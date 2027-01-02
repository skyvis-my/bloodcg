"""Compare fresh local indexes with the same inputs on macOS."""
import argparse
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil
import statistics
import subprocess
import tempfile
import time


def write_fixture(root):
    for source in range(100):
        targets = [target for target in (source + 1, source + 7) if target < 100]
        imports = ''.join(
            f'import {{ fn{target} as link{target} }} from "./unit{target}.js";\n'
            for target in targets
        )
        body = ' + '.join(f'link{target}()' for target in targets) or '1'
        (root / f'unit{source}.js').write_text(
            f'{imports}export function fn{source}() {{ return {body}; }}\n'
        )


def measure(command, index, root, env):
    started = time.perf_counter()
    result = subprocess.run(
        ['/usr/bin/time', '-l', *command], cwd=root, env=env,
        capture_output=True, text=True, check=True, timeout=120,
    )
    elapsed = time.perf_counter() - started
    files = [file for file in (root / index).rglob('*') if file.is_file()]
    rss = re.search(r'(\d+)\s+maximum resident set size', result.stderr)
    if not files or rss is None:
        raise RuntimeError(f'Missing index files or RSS from {command[0]}')
    return {
        'wall_ms': round(elapsed * 1000, 2),
        'peak_rss_bytes': int(rss[1]),
        'index_bytes': sum(file.stat().st_size for file in files),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('bloodcg', 'codegraph', 'gitnexus', 'excalidraw'):
        parser.add_argument(name, type=lambda path: Path(path).absolute())
    args = parser.parse_args()
    commit = subprocess.check_output(
        ['git', '-C', args.excalidraw, 'rev-parse', 'HEAD'], text=True,
    ).strip()
    if commit != '65d0ecd9010eb5aaba3e504ca7c5bf851e36489e':
        parser.error('Use the pinned Excalidraw checkout documented in the benchmark.')
    if subprocess.check_output(
        ['git', '-C', args.excalidraw, 'status', '--porcelain', '--ignored'],
        text=True,
    ).strip():
        parser.error('The Excalidraw checkout must be clean, including ignored files.')
    tools = {
        'BloodCG': ([args.bloodcg, 'index', '.'], '.bloodcg'),
        'CodeGraph': ([args.codegraph, 'init', '--yes', '--local-only'], '.codegraph'),
        'GitNexus': ([args.gitnexus, 'analyze', '--index-only'], '.gitnexus'),
    }
    results = {
        'host': platform.platform(),
        'node': subprocess.check_output(['node', '--version'], text=True).strip(),
        'excalidraw_commit': commit,
        'tools': {name: command[1:] for name, (command, _) in tools.items()},
        'corpora': {},
    }
    for corpus in ('fixture', 'excalidraw'):
        runs = {name: [] for name in tools}
        for trial in range(5):
            order = list(tools)
            random.Random(trial).shuffle(order)
            for name in order:
                with tempfile.TemporaryDirectory(prefix='bloodcg-peer-') as temp:
                    root = Path(temp) / 'repo'
                    if corpus == 'fixture':
                        root.mkdir()
                        write_fixture(root)
                        subprocess.run(['git', 'init', '--quiet', root], check=True)
                        subprocess.run(['git', '-C', root, 'add', '--all'], check=True)
                        subprocess.run(
                            ['git', '-C', root, '-c', 'user.name=Fixture',
                             '-c', 'user.email=fixture@example.invalid', 'commit',
                             '--quiet', '--no-verify', '-m', 'Benchmark fixture'],
                            check=True,
                        )
                    else:
                        shutil.copytree(args.excalidraw, root, symlinks=True)
                    env = dict(os.environ, GITNEXUS_HOME=str(Path(temp) / 'registry'),
                               DO_NOT_TRACK='1', CODEGRAPH_NO_UPDATE_CHECK='1')
                    runs[name].append(measure(*tools[name], root, env))
        results['corpora'][corpus] = {
            name: {
                'runs': samples,
                'median': {key: statistics.median(sample[key] for sample in samples)
                           for key in samples[0]},
            }
            for name, samples in runs.items()
        }
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
