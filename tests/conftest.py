import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / 'actions_log.jsonl')


@pytest.fixture
def client(store):
    with TestClient(create_app(store)) as api:
        yield api


@pytest.fixture
def call(client):
    def invoke(tool, caller, **args):
        role = {'S': 'teen', 'P': 'parent', 'C': 'coach'}[caller[0]]
        response = client.post(f'/tools/{tool}', json={'caller_id': caller, 'role': role, 'args': args})
        assert response.status_code == 200
        result = response.json()
        if not result['ok']:
            assert set(result) == {'ok', 'error'}
            assert set(result['error']) == {'code', 'message'}
            assert result['error']['message']
        return result
    return invoke
