import json
import os
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

from .schemas import Roadmap, ToolError

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    return json.loads((ROOT / 'data' / f'{name}.json').read_text(encoding='utf8'))


def index(name, key):
    result = {}
    for row in load(name):
        if result.setdefault(row[key], row) != row:
            raise ValueError(f'Conflicting IDs in {name}')
    return result


class Store:
    def __init__(self, log=ROOT / 'actions_log.jsonl'):
        self.log = log
        self.lock = Lock()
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
        self._restore()
        if log.exists():
            for line in log.read_text(encoding='utf8').split('\n'):
                if line:
                    self._apply(json.loads(line))

    def _restore(self):
        self.sessions = self.original.copy()
        self.moves = Counter()
        self.counts = Counter()

    def reset(self):
        self.log.write_bytes(b'')
        self._restore()

    def _apply(self, event):
        self.counts[event['action']] += 1
        if event['action'] == 'reschedule_session':
            details = event['details']
            key = details['session_id']
            self.sessions[key] = dict(self.sessions[key], start=details['new_start'])
            if event['timestamp'][:7] == self.now.strftime('%Y-%m'):
                self.moves[event['student_id']] += 1

    def record(self, action, caller, student_id, details):
        event = dict(action_id=f'ACT-{self.counts.total() + 1:04}', action=action,
                     timestamp=self.now.isoformat(), caller_id=caller.caller_id,
                     role=caller.role, student_id=student_id, details=details)
        line = (json.dumps(event) + '\n').encode()
        # The request holds the lock through validation, append and publication.
        with self.log.open('ab', buffering=0) as stream:
            offset = stream.tell()
            try:
                if stream.write(line) != len(line):
                    raise OSError('Incomplete action log write')
                os.fsync(stream.fileno())
            except OSError:
                stream.truncate(offset)
                raise
        self._apply(event)

    def scope(self, request):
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
        return ids
