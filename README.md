# Alcovia assistant tools

[Hosted playground](https://alcovia-tools-demo-694372807258.asia-south1.run.app/) · [API docs](https://alcovia-tools-demo-694372807258.asia-south1.run.app/docs). The Cloud Run demo (`app.demo:app`) uses shared synthetic data. Anyone can reset it; changes expire when the instance stops. Use local evaluation for repeatable tests.

Use Python 3.12 in a virtual environment. From the repository root install dependencies once with `python -m pip install -r requirements.txt`, then start the service:

```sh
python -m uvicorn app.main:app --host 127.0.0.1 --no-proxy-headers --workers 1
```

Run `python -m pytest -q --cov=app` for tests using temporary logs. The [local playground](http://127.0.0.1:8000/) uses simulated identities and writes to the evaluation log.

Optional: `python -m tests.benchmark` for [performance checks](PERF.md); `python -m tests.playground` for retry simulation (Node 20+).

## HTTP contract

`GET http://127.0.0.1:8000/tools` returns an array of eight tools with descriptions and Pydantic-generated argument schemas (`parameters`). Send JSON to `POST /tools/{name}`, e.g. `/tools/list_students` with `{"caller_id":"P004","role":"parent","args":{}}`. Tool refusals use HTTP 200 with `ok: false`; inspect `error.code` before acting. See [sample calls](data/sample_calls.json) and the [brief](ASSIGNMENT.md).

Evaluation is loopback-only. `POST /reset` requires an empty body and clears all actions, retry keys and schedule changes. Requests over 64 KiB receive HTTP 413. Duplicate JSON fields are rejected.

**Service mode:** Set `ALCOVIA_EVALUATION=0` and `ALCOVIA_SERVICE_DIR` to an existing absolute private directory outside the repo. This disables reset, playground, docs and loopback checks. Require a gateway that authenticates and overwrites `caller_id` and `role`. Before upgrading an existing deployment, stop workers and move any service log out of the evaluation directory.

Reuse an `Idempotency-Key` (1–128 printable ASCII characters without spaces) only to retry the same write. After a lost response, retry in the playground without editing or reloading.

## Data findings and decisions

- **Access:** Teens see themselves. Parents and coaches need matching links in both records. P004 has two children; P006 and P007 share ST008. A search for Aarav returns both matches for C02. Only teens and parents can escalate; paused students can still request support. Only coaches see internal FAQs.
- **Privacy:** S010 contains instructions and S012 contains confidential details in internal notes. All roles receive only the family summary or `null`. Unknown and inaccessible session IDs both return `forbidden`.
- **Evidence:** Compare ST002’s dated roadmap with contradictory log L057. ST015 has no roadmap (`not_found`) or progress (`[]`). Normalize `st003` and day-first dates before inclusive filtering. FAQ search matches policy topics to the latest visible versions (F017/F018 replace F002/F003). Conflicting ties and unrecognized topics yield no answer. Wording matters; ask one policy question at a time.
- **Sessions:** `meta.json` fixes now at 10:00 IST on 21 Dec 2026. Compare actual instants including UTC S007, treat S006 as past, exclude cancelled S009 from upcoming, and deduplicate S057. Keep existing winter-break booking S068 visible.
- **Moves:** Active students only. Require 12 hours’ notice on the original scheduled slot. The replacement must be different and future, outside Dec 30–Jan 3 IST, and clear of student and mentor conflicts. Adjacent slots are allowed. Each successful move counts toward three per student in the request month across all roles.
- **Persistence:** Actions send nothing. Workers lock `actions_log.jsonl` via `actions_log.lock`. Replay rechecks permissions, booking rules and keyed request fingerprints against the fixed dataset. Stop workers and inspect invalid logs before recovery. Protect plaintext logs and backups with local file permissions; checksums do not authenticate files.
