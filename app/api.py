import json
import re
import secrets
from contextlib import nullcontext
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Header, Path as PathParam, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import ValidationError
from starlette.datastructures import MutableHeaders

from . import schemas as s
from .store import Store, load
from .tools import action_result, actions, registry


def failure(code, message, status=200):
    return JSONResponse({'ok': False, 'error': {'code': code, 'message': message}}, status_code=status)


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise s.ToolError('invalid_request', 'Provide each JSON field only once.')
    return fields


class StrictRequest(Request):
    async def json(self):
        return json.loads(await self.body(), object_pairs_hook=unique_fields)


class ToolRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def checked(request: Request):
            if len(request.headers.getlist('idempotency-key')) > 1:
                raise s.ToolError('invalid_request', 'Provide only one Idempotency-Key.')
            return await handle(StrictRequest(request.scope, request.receive))

        return checked


class BrowserProtection:
    def __init__(self, app, evaluation):
        self.app = app
        self.evaluation = evaluation

    def refusal(self, request):
        headers = request.headers
        hosts = headers.getlist('host')
        if len(hosts) != 1:
            return failure('forbidden', 'Invalid service host.', 403)
        host = hosts[0].lower()
        if self.evaluation:
            peer = request.client.host if request.client else None
            local = peer in {'127.0.0.1', '::1'} and re.fullmatch(r'(localhost|127\.0\.0\.1|\[::1\])(:[0-9]+)?', host)
            if not local:
                return failure('forbidden', 'Evaluation mode is local only.', 403)
        if request.method == 'POST':
            origins = headers.getlist('origin')
            if origins and origins != [f'{request.scope["scheme"]}://{host}']:
                return failure('forbidden', 'Use the same origin as the service.')
            if headers.get('sec-fetch-site', 'same-origin') != 'same-origin':
                return failure('forbidden', 'Cross-site submissions are disabled.')

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message['type'] == 'http.response.start':
                headers = MutableHeaders(scope=message)
                headers['Cache-Control'] = 'no-store'
                headers['X-Frame-Options'] = 'DENY'
                headers['X-Content-Type-Options'] = 'nosniff'
                headers['Referrer-Policy'] = 'no-referrer'
                headers['Cross-Origin-Resource-Policy'] = 'same-origin'
                headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
                if scope['scheme'] == 'https' and not self.evaluation:
                    headers['Strict-Transport-Security'] = 'max-age=31536000'
            await send(message)

        response = self.refusal(Request(scope))
        await (response or self.app)(scope, receive, send_with_headers)


