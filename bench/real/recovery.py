"""Check previously missed call shapes and guard against literal-text matches."""
import subprocess
import sys
import tempfile
from pathlib import Path

binary = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / 'sub').mkdir()
    (root / 'index.ts').write_text('export function probe(){return 1;}\n')
    (root / 'sub/alias.ts').write_text("""import * as api from '..';
export import forwarded = api.probe;
""")
    sources = {
        'direct.ts': "import {probe} from '.';\nexport function direct(){return probe();}",
        'sub/consumer.ts': "import {forwarded} from './alias';\nexport function consumer(){return forwarded();}",
        'template.ts': r'''import {probe} from './index';
export function template(ok:boolean){
  return `π probe() \${probe()}
    ${ok
       ? probe()
       : 'probe()'}
    ${probe()}`;
}''',
        'markup.tsx': '''import {probe} from './index';
export function markup(){return <>
  Example ```text<br />
  {probe()}
</>;}
export function following(){return probe();}''',
        'context.ts': '''import {probe} from './index';
export function choose(type:string){return type === "yes" ? probe() : 0;}''',
    }
    for name, body in sources.items():
        (root/name).write_bytes((body+'\n').replace('\n','\r\n').encode())
    def cli(*args):
        return subprocess.check_output([binary,*args],cwd=root,text=True,timeout=10)
    cli('index','.')
    result=cli('callers','probe','--brief')
    assert 'total=7 ' in result,result
    for name in ['direct','consumer','markup','following','choose','template']:
        expected=2 if name=='template' else 1
        assert result.count('from='+name+'@')==expected,result
    raw=(root/'template.ts').read_bytes()
    for token in (b'? probe()',b'${probe()}`;'):
        assert ':'+str(raw.index(token)+2) in result,result
print('Directory, namespace, template, JSX and contextual keyword cases passed')
