"""Print two known failures without modifying the checkout."""
from pathlib import Path
import subprocess,sys,tempfile
binary=Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    (root/'lib.ts').write_text('export function pick(){return 1;}\n')
    (root/'use.ts').write_text('''import {pick} from "./lib.js";
class Scene {
  pick(){return 2;}
  run(){return pick();}
}
''')
    (root/'barrel.ts').write_text('export {\n pick\n} from "./lib.js";\n')
    for args in [('index','.'),('graph',),('callees','run','--brief')]:
        subprocess.run([binary,*args],cwd=root,check=True)
