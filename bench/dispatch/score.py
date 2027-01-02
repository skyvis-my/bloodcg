"""Pass the BloodCG binary and the real benchmark scratch directory."""
import collections, json, pathlib, re, shutil, statistics, subprocess, sys, tempfile
P = pathlib.Path
here = P(__file__).resolve().parent
sys.path.insert(0, str(here.parent))
from bloodindex import Index

def edges(ix, locations):
    sites = set()
    targets = collections.defaultdict(set)
    for f, off, meta in zip(ix.site_file, ix.site_off, ix.site_meta):
        if not meta & 7 and (f, off) in locations:
            sites.add((f, off))
    for k, meta in enumerate(ix.fwd_meta):
        if meta & 7:
            continue
        site = ix.fwd_site[k]
        loc = ix.site_file[site], ix.site_off[site]
        t = ix.fwd_tgt[k] - ix.n_files
        if loc in locations and t >= 0:
            targets[loc].add((ix.sym_file[t], ix.sym_line[t], ix.sname(ix.sym_sname[t])))
    return sites, targets

def runtime(binary):
    with tempfile.TemporaryDirectory() as tmp:
        path = P(tmp)/'fixture.ts'
        shutil.copyfile(here/'fixture.ts', path)
        observed = json.loads(subprocess.check_output(['node',path], cwd=tmp))
        subprocess.run([binary,'index','.'], cwd=tmp, check=True, stdout=subprocess.DEVNULL)
        ix = Index(P(tmp)/'.bloodcg/index.bin')
        tags, positions = {}, {}
        offset = 0
        for line_no, line in enumerate(path.read_bytes().splitlines(True),1):
            if m := re.search(rb'return "(\w+)";',line):
                tags[line_no] = m[1].decode()
            if b'// site ' in line:
                start = line.index(b'return ')+7
                positions[line.split(b'// site ')[1].strip().decode()] = [
                    (0,offset+i) for i in range(start,line.index(b';',start))]
            offset += len(line)
        assert observed.keys() == positions.keys()
        sites, targets = edges(ix,{loc for span in positions.values() for loc in span})
        result = {}
        for name, span in positions.items():
            predicted = sorted(tags.get(line, f'{sym}@{line}') for loc in span for _,line,sym in targets[loc])
            result[name] = dict(observed=sorted(set(observed[name])),predicted=predicted,
                                executions=len(observed[name]),site=any(loc in sites for loc in span))
        ix.close()
        return result

def score(work,name):
    ix = Index(work/(name+'.bin'))
    files = json.loads((work/(name+'.paths.json')).read_text())
    assert files == [ix.file_path(i) for i in range(ix.n_files)]
    import os
    root = P(os.path.commonpath(files))
    data = json.loads((work/(name+'.dispatch.json')).read_text())
    rows = data.pop('rows')
    data['sample'] = len(rows)
    data['commit'] = json.loads((work/(name+'.timing.json')).read_text())['commit']
    sites, targets = edges(ix,{(r[0],p) for r in rows for p in r[1:3]})
    indexed = collections.defaultdict(set)
    for i in range(ix.n_syms):
        indexed[ix.sname(ix.sym_sname[i])].add((ix.sym_file[i],ix.sym_line[i]))
    counts = collections.Counter()
    sizes = []
    examples = {}
    for f,start,prop,sym,line,candidates,is_this in rows:
        locs = [(f,start),(f,prop)]
        seen = any(loc in sites for loc in locs)
        pred = set().union(*(targets[loc] for loc in locs))
        counts['any_site'] += seen
        counts['any_edge'] += bool(pred)
        if not candidates:
            continue
        counts['typed'] += 1
        counts['this'] += is_this
        counts['multiple'] += len(candidates)>1
        counts['body'] += any(c[2] for c in candidates)
        counts['site'] += seen
        counts['flagged'] += bool(ix.file_dyn[f])
        counts['site_flagged'] += seen and bool(ix.file_dyn[f])
        counts['edge'] += bool(pred)
        expected = {(df,ln,sym) for df,ln,_ in candidates}
        counts['match'] += bool(pred & expected)
        counts['extra'] += bool(pred - expected)
        possible = indexed[sym]
        sizes.append(len(possible))
        available = any((df,ln) in possible for df,ln,_ in candidates)
        counts['indexed'] += available
        counts['unique_indexed'] += available and len(possible)==1
        if sym not in examples and len(possible)>10:
            examples[sym] = [str(P(files[f]).relative_to(root)),line,len(possible)]
    ix.close()
    return dict(**data,counts=counts,median_names=statistics.median(sizes),
                max_names=max(sizes),examples=sorted(examples.items(),key=lambda x:-x[1][-1])[:4])

if __name__ == '__main__':
    binary,work = (P(s).resolve() for s in sys.argv[1:])
    result = dict(runtime=runtime(binary),repos={})
    for name in ['excalidraw','playwright','vscode']:
        result['repos'][name] = score(work,name)
    (here/'results.json').write_text(json.dumps(result,indent=2)+'\n')
    print(result)
