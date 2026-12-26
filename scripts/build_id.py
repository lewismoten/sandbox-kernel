#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Content ID from original build inputs, without reading repository metadata."""
import argparse
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def content_id():
    digest = hashlib.sha256()
    files = [ROOT / 'Makefile', ROOT / 'scripts/fetch.py', ROOT / 'scripts/firmware-lock.json']
    for folder in ('arch', 'core', 'drivers', 'include'):
        files.extend(p for p in (ROOT / folder).rglob('*') if p.is_file())
    for path in sorted(files):
        digest.update(str(path.relative_to(ROOT)).encode() + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()[:12]


def write_header(value):
    if not 1 <= len(value) <= 31 or any(not ' ' <= char <= '~' for char in value):
        raise ValueError('Build ID must be 1–31 printable ASCII bytes')
    # C11 translates trigraphs before parsing string literals. Escape every '?'.
    escaped = value.replace('\\', r'\\').replace('"', r'\"').replace('?', r'\?')
    data = f'#define BUILD_ID "{escaped}"\n'.encode('ascii')
    dest = ROOT / 'build/build_id.h'
    if not dest.exists() or dest.read_bytes() != data:
        with dest.open('wb') as header:
            header.write(data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--hash', action='store_true')
    mode.add_argument('--write-header', metavar='ID')
    args = parser.parse_args()
    if args.hash:
        print(content_id())
    else:
        write_header(args.write_header)
