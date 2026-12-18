import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.store import Store


def send(client, tool='log_feedback', key='intent-1', caller='P001', **args):
    body = dict(caller_id=caller, role='parent', args=args)
    return client.post('/tools/' + tool, json=body, headers={'Idempotency-Key': key}).json()


@pytest.mark.parametrize('tool,args', [
    ('log_feedback', dict(student_id='ST001', text='More practice')),
    ('escalate_to_coach', dict(student_id='ST001', reason='timing', summary='Please call')),
    ('reschedule_session', dict(session_id='S001', new_datetime='2026-12-28T07:30:00Z')),
])
def test_concurrent_retries_and_restart(client, store, local_client, tool, args):
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda _: send(client, tool, **args), range(12)))
    assert results[0]['ok'] and all(result == results[0] for result in results)
    with local_client(Store(store.log)) as restarted:
        assert send(restarted, tool, **args) == results[0]
    assert len(store.log.read_bytes().splitlines()) == 1
    assert b'intent-1' not in store.log.read_bytes()


def test_replay_does_not_move_session_back_or_consume_quota(client, store):
    move = dict(tool='reschedule_session', session_id='S001', new_datetime='2026-12-28T07:30:00Z')
    first = send(client, **move)
    later = send(client, key='intent-2', **{**move, 'new_datetime': '2026-12-28T09:30:00Z'})
    assert first['ok'] and later['ok']
    assert send(client, **move) == first
    assert store.moves['ST001'] == 2
    assert store.sessions['S001']['start'] == later['data']['session']['start']


def test_retry_key_is_bound_to_intent_and_current_authorization(client, store):
    args = dict(student_id='ST001', text='First')
    first = send(client, **args)
    assert first['ok']
    changed = send(client, student_id='ST001', text='Second')
    assert changed['error']['code'] == 'invalid_request'
    other = send(client, caller='P002', student_id='ST002', text='First')
    assert other['ok'] and other != first
    store.students['ST001']['parent_ids'].clear()
    assert send(client, **args)['error']['code'] == 'forbidden'
    assert len(store.log.read_bytes().splitlines()) == 2
    assert client.post('/reset').json()['ok']
    assert send(client, caller='P002', student_id='ST002', text='New')['ok']
    assert len(store.log.read_bytes().splitlines()) == 1


def test_failed_write_does_not_claim_key(client, store, monkeypatch):
    args = dict(student_id='ST001', text='Retry')
    with monkeypatch.context() as patch:
        def fail(_):
            raise OSError('flush failed')

        patch.setattr('app.store.os.fsync', fail)
        assert not send(client, **args)['ok']
    assert send(client, **args)['ok']
    assert len(store.log.read_bytes().splitlines()) == 1


def test_workers_share_conflicts_and_reset(client, store, local_client):
    slot = '2026-12-28T07:30:00Z'
    with local_client(Store(store.log)) as other:
        assert send(client, 'reschedule_session', session_id='S001', new_datetime=slot)['ok']
        conflict = send(other, 'reschedule_session', caller='P004', session_id='S002', new_datetime=slot)
        assert conflict['error']['code'] == 'invalid_request'
        request = dict(caller_id='P001', role='parent', args={'student_id': 'ST001'})

        def starts():
            data = other.post('/tools/list_sessions', json=request).json()['data']
            return {r['start'] for r in data['sessions']}

        assert slot in starts()
        assert client.post('/reset').json()['ok']
        assert slot not in starts()
        assert send(other, 'reschedule_session', caller='P004', session_id='S002', new_datetime=slot)['ok']


def test_workers_share_retry_keys_and_counters(client, store, local_client):
    args = dict(student_id='ST001', text='More practice')
    with local_client(Store(store.log)) as other, ThreadPoolExecutor(4) as pool:
        def feedback(i):
            return send([client, other][i % 2], key=f'intent-{i // 2}', **args)['data']['feedback']['feedback_id']

        ids = list(pool.map(feedback, range(16)))
    assert ids[::2] == ids[1::2] and len(set(ids)) == 8
    assert len(store.log.read_bytes().splitlines()) == 8


def test_incomplete_log_cannot_swallow_the_next_write(client, store):
    args = dict(student_id='ST001', text='First')
    assert send(client, **args)['ok']
    with store.log.open('ab') as stream:
        stream.write(b'{"action_id":')
    before = store.log.read_bytes()
    assert not send(client, key='new', **args)['ok']
    assert client.post('/tools/list_students', json=dict(caller_id='ST001', role='teen', args={})).json()['ok']
    with pytest.raises(OSError, match='action log'):
        Store(store.log)
    assert store.log.read_bytes() == before


def test_log_replay_refuses_reassigned_session(client, store):
    assert send(client, 'reschedule_session', session_id='S001', new_datetime='2026-12-28T07:30:00Z')['ok']
    before = store.log.read_bytes().replace(b'ST001', b'ST002')
    store.log.write_bytes(before)
    with pytest.raises(OSError, match='action log'):
        Store(store.log)
    assert store.log.read_bytes() == before


