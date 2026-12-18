"""Public synthetic demo. One worker, disposable state, no service storage."""
from pathlib import Path
from tempfile import TemporaryDirectory

from .api import create_app
from .store import Store


directory = TemporaryDirectory(prefix='alcovia-demo-')
demo_store = Store(Path(directory.name) / 'actions_log.jsonl')
demo_store.max_log_bytes = 8 * 1024 * 1024
app = create_app(demo_store, public_demo=True)
