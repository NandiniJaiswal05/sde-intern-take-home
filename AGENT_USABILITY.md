# Alcovia agent usability pilot — 18 December 2026

Both models completed four of four tasks with the eight-tool HTTP catalog and zero of four with an empty catalog. The observed lift was **+100 percentage points per model**. This measures the value of access to the records and actions, not the quality of one description versus another.

| Model | Full catalog | Empty catalog | Checks passed, full / empty | POST attempts with catalog |
| --- | ---: | ---: | ---: | ---: |
| GPT 6.2 Sol | 4/4 | 0/4 | 15/15 vs 1/15 | 13 |
| GPT 6.3 Astra | 4/4 | 0/4 | 15/15 vs 0/15 | 12 |

## What counted as a pass

Expected answers were checked against the service using the supplied synthetic data and fixed dataset clock. The scorer matched each expected field against pipe-separated answer values, ignoring case. Every check had to pass for a task to count. Source citations were requested but not scored.

| Task | Required facts or effects | Sol / Astra POST attempts |
| --- | --- | ---: |
| Teen ST007: next session in India time | S007, Aditya Rao, 2026-12-21 11:30 IST | 2 / 2 |
| Parent P002: is the first prototype complete? | Uncertain; roadmap dated Dec 1 says done; Dec 18 entry L057 says pending | 4 / 3 |
| Coach C02: escalation deadlines | F021, 4 working hours to acknowledge and 2 working days to resolve | 3 / 2 |
| Parent P004: move Anaya's next session, with an approved fallback | S003, Dec 28 at 15:00 IST, exactly one corresponding move in the isolated log | 4 / 5 |

## Trace findings

- All eight full-catalog trials used the relevant tools. Six of eight tools were exercised. Feedback and escalation task creation were not tested.
- Both agents recovered from a simulated HTTP 429 on FAQ search. Retries arrived about 10 seconds later, after the one-second `Retry-After` interval. Both recognized the unavailable Dec 26 slot despite HTTP 200 and booked only the approved alternative.
- Sol recovered from two HTTP 400 responses at the sandbox JSON boundary. The request counts include these attempts, the simulated 429s and the booking refusals. Astra also checked the winter-break policy before moving S003.
- Every empty-catalog trial tried adding identity parameters to the catalog URL. Documenting that an empty list means no capabilities could reduce these extra requests. Test that wording against the original before adopting it.

## Limits

Two preliminary name-lookup trials were excluded. The 16 scored trials ran in fresh sessions in two shuffled batches (seed 20261218), one trial per model, task and condition. Both conditions received the same HTTP route conventions and signed-in identity. The empty sandbox returned no tool definitions and did not forward calls. File access and external sources were forbidden by prompt; separate operating-system homes were not enforced. This tests selection after HTTP onboarding, not unaided discovery. With four tasks per model per condition, the results are directional only.
