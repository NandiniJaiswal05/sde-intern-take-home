import re
from functools import lru_cache


ALIASES = {
    'moving': 'move', 'rescheduling': 'reschedule', 'changing': 'change',
    'rescheduled': 'reschedule', 'duration': 'long', 'length': 'long', 'minutes': 'long',
    'misses': 'miss', 'missed': 'miss', 'switch': 'change', 'switching': 'change',
    'contacting': 'contact', 'reach': 'contact', 'message': 'contact', 'paused': 'pause',
    'replies': 'reply', 'coaches': 'coach',
    'tracking': 'tracked', 'track': 'tracked', 'pay': 'payment', 'upi': 'payment',
    'renewal': 'retention', 'privacy': 'data', 'program': 'programme', 'college': 'university',
}
TOPICS = set('''reschedule refund roadmap payment sibling retention escalation sla support whatsapp
                pause'''.split())
BREAK_DATE = re.compile(
    r'\b(?:dec(?:ember)?\s+3[01]|jan(?:uary)?\s+0?[1-3])(?:st|nd|rd|th)?\b|'
    r'\b(?:3[01](?:st|th)?\s+dec(?:ember)?|0?[1-3](?:st|nd|rd)?\s+jan(?:uary)?)\b|'
    r'\b\d{4}-(?:12-3[01]|01-0[1-3])\b')


def topics(text):
    """Use the same subject and intent rules for queries and published questions."""
    text = re.sub(r'\bmoney\s+back\b', 'refund', text.casefold())
    words = {ALIASES.get(w, re.sub(r'(?<!s)s$', '', w)) for w in re.findall('[a-z]+', text)}
    # Programme refunds cover eligibility, not individual workshops or payment timing.
    if 'refund' in words:
        if words & {'workshop', 'process', 'processed', 'processing', 'receive', 'arrive',
                    'account', 'credited', 'status', 'issued', 'wait', 'waiting'}:
            return set()
        if 'take' in words and 'long' in words:
            return set()
        return {'refund'}
    if words & {'price', 'cost', 'charge', 'fee'} and 'sibling' not in words:
        return set()
    if 'university' in words:
        if words & {'deadline', 'date', 'when', 'due', 'admission', 'eligibility'}:
            return set()
        return {'university'} if words & {'application', 'apply', 'help', 'support'} else set()
    if 'data' in words:
        if words & {'retention', 'erase', 'remove', 'delete', 'deletion', 'export', 'download', 'store', 'stored'}:
            return set()
        return {'data'} if words & {'see', 'access', 'view', 'visible', 'protected', 'protect', 'protection', 'safe', 'security'} or 'privacy' in text else set()
    if 'certificate' in words:
        if words & {'miss', 'missing', 'lost', 'replace', 'replacement', 'download', 'payment', 'workshop', 'transfer', 'send'}:
            return set()
        return {'certificate'}
    if 'workshop' in words:
        # The only workshop policy describes the schedule.
        if words & {'reschedule', 'move', 'change', 'miss', 'cancel', 'winter', 'recording'}:
            return set()
        return {'workshop'} if words == {'workshop'} or words & {'when', 'time', 'timing', 'schedule', 'day', 'held', 'often', 'long'} else set()
    if 'session' in words and BREAK_DATE.search(text):
        return {'winter'}
    if 'winter' in words:
        return {'winter'} if words & {'break', 'holiday', 'session', 'vacation'} else set()
    if 'break' in words and words & {'exam', 'travel', 'programme'}:
        return {'pause'}
    if {'freeze', 'programme'} <= words:
        return {'pause'}
    if 'age' in words and words & {'join', 'programme', 'alcovia', 'enrol', 'enroll', 'eligible'}:
        return {'overview'}
    if words & {'move', 'change'}:
        # Changing a mentor after a session is different from changing a mentor session.
        if {'mentor', 'change'} <= words and not re.search(r'\bmentor\s+sessions?\b', text):
            return {'change'}
        return {'reschedule'} if 'session' in words else set()
    if words & {'miss', 'missing'}:
        return {'miss'} if 'session' in words else set()
    if 'coach' in words and words & {'contact', 'reply', 'respond', 'response'}:
        return {'contact'}
    if 'report' in words and words & {'progress', 'parent'}:
        return {'report'}
    if {'progress', 'tracked'} <= words:
        return {'tracked'}
    if 'download' in words:
        return {'download'} if words & {'app', 'link'} else set()
    if 'card' in words and words & {'accept', 'accepted', 'use', 'payment'} and 'freeze' not in words:
        return {'payment'}
    if 'support' in words and not words & {'hour', 'whatsapp', 'timing', 'available', 'open'}:
        return set()
    if words & {'financial', 'financially', 'scholarship', 'funding'}:
        return set()
    if subjects := words & TOPICS:
        return subjects
    if 'long' in words and words & {'session', 'mentor', 'coach'}:
        if words & {'wait', 'waiting', 'waitlist', 'queue'}:
            return set()
        return {'duration'}
    if 'programme' in words and words & {'long', 'alcovia'}:
        return {'overview'}
    return set()


# Cache only catalog questions, never caller queries or permission-filtered results.
question_topics = lru_cache(maxsize=256)(topics)


def search_faqs(db, caller, args, allowed):
    """Look up current program policy by topic, not personal records. Only coaches see internal policies. Empty results mean no supported answer; ask a coach rather than guessing."""
    current = {}
    ambiguous = set()
    today = db.now.date().isoformat()
    for row in db.faqs:
        if row['updated_at'] > today:
            continue
        if row['audience'] != 'all' and not (row['audience'] == 'internal' and caller.role == 'coach'):
            continue
        key = ' '.join(row['question'].casefold().split())
        if key not in current or current[key]['updated_at'] < row['updated_at']:
            current[key] = row
            ambiguous.discard(key)
        elif current[key]['updated_at'] == row['updated_at'] and current[key]['answer'] != row['answer']:
            ambiguous.add(key)

    query = topics(args.query)
    ranked = []
    for key, row in current.items():
        if key in ambiguous:
            continue
        shared = question_topics(key) & query
        if shared:
            ranked.append((len(shared), row))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    fields = ('faq_id', 'question', 'answer', 'updated_at')
    return {'results': [{k: row[k] for k in fields} for _, row in ranked]}
