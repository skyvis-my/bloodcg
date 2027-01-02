import json, os, pathlib as p, re, shutil, signal, subprocess as sp, sys, tarfile, tempfile, time
data=p.Path(sys.argv[1]); output=p.Path(sys.argv[2]); peer=p.Path(sys.argv[3]).resolve()
rows=[r for r in json.loads(data.read_text()) if r['stage']=='SpannerCG cold build' and r.get('failure')=='stage hit time or free-space limit']
results=[]
def stage(cmd,root,seconds,env=None):
    with tempfile.TemporaryFile() as log:
        with sp.Popen(cmd,cwd=root,env=env,stdout=log,stderr=sp.STDOUT,start_new_session=True) as proc:
            start=time.perf_counter()
            status=None
            while proc.poll() is None:
                if time.perf_counter()-start>=seconds:status='timeout'
                elif shutil.disk_usage(root).free<1024**3:status='free-space guard'
                if status:
                    os.killpg(proc.pid,signal.SIGKILL); proc.wait(); break
                try:proc.wait(timeout=.25)
                except sp.TimeoutExpired:pass
            elapsed=time.perf_counter()-start
            log.seek(0); text=log.read().decode('utf8','replace')
            return elapsed,status or ('complete' if proc.returncode==0 else f'exit {proc.returncode}'),text
for r in rows:
    name=r['repository']; sha=r['commit']
    result=dict(rank=r['rank'],repository=name,commit=sha,bloodcg_original_cold_s=r.get('bloodcg_cold_s'))
    print('Starting',name,flush=True)
    try:
        with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
            d=p.Path(temporary); archive=d/'repo.tgz'
            _,status,log=stage(['curl','-fsSL','--max-time','120','-o',str(archive),f'https://codeload.github.com/{name}/tar.gz/{sha}'],d,130)
            if status!='complete':raise RuntimeError('checkout '+status)
            with tarfile.open(archive) as t:
                items=t.getmembers()
                if sum(x.size for x in items)>512*1024**2:raise RuntimeError('checkout exceeds original 512 MiB limit')
                t.extractall(d,members=items,filter='data')
            archive.unlink()
            root=next(x for x in d.iterdir() if x.is_dir())
            if (root/'.spannercg').exists():raise RuntimeError('checkout contains SpannerCG state')
            f=root/'bloodcg_benchmark_fixture';f.mkdir()
            (f/'a.ts').write_text('export function bcgBenchProvide() { return 11; }\n')
            (f/'b.ts').write_text('export function bcgBenchProvide() { return 23; }\n')
            (f/'consumer.ts').write_text("import { bcgBenchProvide } from './a';\nexport function bcgBenchConsume() { return bcgBenchProvide(); }\n")
            env={k:v for k,v in os.environ.items() if not k.startswith('SPANNERCG_SPANNER_')}
            env['XDG_CONFIG_HOME']=env['APPDATA']=str(d/'isolated-config')
            elapsed,status,log=stage(['/usr/bin/time','-l',str(peer),'index','--no-store-source','.'],root,420,env)
            result.update(status=status,elapsed_s=round(elapsed,3))
            if status=='complete':
                result['spannercg_cold_s']=round(elapsed,3)
                result['spannercg_index_bytes']=(root/'.spannercg'/'spannercg.db').stat().st_size
                m=re.search(r'Indexed ([\d,]+) files',log)
                if m:result['spannercg_files']=int(m[1].replace(',',''))
                m=re.search(r'([\d.]+) user\s+([\d.]+) sys',log)
                if m:result['cpu_s']=sum(map(float,m.groups()))
                m=re.search(r'(\d+)\s+maximum resident set size',log)
                if m:result['peak_rss_bytes']=int(m[1])
    except (OSError,RuntimeError,tarfile.TarError) as e:
        result['status']=str(e).replace(str(output.parent),'<scratch>')
    results.append(result)
    output.write_text(json.dumps(results,indent=2)+'\n')
    print(name,result['status'],result.get('elapsed_s',''),flush=True)
