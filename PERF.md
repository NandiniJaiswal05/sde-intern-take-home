# API performance checks

Run `python -m tests.benchmark` from the repository root with the project environment active. It uses isolated logs and an in-process HTTP client. Each result is the median of three p95 measurements, each over 100 sequential calls after 10 warmups. The script checks responses and flags p95 at or above 200 ms. Compare on the same machine; startup, network latency, concurrent load and successful disk writes are outside this benchmark.

| Request | Before | After |
| --- | ---: | ---: |
| Tool catalog, sample | 3.76 ms | 0.93 ms |
| FAQ search, sample | 2.05 ms | 1.74 ms |
| List upcoming sessions, 50,068 sessions | 7.01 ms | 1.62 ms |
| Reject mentor conflict, 50,068 sessions | 9.18 ms | 2.28 ms |
| Single-day filter, 10,004 progress entries | 3.35 ms | 1.40 ms |

Measured on Windows, Python 3.12. Small responses vary with scheduling: the sample progress p95 rose from 1.72 to 2.39 ms, with final runs spanning 1.30–2.76 ms. The benefit of binary search is clearest on long histories.

The catalog is serialized once per app instance. Direct ASGI header handling reduced catalog p95 from 1.51 to 0.93 ms after serialization was moved to startup. The bounded FAQ cache holds tokens for up to 256 question strings; isolated search time fell from 112 to 23 µs. Audience, date and ambiguity checks still run per request.

Session indexes add one ID reference per student booking and one per scheduled mentor booking. Lookups read current rows by ID so moves, replay and reset remain visible. Rebuild the indexes if future actions change booking ownership or status.

## Retry lookup

The benchmark also replays 20,000 synthetic keyed actions and times lookups under the transaction lock (median of five batches of five, 2 ms budget per lookup). A new key took 11.58 ms with a full log scan and 0.0015 ms with the index. Retrying the first key took 0.080 ms including a checksum-verified read. These are lookup times, excluding HTTP, startup and writes.

Each worker caches the most recent 4,096 key locations. Older hashed keys, offsets and checksums go into a private temporary SQLite index using Python's standard library. The index is rebuilt from JSONL on restart and discarded on reset. Startup time and temporary storage grow with log size.
