"""Run with python3 run.py /absolute/path/to/bloodcg after npm ci."""
import json, pathlib, random, re, statistics, subprocess, sys, tempfile, time
P = pathlib.Path
here = P(__file__).resolve().parent
blood = str(P(sys.argv[1]).resolve())
versions = json.loads((here/'package-lock.json').read_text())['packages']
tools = list(versions['']['dependencies']) + ['bloodcg','codegraph']
expected = set()
def call(*args):
    return subprocess.check_output(args,cwd=root,text=True,timeout=60)
def fixture():
    for i in range(100):
        deps = [j for j in (i+1,i+7) if j<100]
        imports = ''.join(f'import {{fn{j} as link{j}}} from "./unit{j}.js";\n' if j==i+7 else f'import {{fn{j}}} from "./unit{j}.js";\n' for j in deps)
        body = ' + '.join(('link' if j==i+7 else 'fn')+str(j)+'()' for j in deps) or '1'
        (root/f'unit{i}.js').write_text(imports+f'export function fn{i}() {{\n  return {body};\n}}\n')
        expected.update(f'unit{i}.js>unit{j}.js' for j in deps)
def module_score():
    pairs = set()
    cursor = []
    for _ in range(200):
        header,*rows = call(blood,'graph','--verify-full',*cursor).splitlines()
        for row in rows:
            a,b = row.split('\t')
            pairs.add(P(a).name+'>'+P(b).name)
        if 'cursor=' not in header:
            assert pairs == expected, pairs ^ expected
            return len(pairs)
        cursor = ['--cursor',header.split('cursor=')[1]]
    raise AssertionError('Graph cursor failed to terminate')

def callers(name,j):
    if name=='codegraph':
        rows=json.loads(call(name,'callers',f'fn{j}','--json'))['callers']
        return sorted(r['name'] for r in rows if r['kind']=='function')
    return sorted(re.findall(r'from=(fn\d+)@',call(blood,'callers',f'fn{j}','--brief')))
results={t:{'ms':[]} for t in tools}
for trial in range(5):
    random.Random(trial).shuffle(tools)
    for t in tools:
        with tempfile.TemporaryDirectory() as tmp:
            root=P(tmp).resolve()
            fixture()
            r=results[t]
            args={'bloodcg':[blood,'index',str(root)],'codegraph':['codegraph','init','.']}.get(t,['node',str(here/'graph.mjs'),t])
            start=time.perf_counter()
            out=call(*args)
            r['ms'].append(round((time.perf_counter()-start)*1000,2))
            if t in ('bloodcg','codegraph'):
                if trial==0:
                    r['callers']={j:callers(t,j) for j in range(100)}
                    if t=='bloodcg':
                        r['absolute']=out.strip()
                        r['module_pairs']=module_score()
                        r['relative']=call(blood,'index','.').strip()
                        r['relative_module_pairs']=module_score()
                        r['relative_callers']={j:callers(t,j) for j in r['callers']}
            else:
                graph=json.loads(out)
                edges=set(graph['edges'])
                score=dict(files=len(graph['files']),hits=len(edges&expected),extra=sorted(edges-expected),missing=sorted(expected-edges))
                if trial: assert score==r['graph']
                r['graph']=score
                r['version']=versions['node_modules/'+t]['version']
            r['median_ms']=statistics.median(r['ms'])
            print(trial,t,r['ms'][-1],r.get('graph',{}).get('hits'),flush=True)
(here/'results.json').write_text(json.dumps(results,indent=2)+'\n')
