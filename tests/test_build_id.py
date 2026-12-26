# SPDX-License-Identifier: MIT
"""Check that a build-ID override survives Make, C11 compilation and packaging."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BuildIdTests(unittest.TestCase):
    def test_override_matches_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / 'scripts').mkdir()
            shutil.copy2(ROOT / 'Makefile', work)
            for script in ('build_id.py', 'image.py', 'fetch.py', 'firmware-lock.json'):
                shutil.copy2(ROOT / 'scripts' / script, work / 'scripts')
            build = work / 'build'
            build.mkdir()
            (work / 'probe.c').write_text(
                '#include <stdio.h>\n#include "build/build_id.h"\n'
                'int main(void) { return fwrite(BUILD_ID, sizeof BUILD_ID, 1, stdout) != 1; }\n')

            for override in ('QA 17', '--hash', 'QA??-17', r"""QA'"\$x"""):
                with self.subTest(override=override):
                    make = ['make', '-s', f'BUILD_ID={override}']
                    # A successful header recipe must replace a stale value.
                    (build / 'build_id.h').write_text('#define BUILD_ID "stale"\n')
                    subprocess.run([*make, 'build/build_id.h'], cwd=work, check=True)
                    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                                    'probe.c', '-o', 'probe'], cwd=work, check=True)
                    compiled = subprocess.check_output(['./probe'], cwd=work)
                    self.assertEqual(compiled, override.encode('ascii') + b'\0')

                    # Package the host probe's output as the runtime payload.
                    runtime = build / 'runtime' / 'device-rotate1'
                    runtime.mkdir(parents=True, exist_ok=True)
                    (runtime / 'runtime.img').write_bytes(compiled)
                    image = build / 'runtime.ski'
                    for stale in (runtime / 'runtime.ski', image):
                        if stale.exists():
                            stale.unlink()
                    subprocess.run([*make, '-o', 'build/runtime/device-rotate1/runtime.img', 'build/runtime.ski'],
                                   cwd=work, check=True)
                    self.assertEqual(image.read_bytes()[64:96], compiled.ljust(32, b'\0'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
