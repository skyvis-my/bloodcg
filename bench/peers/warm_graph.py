"""Measure persistent MCP queries and Codebase Memory MCP indexing on macOS."""
import argparse
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import statistics
import subprocess
import threading
import time

from real_index import size


def cpu_timebase():
    ratio = (ctypes.c_uint32 * 2)()
    if ctypes.CDLL('/usr/lib/libSystem.B.dylib').mach_timebase_info(ctypes.byref(ratio)):
        raise RuntimeError('Could not read the Darwin CPU timebase')
    return ratio[0] / ratio[1]


CPU_NS_PER_TICK = cpu_timebase()


class Session:
    def __init__(self, process):
        self.process = process
        self.sequence = 0
        self.input = bytearray()
        self.selector = selectors.DefaultSelector()
        self.selector.register(process.stdout, selectors.EVENT_READ)

    def send(self, request):
        self.process.stdin.write(json.dumps({'jsonrpc': '2.0', **request}).encode() + b'\n')
        self.process.stdin.flush()

    def call(self, method, params=None):
        self.sequence += 1
        self.send({'id': self.sequence, 'method': method, 'params': params or {}})
        deadline = time.monotonic() + 360
        while time.monotonic() < deadline:
            line, separator, remaining = self.input.partition(b'\n')
            if not separator:
                if not self.selector.select(max(0, deadline - time.monotonic())):
                    break
                block = os.read(self.process.stdout.fileno(), 65536)
                if not block:
                    raise RuntimeError(f'MCP server closed stdout during {method}')
                self.input.extend(block)
                continue
            self.input = remaining
            result = json.loads(line)
            if result.get('id') != self.sequence:
                continue
            if 'error' in result or result['result'].get('isError'):
                raise RuntimeError(str(result)[:500])
            return result['result'], len(line)
        raise TimeoutError(method)

    def tool(self, name, args):
        return self.call('tools/call', {'name': name, 'arguments': args})


@contextmanager
def connect(command, repo, state, env):
    with (state / 'warm-stderr').open('w') as stderr:
        process = subprocess.Popen(
            command, cwd=repo, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=stderr,
        )
        session = Session(process)
        try:
            session.call('initialize', {
                'protocolVersion': '2024-11-05', 'capabilities': {},
                'clientInfo': {'name': 'bloodcg-peer-bench', 'version': '1'},
            })
            session.send({'method': 'notifications/initialized'})
            yield session
        finally:
            session.selector.close()
            process.stdin.close()
            try:
                process.wait(timeout=6)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=6)
            process.stdout.close()


def cpu(pids, include_reaped=True):
    # Darwin rusage_info_v1 includes the accumulated CPU of reaped children.
    get_usage = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True).proc_pid_rusage
    get_usage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    get_usage.restype = ctypes.c_int
    user = system = 0
    for pid in set(pids):
        usage = (ctypes.c_uint64 * 18)()
        if get_usage(pid, 1, ctypes.byref(usage)):
            raise OSError(ctypes.get_errno(), f'proc_pid_rusage({pid})')
        user += usage[2] + (usage[12] if include_reaped else 0)
        system += usage[3] + (usage[13] if include_reaped else 0)
    return user * CPU_NS_PER_TICK / 1e9, system * CPU_NS_PER_TICK / 1e9


def timed(callback, pids):
    before = cpu(pids)
    start = time.perf_counter()
    result = callback()
    wall = time.perf_counter() - start
    after = cpu(pids)
    return result, {'wall_ms': wall * 1000,
                    'user_cpu_s': after[0] - before[0], 'system_cpu_s': after[1] - before[1]}


def cbm_query(target):
    name, file = (json.dumps(target[key]) for key in ('name', 'file'))
    return {
        'project': 'bench', 'format': 'json', 'max_rows': 1000, 'max_output_tokens': 16000,
        'query': f'MATCH (a)-[:CALLS]->(b) WHERE b.name = {name} AND b.file_path = {file} '
                 'RETURN DISTINCT a.file_path AS source',
    }


def cbm_json(response):
    data = response.get('structuredContent')
    if not data:
        data = json.loads(response['content'][0]['text'])
    return data


def warm_corpus(session, pids, targets, query):
    calls = [query(target) for target in targets]
    for name, args in calls:
        session.tool(name, args)
    output = []
    for _ in range(3):
        for name, args in calls:
            (_, payload), metrics = timed(lambda: session.tool(name, args), pids)
            output.append({**metrics, 'response_bytes': payload})
    return {'samples': output, 'median': {key: statistics.median(r[key] for r in output)
                                         for key in output[0]}}


