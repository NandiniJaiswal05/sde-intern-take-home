from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from . import schemas as s
from .store import Store
from .tools import registry


def failure(code, message):
    return JSONResponse({'ok': False, 'error': {'code': code, 'message': message}})


def create_app(store: Store):
    api = FastAPI(title='Alcovia assistant tools')

    @api.exception_handler(RequestValidationError)
    async def invalid_body(_, error):
        return failure('invalid_request', 'Send JSON with caller_id, role (teen, parent or coach), and args.')

    @api.exception_handler(s.ToolError)
    async def refused(_, error):
        return failure(error.code, str(error))

    @api.exception_handler(OSError)
    async def write_failed(_, error):
        return failure('invalid_request', 'Storage unavailable. Check the current state before retrying.')

    @api.get('/tools')
    def discover():
        return [dict(name=name, description=fn.__doc__, parameters=model.model_json_schema())
                for name, (model, fn) in registry.items()]

    @api.post('/tools/{name}')
    def invoke(name: str, body: s.Request):
        if name not in registry:
            raise s.ToolError('not_found', 'Unknown tool. See GET /tools.')
        model, fn = registry[name]
        allowed = store.scope(body)
        if name == 'escalate_to_coach' and body.role == 'coach':
            raise s.ToolError('forbidden', 'Only teens and parents can request a coach task.')
        try:
            args = model.model_validate(body.args)
        except ValidationError as exc:
            issues = exc.errors(include_input=False)
            if all(e['type'] == 'missing' for e in issues):
                fields = ', '.join(e['loc'][0] for e in issues)
                return failure('needs_clarification', f'Ask the user for: {fields}.')
            return failure('invalid_request', f'Check the arguments and date ranges for {name} against GET /tools.')

        with store.lock:
            if isinstance(args, s.Move):
                session = store.sessions.get(args.session_id)
                if not session:
                    raise s.ToolError('not_found', 'Session not found. Check list_sessions.')
                target = session['student_id']
            elif isinstance(args, s.Student):
                target = args.student_id
            else:
                target = None
            if target is not None and target not in allowed:
                raise s.ToolError('forbidden', 'Use only records available to this caller.')
            return {'ok': True, 'data': fn(store, body, args, allowed)}

    @api.post('/reset')
    def reset():
        with store.lock:
            store.reset()
        return {'ok': True, 'data': {}}

    return api


app = create_app(Store())
