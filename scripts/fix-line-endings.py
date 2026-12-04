#!/usr/bin/env python3
"""Normalize tracked shell scripts and justfiles to LF without running them."""
import argparse
from pathlib import Path
import subprocess
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', nargs='?', default='.')
    parser.add_argument('--check', action='store_true', help='report CRLF files without modifying them')
    args = parser.parse_args(argv)
    try:
        root = Path(subprocess.check_output(
            ['git', '-C', args.repository, 'rev-parse', '--show-toplevel'], text=True).strip())
        names = subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z', '--',
                                         '*.sh', 'justfile', '.gitattributes', '.editorconfig'])
        changed = False
        for raw in names.split(b'\0'):
            if not raw:
                continue
            path = root / raw.decode('utf-8', 'surrogateescape')
            if path.is_symlink() or not path.is_file():
                continue
            content = path.read_bytes()
            if b'\0' in content or b'\r\n' not in content:
                continue
            changed = True
            if not args.check:
                path.write_bytes(content.replace(b'\r\n', b'\n'))
            print(f'{"CRLF" if args.check else "Fixed"}: {path.relative_to(root)}')
        return 1 if args.check and changed else 0
    except (OSError, subprocess.CalledProcessError) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
