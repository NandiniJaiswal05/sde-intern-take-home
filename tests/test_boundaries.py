import runpy
import shutil

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.store import ROOT, Store


@pytest.mark.parametrize('content', [b'{', b'\xff', b'[]', b'null'])
def test_invalid_json_never_writes(client, store, content):
    response = client.post('/tools/log_feedback', content=content, headers={'Content-Type': 'application/json'})
    assert response.json()['error']['code'] == 'invalid_request'
    assert not store.log.exists()


@pytest.mark.parametrize('field,value', [
    ('text', 'x' * 8193), ('text', '\u0000'), ('text', '\u200b'), ('text', ['a']),
    ('student_id', 1), ('caller_id', 'P001'), ('role', 'coach'),
], ids=['too long', 'null byte', 'invisible', 'array', 'numeric ID', 'nested caller', 'nested role'])
def test_invalid_action_arguments(call, store, field, value):
    args = {'student_id': 'ST001', 'text': 'Original'}
    args[field] = value
    result = call('log_feedback', 'ST001', **args)
    assert result['error']['code'] == 'invalid_request'
    assert not store.log.exists()


def test_body_limit_applies_to_streams(client, store):
    body = (chunk for chunk in [b' ' * 65536, b'{}'])
    response = client.post('/tools/log_feedback', content=body, headers={'Content-Type': 'application/json'})
    assert response.status_code == 413
    assert not store.log.exists()


def test_catalog_limits_match_validation(client, call):
    catalog = {t['name']: t['parameters']['properties'] for t in client.get('/tools').json()}
    assert catalog['search_faqs']['query']['maxLength'] == 1024
    assert call('search_faqs', 'P001', query='a' * 1025)['error']['code'] == 'invalid_request'
    assert catalog['escalate_to_coach']['reason']['maxLength'] == 256


def test_same_origin_playground_can_read_without_caching(client):
    body = dict(caller_id='ST001', role='teen', args={})
    response = client.post('/tools/list_students', json=body, headers={'Origin': 'http://localhost'})
    assert response.json()['ok'] and response.headers['cache-control'] == 'no-store'


def test_cross_origin_reset_preserves_log(client, store, call):
    assert call('log_feedback', 'ST001', student_id='ST001', text='First')['ok']
    before = store.log.read_bytes()
    response = client.post('/reset', headers={'Origin': 'https://other.example'})
    assert response.json()['error']['code'] == 'forbidden'
    assert store.log.read_bytes() == before


def test_service_mode_excludes_evaluation_routes(store):
    with TestClient(create_app(store, evaluation=False)) as client:
        assert client.get('/').status_code == client.get('/docs').status_code == 404
        assert client.post('/reset').status_code == 404
        assert len(client.get('/tools').json()) == 8
        assert not store.log.exists()


def test_evaluation_reset_cannot_erase_service_actions(tmp_path, monkeypatch):
    # Run both entry points against a disposable copy of the dataset.
    shutil.copytree(ROOT / 'data', tmp_path / 'data')
    monkeypatch.setattr('app.store.ROOT', tmp_path)
    private = tmp_path / 'private'
    private.mkdir()
    monkeypatch.setenv('ALCOVIA_SERVICE_DIR', str(private))
    monkeypatch.setenv('ALCOVIA_EVALUATION', '0')
    service = runpy.run_module('app.main')['app']
    monkeypatch.delenv('ALCOVIA_EVALUATION')
    evaluation = runpy.run_module('app.main')['app']
    slot = '2026-12-28T07:30:00Z'
    body = dict(role='parent', caller_id='P001', args=dict(session_id='S001', new_datetime=slot))
    with TestClient(service) as api, TestClient(evaluation, base_url='http://localhost', client=('127.0.0.1', 1234)) as local:
        assert api.post('/tools/reschedule_session', json=body).json()['ok']
        assert local.post('/reset').json()['ok']
        body['args'] = {'student_id': 'ST001'}
        rows = api.post('/tools/list_sessions', json=body).json()['data']['sessions']
        assert slot in {r['start'] for r in rows}
    assert (tmp_path / 'actions_log.jsonl').read_bytes() == b''
    assert Store(private / 'actions_log.jsonl').sessions['S001']['start'] == slot


def test_service_refuses_evaluation_directory(monkeypatch, tmp_path):
    monkeypatch.setattr('app.store.ROOT', tmp_path)
    monkeypatch.setenv('ALCOVIA_EVALUATION', '0')
    monkeypatch.setenv('ALCOVIA_SERVICE_DIR', str(tmp_path))
    with pytest.raises(ValueError, match='ALCOVIA_SERVICE_DIR'):
        runpy.run_module('app.main')


@pytest.mark.parametrize('caller', ['P001', 'ST001', 'C01'])
def test_no_cross_student_actions(call, store, caller):
    for tool, args in [('log_feedback', dict(text='hello')),
                       ('escalate_to_coach', dict(reason='mentor', summary='please call'))]:
        result = call(tool, caller, student_id='ST003', **args)
        assert result['error']['code'] == 'forbidden'
        assert 'ST003' not in str(result)
    assert not store.log.exists()


def test_stale_relationships_are_not_enough(call, store):
    store.students['ST005']['parent_ids'].remove('P004')
    store.students['ST005']['coach_id'] = 'C02'
    for caller in ['P004', 'C01', 'C02']:
        students = call('list_students', caller)['data']['students']
        assert 'ST005' not in {row['student_id'] for row in students}
        assert call('get_progress', caller, student_id='ST005')['error']['code'] == 'forbidden'
