"""Arguments: binary, scratch directory, one or more repository paths."""
import json, re, statistics, subprocess, sys, time
from pathlib import Path
binary, work, *roots = map(lambda s: Path(s).resolve(),sys.argv[1:])
work.mkdir(exist_ok=True)
def run(*args):
    start=time.perf_counter()
    out=subprocess.check_output([binary,*args],cwd=work,text=True,timeout=300)
    return round(1000*(time.perf_counter()-start),2),out
for root in roots:
    name=subprocess.check_output(['git','-C',root,'remote','get-url','origin'],text=True).strip().split('/')[-1].removesuffix('.git')
    commit=subprocess.check_output(['git','-C',root,'rev-parse','HEAD'],text=True).strip()
    index=work/(name+'.bin')
    result=dict(name=name,commit=commit,build_ms=[])
    for _ in range(3):
        ms,out=run('index',root,index)
        result['build_ms'].append(ms)
        print(name,ms,out.strip(),flush=True)
    result['index']={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',out)}
    flags=['--index',index]
    assert 'seal mismatch' not in run('stats','--verify-full',*flags)[1]
    for op in ['graph','diagnostics','callers']:
        samples=[]
        for _ in range(5):
            ms,out=run(op,*(['assert'] if op=='callers' else []),*flags,'--brief')
            samples.append(ms)
        result[op]=dict(ms=samples,header=next((x for x in out.splitlines() if x.startswith('total=')),out[:100]))
    total=int(re.search(r'total=(\d+)',result['graph']['header'])[1])
    for label,offset in [('middle',total//2),('last',max(0,total-10))]:
        samples=[]
        for _ in range(5):
            ms,out=run('graph','--cursor',str(offset),*flags,'--brief')
            samples.append(ms)
        assert out.startswith(f'total={total}') and len(out.splitlines())>1
        result['graph_'+label]=dict(ms=samples,offset=offset,header=out.splitlines()[0])
    (work/(name+'.timing.json')).write_text(json.dumps(result,indent=2))
