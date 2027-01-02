"""Compare incremental and fallback output with a clean native build."""
import json
import pathlib
import struct
import subprocess
import sys
import tempfile

binary = pathlib.Path(sys.argv[1]).resolve()
def logical_image(index):
    image = bytearray(index.read_bytes()[:-32])
    side = pathlib.Path(f'{index}.meta')
    if side.exists():
        table, = struct.unpack_from('<Q', image, 40)
        for file, size, digest in struct.iter_unpack('<QQ16s', side.read_bytes()[32:-32]):
            struct.pack_into('<Q16s', image, table + file * 40 + 8, size, digest)
    return image


with tempfile.TemporaryDirectory() as scratch:
    parent = pathlib.Path(scratch).resolve()
    root = parent / 'repo'
    root.mkdir()
    source = root / 'source.ts'
    index = parent / 'active.bin'
    clean = parent / 'clean.bin'
    source.write_text('export function first() { return 1; }\n')
    (root / 'caller.ts').write_text(
        "import { first } from './source';\nexport function caller() { return first(); }\n"
    )

    def run(*args):
        return subprocess.check_output([binary, *args], cwd=root, text=True)

    def check(relative, mode, *flags):
        assert run('sync', root, relative, '--index', index, *flags).strip() == f'mode={mode}'
        run('index', root, clean)
        assert logical_image(index) == logical_image(clean)
        actual = run('context', 'first', '--index', index, '--verify-full')
        assert actual == run('context', 'first', '--index', clean, '--verify-full')

    check('source.ts', 'rebuild')
    source.write_text(source.read_text() + '// graph-neutral append\n')
    base = index.read_bytes()
    check('source.ts', 'incremental')
    assert index.read_bytes() == base
    (root / 'caller.ts').write_text((root / 'caller.ts').read_text() + '// second update\n')
    check('caller.ts', 'incremental')
    check('source.ts', 'incremental')
    before = parent / 'before.ts'
    before.write_bytes(source.read_bytes())
    source.write_text(source.read_text().replace('return 1', 'return 3'))
    check('source.ts', 'incremental', '--before', before)
    source.write_text('export function second() { return 2; }\n')
    check('source.ts', 'rebuild')
    assert not pathlib.Path(f'{index}.meta').exists()
    source.unlink()
    check('source.ts', 'rebuild')
    source.write_text('export function first() { return 1; }\n')
    check('source.ts', 'rebuild')

    # A call retarget changes both adjacency directions without changing the offsets.
    source.write_text(
        'function first() { return 1; }\n'
        'function other() { return 2; }\n'
        'export function invoke() { return first(); }\n'
        'export function stable() { return other(); }\n'
    )
    run('index', root, index)
    sealed = index.read_bytes()

    with subprocess.Popen(
        [binary, 'mcp', '--index', index], cwd=root,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as mcp:
        def send(message):
            mcp.stdin.write(json.dumps({'jsonrpc': '2.0', **message}) + '\n')
            mcp.stdin.flush()

        def ask(request_id, method, params):
            send({'id': request_id, 'method': method, 'params': params})
            response = json.loads(mcp.stdout.readline())
            assert response['id'] == request_id and 'error' not in response
            return response['result']

        ask(1, 'initialize', {'protocolVersion': '2024-11-05', 'capabilities': {},
                              'clientInfo': {'name': 'incremental-test', 'version': '1'}})
        send({'method': 'notifications/initialized'})
        for previous, target in [('first', 'other'), ('other', 'first')]:
            original = source.read_text()
            before.write_text(original)
            source.write_text(original.replace(f'invoke() {{ return {previous}()', f'invoke() {{ return {target}()'))
            assert run('sync', root, 'source.ts', '--index', index, '--before', before).strip() == 'mode=incremental'
            assert index.read_bytes() == sealed
            run('index', root, clean)
            for query, name in [('callers', 'first'), ('callers', 'other'), ('callees', 'invoke'), ('context', 'other')]:
                for flags in [(), ('--limit', '1')]:
                    assert run(query, name, '--index', index, '--verify-full', *flags) == run(
                        query, name, '--index', clean, '--verify-full', *flags
                    ), (query, name, flags)

            result = ask(2 if target == 'other' else 3, 'tools/call', {
                'name': 'bloodcg_query',
                'arguments': {'op': 'callers', 'name': target, 'budget_tokens': 1000},
            })
            expected = run("callers", target, "--index", clean)
            assert result["content"][0]["text"] == expected, (result["content"][0]["text"], expected)
        mcp.stdin.close()
        assert mcp.wait(timeout=5) == 0

    # Fixed-width insertion/removal in a function and a true EOF append.
    baseline = (
        'function first() { return 1; }\n'
        'export function invoke() {          first(); }\n'
        'export function stable() { first(); }\n'
    )
    source.write_text(baseline)
    run('index', root, index)
    sealed = index.read_bytes()
    with_call = baseline.replace('{          first()', '{ first(); first()')
    without_base_call = baseline.replace('stable() { first(); }', 'stable() {          }')
    for changed in [with_call, baseline, without_base_call, baseline, baseline + 'first();\n', baseline]:
        previous = source.read_text()
        before.write_text(previous)
        source.write_text(changed)
        flags = () if changed.startswith(previous) else ('--before', before)
        assert run('sync', root, 'source.ts', '--index', index, *flags).strip() == 'mode=incremental'
        assert index.read_bytes() == sealed
        run('index', root, clean)
        for query, name in [('callers', 'first'), ('callees', 'invoke'), ('context', 'first')]:
            for flags in [(), ('--limit', '1'), ('--limit', '1', '--cursor', '0:1')]:
                assert run(query, name, '--index', index, '--verify-full', *flags) == run(
                    query, name, '--index', clean, '--verify-full', *flags
                ), (query, name, flags, changed)

    # Discovery and re-linking use current declarations and import facts.
    a = root / 'alpha.ts'
    b = root / 'omega.ts'
    consumer = root / 'consumer.ts'
    a.write_text('export function sourceValue() { return 1; }\n')
    b.write_text('export function sourceValue() { return 2; }\n')
    consumer.write_text("import { sourceValue } from './alpha';\nexport function consume() { return sourceValue(); }\n")
    run('index', root, index, '--keep-facts')

    def relink():
        result = run('sync', root, '--index', index).strip()
        assert result.startswith('mode=relink facts_reused='), result
        assert 'facts_scanned=2' in result, result
        run('index', root, clean)
        assert index.read_bytes() == clean.read_bytes()
        assert run('callees', 'consume', '--index', index) == run('callees', 'consume', '--index', clean)

    consumer.write_text(consumer.read_text().replace('./alpha', './omega'))
    relink()
    unchanged = run('sync', root, '--index', index)
    assert 'facts_scanned=0' in unchanged and 'bytes_patched=0' in unchanged, unchanged
    b.write_text('export function renamedValue() { return 2; }\n')
    relink()
    b.unlink()
    assert 'facts_scanned=0' in run('sync', root, '--index', index)
    run('index', root, clean)
    assert index.read_bytes() == clean.read_bytes()

    # A damaged fact file is ignored and regenerated.
    for path in pathlib.Path(f'{index}.facts').iterdir():
        path.write_bytes(b'bad cache')
    result = run('sync', root, '--index', index)
    assert 'facts_reused=0' in result and 'mode=rebuild' in result
    assert index.read_bytes() == clean.read_bytes()
