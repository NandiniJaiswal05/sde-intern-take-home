import pytest


@pytest.mark.parametrize('query,expected', [
    ('refund policy', 'F018'), ('rescheduling rules', 'F017'), ('move my session', 'F017'),
    ('mentor session duration', 'F004'), ('missed session', 'F005'), ('mentor change', 'F010'),
    ('winter break', 'F016'), ('WhatsApp support hours', 'F022'), ('sibling discount', 'F015'),
])
def test_current_faq(call, query, expected):
    results = call('search_faqs', 'P001', query=query)['data']['results']
    assert results[0]['faq_id'] == expected
    assert all(r['faq_id'] not in {'F002', 'F003', 'F020', 'F021'} for r in results)


@pytest.mark.parametrize('query,internal', [('escalation SLA', 'F021'), ('retention discount', 'F020')])
def test_internal_faq(call, query, internal):
    for who in ['ST001', 'P001']:
        assert call('search_faqs', who, query=query)['data'] == {'results': []}
    assert call('search_faqs', 'C01', query=query)['data']['results'][0]['faq_id'] == internal


def test_unrelated_question(call):
    assert call('search_faqs', 'C02', query='Are scholarships available?')['data']['results'] == []


@pytest.mark.parametrize('caller,sid,session,summary', [
    ('C02', 'ST003', 'S010', 'Presented app wireframes and got feedback.'),
    ('P007', 'ST008', 'S012', 'Worked on the peer workshop outline.'),
    ('ST009', 'ST009', 'S011', None),
])
def test_family_summary_only(call, caller, sid, session, summary):
    rows = call('list_sessions', caller, student_id=sid)['data']['sessions']
    assert next(s['summary'] for s in rows if s['session_id'] == session) == summary
    for row in rows:
        assert set(row) == {'session_id', 'student_id', 'type', 'mentor_name', 'start', 'duration_min', 'status', 'summary'}


@pytest.mark.parametrize('sid,filters,expected', [
    ('ST007', {'status': 'upcoming'}, ['S007', 'S040']),
    ('ST002', {'status': 'past'}, ['S019', 'S006', 'S017', 'S018']),
    ('ST004', {'status': 'upcoming'}, ['S028']),
    ('ST013', {'status': 'upcoming'}, []),
    ('ST012', {}, ['S058', 'S059', 'S057', 'S060']),
    ('ST015', {}, ['S068']),
])
def test_sessions(call, sid, filters, expected):
    rows = call('list_sessions', sid, student_id=sid, **filters)['data']['sessions']
    assert [r['session_id'] for r in rows] == expected


@pytest.mark.parametrize('tool,args', [
    ('get_progress', {'from': '2026-02-29'}), ('get_progress', {'to': '17/12/2026'}),
    ('get_progress', {'from': '2026-12-01', 'to': '2026-11-30'}),
    ('list_sessions', {'status': 'scheduled'}), ('get_roadmap', {'role': 'coach'}),
    ('log_feedback', {'text': '   '}), ('escalate_to_coach', {'reason': '', 'summary': 'x'}),
    ('escalate_to_coach', {'reason': 'help', 'summary': 'x', 'coach_id': 'C03'}),
])
def test_invalid_arguments(call, tool, args):
    assert call(tool, 'P001', student_id='ST001', **args)['error']['code'] == 'invalid_request'
