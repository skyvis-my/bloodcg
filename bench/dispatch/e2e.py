"""Fresh process, index/program creation through JSON answers. No test execution timed."""
import json, pathlib, subprocess, sys, tempfile, time
P=pathlib.Path
here=P(__file__).resolve().parent
binary,work,*engines=sys.argv[1:]
work=P(work)
for repo in ['excalidraw','playwright','vscode']:
    files=json.loads((work/f'{repo}.paths.json').read_text())
    sample=json.loads((work/f'{repo}.dispatch.json').read_text())['rows']
    groups={}
    reference={}
    for file,offset,_,_,_,targets,*rest in sample:
        groups.setdefault(file,[]).append(offset)
        bodies={f'{f}:{line}' for f,line,body in targets if body}
        if bodies: reference[f'{file}:{offset}']=bodies
    root=P(files[0]).parent
    while not (root/'.git').exists():
        if root.parent==root: raise ValueError('missing checkout')
        root=root.parent
    with tempfile.TemporaryDirectory() as temp:
        manifest=P(temp)/'request.json'
        manifest.write_text(json.dumps(dict(files=files,requests=[dict(file=k,offsets=v) for k,v in groups.items()])))
        index=P(temp)/'fresh.bin'
        for engine in engines:
            start=time.perf_counter()
            if engine in ('flow','companion'):
                subprocess.check_output([binary,'index',root,index],cwd=temp)
            if engine=='flow-manifest':
                cli=here/'../../tools/dispatch/dispatch.cjs'
                output=subprocess.check_output(['node','--max-old-space-size=12000',cli,'--flow-manifest',manifest])
                rows={}
                for line in output.splitlines():
                    row=json.loads(line)
                    rows[f"{row['file']}:{row['offset']}"]=list(dict.fromkeys(
                        f"{target['file']}:{target['line']}" for target in row['possible']
                    ))
            else:
                rows=json.loads(subprocess.check_output(['node','--max-old-space-size=12000',here/'query.cjs',engine,manifest,index]))
            result=dict(engine=engine,repo=repo,ms=round((time.perf_counter()-start)*1000),files=len(files),sites=len(sample),
                        answered=sum(bool(v) for v in rows.values()),bodySites=len(reference),
                        matches=sum(bool(v.intersection(rows.get(k,[]))) for k,v in reference.items()))
            print(result,flush=True)
            (here/f'e2e-{repo}-{engine}.json').write_text(json.dumps(result,indent=2)+'\n')
