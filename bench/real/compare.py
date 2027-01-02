"""Compare two benchmark runs at the same compiler locations and commits."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bloodindex import Index

def load_run(folder, name):
    def read(ext):
        return json.loads((folder / f'{name}.{ext}.json').read_text())
    meta = read('timing')
    paths = read('paths')
    oracle = read('oracle')
    ix = Index(folder / f'{name}.bin')
    assert paths == [ix.file_path(i) for i in range(ix.n_files)]
    expected = {(src, off): (dst, symbol)
                for src, off, dst, symbol, *_ in oracle['calls']}
    assert len(expected) == len(oracle['calls'])
    seen = set()
    wrong = set()
    for k, tag in enumerate(ix.fwd_meta):
        if tag & 7:
            continue
        site = ix.fwd_site[k]
        loc = ix.site_file[site], ix.site_off[site]
        if loc not in expected:
            continue
        target = ix.fwd_tgt[k] - ix.n_files
        if target < 0 or (ix.sym_file[target], ix.sname(ix.sym_sname[target])) != expected[loc]:
            wrong.add(loc)
        else:
            seen.add(loc)
    ix.close()
    return (meta['commit'], oracle['ts'], paths, expected), seen, wrong

if __name__ == '__main__':
    before, after = map(Path, sys.argv[1:])
    for timing in sorted(after.glob('*.timing.json')):
        repo = timing.name.split('.timing.json')[0]
        a, old, _ = load_run(before, repo)
        b, new, wrong = load_run(after, repo)
        assert a == b, 'Commit, file ordering or compiler targets changed'
        print(repo, 'targets', len(a[-1]), 'recovered', len(new-old),
              'lost', len(old-new), 'wrong', len(wrong), 'missing', len(a[-1])-len(new))
        assert new == set(a[-1]) and not wrong
