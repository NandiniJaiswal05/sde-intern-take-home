import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / 'actions_log.jsonl')


@pytest.fixture
def local_client():
    def connect(store):
        return TestClient(create_app(store), base_url='http://localhost', client=('127.0.0.1', 1234))
    return connect


@pytest.fixture
def client(store, local_client):
    with local_client(store) as api:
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
