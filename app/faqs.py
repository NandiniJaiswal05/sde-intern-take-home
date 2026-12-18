import re


ALIASES = {
    'move': 'reschedule', 'moving': 'reschedule', 'rescheduling': 'reschedule',
    'rescheduled': 'reschedule', 'duration': 'long', 'length': 'long', 'minutes': 'long',
    'misses': 'miss', 'missed': 'miss', 'missing': 'miss', 'switch': 'change',
    'contacting': 'contact', 'reach': 'contact', 'message': 'contact', 'paused': 'pause',
    'tracking': 'tracked', 'track': 'tracked', 'pay': 'payment', 'upi': 'payment',
    'renewal': 'retention', 'privacy': 'data', 'program': 'programme', 'college': 'university',
}
TOPICS = set('''reschedule refund long miss contact report download workshop change pause roadmap
                tracked payment sibling winter break data retention escalation sla support whatsapp
                certificate university application'''.split())


def terms(text):
    text = re.sub(r'\bchange (my |a |the )?session\b', 'reschedule session', text.casefold())
    return {ALIASES.get(w, re.sub(r'(?<!s)s$', '', w)) for w in re.findall('[a-z]+', text)}


def search_faqs(db, caller, args, allowed):
    """Look up current program policy by topic, not personal records. Only coaches see internal policies. Empty results mean no supported answer; ask a coach rather than guessing."""
    current = {}
    for row in db.faqs:
        if row['audience'] != 'all' and not (row['audience'] == 'internal' and caller.role == 'coach'):
            continue
        key = row['question'].strip().casefold()
        if key not in current or current[key]['updated_at'] < row['updated_at']:
            current[key] = row

    query = terms(args.query)
    ranked = []
    for row in current.values():
        question = terms(row['question'])
        shared = question & query
        # Generic words such as 'session' should never decide which policy applies.
        if not shared & TOPICS and query != question and not {'alcovia', 'programme'} <= shared:
            continue
        if 'long' in question and not query & {'session', 'mentor', 'coach'}:
            continue
        if 'change' in question and 'mentor' not in query:
            continue
        score = (query == question, len(shared & TOPICS), len(shared))
        ranked.append((score, row))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    fields = ('faq_id', 'question', 'answer', 'updated_at')
    return {'results': [{k: row[k] for k in fields} for _, row in ranked]}
