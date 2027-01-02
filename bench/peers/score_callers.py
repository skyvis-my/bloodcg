"""Score incoming caller-file pairs on the retained third cold-index trial."""
import argparse
import json
import os
from pathlib import Path
import random
import re
import statistics
import subprocess
import time


def invoke(command, state):
    env = dict(os.environ, GITNEXUS_HOME=str(state / 'gitnexus'),
               CBM_CACHE_DIR=str(state / 'cbm'), DO_NOT_TRACK='1',
               CODEGRAPH_NO_UPDATE_CHECK='1')
    started = time.perf_counter()
    result = subprocess.run(command, cwd=state / 'repo', env=env, capture_output=True,
                            check=True, timeout=60)
    return result.stdout.decode(), round((time.perf_counter() - started) * 1000, 2), len(result.stdout)


def blood_files(binary, state, target):
    command = [binary, 'callers', target['name'], '--brief', '--budget', '4096', '--limit', '200']
    files = set()
    visits = set()
    times, size = [], 0
    args = command
    while True:
        text, latency, payload = invoke(args, state)
        times.append(latency)
        size += payload
        focus = re.search(r'^focus=.*?@(.+):\d+\.\.\d+$', text, re.M)
        prefix = re.search(r'^d=(.*)$', text, re.M)
        base = prefix[1] if prefix else ''
        legend = dict(re.findall(r'^(f\d+)=(.*)$', text, re.M))

        def expand(ref):
            path = legend.get(ref, ref)
            return norm(path if path.startswith("./") else base + path)

        for line in text.splitlines():
            source = re.search(r'\bfrom=(?:[^ ]+@)?([^ ]+):\d+', line)
            if not source:
                continue
            destination = re.search(r'\bto=([^ ]+)@([^ ]+):\d+\.\.\d+', line)
            if destination:
                if destination[1] != target['name'] or expand(destination[2]) != target['file']:
                    continue
            elif not focus or norm(focus[1]) != target['file']:
                continue
            files.add(expand(source[1]))
        token = re.search(r'\bcursor=(\d+:\d+)', text)
        if not token:
            if 'truncated=true' in text:
                raise RuntimeError(f'Incomplete BloodCG result: {target["name"]}')
            return files, sum(times), size
        if token[1] in visits:
            raise RuntimeError(f'Repeated BloodCG cursor: {target["name"]}')
        visits.add(token[1])
        args = [*command, '--cursor', token[1]]


def codegraph_files(binary, state, target):
    text, elapsed, size = invoke(
        [binary, 'callers', target['name'], '--file', target['file'],
         '--limit', '1000', '--json'], state,
    )
    data = json.loads(text)
    files = set()
    for definition in data.get('definitions', []):
        if norm(definition['definition']['filePath']) != target['file']:
            continue
        if definition['truncated']:
            raise RuntimeError(f'Incomplete CodeGraph result: {target["name"]}')
        files.update(row['filePath'] for row in definition['callers']
                     if 'calls' in row['relationships'])
    return files, elapsed, size


def cypher_files(binary, state, target, cbm):
    name, file = (json.dumps(target[key]) for key in ('name', 'file'))
    if cbm:
        query = (f'MATCH (a)-[:CALLS]->(b) WHERE b.name = {name} AND b.file_path = {file} '
                 'RETURN DISTINCT a.file_path AS source')
        command = [binary, 'cli', 'query_graph', '--project', 'bench', '--format', 'json',
                   '--max-rows', '1000', '--max-output-tokens', '16000', '--query', query]
        text, elapsed, size = invoke(command, state)
        data = json.loads(text)
        if data.get('truncated') or data.get('has_more') or 'rows' not in data:
            raise RuntimeError(f'Invalid or incomplete Codebase Memory MCP response: {text[:200]}')
        return {row[0] for row in data['rows'] if row[0]}, elapsed, size
    query = (f'MATCH (a)-[r:CodeRelation]->(b) WHERE r.type = "CALLS" '
             f'AND b.name = {name} AND b.filePath = {file} RETURN DISTINCT a.filePath AS source')
    text, elapsed, size = invoke([binary, 'cypher', '--limit', '1000', query], state)
    start = re.search(r'^(?:\[|\{)', text, re.M)
    if not start:
        raise RuntimeError(f'No JSON in GitNexus response: {text[:200]}')
    data = json.loads(text[start.start():])
    if data == []:
        return set(), elapsed, size
    rows = data.get('markdown', '').splitlines()[2:]
    files = {row.strip().strip('|').strip() for row in rows}
    if len(rows) != data.get('row_count') or len(rows) >= 1000:
        raise RuntimeError(f'Invalid or incomplete GitNexus response: {text[:200]}')
    return files - {'', 'null'}, elapsed, size


