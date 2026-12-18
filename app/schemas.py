from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def visible_text(value: str) -> str:
    if '\x00' in value or not any(c.isprintable() and not c.isspace() for c in value):
        raise ValueError('Expected visible text without null bytes')
    return value


Text = Annotated[str, Field(min_length=1, pattern=r'\S'), AfterValidator(visible_text)]
Identifier = Annotated[Text, Field(max_length=128)]
Day = Annotated[str, Field(pattern=r'^\d{4}-\d{2}-\d{2}$', json_schema_extra={'format': 'date'}),
                AfterValidator(lambda value: date.fromisoformat(value).isoformat())]


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Args(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Request(Args):
    caller_id: Identifier
    role: Literal['teen', 'parent', 'coach']
    args: dict


class Success(Args):
    ok: Literal[True]
    data: dict


class Error(Args):
    code: Literal['forbidden', 'not_found', 'invalid_request', 'needs_clarification']
    message: str


class Refusal(Args):
    ok: Literal[False]
    error: Error


class FindStudent(Args):
    name: Text | None = Field(None, max_length=256, description='Part of a student name. Omit to see all matches.')


class Student(Args):
    student_id: Identifier = Field(description='Exact ID from list_students. Ask which student if ambiguous.')


class Progress(Student):
    since: Day | None = Field(None, alias='from', description='Inclusive first date (YYYY-MM-DD).')
    to: Day | None = Field(None, description='Inclusive last date (YYYY-MM-DD).')

    def model_post_init(self, context):
        if self.since and self.to and self.since > self.to:
            raise ToolError('invalid_request', "'from' must be on or before 'to' (YYYY-MM-DD).")


class Sessions(Student):
    status: Literal['upcoming', 'past'] | None = None


class Query(Args):
    query: Text = Field(max_length=1024, description='One program policy question or topic.')


class Move(Args):
    session_id: Identifier = Field(description='Exact session_id from list_sessions.')
    new_datetime: str = Field(
        description='Confirmed ISO time with offset, e.g. 2026-12-28T17:30:00+05:30.',
        pattern=r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?(Z|[+-]\d\d:[0-5]\d)$',
        json_schema_extra={'format': 'date-time'},
    )


class Escalation(Student):
    reason: Text = Field(max_length=256, description='Short reason, e.g. mentor_change.')
    summary: Text = Field(max_length=8192, description='Facts and requested next step for this student only.')


class Feedback(Student):
    text: Text = Field(max_length=8192, description='Record the caller’s feedback in their own words.')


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
