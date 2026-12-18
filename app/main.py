import os
from pathlib import Path

from .api import create_app
from .store import ROOT, Store


mode = os.getenv('ALCOVIA_EVALUATION', '1')
directory = ROOT
if mode == '0':
    directory = Path(os.getenv('ALCOVIA_SERVICE_DIR', ''))
    if not directory.is_absolute() or not directory.is_dir() or directory.samefile(ROOT):
        raise ValueError('Set ALCOVIA_SERVICE_DIR to an existing absolute private directory separate from evaluation.')
elif mode != '1':
    raise ValueError('ALCOVIA_EVALUATION must be 0 or 1.')

app = create_app(Store(directory / 'actions_log.jsonl'), evaluation=mode == '1')
