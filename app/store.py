import json
import os
import sqlite3
import stat
from collections import Counter, OrderedDict, defaultdict
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from zoneinfo import ZoneInfo

from .schemas import Move, Request, Roadmap, Student, ToolError
from .tools import actions

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    return json.loads((ROOT / 'data' / f'{name}.json').read_text(encoding='utf8'))


def digest(*values):
    return sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def private_file(path, flags):
    # opener for the log and lock: never follow links or write through a shared inode.
    if os.path.islink(path):
        raise OSError('Unsafe action log path')
    fd = os.open(path, flags | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0), 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError('Expected a private regular file')
        return fd
    except OSError:
        os.close(fd)
        raise


@contextmanager
def exclusive_log(log):
    # Lock a stable sibling because reset replaces the log itself. Close releases the lock.
    with open(log.with_suffix('.lock'), 'a+b', opener=private_file) as handle:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def index(name, key):
    result = {}
    for row in load(name):
        if result.setdefault(row[key], row) != row:
            raise ValueError(f'Conflicting IDs in {name}')
    return result


class Store:
    retry_limit = 4096
    max_log_bytes = None
    _history = None

    def __init__(self, log):
        self.log = log
        self._lock = Lock()
        meta = load('meta')
        self.zone = ZoneInfo(meta['timezone'])
        self.now = datetime.fromisoformat(meta['now']).astimezone(self.zone)
        self.students = index('students', 'student_id')
        self.parents = index('parents', 'parent_id')
        self.coaches = index('coaches', 'coach_id')
        self.roadmaps = {r['student_id']: Roadmap.model_validate(r) for r in load('roadmaps')}
        self.progress = defaultdict(list)
        for row in load('progress_logs'):
            sid = row['student_id'].upper()
            day = row['date']
            if '/' in day:
                day = datetime.strptime(day, '%d/%m/%Y').date().isoformat()
            self.progress[sid].append(dict(student_id=sid, date=day, text=row['text'], log_id=row['log_id']))
        for entries in self.progress.values():
            entries.sort(key=lambda e: e['date'])
        self.faqs = load('faqs')
        self.original = index('sessions', 'session_id')
        # Moves only change start times. Index stable IDs, then read the current row on each call.
        self.by_student = defaultdict(list)
        self.by_mentor = defaultdict(list)
        for key, row in self.original.items():
            self.by_student[row['student_id']].append(key)
            if row['status'] == 'scheduled':
                self.by_mentor[row['mentor_id']].append(key)
        self._restore()
        if log.exists():
            with exclusive_log(log):
                self._sync()

    def _restore(self):
        self._offset = 0
        self._inode = None
        self.sessions = self.original.copy()
        self.moves = Counter()
        self.counts = Counter()
        self.retries = OrderedDict()
        if self._history is not None:
            self._history.close()
            self._history = None

    @contextmanager
    def transaction(self):
        with self._lock, exclusive_log(self.log):
            try:
                self._sync()
                yield
            except sqlite3.Error as exc:
                self._restore()
                raise OSError('Retry index unavailable') from exc

    def _sync(self):
        """Replay only complete records appended by other workers since our last call."""
        if not self.log.exists() and self._offset == 0:
            return
        with open(self.log, 'rb', opener=private_file) as stream:
            stat = os.fstat(stream.fileno())
            if self._inode != stat.st_ino:
                self._restore()
                self._inode = stat.st_ino
            if stat.st_size < self._offset:
                raise OSError('Truncated action log')
            stream.seek(self._offset)
            for line in stream:
                try:
                    event = json.loads(line)
                    expected = f'ACT-{self.counts.total() + 1:04}'
                    if not line.endswith(b'\n') or event['action_id'] != expected:
                        raise ValueError('Incomplete or out-of-order record')
                    self._validate_record(event)
                    if 'retry_key' in event:
                        if self._location(event['retry_key']) is not None:
                            raise ValueError('Repeated retry key')
                        self._reserve_retry()
                    self._apply(event, line)
                except (KeyError, TypeError, ValueError, ToolError, RecursionError, sqlite3.Error) as exc:
                    self._restore()
                    raise OSError('Invalid action log; inspect before restarting') from exc
                self._offset += len(line)

    def reset(self):
        with self._lock, exclusive_log(self.log):
            with NamedTemporaryFile(dir=self.log.parent, delete_on_close=False) as empty:
                empty.close()
                os.replace(empty.name, self.log)
            self._restore()

    def _validate_record(self, event):
        # Rebuild the request and run the same side-effect-free checks as a live action.
        action = event['action']
        model, prepare = actions[action]
        sid = event['student_id']
        details = event['details']
        if event['timestamp'] != self.now.isoformat():
            raise ValueError('Unexpected dataset timestamp')
        if model is Move:
            raw = dict(session_id=details['session_id'], new_datetime=details['new_start'])
        else:
            raw = {field: details[field] for field in model.model_fields if field != 'student_id'}
            raw['student_id'] = sid
        caller = Request(role=event['role'], caller_id=event['caller_id'], args=raw)
        allowed = self.scope(caller, action)
        args = model.model_validate(raw)
        if self.authorized_target(args, allowed) != sid or prepare(self, caller, args, allowed) != details:
            raise ValueError('Inconsistent action details')
        if 'retry_key' in event or 'request_hash' in event:
            key = event['retry_key']
            if len(key) != 64 or bytes.fromhex(key).hex() != key or event['request_hash'] != digest(action, sid, raw):
                raise ValueError('Invalid retry metadata')

    def _reserve_retry(self):
        # Make room before committing. Only hashed keys, offsets and checksums spill to temporary storage.
        if len(self.retries) < self.retry_limit:
            return
        if self._history is None:
            self._history = sqlite3.connect('', check_same_thread=False, autocommit=True)
            self._history.execute('CREATE TABLE history (key TEXT PRIMARY KEY, pos INTEGER, checksum BLOB)')
        old_key, location = self.retries.popitem(last=False)
        self._history.execute('INSERT INTO history VALUES (?, ?, ?)', (old_key, *location))

    def _apply(self, event, line):
        action = event['action']
        details = event['details']
        if 'retry_key' in event:
            self.retries[event['retry_key']] = (self._offset, sha256(line).digest())
        if action == 'reschedule_session':
            key = details['session_id']
            self.sessions[key] = dict(self.sessions[key], start=details['new_start'])
            self.moves[event['student_id']] += 1
        self.counts[action] += 1

    def _location(self, scoped):
        location = self.retries.get(scoped)
        if location is None and self._history is not None:
            location = self._history.execute('SELECT pos, checksum FROM history WHERE key=?', (scoped,)).fetchone()
        return location

    def _previous_action(self, scoped):
        location = self._location(scoped)
        if location is None:
            return None
        offset, checksum = location
        with open(self.log, 'rb', opener=private_file) as stream:
            stream.seek(offset)
            line = stream.readline()
        if sha256(line).digest() != checksum:
            raise OSError('Changed action log record')
        event = json.loads(line)
        return event['request_hash'], event['details']

    def run_action(self, action, caller, student_id, key, prepare):
        # Authorization precedes replay; the lock covers lookup, validation and commit.
        retry = {}
        if key is not None:
            scoped = digest(caller.role, caller.caller_id, key)
            fingerprint = digest(action, student_id, caller.args)
            saved = self._previous_action(scoped)
            if saved is not None:
                previous, details = saved
                if previous != fingerprint:
                    raise ToolError('invalid_request', 'Use a new Idempotency-Key for a different action.')
                return details
            retry = dict(retry_key=scoped, request_hash=fingerprint)
        details = prepare()
        if retry:
            self._reserve_retry()
        event = dict(action_id=f'ACT-{self.counts.total() + 1:04}', action=action,
                     timestamp=self.now.isoformat(), caller_id=caller.caller_id,
                     role=caller.role, student_id=student_id, details=details, **retry)
        line = (json.dumps(event) + '\n').encode()
        if self.max_log_bytes is not None and self._offset + len(line) > self.max_log_bytes:
            raise ToolError('invalid_request', 'Demo storage full. Reset the demo before adding more actions.')
        # The request holds the lock through validation, append and publication.
        with open(self.log, 'ab', buffering=0, opener=private_file) as stream:
            self._inode = os.fstat(stream.fileno()).st_ino
            offset = stream.tell()
            try:
                if stream.write(line) != len(line):
                    raise OSError('Incomplete action log write')
                os.fsync(stream.fileno())
            except OSError:
                stream.truncate(offset)
                raise
        self._apply(event, line)
        self._offset += len(line)
        return details

    def authorized_target(self, args, allowed):
        if isinstance(args, Move):
            session = self.original.get(args.session_id)
            if not session or session['student_id'] not in allowed:
                raise ToolError('forbidden', 'Use a session from list_sessions for this caller.')
            return session['student_id']
        if isinstance(args, Student):
            if args.student_id not in allowed:
                raise ToolError('forbidden', 'Use only records available to this caller.')
            return args.student_id

    def scope(self, request, name):
        caller = request.caller_id
        if request.role == 'teen':
            ids = {caller} & self.students.keys()
        elif request.role == 'parent':
            linked = self.parents.get(caller, {}).get('student_ids', [])
            ids = {i for i in linked if caller in self.students.get(i, {}).get('parent_ids', [])}
        else:
            linked = self.coaches.get(caller, {}).get('student_ids', [])
            ids = {i for i in linked if self.students.get(i, {}).get('coach_id') == caller}
        if not ids:
            raise ToolError('forbidden', 'Check the signed-in identity and role.')
        if name == 'escalate_to_coach' and request.role == 'coach':
            raise ToolError('forbidden', 'Only teens and parents can request a coach task.')
        return ids
