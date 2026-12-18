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


@pytest.mark.parametrize('query', [
    'Are scholarships available?', 'Is there a summer break?', 'How do I report a bug in the app?',
    'Can I contact my mentor?', 'What data retention policy applies?',
    'Can I apply for a winter internship?', 'Can I move to another city?',
    'I am missing my certificate', 'How do I reschedule a workshop?',
    'What happens if I miss a workshop?', 'Is there a certificate for every workshop?',
    'How do I get a certificate of payment?', 'Can I download my certificate?',
    'How can I change my coach?', 'Can I move my payment date?',
    'Do you offer financial support?', 'How do I delete my data?',
    'How long does a refund take to process?', 'When will the refund reach my account?',
    'When will my refund be processed?', 'Can I get a refund for a missed workshop?',
    'Can I get my money back for a workshop?', 'How long is the waiting list for a mentor?',
    'How long do I have to wait for a mentor session?', 'How long is the coach waitlist?',
    'What is the deadline to submit my university application?',
    'Can I transfer my certificate to another student?', 'How much does it cost to change my mentor?',
    'How do I erase my personal information?', 'Can I get a student credit card?',
    'Are there sessions on January 4?', 'Can I freeze my credit card?',
])
def test_unrelated_question(call, query):
    assert call('search_faqs', 'C02', query=query)['data']['results'] == []


@pytest.mark.parametrize('query,expected', [
    ('How long does it take to change my mentor?', 'F010'),
    ('Can I change my mentor session time?', 'F017'),
    ('How long before my session must I reschedule?', 'F017'),
    ('How long are coach check-ins?', 'F004'),
    ('How do I pay by card?', 'F014'),
    ('Can I take a break for exams?', 'F011'),
    ('Can I take a break to travel?', 'F011'),
    ('How long does my coach take to reply?', 'F006'),
    ('How long do I have to wait for my coach to respond?', 'F006'),
    ('How do I get my money back?', 'F018'),
    ('How do I change the time of a session?', 'F017'),
    ('Can I change the date of my mentor session?', 'F017'),
    ('How long does the program last?', 'F001'),
    ('When do I get my progress report?', 'F007'),
    ('Can I change my mentor after my first session?', 'F010'),
    ('How do I switch mentors for future sessions?', 'F010'),
    ('Can I move Thursday’s session?', 'F017'),
    ('How long can I pause the programme?', 'F011'),
    ('When are the workshop timings?', 'F009'),
    ('Are sessions held over the winter holidays?', 'F016'),
    ('What happens if I miss my mentor session?', 'F005'),
    ('Do you accept credit cards?', 'F014'), ('Can I use a debit card?', 'F014'),
    ('Are there sessions on January 1?', 'F016'), ('Are sessions held on 30th December?', 'F016'),
    ('Do mentor sessions run on 2027-01-03?', 'F016'),
    ('What is the minimum age to join?', 'F001'), ('What ages can join the program?', 'F001'),
    ('How many weeks can I freeze the programme?', 'F011'),
    ('How long do I have to request a refund?', 'F018'), ('Who can see my data?', 'F019'),
])
def test_policy_intent_over_generic_terms(call, query, expected):
    rows = call('search_faqs', 'ST001', query=query)['data']['results']
    assert [r['faq_id'] for r in rows] == [expected]


def test_catalog_questions_return_only_the_current_visible_answer(call, store):
    for row in store.faqs:
        who = 'C02' if row['audience'] == 'internal' else 'P001'
        versions = [f for f in store.faqs if f['question'] == row['question']]
        latest = max(versions, key=lambda f: f['updated_at'])
        rows = call('search_faqs', who, query=row['question'])['data']['results']
        assert [r['faq_id'] for r in rows] == [latest['faq_id']]


def test_new_policy_versions_respect_date_and_ambiguity(call, store):
    def refunds():
        return call('search_faqs', 'ST001', query='refund')['data']['results']

    current, = refunds()
    store.faqs.append(dict(current, audience='all', updated_at='2026-12-22', answer='Not yet effective'))
    assert refunds() == [current]
    store.faqs.append(dict(current, audience='all', faq_id='other', answer='Conflicting terms'))
    assert refunds() == []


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


@pytest.mark.parametrize('text', ['', '  \t\n'])
def test_blank_feedback_message(call, text):
    error = call('log_feedback', 'ST010', student_id='ST010', text=text)['error']
    assert error == {'code': 'invalid_request', 'message': 'Please enter your feedback.'}
