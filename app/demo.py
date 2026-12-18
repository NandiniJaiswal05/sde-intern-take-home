"""One disposable synthetic sandbox per hosted browser or HTTP cookie jar."""
import secrets
from collections import OrderedDict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from .api import create_app
from .store import Store


class Sandbox(Store):
    max_log_bytes = 1024 * 1024

    def __init__(self):
        self.directory = TemporaryDirectory(prefix='alcovia-demo-')
        super().__init__(Path(self.directory.name) / 'actions_log.jsonl')


COOKIE = '__Host-alcovia-demo'
sandboxes = OrderedDict()
lock = Lock()
app = create_app(Sandbox(), public_demo=True)


@app.middleware('http')
async def isolate(request, call_next):
    if request.method != 'POST' and request.url.path not in ('/', '/docs', '/tools'):
        return await call_next(request)
    token = request.cookies.get(COOKIE)
    with lock:
        fresh = token not in sandboxes
        if fresh:
            token = secrets.token_urlsafe(32)
            sandboxes[token] = Sandbox()
            if len(sandboxes) > 64:
                sandboxes.popitem(last=False)
        sandboxes.move_to_end(token)
        # The request keeps the directory alive even if the cache evicts it mid-call.
        request.state.sandbox = sandboxes[token]
    response = await call_next(request)
    if fresh:
        response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite='strict', max_age=7200)
    return response
