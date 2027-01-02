"""Score enclosing callers of run, independent of overload identity."""
import time, sys, json, pathlib, re, shutil, subprocess, tempfile
here = pathlib.Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    fixture = root/'fixture.ts'
    shutil.copyfile(here/'fixture.ts', fixture)
    def run(*args):
        return subprocess.check_output(args, cwd=root, text=True).strip()
    observed = json.loads(run('node', 'fixture.ts'))
    binary=pathlib.Path(sys.argv[1]).resolve()
    start=time.perf_counter()
    run(binary,'index','.')
    rows=[json.loads(s) for s in run('node',here.parents[1]/'tools/dispatch/dispatch.cjs','--flow','.bloodcg/index.bin','fixture.ts').splitlines()]
    callers={r['line'] for r in rows if any(p['name']=='run' for p in r['possible'])}
    flow_ms=round((time.perf_counter()-start)*1000,2)
    shutil.rmtree(root/'.bloodcg')
    expected, found = set(), set()
    tags={i:m[1] for i,line in enumerate(fixture.read_text().splitlines(),1)
          if (m:=re.search(r'return "(\w+)";',line))}
    pairs=0
    for number,line in enumerate(fixture.read_text().splitlines(),1):
        if m := re.match(r'^(?:function |  )(\w+)\(',line):
            owner = m[1]
        if '// site ' not in line:
            continue
        tag = line.split('// site ')[1]
        actual=set(observed[tag])
        predicted={tags.get(p['line']) for row in rows if row['line']==number for p in row['possible']}
        assert predicted==actual,(tag,actual,predicted)
        pairs+=len(actual)
        if set(observed[tag]) & {'base','derived','alternate'}:
            expected.add(owner)
        if number in callers:
            found.add(owner)
    start=time.perf_counter()
    run('codegraph','init','.')
    peer = {r['name'] for r in json.loads(run('codegraph','callers','run','--json'))['callers']}
    peer_ms=round((time.perf_counter()-start)*1000,2)
    def score(actual):
        return dict(hits=sorted(expected & actual),missing=sorted(expected-actual),extra=sorted(actual-expected))
    report=dict(verified_pairs_including_controls=pairs,flow_ms=flow_ms,codegraph_ms=peer_ms,version=run('codegraph','--version'),expected=sorted(expected),bloodcg=score(found),codegraph=score(peer))
    print(report)
    (here/'flow-peer.json').write_text(json.dumps(report,indent=2)+'\n')
