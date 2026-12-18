"""Optional Node 20+ retry simulation: python -m tests.playground."""
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from app.api import create_app
from app.store import Store


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        app = create_app(Store(Path(folder) / 'actions_log.jsonl'))
        with TestClient(app, base_url='http://localhost', client=('127.0.0.1', 1234)) as client:
            page = client.get('/')
            page.raise_for_status()
            subprocess.run(['node', Path(__file__).with_suffix('.mjs')], input=page.content, check=True)
    print('Playground retry simulation passed')