def norm(file):
    return file.removeprefix('./')


def evaluate(result, target):
    files, elapsed, size = result
    files = {norm(file) for file in files} - {target['file']}
    expected = set(target['direct']) | set(target['aliased'])
    controls = set(target['unused'])
    return {
        'hits': sorted(expected & files),
        'misses': sorted(expected - files),
        'unused_import_hits': sorted(controls & files),
        'unverified': sorted(files - expected - controls),
        'query_ms': round(elapsed, 2),
        'stdout_bytes': size,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('work', 'oracles', 'bloodcg', 'codegraph', 'gitnexus', 'cbm'):
        parser.add_argument(name, type=lambda path: Path(path).absolute())
    parser.add_argument('corpora', nargs='+')
    parser.add_argument('--trial', type=int, default=2)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--targets', type=Path)
    selection.add_argument('--all-targets', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--only-bloodcg', action='store_true')
    args = parser.parse_args()
    adapters = {
        'bloodcg': lambda state, target: blood_files(args.bloodcg, state, target),
        'codegraph': lambda state, target: codegraph_files(args.codegraph, state, target),
        'gitnexus': lambda state, target: cypher_files(args.gitnexus, state, target, False),
        'codebase-memory-mcp': lambda state, target: cypher_files(args.cbm, state, target, True),
    }
    if args.only_bloodcg:
        adapters = {'bloodcg': adapters['bloodcg']}
    explicit = json.loads(args.targets.read_text()) if args.targets else None
    output = {}
    for corpus in args.corpora:
        oracle = json.loads((args.oracles / f'{corpus}-oracle.json').read_text())
        eligible = sorted(oracle['eligible'], key=lambda row: (row['file'], row['name']))
        special = [row for row in eligible if row['aliased'] or row['unused']]
        ordinary = [row for row in eligible if row not in special]
        if args.all_targets:
            sample = eligible
        elif explicit:
            indexed = {(row['file'], row['name']): row for row in eligible}
            keys = [(row['file'], row['name']) for row in explicit[corpus]['targets']]
            sample = [indexed[key] for key in keys if key in indexed]
        else:
            sample = special + random.Random(27).sample(ordinary, 20 - len(special))
        results = {}
        for name, query in adapters.items():
            print(corpus, name, flush=True)
            state = args.work / corpus / name / str(args.trial)
            records = [evaluate(query(state, target), target) for target in sample]
            totals = {key: sum(len(row[key]) for row in records)
                      for key in ('hits', 'misses', 'unused_import_hits', 'unverified')}
            totals.update({f'median_{key}': statistics.median(row[key] for row in records)
                           for key in ('query_ms', 'stdout_bytes')})
            results[name] = {'totals': totals, 'targets': records}
        output[corpus] = {
            'compiler': oracle['compiler'], 'source_files': oracle['files'],
            'eligible_symbols': len(eligible), 'targets': sample, 'tools': results,
        }
        destination = args.output or (args.work / 'caller-score.json')
        destination.write_text(json.dumps(output, indent=2) + '\n')


if __name__ == '__main__':
    main()
