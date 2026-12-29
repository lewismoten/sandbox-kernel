#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Content ID from original build inputs, without reading repository metadata."""
import argparse
import hashlib
import os
import re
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


HEADER = ROOT / 'build/build_id.h'
HEADER_LINE = re.compile(r'#define BUILD_ID "((?:[^"\\]|\\.)*)"\n')


def render(value):
    """Validate an ID and return the C11 header that defines it."""
    if not 1 <= len(value) <= 31 or any(not ' ' <= char <= '~' for char in value):
        raise ValueError('Build ID must be 1–31 printable ASCII bytes')
    # C11 translates trigraphs before parsing string literals. Escape every '?'.
    escaped = value.replace('\\', r'\\').replace('"', r'\"').replace('?', r'\?')
    return f'#define BUILD_ID "{escaped}"\n'.encode('ascii')


def write_header(value, dest=HEADER):
    data = render(value)
    if not dest.exists() or dest.read_bytes() != data:
        # Readers (the compiler, the packer) see the old header or the new one, never part.
        tmp = dest.with_name(f'{dest.name}.tmp{os.getpid()}')
        try:
            tmp.write_bytes(data)
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)


def read_header(path=HEADER):
    """Return the ID that a header written by write_header defines.

    Packaging reads the ID back from the header the compiler included, so the manifest
    reuses the ID that was calculated and validated once, rather than recalculating it."""
    data = Path(path).read_bytes()
    match = HEADER_LINE.fullmatch(data.decode('ascii', 'replace'))
    value = match and re.sub(r'\\(.)', r'\1', match.group(1))
    if not value or render(value) != data:
        raise ValueError(f'{path} does not define a valid build ID')
    return value


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--hash', action='store_true', help='print the content ID')
    mode.add_argument('--write-header', metavar='ID', help='write build/build_id.h for ID')
    mode.add_argument('--write-hash-header', action='store_true',
                      help='calculate the content ID and write build/build_id.h for it')
    args = parser.parse_args()
    if args.hash:
        print(content_id())
    elif args.write_hash_header:
        write_header(content_id())
    else:
        write_header(args.write_header)