def create_app(store: Store, *, evaluation=True, public_demo=False):
    clock = f'{store.now.isoformat()} ({store.zone.key})'
    samples = load('sample_calls') if evaluation else []
    examples = {sample['tool']: {'value': sample['request']} for sample in samples}
    api = FastAPI(title='Alcovia assistant tools', max_body_size=65536,
                  description=f'Dataset time: {clock}. Select a tool name and its matching request example. '
                              'See GET /tools for argument schemas. Keep cookies for consecutive hosted calls.',
                  openapi_url='/openapi.json' if evaluation else None)
    api.add_middleware(BrowserProtection, evaluation=evaluation and not public_demo)

    @api.exception_handler(400)
    @api.exception_handler(RequestValidationError)
    async def invalid_body(_, error):
        # FastAPI wraps exceptions raised by Request.json() in HTTP 400.
        if isinstance(error.__cause__, s.ToolError):
            return failure(error.__cause__.code, str(error.__cause__))
        return failure('invalid_request', 'Send JSON with caller_id, role (teen, parent or coach), and args.')

    @api.exception_handler(s.ToolError)
    async def refused(_, error):
        return failure(error.code, str(error))

    @api.exception_handler(OSError)
    async def write_failed(_, error):
        return failure('invalid_request', 'Storage unavailable. Check the current state before retrying.')

    catalog = JSONResponse([
        dict(name=name, description=fn.__doc__ + (f' Now: {clock}.' if model in (s.Progress, s.Sessions, s.Move) else ''),
             parameters=model.model_json_schema())
        for name, (model, fn) in registry.items()
    ]).body

    @api.get('/tools')
    async def discover():
        return Response(catalog, media_type='application/json')

    def request_store(request: Request):
        return request.state.sandbox if public_demo else store

    def invoke(name: str = PathParam(json_schema_extra={'enum': list(registry)}),
               body: s.Request = Body(openapi_examples=examples), store: Store = Depends(request_store),
               idempotency_key: str | None = Header(None, pattern=r'^[!-~]{1,128}$')):
        if name not in registry:
            raise s.ToolError('not_found', 'Unknown tool. See GET /tools.')
        model, fn = registry[name]
        allowed = store.scope(body, name)
        try:
            args = model.model_validate(body.args)
        except ValidationError as exc:
            issues = exc.errors(include_input=False)
            if all(e['type'] == 'missing' for e in issues):
                fields = ', '.join(e['loc'][0] for e in issues)
                return failure('needs_clarification', f'Ask the user for: {fields}.')
            issue = issues[0]
            field = issue['loc'][0] if issue['loc'] else None
            if issue['type'] == 'extra_forbidden':
                return failure('invalid_request', f'Remove unexpected arguments. See GET /tools for {name}.')
            if field in ('from', 'to'):
                return failure('invalid_request', f"Use a valid calendar date for '{field}' (YYYY-MM-DD).")
            if field == 'new_datetime':
                return failure('invalid_request', "Use an ISO timestamp with offset for 'new_datetime', e.g. 2026-12-28T17:30:00+05:30.")
            if field == 'status':
                return failure('invalid_request', "Use 'upcoming' or 'past' for status, or omit it.")
            if field == 'text' and issue['type'] in ('string_too_short', 'string_pattern_mismatch'):
                return failure('invalid_request', 'Please enter your feedback.')
            return failure('invalid_request', f"Check '{field}': {issue['msg']}.")

        target = store.authorized_target(args, allowed)
        action = name in actions
        with store.transaction() if action or isinstance(args, s.Sessions) else nullcontext():
            if action:
                details = store.run_action(name, body, target, idempotency_key,
                                           lambda: fn(store, body, args, allowed))
                data = action_result(store, name, target, details)
            else:
                data = fn(store, body, args, allowed)
            return {'ok': True, 'data': data}

    responses = {
        200: {'model': s.Success | s.Refusal, 'description': 'Inspect ok first. forbidden: stop; not_found: no record; '
              'invalid_request: correct the request; needs_clarification: ask before acting.',
              'content': {'application/json': {'examples': {r['tool']: {'value': r['response']} for r in samples}}}},
        413: {'description': 'Request exceeds 64 KiB.'},
        '4XX': {'description': 'HTTP request rejected before tool execution.'},
    }
    api.router.add_api_route('/tools/{name}', invoke, methods=['POST'], responses=responses, route_class_override=ToolRoute)

    if evaluation:
        page = Path(__file__).with_name('index.html').read_text(encoding='utf8')
        page = page.replace('__ACTIONS__', json.dumps(list(actions)))
        page = page.replace('__CLOCK__', clock)
        page = page.replace('__SAMPLES__', json.dumps({s['tool']: s['request'] for s in samples}).replace('<', r'\u003c'))
        page = page.replace('__STORAGE__', 'Temporary browser session. Keep cookies enabled.' if public_demo
                            else 'Changes are saved to the local evaluation log.')

        @api.get('/', include_in_schema=False)
        async def playground():
            nonce = secrets.token_urlsafe(24)
            policy = ("default-src 'none'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                      f"form-action 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'")
            return HTMLResponse(page.replace('__NONCE__', nonce), headers={'Content-Security-Policy': policy})

        async def require_empty_body(request: Request):
            if await request.body():
                raise s.ToolError('invalid_request', 'Reset takes no request body.')

        @api.post('/reset', dependencies=[Depends(require_empty_body)])
        def reset(store: Store = Depends(request_store)):
            store.reset()
            return {'ok': True, 'data': {}}

    return api
