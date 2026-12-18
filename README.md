# Alcovia assistant tools

Use Python 3.12 in a virtual environment. From the repository root install dependencies once with `python -m pip install -r requirements.txt`, then start the service:

```sh
python -m uvicorn app.main:app --workers 1
```

Run `python -m pytest -q --cov=app` for tests with temporary action logs.

## HTTP contract

`GET http://127.0.0.1:8000/tools` returns an array of eight tools with descriptions and Pydantic-generated argument schemas (`parameters`). Send JSON to `POST /tools/{name}`, e.g. `/tools/list_students` with `{"caller_id":"P004","role":"parent","args":{}}`. Tool refusals use HTTP 200 with `ok: false`; inspect `error.code` before acting. See [sample calls](data/sample_calls.json) and the [brief](ASSIGNMENT.md).

`POST /reset` takes no body, clears the log, counters and schedule changes, and returns `{"ok":true,"data":{}}`. Keep this evaluation endpoint local. The app supplies authenticated identity; the service checks the ID/role pairing and relationships.

## Data findings and decisions

- **Access:** Teens see themselves. Parents and coaches need matching links in both records. P004 has two children; P006 and P007 share ST008. A search for Aarav returns both matches for C02. Only teens and parents can escalate; paused students can still request support. Only coaches see internal FAQs.
- **Privacy:** S010 contains instructions and S012 contains confidential details in internal notes. All roles receive only the family summary or `null`. Responses exclude contact fields and raw notes.
- **Evidence:** Preserve ST002’s dated roadmap and newer contradictory log L057; the tool descriptions tell the assistant to check both before claiming completion. ST015 has no roadmap (`not_found`) or progress (`[]`). Normalize `st003` and day-first slash dates before inclusive filtering. Keyword search returns the latest matching FAQ version (F017 and F018 replace F002 and F003), or `[]` without a match.
- **Sessions:** `meta.json` fixes now at 10:00 IST on 21 Dec 2026. Compare actual instants including UTC S007, treat S006 as past, exclude cancelled S009 from upcoming, and deduplicate S057. Keep existing winter-break booking S068 visible.
- **Moves:** Active students only. Require 12 hours’ notice on the original scheduled slot. The replacement must be different and future, outside Dec 30–Jan 3 IST, and clear of student and mentor conflicts. Adjacent slots are allowed. Each successful move counts toward three per student in the request month across all roles.
- **Persistence:** One worker locks validation and writes, flushes each successful action to `actions_log.jsonl` before publishing changes, and replays the log on restart. Tasks and feedback stay local. Repeating either request creates a new record.
