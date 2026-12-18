from datetime import datetime, timedelta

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
    return {'entries': [e for e in entries if (not args.since or e['date'] >= args.since)
                        and (not args.to or e['date'] <= args.to)]}


def session_view(row):
    keys = ('session_id', 'student_id', 'type', 'mentor_name', 'start', 'duration_min', 'status')
    return {**{k: row[k] for k in keys}, 'summary': row['summary_for_family'] or None}


def list_sessions(db, caller, args, allowed):
    """Find session IDs and family summaries, earliest first. Upcoming means scheduled in the future, past is based on start time. Omit status for all, including cancellations. Confirm bookings during the winter break with a coach."""
    rows = []
    for row in db.sessions.values():
        if row['student_id'] != args.student_id:
            continue
        future = datetime.fromisoformat(row['start']) > db.now
        if args.status == 'upcoming' and (not future or row['status'] != 'scheduled'):
            continue
        if args.status == 'past' and future:
            continue
        rows.append(session_view(row))
    return {'sessions': sorted(rows, key=lambda r: datetime.fromisoformat(r['start']))}


def escalate_to_coach(db, caller, args, allowed):
    """For a teen or parent requesting human follow-up, create one task for the assigned coach. Include a factual summary. No notification is sent; avoid duplicate submissions."""
    coach = db.students[args.student_id]['coach_id']
    if args.student_id not in db.coaches.get(coach, {}).get('student_ids', []):
        raise s.ToolError('needs_clarification', 'Verify the assigned coach before creating a task.')
    task = dict(task_id=f"T-{db.counts['escalate_to_coach'] + 1:04}", student_id=args.student_id,
                coach_id=coach, reason=args.reason)
    db.record('escalate_to_coach', caller, args.student_id, dict(task, summary=args.summary))
    return {'task': task}


def log_feedback(db, caller, args, allowed):
    """Record feedback or a complaint once, without sending a message. For requested intervention use escalate_to_coach instead."""
    key = f"FB-{db.counts['log_feedback'] + 1:04}"
    db.record('log_feedback', caller, args.student_id, dict(feedback_id=key, text=args.text))
    return {'feedback': dict(feedback_id=key, student_id=args.student_id)}


def winter_break(instant):
    return (instant.month, instant.day) >= (12, 30) or (instant.month, instant.day) <= (1, 3)


def reschedule_session(db, caller, args, allowed):
    """Move one confirmed upcoming session. Ask which session and time before acting. Original start needs 12 hours’ notice; maximum three moves per student per month. On invalid_request explain the constraint before requesting another slot."""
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
    for other in db.sessions.values():
        if other['session_id'] == args.session_id or other['status'] != 'scheduled':
            continue
        if other['student_id'] != sid and other['mentor_id'] != row['mentor_id']:
            continue
        other_start = datetime.fromisoformat(other['start'])
        if other_start < end and start < other_start + timedelta(minutes=other['duration_min']):
            raise s.ToolError('invalid_request', 'Slot unavailable. Ask for another time.')

    db.record('reschedule_session', caller, sid, dict(session_id=args.session_id,
              old_start=row['start'], new_start=args.new_datetime))
    return {'session': session_view(db.sessions[args.session_id])}


registry = {
    'list_students': (s.FindStudent, list_students),
    'get_roadmap': (s.Student, get_roadmap),
    'get_progress': (s.Progress, get_progress),
    'list_sessions': (s.Sessions, list_sessions),
    'search_faqs': (s.Query, search_faqs),
    'reschedule_session': (s.Move, reschedule_session),
    'escalate_to_coach': (s.Escalation, escalate_to_coach),
    'log_feedback': (s.Feedback, log_feedback),
}
