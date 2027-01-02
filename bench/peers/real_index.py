"""Measure cold local indexes on pinned real checkouts, retaining the last trial for scoring."""
import argparse
import json
import os
from pathlib import Path
import random
import re
import shutil
import statistics
import subprocess
import time


def size(directory):
    files = [p.stat() for p in directory.rglob('*') if p.is_file()]
    return sum(f.st_size for f in files), sum(f.st_blocks * 512 for f in files)


def peak_sample(root_pid, detached_binary):
    rows = subprocess.check_output(
        ['/bin/ps', '-axo', 'pid=,ppid=,rss=,command='], text=True,
    ).splitlines()
    processes = {}
    selected = {root_pid}
    for row in rows:
        pid, parent, rss, command = row.strip().split(maxsplit=3)
        processes[int(pid)] = (int(parent), int(rss) * 1024)
        if detached_binary and command.split()[0] == detached_binary:
            selected.add(int(pid))
    while True:
        children = {pid for pid, (parent, _) in processes.items() if parent in selected}
        if children <= selected:
            break
        selected.update(children)
    return sum(processes[pid][1] for pid in selected if pid in processes)


def measure(command, repo, state, index, env, detached_binary):
    peak = 0
    with (state / 'stdout').open('w') as out, (state / 'stderr').open('w') as err:
        started = time.perf_counter()
        with subprocess.Popen(['/usr/bin/time', '-l', *command], cwd=repo, env=env,
                              stdout=out, stderr=err) as child:
            while child.poll() is None:
                peak = max(peak, peak_sample(child.pid, detached_binary))
                if time.perf_counter() - started > 240:
                    child.kill()
                    raise TimeoutError(str(state))
                time.sleep(0.02)
            elapsed = time.perf_counter() - started
    stderr = (state / 'stderr').read_text()
    logical, allocated = size(index)
    if child.returncode or not logical:
        raise RuntimeError(f'Index failed: {state}, exit {child.returncode}')
    time_row = re.search(r'([\d.]+) real\s+([\d.]+) user\s+([\d.]+) sys', stderr)
    if not time_row:
        raise RuntimeError(f'macOS resource report missing: {state}')
    wall, user, system = map(float, time_row.groups())
    return {
        'wall_ms': round(wall * 1000, 2) if wall >= 0.1 else round(elapsed * 1000, 2),
        'peak_sampled_rss_bytes': peak,
        'user_cpu_s': None if detached_binary else user,
        'system_cpu_s': None if detached_binary else system,
        'index_bytes': logical,
        'index_allocated_bytes': allocated,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('work', 'bloodcg', 'codegraph', 'gitnexus', 'cbm'):
        parser.add_argument(name, type=lambda path: Path(path).absolute())
    parser.add_argument('checkouts', nargs='+', type=lambda path: Path(path).absolute())
    parser.add_argument('--trials', type=int, choices=(1, 3), default=3)
    parser.add_argument('--only-bloodcg', action='store_true')
    args = parser.parse_args()
    args.work.mkdir()
    tools = {
        'BloodCG': (args.bloodcg, ['index', '.'], '.bloodcg'),
        'CodeGraph': (args.codegraph, ['init', '--yes', '--local-only'], '.codegraph'),
        'GitNexus': (args.gitnexus, ['analyze', '--index-only'], '.gitnexus'),
        'Codebase Memory MCP': (args.cbm,
                                ['--ui=false', 'cli', 'index_repository', '--repo-path', '.',
                                 '--name', 'bench', '--mode', 'fast'], '../cbm'),
    }
    if args.only_bloodcg:
        tools = {'BloodCG': tools['BloodCG']}
    summary = {}
    for checkout in args.checkouts:
        if subprocess.check_output(['git', '-C', checkout, 'status', '--porcelain', '--ignored']).strip():
            raise ValueError(f'Checkout is not clean: {checkout}')
        commit = subprocess.check_output(
            ['git', '-C', checkout, 'rev-parse', 'HEAD'], text=True,
        ).strip()
        runs = {name: [] for name in tools}
        for trial in range(args.trials):
            order = list(tools)
            random.Random(trial).shuffle(order)
            for name in order:
                key = name.lower().replace(' ', '-')
                state = args.work / checkout.name / key / str(trial)
                repo = state / 'repo'
                shutil.copytree(checkout, repo, symlinks=True)
                executable, flags, index_name = tools[name]
                detached = str(executable.resolve()) if index_name == '../cbm' else None
                index = repo / index_name
                env = dict(os.environ, GITNEXUS_HOME=str(state / 'gitnexus'),
                           CBM_CACHE_DIR=str(state / 'cbm'), DO_NOT_TRACK='1',
                           CODEGRAPH_NO_UPDATE_CHECK='1')
                command = [str(executable), *flags]
                if detached:
                    command[command.index('--repo-path') + 1] = str(repo)
                print(checkout.name, trial + 1, name, flush=True)
                runs[name].append(measure(command, repo, state, index, env, detached))
        summary[checkout.name] = {
            'commit': commit,
            'tools': {
                name: {'runs': samples, 'median': {
                    key: statistics.median(sample[key] for sample in samples)
                    if value is not None else None for key, value in samples[0].items()
                }} for name, samples in runs.items()
            },
        }
        (args.work / 'resources.json').write_text(json.dumps(summary, indent=2) + '\n')


if __name__ == '__main__':
    main()
