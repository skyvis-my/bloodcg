"""Does an unrelated dynamic feature change retention of an unchanged call?"""
from pathlib import Path
import sys, subprocess, tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bloodindex import Index
binary=Path(sys.argv[1]).resolve()
base='''class Worker {
  work() { return 42; }
}
function use(worker: Worker) { return worker.work(); }
'''
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    for label, suffix in [('plain',''),('unrelated bind','function other(f: Function) { return f.bind(null); }\n')]:
        (root/'example.ts').write_text(base+suffix)
        subprocess.run([binary,'index','.'],cwd=root,stdout=subprocess.DEVNULL,check=True)
        ix=Index(root/'.bloodcg/index.bin')
        sites=[i for i in range(ix.n_sites) if ix.site_off[i]==base.index('worker.work()') and ix.site_meta[i]&7==0]
        edges=sum(s in sites for s in ix.fwd_site)
        print(label, 'mask', ix.file_dyn[0], 'sites',len(sites),'edges',edges)
        ix.close()
