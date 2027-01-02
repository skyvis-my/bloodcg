"""Run with python3 bench/peers/regression.py /path/to/bloodcg."""
import subprocess, sys, tempfile, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent_bench import Mcp

binary = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    project = root / 'project'
    project.mkdir()
    def cli(*args, cwd=project):
        return subprocess.check_output([binary,*args],cwd=cwd,text=True,timeout=10)
    sources = {
        'main.ts': 'import {published as alias} from "./api.js";\nexport function use(){return alias();}\n',
        'api.ts': 'export {original as published} from "./lib.js";\n',
        'lib.ts': 'import "./main.js";\nexport function original(){return 1;}\nexport function alias(){return 2;}\n',
        'broken.ts': 'import "./absent.js";\nimport "outside";\nimport {unknown} from "./lib.js";\n',
        'left.ts': 'export function shared(){return 1;}\n',
        'right.ts': 'export function shared(){return 2;}\n',
        'mix.ts': 'export * from "./left.js";\nexport * from "./right.js";\n',
        'arrows.ts': ('function increment(value: number) { return value + 1; }\n'
                      'export const concise = (value: number) => increment(value);\n'
                      'export const bare = value => increment(value)\n'
                      'export const plain = increment(0);\n'),
        'worker-a.blood': 'namespace north.Worker\n\nfn work() -> u32 { 1u32 }\n',
        'worker-b.blood': 'namespace south.Worker\n\nfn work() -> u32 { 2u32 }\n',
        'worker-a.blood': 'namespace north.Worker\n\nfn work() -> u32 { 1u32 }\n',
        'worker-b.blood': 'namespace south.Worker\n\nfn work() -> u32 { 2u32 }\n',
        'consumer.ts': 'import {shared} from "./mix.js";\n',
        'entry.ts': 'import {buildConfig} from "./utils/build/config.js";\n'
                    'import {keyValue} from "./third_party/keyboard.js";\n'
                    'export function verifyPaths(){return buildConfig() + keyValue();}\n',
        'utils/build/config.ts': 'export function buildConfig(){return 1;}\n',
        'third_party/keyboard.ts': 'export function keyValue(){return 2;}\n',
        'packages/build/generated.ts': 'export function generatedBuildOutput(){return 3;}\n',
        'packages/third_party/generated.ts': 'export function generatedThirdPartyOutput(){return 4;}\n',
        'packages/.gitignore': '/build/\n/third_party/\n',
    }
    for name, body in sources.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
    for cwd, arg in [(root,'project'),(project,str(project)),(project,'.')]:
        cli('index',arg,cwd=cwd)
        assert 'from=use@' in cli('callers','original','--brief',cwd=cwd)
        assert 'total=0 ' in cli('callers','alias','--brief',cwd=cwd)
        for symbol in ('buildConfig', 'keyValue'):
            assert 'from=verifyPaths@' in cli('callers', symbol, '--brief', cwd=cwd)
        for symbol in ('generatedBuildOutput', 'generatedThirdPartyOutput'):
            assert f'not found: {symbol}' in cli('find', symbol, '--brief', cwd=cwd)
    arrow_callers = cli('callers','increment','--brief')
    assert 'from=concise@' in arrow_callers and 'from=bare@' in arrow_callers, arrow_callers
    assert 'from=plain@' not in arrow_callers and 'total=3 ' in arrow_callers, arrow_callers
    assert 'to=increment@' in cli('callees','concise','--brief')
    assert 'to=increment@' in cli('callees','bare','--brief')
    assert 'matched_definitions=2;' in cli('context','shared','--brief')
    assert 'matched_definitions=2;' in cli('context','Worker.work','--brief')
    assert 'matched_definitions=2;' in cli('context','Worker.work','--brief')
    assert cli('cycle','main.ts').splitlines()[1:] == ['./main.ts','./api.ts','./lib.ts','./main.ts']
    assert cli('deps','consumer.ts').splitlines()[1:] == ['./mix.ts','./left.ts','./right.ts']
    assert cli('dependents','left.ts').splitlines()[1:] == ['./mix.ts','./consumer.ts']
    diag = cli('diagnostics','--verify-full')
    for reason in ['missing_relative','external_or_unmapped','unresolved_binding','ambiguous_reexport']:
        assert reason+'=1' in diag, diag
    rows = cli('graph').splitlines()[1:]
    assert len(rows)==9 and len(set(rows))==9, rows
    m = Mcp(str(binary),str(project/'.bloodcg/index.bin'))
    try:
        for op in ['graph','diagnostics']:
            args=dict(op=op,name='*',budget_tokens=1024,limit=1)
            actual=[]
            for _ in range(20):
                text,_,err,_ = m.call('bloodcg_query', args)
                assert not err and len(text.encode())<=4096, text
                header,*page=text.splitlines()
                actual.extend(page)
                if 'cursor=' not in header: break
                args['cursor']=header.split('cursor=')[1]
            assert actual==cli(op).splitlines()[1:],actual
    finally:
        m.close()
    namespaces = root / 'namespace-calls'
    namespaces.mkdir()
    (namespaces/'target.ts').write_text(
        'export function visible() { return 1; }\n'
        'function internal() { return 2; }\n'
        'export {internal as publicAlias, type internal as typeAlias};\n'
        'function hidden() { return 3; }\n')
    (namespaces/'barrel.ts').write_text('export * as api from "./target.js";\n')
    (namespaces/'consumer.ts').write_text(
        'import * as direct from "./target.js";\n'
        'import {api as forwarded} from "./barrel.js";\n'
        'import type * as erased from "./target.js";\n'
        'export const run = () => // body follows\n'
        '  (direct.visible() + forwarded.publicAlias() + forwarded.typeAlias() +\n'
        '   direct.hidden() + erased.visible());\n'
        'export function other(obj) { return obj?.direct.visible(); }\n')
    (namespaces/'shadow.ts').write_text(
        'import * as direct from "./target.js";\n'
        'function shadowed(direct) { return direct.visible(); }\n'
        'function outside() { return direct.visible(); }\n')
    def ns_query(op, name):
        return cli(op, name, '--brief', cwd=namespaces)
    cli('index', '.', '--keep-facts', cwd=namespaces)
    for _ in range(2):
        outgoing = ns_query('callees', 'run')
        assert 'to=visible@' in outgoing and 'to=internal@' in outgoing, outgoing
        assert 'total=2 ' in outgoing, outgoing
        assert 'total=1 ' in ns_query('callers','visible')
        assert 'total=1 ' in ns_query('callers','internal')
        assert 'total=0 ' in ns_query('callees','shadowed')
        assert 'total=0 ' in ns_query('callees','other')
        assert 'total=0 ' in ns_query('callers','hidden')
        cli('sync', '.', cwd=namespaces)
print('Graph, diagnostics, aliases, roots, namespace imports and MCP pagination passed')
