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
                university pause'''.split())


def topics(text):
    """Use the same subject and intent rules for queries and published questions."""
    text = re.sub(r'\bmoney\s+back\b', 'refund', text.casefold())
    words = {ALIASES.get(w, re.sub(r'(?<!s)s$', '', w)) for w in re.findall('[a-z]+', text)}
    if 'certificate' in words:
        if words & {'miss', 'missing', 'lost', 'replace', 'replacement', 'download', 'payment', 'workshop'}:
            return set()
        return {'certificate'}
    if 'workshop' in words:
        # The only workshop policy describes the schedule.
        if words & {'reschedule', 'move', 'change', 'miss', 'cancel', 'refund', 'winter', 'recording'}:
            return set()
        return {'workshop'} if words == {'workshop'} or words & {'when', 'time', 'timing', 'schedule', 'day', 'held', 'often', 'long'} else set()
    if 'winter' in words:
        return {'winter'} if words & {'break', 'holiday', 'session', 'vacation'} else set()
    if 'break' in words and words & {'exam', 'travel', 'programme'}:
        return {'pause'}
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
    if 'data' in words:
        return set() if 'retention' in words else {'data'}
    if subjects := words & TOPICS:
        return subjects
    if 'long' in words and words & {'session', 'mentor', 'coach'}:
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
