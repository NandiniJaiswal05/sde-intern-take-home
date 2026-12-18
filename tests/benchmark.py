"""Run with python -m tests.benchmark. In-process HTTP, isolated data and log."""

import asyncio
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from timeit import repeat
from unittest.mock import patch

import httpx

from app.api import create_app
from app.store import Store, digest, load


def scaled_data(name):
    rows = load(name)
    if name == 'sessions':
        # Keep the actual mentor conflict at the end of the schedule.
        return [dict(rows[0], session_id=f'SX{i}', student_id=f'X{i // 10}', mentor_id=f'MX{i // 100}')
                for i in range(50_000)] + rows
    if name == 'progress_logs':
        return rows + [dict(rows[0], log_id=f'LX{i}', date='2025-01-01') for i in range(10_000)]
    return rows


async def measure(client, name, **args):
    async def request():
        if name == 'catalog':
            return await client.get('/tools')
        body = dict(role='parent', caller_id='P004' if name == 'reschedule_session' else 'P001', args=args)
        return await client.post('/tools/' + name, json=body)

    expected = (await request()).json()
    if name == 'catalog':
        assert len(expected) == 8
    elif name == 'reschedule_session':
        assert expected['error']['message'].startswith('Slot unavailable')
    else:
        assert expected['ok'] and any(expected['data'].values())
    for _ in range(9):
        await request()
    runs = []
    for _ in range(3):
        times = []
        for _ in range(100):
            start = perf_counter()
            response = await request()
            times.append((perf_counter() - start) * 1000)
            assert response.status_code == 200 and response.json() == expected
        runs.append(sorted(times)[94])
    print(f'{name:20} p95 {median(runs):6.3f} ms  (runs: {", ".join(f"{t:.3f}" for t in runs)})')
    assert median(runs) < 200, f'{name} exceeded the 200 ms p95 budget'


def benchmark_retry_lookup():
    with TemporaryDirectory() as folder:
        path = Path(folder) / 'actions_log.jsonl'
        now = load('meta')['now']
        args = dict(student_id='ST001', text='Great workshop')
        fingerprint = digest('log_feedback', 'ST001', args)
        with path.open('wb') as stream:
            for i in range(1, 20001):
                row = dict(action_id=f'ACT-{i:04}', action='log_feedback', timestamp=now,
                           caller_id='ST001', role='teen', student_id='ST001',
                           details=dict(feedback_id=f'FB-{i:04}', text=args['text']),
                           retry_key=digest('teen', 'ST001', str(i)), request_hash=fingerprint)
                stream.write((json.dumps(row) + '\n').encode())
        store = Store(path)
        with store.transaction():
            for key in ('fresh', '1'):
                scoped = digest('teen', 'ST001', key)
                saved = store._previous_action(scoped)
                assert saved is None if key == 'fresh' else saved[1]['feedback_id'] == 'FB-0001'
                ms = median(repeat(lambda: store._previous_action(scoped), repeat=5, number=5)) * 200
                print(f'20,000 actions; retry key {key}: {ms:.4f} ms median lookup')
                assert ms < 2, 'Retry lookup exceeded 2 ms'


async def benchmark():
    for loader in (load, scaled_data):
        with TemporaryDirectory() as folder, patch('app.store.load', loader):
            store = Store(Path(folder) / 'actions_log.jsonl')
            print(f'{len(store.sessions)} sessions; {len(store.progress["ST001"])} progress entries for ST001')
            transport = httpx.ASGITransport(app=create_app(store))
            async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
                if loader is load:
                    await measure(client, 'catalog')
                    await measure(client, 'search_faqs', query='mentor session duration')
                await measure(client, 'list_sessions', student_id='ST001', status='upcoming')
                await measure(client, 'reschedule_session', session_id='S003', new_datetime='2026-12-26T12:30:00Z')
                await measure(client, 'get_progress', student_id='ST001', **{'from': '2026-11-17', 'to': '2026-11-17'})
            assert not store.log.exists()
    benchmark_retry_lookup()


if __name__ == '__main__':
    asyncio.run(benchmark())
