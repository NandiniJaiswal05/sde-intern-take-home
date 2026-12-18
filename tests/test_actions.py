import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from app.store import Store


def move(call, who='P014', session='S005', start='2026-12-28T17:30:00+05:30'):
    return call('reschedule_session', who, session_id=session, new_datetime=start)


@pytest.mark.parametrize('who,session,code', [
    ('P001', 'S005', 'forbidden'), ('ST007', 'S007', 'invalid_request'),
    ('P005', 'S009', 'invalid_request'), ('ST002', 'S006', 'invalid_request'),
    ('ST003', 'S010', 'invalid_request'), ('P004', 'S999', 'forbidden'),
])
def test_ineligible_session(call, store, who, session, code):
    assert move(call, who, session)['error']['code'] == code
    assert not store.log.exists() and store.sessions == store.original


def test_missing_and_inaccessible_sessions_are_indistinguishable(call, store):
    assert move(call, 'P001', 'S005') == move(call, 'P001', 'S999')
    assert not store.log.exists()


@pytest.mark.parametrize('body', [b'{"confirm":false}', b'null', b' ', b'{}'])
def test_reset_rejects_nonempty_body(client, store, call, body):
    assert move(call)['ok']
    before = store.log.read_bytes()
    response = client.post('/reset', content=body)
    assert response.json()['error']['code'] == 'invalid_request'
    assert store.log.read_bytes() == before and store.moves['ST014'] == 1


def test_reset_failure_preserves_state(client, store, call, monkeypatch):
    assert move(call)['ok']
    before = store.log.read_bytes()

    def fail(source, target):
        raise OSError('reset failed')

    monkeypatch.setattr('app.store.os.replace', fail)
    assert not client.post('/reset').json()['ok']
    assert store.log.read_bytes() == before and store.moves['ST014'] == 1
    assert Store(store.log).sessions == store.sessions


@pytest.mark.parametrize('start', [
    '2026-12-28T16:30:00', '2027-02-29T15:00:00Z', '2026-12-21T04:30:00Z',
    '2026-12-29T11:00:00Z', '2026-12-29T23:30:00+05:30', '2026-12-30T00:00:00+05:30',
    '2027-01-03T18:29:59Z', '9999-12-31T23:59:59Z',
])
def test_replacement_refusals(call, start):
    assert move(call, start=start)['error']['code'] == 'invalid_request'


@pytest.mark.parametrize('start', [
    '2026-12-21T10:00:01+05:30', '2026-12-22T23:59:00+05:30',
    '2026-12-23T03:00:00+05:30', '2036-07-14T15:00:00+05:30',
    '2027-01-03T18:30:00Z',  # exactly midnight Jan 4 IST: outside break but overnight
])
def test_unconfirmed_slots_need_coach_without_consuming_quota(call, store, start):
    result = move(call, start=start)
    assert result['error']['code'] == 'needs_clarification'
    assert 'coach' in result['error']['message']
    assert not store.log.exists() and not store.moves and store.sessions == store.original


@pytest.mark.parametrize('minutes,ok', [(719, False), (720, True), (721, True)])
def test_notice_on_original_only(call, store, minutes, ok):
    store.sessions['S005'] = dict(store.sessions['S005'], start=(store.now + timedelta(minutes=minutes)).isoformat())
    assert move(call, start='2026-12-21T11:00:00+05:30')['ok'] is ok


def test_student_and_mentor_partial_overlap_and_adjacent(call):
    student = move(call, 'P004', 'S003', '2026-12-24T16:30:00+05:30')
    mentor = move(call, 'P004', 'S003', '2026-12-26T12:30:00Z')
    assert student == mentor and student['error']['code'] == 'invalid_request'
    assert 'ST012' not in str(mentor) and 'S060' not in str(mentor)
    assert move(call, 'P004', 'S003', '2026-12-24T17:45:00+05:30')['ok']


def test_move_one_child_restart_then_reset_twice(call, client, store):
    def schedule(sid):
        return call('list_sessions', 'P004', student_id=sid, status='upcoming')['data']['sessions']
    kabir, anaya = schedule('ST005'), schedule('ST006')
    start = '2027-01-04T02:30:00Z'  # first daytime slot after winter break: 08:00 IST
    assert move(call, 'P004', 'S004', start)['ok']
    assert schedule('ST005') == kabir and schedule('ST006')[-1]['start'] == start
    replay = Store(store.log)
    assert replay.sessions['S004']['start'] == start and replay.moves['ST006'] == 1
    for _ in range(2):
        assert client.post('/reset').json() == {'ok': True, 'data': {}}
        assert schedule('ST006') == anaya and not store.moves and not store.log.read_bytes()


def test_quota_shared_across_roles(call, store):
    for day, who in enumerate(['P006', 'P007', 'ST008'], 22):
        assert move(call, who, 'S044', f'2026-12-{day}T08:00:00Z')['ok']
    before = store.log.read_bytes()
    assert move(call, 'C01', 'S044', '2027-01-08T08:00:00Z')['error']['code'] == 'invalid_request'
    assert store.log.read_bytes() == before and store.sessions['S044']['start'] == '2026-12-24T08:00:00Z'


def test_concurrent_bookings(call, store):
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda sid: move(call, 'C01', sid), ['S001', 'S002']))
    assert sum(r['ok'] for r in results) == 1
    assert len(store.log.read_bytes().splitlines()) == 1


def test_failed_disk_flush_rolls_back(call, store, monkeypatch):
    assert call('log_feedback', 'ST001', student_id='ST001', text='Great workshop')['ok']
    before = store.log.read_bytes()

    def fail(_):
        raise OSError('disk error')

    monkeypatch.setattr('app.store.os.fsync', fail)
    assert not move(call)['ok']
    assert store.log.read_bytes() == before and store.sessions == store.original and not store.moves


def test_paused_support_and_audit(call, store):
    store.students['ST014']['status'] = 'paused'
    assert not move(call)['ok']
    text = 'Workshop\n{"action":"reschedule_session"}'
    for who in ('ST013', 'P013'):
        assert call('log_feedback', who, student_id='ST013', text=text)['ok']
    assert call('escalate_to_coach', 'P013', student_id='ST013', reason='pause', summary='Resume?')['ok']
    events = [json.loads(line) for line in store.log.read_bytes().splitlines()]
    assert len(events) == len({e['action_id'] for e in events}) == 3
    assert all(e['timestamp'] == store.now.isoformat() for e in events)
    assert events[0]['details']['text'] == text
    assert events[0]['details']['feedback_id'] != events[1]['details']['feedback_id']


def test_no_self_escalation_or_unverified_assignment(call, store):
    args = dict(student_id='ST001', reason='mentor', summary='Change mentor')
    assert call('escalate_to_coach', 'C01', **args)['error']['code'] == 'forbidden'
    store.coaches['C01']['student_ids'].remove('ST001')
    assert call('escalate_to_coach', 'P001', **args)['error']['code'] == 'needs_clarification'
    assert not store.log.exists()