def measure_cbm(binary, checkout, state, mode, targets, warm):
    repo = state / 'repo'
    shutil.copytree(checkout, repo, symlinks=True)
    cache = state / 'cache'
    env = dict(os.environ, CBM_CACHE_DIR=str(cache), DO_NOT_TRACK='1')
    with connect([binary, '--ui=false'], repo, state, env) as session:
        session.tool('list_projects', {})
        log = (cache / 'logs/cbm-daemon.log').read_text()
        daemon = int(re.findall(r'daemon\.start .*?pid=(\d+)', log)[-1])
        pids = [session.process.pid, daemon]
        samples = []
        worker_usage = {}
        executable = str(binary.resolve())
        finished = threading.Event()

        def sample():
            while not finished.is_set():
                total_rss = 0
                listing = subprocess.check_output(
                    ['/bin/ps', '-axo', 'pid=,rss=,command='], text=True,
                )
                for line in listing.splitlines():
                    fields = line.strip().split(maxsplit=2)
                    if len(fields) != 3:
                        continue
                    pid, rss, command = fields
                    pid = int(pid)
                    if pid in pids or command.split()[0] == executable:
                        total_rss += int(rss) * 1024
                    if command.split()[0] == executable and '--index-worker' in command:
                        try:
                            worker_usage[pid] = cpu([pid], include_reaped=False)
                        except OSError as error:
                            if error.errno not in (2, 3):
                                raise
                            continue
                samples.append(total_rss)
                finished.wait(0.01)

        own_before = cpu(pids, include_reaped=False)
        worker = threading.Thread(target=sample)
        worker.start()
        try:
            (response, _), metrics = timed(
                lambda: session.tool('index_repository', {
                    'repo_path': str(repo), 'name': 'bench', 'mode': mode,
                }), pids,
            )
        finally:
            finished.set()
            worker.join()
        own_after = cpu(pids, include_reaped=False)
        if not worker_usage:
            raise RuntimeError('The index worker CPU was not sampled')
        for dimension, key in enumerate(('user_cpu_s', 'system_cpu_s')):
            sampled = sum(usage[dimension] for usage in worker_usage.values())
            own = own_after[dimension] - own_before[dimension]
            # Use reaped-child accounting if it captured more than the last live sample.
            metrics[key] = max(metrics[key], own + sampled)
        result = cbm_json(response)
        if result.get('status') != 'indexed':
            raise RuntimeError(str(result)[:500])
        logical, allocated = size(cache)
        if not logical or not max(samples, default=0):
            raise RuntimeError('Index disk size or RSS samples are missing')
        metrics.update({
            'peak_sampled_rss_bytes': max(samples), 'index_bytes': logical,
            'index_allocated_bytes': allocated, 'indexed_files': result['files_indexed'],
        })
        accuracy = query_results = None
        if warm:
            accuracy = []
            for target in targets:
                result = cbm_json(session.tool('query_graph', cbm_query(target))[0])
                if result.get('has_more') or result.get('truncated') or 'rows' not in result:
                    raise RuntimeError('Incomplete caller response')
                actual = {row[0] for row in result['rows'] if row[0]} - {target['file']}
                expected = set(target['aliased']) | set(target['direct'])
                controls = set(target['unused'])
                accuracy.append({'hits': sorted(actual & expected), 'misses': sorted(expected - actual),
                                 'unused_import_hits': sorted(actual & controls),
                                 'unverified': sorted(actual - expected - controls)})
            query_results = warm_corpus(session, pids, targets, lambda row: ('query_graph', cbm_query(row)))
    return metrics, accuracy, query_results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('work', 'binary', 'scores'):
        parser.add_argument(name, type=lambda path: Path(path).absolute())
    parser.add_argument('checkouts', nargs='+', type=lambda path: Path(path).absolute())
    parser.add_argument('--trials', type=int, choices=(1, 3), default=3)
    args = parser.parse_args()
    args.work.mkdir()
    scores = json.loads(args.scores.read_text())
    report = {}
    for checkout in args.checkouts:
        targets = scores[checkout.name]['targets']
        report[checkout.name] = {}
        for mode in ('fast', 'full'):
            trials = []
            for trial in range(args.trials):
                print(checkout.name, mode, trial + 1, flush=True)
                state = args.work / checkout.name / mode / str(trial)
                metrics, accuracy, warm = measure_cbm(
                    args.binary, checkout, state, mode, targets, trial == args.trials - 1,
                )
                trials.append(metrics)
            report[checkout.name][mode] = {
                'index_runs': trials,
                'index_median': {key: statistics.median(r[key] for r in trials) for key in trials[0]},
                'accuracy': accuracy, 'warm_queries': warm,
            }
            (args.work / 'cbm-modes.json').write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
