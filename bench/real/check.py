import sys,json,struct,subprocess,collections,os
from pathlib import Path
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent))
from bloodindex import Index,NONE
def check(timing):
    r=json.loads(timing.read_text())
    stem=timing.parent/r['name']
    ix=Index(stem.with_suffix('.bin'))
    files=[ix.file_path(i) for i in range(ix.n_files)]
    inp=stem.with_suffix('.paths.json')
    inp.write_text(json.dumps(files))
    out=stem.with_suffix('.oracle.json')
    subprocess.run(['node','--max-old-space-size=10000',here/'oracle.cjs',inp,out],check=True)
    return score(ix,files,r,json.loads(out.read_text()))
def score(ix,files,r,oracle):
    assert files == [ix.file_path(i) for i in range(ix.n_files)], "oracle file ordering changed"
    root=Path(os.path.commonpath(files))
    def rel(f):return str(Path(files[f]).relative_to(root))
    start=ix.off_site_idx+ix.n_sites*4
    if ix._mm[start:start+4] == b'MOD2':
        count, = struct.unpack_from('<I', ix._mm, start+4)
        pairs=set(struct.iter_unpack('<II',ix._mm[start+12:start+12+8*count]))
        assert len(pairs)==count
    else:
        pairs={(a,b) for a,b,reason,off in struct.iter_unpack('<IIII',ix._mm[start+8:-32]) if b!=NONE}
    expected={(a,b) for a,b,*_ in oracle['edges']}
    misses=expected-pairs
    r.update(compiler=oracle['ts'],typescript_files=oracle['files'],excluded_requests=oracle['skipped'],
             module_pairs=len(expected),module_hits=len(expected & pairs))
    r['module_misses_by_statement']=dict(collections.Counter(kind for a,b,spec,line,kind in oracle['edges'] if (a,b) in misses))
    r['missing_examples']=[f'{rel(a)}:{line} -> {spec}' for a,b,spec,line,kind in oracle['edges'] if (a,b) in misses][:5]
    sites={(a,off) for a,off,*_ in oracle['calls']}
    recorded={}
    for f,offset,meta in zip(ix.site_file,ix.site_off,ix.site_meta):
        if (f,offset) in sites:recorded[f,offset]=meta&7
    actual=collections.defaultdict(set)
    for k,meta in enumerate(ix.fwd_meta):
        if meta&7:continue
        site=ix.fwd_site[k]
        loc=(ix.site_file[site],ix.site_off[site])
        target=ix.fwd_tgt[k]-ix.n_files
        if loc in sites and target>=0:
            actual[loc].add((ix.sym_file[target],ix.sname(ix.sym_sname[target])))
    symbols={(ix.sym_file[i],ix.sname(ix.sym_sname[i])) for i in range(ix.n_syms)}
    missed=collections.Counter()
    wrong=collections.Counter()
    groups=collections.defaultdict(collections.Counter)
    examples=collections.defaultdict(list)
    for a,off,b,name,line,local,kind,alias in oracle['calls']:
        targets=actual[a,off]
        status='hit' if (b,name) in targets else 'wrong' if targets else 'absent_symbol' if (b,name) not in symbols else 'no_edge'
        if status=='no_edge':
            missed['no_site' if (a,off) not in recorded else 'non_call' if recorded[a,off] else 'call_without_target']+=1
        if status=='wrong':wrong[name]+=1
        for group in ['all',kind,'renamed' if alias else 'plain']:
            groups[group][status]+=1
            if status=="wrong" and any(f==a for f,n in targets):groups[group]["wrong_same_file"]+=1
            if targets-{(b,name)}:groups[group]['with_extra']+=1
        if status!='hit' and len(examples[status])<4:
            examples[status].append(dict(site=f'{rel(a)}:{line}',local=local,expected=f'{rel(b)}#{name}',actual=sorted(f'{rel(f)}#{n}' for f,n in targets)[:3]))
    r['no_edge_detail']=missed
    r['frequent_wrong_names']=wrong.most_common(5)
    r['calls']=groups
    r['examples']=examples
    ix.close()
    return r
if __name__=='__main__':
    results=[]
    for arg in sys.argv[1:]:
        t=Path(arg)
        if '--cached' in sys.argv and arg=='--cached':continue
        if '--cached' in sys.argv:
            r=json.loads(t.read_text())
            stem=t.parent/r['name']
            results.append(score(Index(stem.with_suffix('.bin')),json.loads(stem.with_suffix('.paths.json').read_text()),r,json.loads(stem.with_suffix('.oracle.json').read_text())))
        else:results.append(check(t))
    (here/'results.json').write_text(json.dumps(results,indent=2)+'\n')
