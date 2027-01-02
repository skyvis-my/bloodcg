"""Validate the installed user-facing analysis command against executed targets."""
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

here = pathlib.Path(__file__).resolve().parent
tool = here.parents[1] / 'tools/dispatch/dispatch.cjs'
binary = pathlib.Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    fixture = root / 'fixture.ts'
    shutil.copyfile(here/'fixture.ts', fixture)
    observed = json.loads(subprocess.check_output(['node',fixture],cwd=root))
    def run(*cmd):
        return subprocess.check_output(cmd,cwd=root,text=True,timeout=30)
    run(binary,'index','.')
    def analyze():
        return [json.loads(line) for line in run('node',tool,'.bloodcg/index.bin','fixture.ts').splitlines()]
    tags, labels = {}, {}
    for line,text in enumerate(fixture.read_text().splitlines(),1):
        if m:=re.search(r'return "(\w+)";',text):
            tags[line]=m[1]
        if '// site ' in text:
            labels[line]=text.split('// site ')[1]
    result={}
    for row in analyze():
        label=labels.get(row['line'])
        if not label: continue
        actual=sorted(set(observed[label]))
        possible=sorted(tags[p['line']] for p in row['possible'])
        assert actual==possible,(label,actual,possible)
        result[label]=dict(observed=actual,possible=possible,reasons=row['reasons'],unknown=row['unknown'])
    assert set(result)==set(observed)-{'control','control2'}
    assert 'total=0 ' in run(binary,'callees','invoke','--brief')
    assert 'total=1 ' in run(binary,'callees','simple','--brief')
    (here/'runtime.json').write_text(json.dumps(result,indent=2)+'\n')
    # A mutable alias and unconstrained key must not pick an unrelated method.
    fixture.write_text('''class One { run(){return 1;} }
function use(obj: One, key:string){
  let saved = obj.run;
  saved = () => 2;
  saved();
  obj[key]();
  obj
    .get();
}
''')
    run(binary,'index','.')
    rows=analyze()
    for expr in ('saved','obj[key]'):
        entry=next(row for row in rows if row['expression']==expr)
        assert entry['unknown'] and not entry['possible'],entry
    fixture.write_text('interface I { run():number }\n'+''.join(
        f'class C{i} implements I {{ run(){{return {i};}} }}\n' for i in range(45))+
        'function use(obj:I){return obj.run();}\n')
    run(binary,'index','.')
    capped=analyze()[0]
    assert len(capped['possible'])==32 and capped['truncated'] and capped['unknown']
print('Runtime, shadowing, mutation, unknown keys and candidate cap passed')
