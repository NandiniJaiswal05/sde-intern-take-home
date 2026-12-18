import json
from pathlib import Path

import pytest


samples = json.loads((Path(__file__).parents[1] / 'data/sample_calls.json').read_text(encoding='utf8'))


def test_catalog(client):
    catalog = client.get('/tools').json()
    assert len(catalog) == 8
    assert {t['name'] for t in catalog} == {s['tool'] for s in samples}
    for tool in catalog:
        assert tool['description']
        schema = tool['parameters']
        assert schema['type'] == 'object' and not schema['additionalProperties']
        assert not {'caller_id', 'role'} & schema['properties'].keys()
        if tool['name'] == 'get_progress':
            assert schema['required'] == ['student_id']
            assert set(schema['properties']) == {'student_id', 'from', 'to'}


def test_missing_identity_or_target(client, call):
    response = client.post('/tools/list_students', json={'args': {}}).json()
    assert response['error']['code'] == 'invalid_request'
    assert call('reschedule_session', 'P004')['error']['code'] == 'needs_clarification'
    assert call('reset', 'P004')['error']['code'] == 'not_found'


def test_fixed_time_visible_in_catalog_and_playground(client, store):
    descriptions = {t['name']: t['description'] for t in client.get('/tools').json()}
    for text in [client.get('/').text, *(descriptions[n] for n in ('list_sessions', 'get_progress', 'reschedule_session'))]:
        assert store.now.isoformat() in text and store.zone.key in text


def test_swagger_examples_are_executable_and_document_refusals(client):
    post = client.get('/openapi.json').json()['paths']['/tools/{name}']['post']
    examples = post['requestBody']['content']['application/json']['examples']
    assert set(examples) == {s['tool'] for s in samples}
    for sample in samples:
        name = sample['tool']
        response = client.post('/tools/' + name, json=examples[name]['value'])
        assert response.json() == sample['response']
    assert '422' not in post['responses'] and '413' in post['responses']
    assert post['responses']['200']['content']['application/json']['schema']


@pytest.mark.parametrize('args,hint', [
    ({'from': '2026-02-29'}, 'from'), ({'to': 'yesterday'}, 'to'),
    ({'from': '2026-12-01', 'to': '2026-11-01'}, 'on or before'),
])
def test_progress_date_errors_guide_correction(call, args, hint):
    error = call('get_progress', 'P001', student_id='ST001', **args)['error']
    assert error['code'] == 'invalid_request' and hint in error['message']
    assert 'YYYY-MM-DD' in error['message']


@pytest.mark.parametrize('sample', samples, ids=lambda s: s['tool'])
def test_reference_contract(client, sample):
    response = client.post('/tools/' + sample['tool'], json=sample['request'])
    assert response.json() == sample['response']


@pytest.mark.parametrize('caller,name,ids', [
    ('ST001', None, ['ST001']), ('P004', None, ['ST005', 'ST006']),
    ('P006', None, ['ST008']), ('P007', None, ['ST008']),
    ('C02', ' AaRaV  ', ['ST003', 'ST011']), ('C01', 'Aarav', []),
    ('C02', 'aarav   KHANNA', ['ST011']), ('P014', 'D’Souza', ['ST014']),
])
def test_discovery(call, caller, name, ids):
    args = {} if name is None else {'name': name}
    rows = call('list_students', caller, **args)['data']['students']
    assert [s['student_id'] for s in rows] == ids
    assert all(set(s) == {'student_id', 'name', 'grade', 'coach_id', 'status'} for s in rows)


@pytest.mark.parametrize('tool', ['list_sessions', 'get_progress', 'get_roadmap'])
@pytest.mark.parametrize('caller,target', [('ST001', 'ST002'), ('P007', 'ST012'), ('C03', 'ST001')])
def test_out_of_scope(call, tool, caller, target):
    result = call(tool, caller, student_id=target)
    assert result['error']['code'] == 'forbidden'
    assert target not in str(result)


@pytest.mark.parametrize('caller,role', [('C99', 'coach'), ('P004', 'coach'), ('ST007', 'parent')])
def test_identity_checked_even_on_faqs(client, caller, role):
    body = {'caller_id': caller, 'role': role, 'args': {'query': 'escalation SLA'}}
    assert client.post('/tools/search_faqs', json=body).json()['error']['code'] == 'forbidden'


@pytest.mark.parametrize('student,day,log', [
    ('ST002', '2026-12-17', 'L006'), ('ST006', '2026-12-07', 'L023'),
    ('ST011', '2026-11-09', 'L042'), ('ST003', '2026-11-02', 'L010'),
])
def test_normalized_dates_and_ids(call, student, day, log):
    result = call('get_progress', student, student_id=student, **{'from': day, 'to': day})
    entry, = result['data']['entries']
    assert (entry['log_id'], entry['student_id'], entry['date']) == (log, student, day)
    assert set(entry) == {'log_id', 'student_id', 'date', 'text'}


@pytest.mark.parametrize('bounds,expected', [
    ({'to': '2026-11-17'}, ['L001', 'L003', 'same-day']),
    ({'from': '2026-11-17'}, ['L003', 'same-day', 'L002', 'L004']),
    ({'from': '2026-11-17', 'to': '2026-11-17'}, ['L003', 'same-day']),
    ({'from': '2026-11-18', 'to': '2026-11-21'}, []),
])
def test_progress_includes_every_entry_on_boundary_dates(call, store, bounds, expected):
    entries = store.progress['ST001']
    entries.insert(2, dict(entries[1], log_id='same-day'))
    data = call('get_progress', 'P001', student_id='ST001', **bounds)['data']
    assert [row['log_id'] for row in data['entries']] == expected


def test_missing_records(call):
    assert call('get_roadmap', 'P015', student_id='ST015')['error']['code'] == 'not_found'
    assert call('get_progress', 'ST015', student_id='ST015')['data'] == {'entries': []}


def test_preserve_conflicting_evidence(call):
    plan = call('get_roadmap', 'C01', student_id='ST002')['data']
    milestone = plan['goals'][0]['milestones'][1]
    assert milestone['title'] == 'Build the first prototype' and milestone['status'] == 'done'
    latest = call('get_progress', 'C01', student_id='ST002')['data']['entries'][-1]
    assert latest['date'] > plan['updated_at'] and 'still pending' in latest['text']
