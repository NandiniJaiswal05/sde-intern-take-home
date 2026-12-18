import json
import re

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.store import Store


def test_evaluation_routes_require_local_peer(store):
    with TestClient(create_app(store), base_url='http://localhost', client=('192.0.2.1', 1234)) as remote:
        assert remote.get('/').status_code == 403
        assert remote.post('/reset').status_code == 403
        assert remote.post('/tools/list_students', json={'role': 'teen', 'caller_id': 'ST001', 'args': {}}).status_code == 403
    assert not store.log.exists()


def test_synthetic_peer_has_no_evaluation_exemption(store):
    with TestClient(create_app(store)) as synthetic:
        assert synthetic.post('/reset').status_code == 403
    assert not store.log.exists()


def test_public_demo_has_isolated_bounded_state(store):
    from app.demo import COOKIE, app, sandboxes

    origin = 'https://demo.example'
    with TestClient(app, base_url=origin, client=('192.0.2.1', 1234)) as remote:
        assert 'synthetic' in remote.get('/').text
        demo_store = sandboxes[remote.cookies[COOKIE]]
        assert len(remote.get('/tools').json()) == 8
        body = dict(role='parent', caller_id='P001', args=dict(student_id='ST001', text='Test'))
        assert remote.post('/tools/log_feedback', json=body, headers={'Origin': origin}).json()['ok']
        assert not remote.post('/reset', headers={'Origin': 'https://other.example'}).json()['ok']
        assert demo_store.log.read_bytes()
        assert remote.post('/reset').json()['ok']
        assert not demo_store.log.read_bytes() and not store.log.exists()


def test_reviewers_have_separate_moves_retries_and_resets():
    from app.demo import app

    origin = 'https://demo.example'
    move = dict(role='parent', caller_id='P001', args=dict(session_id='S001', new_datetime='2026-12-28T07:30:00Z'))
    listing = dict(role='parent', caller_id='P001', args=dict(student_id='ST001'))

    def starts(client):
        rows = client.post('/tools/list_sessions', json=listing).json()['data']['sessions']
        return {r['start'] for r in rows}

    with TestClient(app, base_url=origin) as first, TestClient(app, base_url=origin) as second:
        response = first.get('/')
        second.get('/docs')
        initial = starts(second)
        assert first.post('/tools/reschedule_session', json=move, headers={'Idempotency-Key': 'one'}).json()['ok']
        assert starts(second) == initial
        assert second.post('/reset').json()['ok']
        assert move['args']['new_datetime'] in starts(first)
        move['args']['new_datetime'] = '2026-12-28T09:30:00Z'
        assert second.post('/tools/reschedule_session', json=move, headers={'Idempotency-Key': 'one'}).json()['ok']
        assert move['args']['new_datetime'] not in starts(first)
        cookie = response.headers['set-cookie'].lower()
        assert all(flag in cookie for flag in ('secure', 'httponly', 'samesite=strict'))


def test_full_demo_refuses_new_writes_without_losing_retry(client, store, monkeypatch):
    body = dict(role='parent', caller_id='P001', args=dict(student_id='ST001', text='Test'))
    url = '/tools/log_feedback'
    headers = {'Idempotency-Key': 'first'}
    saved = client.post(url, json=body, headers=headers).json()
    monkeypatch.setattr(store, 'max_log_bytes', store.log.stat().st_size, raising=False)
    assert not client.post(url, json=body).json()['ok']
    assert client.post(url, json=body, headers=headers).json() == saved
    assert client.post('/reset').json()['ok']
    assert client.post(url, json=body).json()['ok']


@pytest.mark.parametrize('headers', [
    {'Host': 'other.example', 'Origin': 'http://other.example'},
    {'Sec-Fetch-Site': 'cross-site'},
    [('Origin', 'http://localhost'), ('Origin', 'http://other.example')],
])
def test_browser_guard_fails_closed(client, store, headers):
    response = client.post('/reset', headers=headers)
    assert not store.log.exists()
    assert response.json()['error']['code'] == 'forbidden'
    assert response.headers['cache-control'] == 'no-store'


@pytest.mark.parametrize('base', ['http://127.0.0.1:8000', 'http://localhost', 'http://[::1]:8000'])
def test_local_playground_policy(store, base):
    with TestClient(create_app(store), base_url=base, client=('127.0.0.1', 1234)) as browser:
        page = browser.get('/')
        assert page.status_code == 200
        policy = page.headers['content-security-policy']
        assert "default-src 'none'" in policy and "connect-src 'self'" in policy
        assert 'unsafe-inline' not in policy and 'unsafe-eval' not in policy
        nonce = re.search(r"script-src 'nonce-([^']+)'", policy)[1]
        assert page.text.count(f'nonce="{nonce}"') == 2
        assert nonce not in browser.get('/').text
        body = dict(caller_id='ST001', role='teen', args={})
        assert browser.post('/tools/list_students', json=body, headers={'Origin': base}).json()['ok']


@pytest.mark.parametrize('content', [
    b'{"caller_id":"P002","caller_id":"P001","role":"parent","args":{"student_id":"ST001","text":"ok"}}',
    b'{"caller_id":"P001","role":"parent","args":{"student_id":"ST001","text":"one","text":"two"}}',
])
def test_ambiguous_json_does_not_create_an_action(client, store, content):
    response = client.post('/tools/log_feedback', content=content, headers={'Content-Type': 'application/json'})
    assert not store.log.exists()
    assert response.json()['error']['code'] == 'invalid_request'
    assert 'only once' in response.json()['error']['message']


def test_retry_key_is_unambiguous(client, store):
    body = dict(caller_id='ST001', role='teen', args=dict(student_id='ST001', text='Hello'))
    headers = [('Idempotency-Key', 'first'), ('Idempotency-Key', 'second')]
    response = client.post('/tools/log_feedback', json=body, headers=headers)
    assert not store.log.exists()
    assert response.json()['error']['code'] == 'invalid_request'


def test_log_rejects_multiple_links(store, call):
    original = store.log.with_name('other.jsonl')
    original.touch()
    store.log.hardlink_to(original)
    response = call('log_feedback', 'ST001', student_id='ST001', text='Private message')
    assert not response['ok']
    assert original.read_bytes() == b''


def test_retry_cannot_return_details_for_a_different_student(store, client):
    body = dict(caller_id='P001', role='parent', args=dict(student_id='ST001', reason='timing', summary='Call'))
    response = client.post('/tools/escalate_to_coach', json=body, headers={'Idempotency-Key': 'first'})
    assert response.json()['ok']
    event = json.loads(store.log.read_bytes())
    event['details']['student_id'] = 'ST002'
    store.log.write_text(json.dumps(event) + '\n', encoding='utf8')
    with pytest.raises(OSError, match='action log'):
        Store(store.log)


def test_https_service_has_transport_protection(store):
    with TestClient(create_app(store, evaluation=False), base_url='https://localhost') as api:
        response = api.get('/tools')
        assert response.headers['strict-transport-security'] == 'max-age=31536000'
        assert response.headers['referrer-policy'] == 'no-referrer'
