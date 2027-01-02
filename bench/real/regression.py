"""Behavioral checks for real repository failures. Pass an absolute or relative binary."""
from pathlib import Path
import subprocess,sys,tempfile
binary=Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    def cli(*args):
        return subprocess.check_output([binary,*args],cwd=root,text=True,timeout=10)
    (root/'lib.ts').write_text('export function pick(){return 1;}\nexport function decorate(){return 2;}\n')
    (root/'use.ts').write_text('''import {pick, decorate} from "./lib.js";
class Scene {
  pick(){return 2;}
  run(){return pick();}
  member(){return this.pick();}
}
function shadow(pick: () => number){return pick();}
const test = new class extends pick<number>() {};
@decorate()
class Other {}
''')
    (root/'barrel.ts').write_bytes(b'export {\r\n pick\r\n} from "./lib.js";\r\n')
    (root/'forward.ts').write_text('import {pick} from "./barrel.js";\nexport { pick as selected };\n')
    (root/'client.ts').write_text('import {selected} from "./forward.js";\nexport function caller(){return selected();}\n')
    (root/'types.ts').write_text('export type * from "./lib.js";\n')
    cli('index','.')
    calls=cli('callers','pick','--brief')
    assert 'from=run@' in calls and 'from=caller@' in calls and 'total=3 ' in calls,calls
    assert 'from=shadow@' not in calls and 'from=member@' not in calls,calls
    assert 'total=1 ' in cli('callers','decorate','--brief')
    rows=cli('graph','--verify-full').splitlines()[1:]
    assert len(set(rows))==len(rows)==5,rows
    assert './types.ts\t./lib.ts' in rows
    for i in range(len(rows)+1):
        assert cli('graph','--cursor',str(i),'--limit','2').splitlines()[1:]==rows[i:i+2]
    assert 'invalid cursor' in cli('graph','--cursor','99')
print('Scope, decorator, anonymous extends, barrels and direct cursor checks passed')
