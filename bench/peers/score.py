import json
from pathlib import Path

results = json.loads(Path(__file__).with_name('results.json').read_text())
direct = {(f'fn{i}', str(i+1)) for i in range(99)}
renamed = {(f'fn{i}', str(i+7)) for i in range(93)}
for tool, row in results.items():
    assert len(row['ms']) == 5
    print(tool, row['median_ms'], 'ms', row.get('version', ''))
    if 'graph' in row:
        g = row['graph']
        print('  files, hits, extras:', g['files'], g['hits'], len(g['extra']))
    for key in ('callers', 'relative_callers'):
        if key not in row:
            continue
        assert set(row[key]) == set(map(str, range(100)))
        pairs = {(caller, target) for target, names in row[key].items() for caller in names}
        print(' ', key, 'direct, renamed, extras:', len(pairs & direct),
              len(pairs & renamed), len(pairs - direct - renamed))
