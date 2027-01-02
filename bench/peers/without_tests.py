"""Copy clean pinned checkouts and remove tracked files with test/spec paths."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess

TEST_PATH = re.compile(r'(^|/)(tests?|__tests__|specs?)(/|$)|\.(test|spec)\.')


def git(root, *args):
    return subprocess.check_output(['git', '-C', root, *args], text=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=lambda path: Path(path).absolute())
    parser.add_argument('checkouts', nargs='+', type=lambda path: Path(path).absolute())
    args = parser.parse_args()
    args.output.mkdir()
    manifest = {}
    for checkout in args.checkouts:
        if git(checkout, 'status', '--porcelain', '--ignored').strip():
            raise RuntimeError(f'Checkout is not clean: {checkout}')
        copy = args.output / checkout.name
        shutil.copytree(checkout, copy, symlinks=True)
        tracked = git(copy, 'ls-files', '-z').split('\0')
        removed = [path for path in tracked if TEST_PATH.search(path)]
        for name in removed:
            (copy / name).unlink()
        git(copy, 'add', '-u')
        git(copy, '-c', 'user.name=BloodCG benchmark', '-c', 'user.email=benchmark@example.invalid',
            'commit', '--no-verify', '-qm', 'Remove test paths for benchmark')
        manifest[checkout.name] = {
            'original_commit': git(checkout, 'rev-parse', 'HEAD').strip(),
            'filtered_tree': git(copy, 'rev-parse', 'HEAD^{tree}').strip(),
            'removed_paths': removed,
        }
    (args.output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')


if __name__ == '__main__':
    main()
