from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Text = Annotated[str, Field(min_length=1, pattern=r'\S')]
Day = Annotated[str, Field(pattern=r'^\d{4}-\d{2}-\d{2}$', json_schema_extra={'format': 'date'})]


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Args(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Request(Args):
    caller_id: Text
    role: Literal['teen', 'parent', 'coach']
    args: dict


class FindStudent(Args):
    name: Text | None = Field(None, description='Part of a student name. Omit to see all matches.')


class Student(Args):
    student_id: Text = Field(description='Exact ID from list_students. Ask which student if ambiguous.')


class Progress(Student):
    since: Day | None = Field(None, alias='from', description='Inclusive first date (YYYY-MM-DD).')
    to: Day | None = Field(None, description='Inclusive last date (YYYY-MM-DD).')

    def model_post_init(self, context):
        if self.since:
            date.fromisoformat(self.since)
        if self.to:
            date.fromisoformat(self.to)
        if self.since and self.to and self.since > self.to:
            raise ValueError('Reversed date range')


class Sessions(Student):
    status: Literal['upcoming', 'past'] | None = None


class Query(Args):
    query: Text = Field(description='One program policy question or topic.')


class Move(Args):
    session_id: Text = Field(description='Exact session_id from list_sessions.')
    new_datetime: str = Field(
        description='Confirmed ISO time with offset, e.g. 2026-12-28T17:30:00+05:30.',
        pattern=r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:[0-5]\d)$',
        json_schema_extra={'format': 'date-time'},
    )


class Escalation(Student):
    reason: Text = Field(description='Short reason, e.g. mentor_change.')
    summary: Text = Field(description='Facts and requested next step for this student only.')


class Feedback(Student):
    text: Text = Field(description='Record the caller’s feedback in their own words.')


class Milestone(BaseModel):
    milestone_id: str
    title: str
    status: Literal['done', 'in_progress', 'not_started']
    due_date: date


class Goal(BaseModel):
    goal_id: str
    title: str
    milestones: list[Milestone]


class Roadmap(BaseModel):
    student_id: str
    updated_at: date
    goals: list[Goal]