@pytest.mark.parametrize('tool,args,changes', [
    ('reschedule_session', dict(session_id='S001', new_datetime='2026-12-28T07:30:00Z'),
     dict(new_start='2026-12-28T09:30:00Z')),
    ('log_feedback', dict(student_id='ST001', text='First'), dict(text='Changed')),
    ('escalate_to_coach', dict(student_id='ST001', reason='timing', summary='Call'), dict(summary='Changed')),
    ('escalate_to_coach', dict(student_id='ST001', reason='timing', summary='Call'), dict(coach_id='C02')),
])
def test_replay_checks_original_intent_and_generated_fields(client, store, tool, args, changes):
    assert send(client, tool, **args)['ok']
    event = json.loads(store.log.read_bytes())
    event['details'].update(changes)
    damaged = (json.dumps(event) + '\n').encode()
    store.log.write_bytes(damaged)
    with pytest.raises(OSError, match='action log'):
        Store(store.log)
    assert store.log.read_bytes() == damaged


@pytest.mark.parametrize('change', ['winter', 'caller', 'timestamp', 'conflict'])
def test_replay_enforces_rules_even_without_a_key(call, store, change):
    assert call('reschedule_session', 'P001', session_id='S001', new_datetime='2026-12-28T07:30:00Z')['ok']
    event = json.loads(store.log.read_bytes())
    if change == 'winter':
        event['details']['new_start'] = '2027-01-01T10:00:00Z'
    elif change == 'conflict':
        event['details']['new_start'] = store.sessions['S002']['start']
    elif change == 'caller':
        event['caller_id'] = 'P002'
    else:
        event['timestamp'] = '2026-11-21T10:00:00+05:30'
    store.log.write_bytes((json.dumps(event) + '\n').encode())
    with pytest.raises(OSError, match='action log'):
        Store(store.log)


@pytest.mark.parametrize('tool,args,field', [
    ('log_feedback', dict(student_id='ST001', text='More practice'), 'feedback_id'),
    ('escalate_to_coach', dict(student_id='ST001', reason='timing', summary='Please call'), 'task_id'),
    ('escalate_to_coach', dict(student_id='ST001', reason='timing', summary='Please call'), 'coach_id'),
    ('reschedule_session', dict(session_id='S001', new_datetime='2026-12-28T07:30:00Z'), 'new_start'),
])
def test_incomplete_action_is_refused_before_replay(client, store, local_client, tmp_path, tool, args, field):
    assert send(client, tool, **args)['ok']
    event = json.loads(store.log.read_bytes())
    del event['details'][field]
    damaged = (json.dumps(event) + '\n').encode()
    path = tmp_path / 'damaged.jsonl'
    reader = Store(path)
    path.write_bytes(damaged)
    with local_client(reader) as other:
        result = send(other, tool, **args)
        assert result['error']['code'] == 'invalid_request'
    assert not reader.counts and not reader.retries and reader.sessions == reader.original
    with pytest.raises(OSError, match='action log'):
        Store(path)
    assert path.read_bytes() == damaged


def test_old_keys_still_protect_writes_when_retry_cache_fills(client, store, local_client, monkeypatch):
    monkeypatch.setattr(Store, 'retry_limit', 2, raising=False)
    args = dict(student_id='ST001', text='First')
    first = send(client, **args)
    for key in ['another', 'third']:
        assert send(client, key=key, **args)['ok']
    assert len(store.retries) == 2
    assert send(client, **args) == first
    with local_client(Store(store.log)) as restarted:
        assert send(restarted, **args) == first
        assert send(restarted, student_id='ST001', text='Changed')['error']['code'] == 'invalid_request'
    assert len(store.log.read_bytes().splitlines()) == 3


def test_evicted_retry_refuses_changed_log_and_recovers_after_reset(client, store, monkeypatch):
    monkeypatch.setattr(Store, 'retry_limit', 1)
    args = dict(student_id='ST001', text='First')
    first = send(client, **args)
    assert send(client, key='next', **args)['ok']
    damaged = store.log.read_bytes().replace(b'FB-0001', b'FB-9999')
    store.log.write_bytes(damaged)
    assert send(client, **args)['error']['code'] == 'invalid_request'
    assert store.log.read_bytes() == damaged
    assert client.post('/reset').json()['ok']
    assert send(client, **args) == first
    assert len(store.log.read_bytes().splitlines()) == 1


def test_retry_index_failure_precedes_commit(client, store, monkeypatch):
    monkeypatch.setattr(Store, 'retry_limit', 1)
    args = dict(student_id='ST001', text='First')
    first = send(client, **args)
    before = store.log.read_bytes()

    def unavailable(*a, **kw):
        raise sqlite3.OperationalError('Out of temporary space')

    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, 'connect', unavailable)
        assert send(client, key='next', **args)['error']['code'] == 'invalid_request'
    assert store.log.read_bytes() == before
    assert send(client, key='next', **args)['ok']
    assert send(client, **args) == first
