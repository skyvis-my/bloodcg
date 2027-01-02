"""Sequential, local BloodCG/SpannerCG benchmark on a saved GitHub ranking."""
import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tarfile
import tempfile
import time

parser = argparse.ArgumentParser()
parser.add_argument('ranking', type=Path)
parser.add_argument('output', type=Path)
parser.add_argument('bloodcg', type=Path)
parser.add_argument('spannercg', type=Path)
args = parser.parse_args()
output = args.output.resolve()
work = output.parent
tools = [args.bloodcg.resolve(), args.spannercg.resolve()]
results = []

def run(argv, cwd, timeout=90):
    start = time.perf_counter()
    env = None
    if Path(argv[0]) == tools[1]:
        env = {k: v for k, v in os.environ.items() if not k.startswith('SPANNERCG_SPANNER_')}
        env['XDG_CONFIG_HOME'] = str(cwd.parent / 'isolated-config')
        env['APPDATA'] = env['XDG_CONFIG_HOME']
    with tempfile.TemporaryFile() as out:
        with subprocess.Popen(list(map(str, argv)), cwd=cwd, stdout=out,
                              stderr=subprocess.STDOUT, start_new_session=True, env=env) as process:
            while process.poll() is None:
                if time.perf_counter() - start > timeout or shutil.disk_usage(cwd).free < 128 * 1024**2:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise RuntimeError('stage hit time or free-space limit')
                try:
                    process.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    pass
            out.seek(0)
            text = out.read().decode('utf-8', 'replace')
            if process.returncode:
                raise RuntimeError(f'command exited {process.returncode}: {text[-300:]}')
            return round(time.perf_counter()-start, 6), text

def size(tree):
    return sum(p.stat().st_size for p in tree.rglob('*') if p.is_file())

def measure(row, directory):
    name = row['repository']
    if 'commit' not in row:
        _, sha = run(['gh','api',f'repos/{name}/commits/HEAD','--jq','.sha'], directory, 30)
        row['commit'] = sha.strip()
    archive = directory / 'repository.tar.gz'
    run(['curl','-fsSL','--max-time','60','-o',archive,f'https://codeload.github.com/{name}/tar.gz/{row["commit"]}'], directory, 65)
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        if sum(m.size for m in members) > 512 * 1024**2:
            raise RuntimeError('expanded checkout exceeds 512 MiB limit')
        tar.extractall(directory, members=members, filter='data')
    archive.unlink()
    root = next(p for p in directory.iterdir() if p.is_dir())
    if (root / '.spannercg').exists():
        raise RuntimeError('checkout contains SpannerCG state; refusing the local-only run')
    fixture = root / 'bloodcg_benchmark_fixture'
    fixture.mkdir()
    (fixture/'a.ts').write_text('export function bcgBenchProvide() { return 11; }\n')
    (fixture/'b.ts').write_text('export function bcgBenchProvide() { return 23; }\n')
    consumer = fixture/'consumer.ts'
    original = "import { bcgBenchProvide } from './a';\nexport function bcgBenchConsume() { return bcgBenchProvide(); }\n"
    consumer.write_text(original)
    native, peer = tools
    index = directory/'active.bin'
    clean = directory/'clean.bin'
    row['stage'] = 'bloodcg cold build'
    row['bloodcg_cold_s'], report = run([native,'index',root,index],root)
    row['bloodcg_build'] = report.strip()
    row['bloodcg_index_bytes'] = index.stat().st_size
    row['bloodcg_cache_seed_s'], _ = run([native,'index',root,index,'--keep-facts'],root)
    row['bloodcg_cache_bytes'] = size(Path(f'{index}.facts'))
    row['stage'] = 'SpannerCG cold build'
    row['spannercg_cold_s'], peer_build = run([peer,'index','--no-store-source','.'],root)
    row['spannercg_build'] = peer_build.strip()
    row['spannercg_index_bytes'] = (root/'.spannercg'/'spannercg.db').stat().st_size
    for edit in ('import','declaration'):
        row['stage'] = edit
        if edit == 'import':
            consumer.write_text(original.replace('./a','./b'))
        else:
            (fixture/'b.ts').write_text('export function bcgBenchRenamed() { return 23; }\n')
        blood_time, report = run([native,'sync',root,'--index',index],root)
        peer_time, peer_report = run([peer,'sync','--no-store-source','.'],root)
        if 'mode=relink' not in report or '1 modified' not in peer_report:
            raise RuntimeError('the tools did not report the requested relink and one-file change')
        verify_time, _ = run([native,'index',root,clean],root)
        run(['cmp',index,clean],root)
        _, calls = run([peer,'callees','bcgBenchConsume','--json'],root)
        target = any(r.get('name')=='bcgBenchProvide' and str(r.get('filePath','')).endswith('/b.ts')
                     for r in json.loads(calls)['callees'])
        if target != (edit=='import'):
            raise RuntimeError('SpannerCG did not report the expected fixture binding')
        row[edit] = dict(bloodcg_s=blood_time, spannercg_s=peer_time,
                         clean_bloodcg_s=verify_time, bloodcg_report=report.strip())
    row['stage']='complete'

for rank, entry in enumerate(json.loads(args.ranking.read_text()), 1):
    row = dict(rank=entry.get('rank', rank), repository=entry['fullName'], stars=entry['stargazersCount'],stage='download')
    if entry.get('commit'):
        row['commit'] = entry['commit']
    try:
        with tempfile.TemporaryDirectory(dir=work) as temp:
            measure(row,Path(temp))
    except Exception as failure:
        row['failure'] = str(failure).replace(str(work),'<scratch>')
    results.append(row)
    output.write_text(json.dumps(results,indent=2)+'\n')
    print(rank,row['repository'],row['stage'],row.get('failure',''),flush=True)
