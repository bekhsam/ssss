"""Summarize measured timings from the trading event journal."""
import argparse
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3
import statistics


def distribution(values):
    samples = sorted(values)
    if not samples:
        return None
    return {
        'count': len(samples),
        'min': samples[0],
        'max': samples[-1],
        'mean': statistics.fmean(samples),
        **{f'p{percent}': samples[math.ceil(percent * len(samples) / 100) - 1]
           for percent in (50, 95, 99)},
    }


def summarize(events):
    attempts = {}
    for event in events:
        signature = event.get('signature')
        side = event.get('side')
        if not signature or side not in ('buy', 'sell'):
            continue
        if event.get('kind') not in ('submit_intent', 'ack', 'alert', 'receipt'):
            continue
        attempt = attempts.setdefault(signature, {'side': side, 'transport': 'rpc'})
        if event.get('transport'):
            attempt['transport'] = event['transport']
        for key in ('to_quote_ms', 'build_ms', 'sign_ms', 'submit_ms', 'ack_ms', 'confirmed_ms'):
            value = event.get(key)
            if type(value) in (float, int) and math.isfinite(value) and value >= 0:
                attempt[key] = value
        if event['kind'] == 'receipt':
            attempt['outcome'] = 'finalized'
        elif event.get('error') == 'Expired transaction without status':
            attempt['outcome'] = 'expired'
        elif event.get('error') == 'Finalized transaction failed':
            attempt['outcome'] = 'failed'

    output = {}
    for transport in sorted({record['transport'] for record in attempts.values()}):
        output[transport] = {}
        for side in ('buy', 'sell'):
            group = [record for record in attempts.values() if (record['transport'], record['side']) == (transport, side)]
            counts = {outcome: sum(record.get('outcome', 'unresolved') == outcome for record in group)
                      for outcome in ('finalized', 'failed', 'expired', 'unresolved')}
            output[transport][side] = {
                'attempts_with_events': len(group),
                **counts,
                'failure_rate': counts['failed'] / len(group) if group else None,
                'expiration_rate': counts['expired'] / len(group) if group else None,
                **{key: distribution([record[key] for record in group if key in record])
                   for key in ('to_quote_ms', 'build_ms', 'sign_ms', 'submit_ms', 'ack_ms', 'confirmed_ms')},
            }
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(args.database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        events = (json.loads(row[0]) for row in db.execute('SELECT body FROM events ORDER BY id'))
        report = summarize(events)
    print(json.dumps({'sample_source': 'SQLite events; confirm environment provenance separately',
                      'results': report}, indent=2))


if __name__ == '__main__':
    main()
