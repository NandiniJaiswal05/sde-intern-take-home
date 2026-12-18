from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta
from operator import itemgetter

from . import schemas as s
from .faqs import search_faqs


def normalize(name):
    return ' '.join(name.casefold().replace('’', "'").split())


def list_students(db, caller, args, allowed):
    """Find authorized student IDs by partial name. Omit name for all. Ask which student if several match; never guess an ID or retry a forbidden record under another identity."""
    query = normalize(args.name or '')
    rows = []
    for sid in sorted(allowed):
        student = db.students[sid]
        if query in normalize(student['name']):
            rows.append(dict(student_id=sid, name=student['name'].strip(), grade=student['grade'],
                             coach_id=student['coach_id'], status=student['status']))
    return {'students': rows}


def get_roadmap(db, caller, args, allowed):
    """Read recorded goals and milestones as of updated_at. For completion questions compare get_progress. If sources disagree, report both dates and ask the coach; never claim certainty. not_found means no plan recorded."""
    if args.student_id not in db.roadmaps:
        raise s.ToolError('not_found', 'No roadmap is recorded for this student.')
    return db.roadmaps[args.student_id].model_dump(mode='json')


def get_progress(db, caller, args, allowed):
    """Read chronological progress within inclusive dates. Omit either bound for an open range. Empty entries mean no records, not lack of progress. Flag discrepancies with the roadmap."""
    entries = db.progress.get(args.student_id, [])
    day = itemgetter('date')
    start = bisect_left(entries, args.since, key=day) if args.since else 0
    stop = bisect_right(entries, args.to, key=day) if args.to else len(entries)
    return {'entries': entries[start:stop]}


def session_view(row):
    keys = ('session_id', 'student_id', 'type', 'mentor_name', 'start', 'duration_min', 'status')
    return {**{k: row[k] for k in keys}, 'summary': row['summary_for_family'] or None}


def list_sessions(db, caller, args, allowed):
    """Find session IDs and family summaries, earliest first. Upcoming means scheduled in the future, past is based on start time. Omit status for all, including cancellations. A Dec 30–Jan 3 IST booking contradicts the winter break policy: report both and ask the coach before confirming."""
    rows = []
    for key in db.by_student.get(args.student_id, ()):
        row = db.sessions[key]
        start = datetime.fromisoformat(row['start'])
        future = start > db.now
        if args.status == 'upcoming' and (not future or row['status'] != 'scheduled'):
            continue
        if args.status == 'past' and future:
            continue
        rows.append((start, row))
    rows.sort(key=itemgetter(0))
    return {'sessions': [session_view(row) for _, row in rows]}


def escalate_to_coach(db, caller, args, allowed):
    """Create a local task for the assigned coach at a teen or parent's request. Include a factual summary for one student. No notification is sent. Clarify unclear assignments and avoid duplicate submissions."""
    coach = db.students[args.student_id]['coach_id']
    if args.student_id not in db.coaches.get(coach, {}).get('student_ids', []):
        raise s.ToolError('needs_clarification', 'Verify the assigned coach before creating a task.')
    return dict(task_id=f"T-{db.counts['escalate_to_coach'] + 1:04}", student_id=args.student_id,
                coach_id=coach, reason=args.reason, summary=args.summary)


def log_feedback(db, caller, args, allowed):
    """Record feedback or a complaint once, without sending a message. For requested intervention use escalate_to_coach instead."""
    key = f"FB-{db.counts['log_feedback'] + 1:04}"
    return dict(feedback_id=key, text=args.text)


def winter_break(instant):
    return (instant.month, instant.day) >= (12, 30) or (instant.month, instant.day) <= (1, 3)


def reschedule_session(db, caller, args, allowed):
    """Move one confirmed upcoming session for an active student. Check list_sessions and confirm the ID and time with offset. Original start needs 12 hours’ notice; maximum three moves per student per request month. Avoid Dec 30–Jan 3 IST. For a replacement under one hour away, beyond 365 days or outside 08:00–21:00 IST, ask the coach instead."""
    row = db.sessions[args.session_id]
    sid = row['student_id']
    original = datetime.fromisoformat(row['start'])
    if db.students[sid]['status'] != 'active':
        raise s.ToolError('invalid_request', 'Only active students may move sessions.')
    if row['status'] != 'scheduled' or original <= db.now:
        raise s.ToolError('invalid_request', 'Only future scheduled sessions may move.')
    if original - db.now < timedelta(hours=12):
        raise s.ToolError('invalid_request', 'The original appointment requires at least 12 hours of notice.')
    if db.moves[sid] >= 3:
        raise s.ToolError('invalid_request', 'This student has used all three moves this month.')
    try:
        start = datetime.fromisoformat(args.new_datetime).astimezone(db.zone)
        end = start + timedelta(minutes=row['duration_min'])
    except (ValueError, OverflowError):
        raise s.ToolError('invalid_request', 'Use a valid time with a UTC offset or Z.')
    if start <= db.now or start == original:
        raise s.ToolError('invalid_request', 'Choose a different time in the future.')
    # Intervals include their start and exclude their end, so adjacent slots are safe.
    if winter_break(start) or winter_break(end - timedelta(microseconds=1)):
        raise s.ToolError('invalid_request', 'Choose a slot outside Dec 30 to Jan 3 inclusive (IST).')
    # No mentor availability calendar: escalate unusual slots rather than promising them.
    if not timedelta(hours=1) <= start - db.now <= timedelta(days=365):
        raise s.ToolError('needs_clarification', 'Ask the coach about slots less than an hour or over 365 days away.')
    if start.hour < 8 or end > start.replace(hour=21, minute=0, second=0, microsecond=0):
        raise s.ToolError('needs_clarification', 'Ask the coach to confirm availability outside 08:00–21:00 IST.')
    candidates = set(db.by_student[sid]).union(db.by_mentor[row['mentor_id']])
    for key in candidates:
        other = db.sessions[key]
        if key == args.session_id or other['status'] != 'scheduled':
            continue
        other_start = datetime.fromisoformat(other['start'])
        if other_start < end and start < other_start + timedelta(minutes=other['duration_min']):
            raise s.ToolError('invalid_request', 'Slot unavailable. Ask for another time.')

    return dict(session_id=args.session_id, old_start=row['start'], new_start=args.new_datetime)


def action_result(db, name, student_id, details):
    """Project only public fields, including when returning an earlier action on retry."""
    if name == 'reschedule_session':
        row = db.sessions[details['session_id']]
        return {'session': session_view(dict(row, start=details['new_start']))}
    if name == 'escalate_to_coach':
        return {'task': {k: details[k] for k in ('task_id', 'student_id', 'coach_id', 'reason')}}
    if name == 'log_feedback':
        return {'feedback': dict(feedback_id=details['feedback_id'], student_id=student_id)}
    raise ValueError('Unknown action')


actions = {
    'reschedule_session': (s.Move, reschedule_session),
    'escalate_to_coach': (s.Escalation, escalate_to_coach),
    'log_feedback': (s.Feedback, log_feedback),
}


registry = {
    'list_students': (s.FindStudent, list_students),
    'get_roadmap': (s.Student, get_roadmap),
    'get_progress': (s.Progress, get_progress),
    'list_sessions': (s.Sessions, list_sessions),
    'search_faqs': (s.Query, search_faqs),
    **actions,
}
