# SPDX-License-Identifier: MIT
"""Check that the build ID survives Make, C11 compilation and packaging, and that a
failed ID never yields a package."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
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


    # Review 2026-12-29-238df6e (P3): the default ID used to be recalculated by a shell
    # command substitution at packaging time, and a failed calculation still ran the packer
    # with an empty ID. These cases use the default (hash) ID, a host probe compiled against
    # the real generated header, and the real Make rules from header to published package.
    def default_id_fixture(self, work):
        (work / 'scripts').mkdir()
        shutil.copy2(ROOT / 'Makefile', work)
        for script in ('build_id.py', 'image.py', 'fetch.py', 'firmware-lock.json'):
            shutil.copy2(ROOT / 'scripts' / script, work / 'scripts')
        for name in ('arch', 'core', 'drivers', 'include'):
            (work / name).symlink_to(ROOT / name, target_is_directory=True)
        (work / 'tinyusb.ready').touch()
        (work / 'probe.c').write_text(
            '#include <stdio.h>\nint main(void) { return fputs(BUILD_ID, stdout) < 0; }\n')
        # OBJCOPY stand-in: copy the host probe into the payload, then run the hook that
        # damages the build between compilation and packaging.
        (work / 'copy_image.py').write_text(
            'import os, shutil, sys\nshutil.copyfile(sys.argv[-2], sys.argv[-1])\n'
            'hook = os.environ.get("BEFORE_PACKAGING")\n'
            'if hook: exec(hook)\n')

    def make_default_id(self, work, before_packaging=''):
        env = {k: v for k, v in os.environ.items()
               if k not in ('BUILD_ID', 'MAKEFLAGS', 'MFLAGS', 'MAKEFILES', 'MAKELEVEL', 'MAKEOVERRIDES')}
        env['BEFORE_PACKAGING'] = before_packaging
        return subprocess.run(
            ['make', '-s', 'build/runtime.ski', f'PYTHON={sys.executable}', 'CC=cc',
             'CFLAGS=-std=c11 -Wall -Wextra -Werror -include build/build_id.h', 'LDFLAGS=',
             'KERNEL=probe.c', 'TUSB_STAMP=tinyusb.ready',
             f'OBJCOPY={sys.executable} copy_image.py', 'SIZE=true'],
            cwd=work, env=env, capture_output=True, text=True)

    def packages(self, work):
        return [p for p in (work / 'build/runtime/device-rotate1/runtime.ski', work / 'build/runtime.ski')
                if p.exists()]

    def test_default_id_is_calculated_once_for_compile_and_package(self):
        """An input that disappears after header generation cannot change the packaged ID:
        packaging reuses the ID the compiler saw instead of recalculating it."""
        for lose_input in (False, True):
            with self.subTest(lose_input=lose_input), tempfile.TemporaryDirectory() as directory:
                work = Path(directory)
                self.default_id_fixture(work)
                hook = 'os.rename("scripts/firmware-lock.json", "scripts/firmware-lock.saved")'
                result = self.make_default_id(work, hook if lose_input else '')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(lose_input, not (work / 'scripts/firmware-lock.json').exists())
                compiled = subprocess.check_output([str(work / 'build/runtime/device-rotate1/runtime.elf')])
                self.assertRegex(compiled, rb'^[0-9a-f]{12}$')
                image = (work / 'build/runtime.ski').read_bytes()
                self.assertEqual(image[64:96], compiled.ljust(32, b'\0'))

    def test_failed_packaging_id_fails_make_without_a_package(self):
        """Header generation succeeds, then the packaging-time ID is unavailable or invalid.
        Make must fail and publish no package, rather than packing an empty ID."""
        damage = {
            'missing header': 'os.remove("build/build_id.h")',
            'empty header': 'open("build/build_id.h", "w").close()',
            'empty ID': 'open("build/build_id.h", "w").write(\'#define BUILD_ID ""\\n\')',
            'unescaped trigraph': 'open("build/build_id.h", "w").write(\'#define BUILD_ID "a??b"\\n\')',
            'extra text': 'open("build/build_id.h", "a").write("int x;\\n")',
        }
        for name, hook in damage.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                work = Path(directory)
                self.default_id_fixture(work)
                result = self.make_default_id(work, hook)
                self.assertTrue((work / 'build/runtime/device-rotate1/runtime.elf').exists(), result.stderr)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('build ID', result.stderr)
                self.assertEqual(self.packages(work), [])

    def test_failed_default_id_fails_before_compiling(self):
        """If the hash itself cannot be calculated, the header step fails and nothing is
        compiled or packaged (no empty ID reaches either stage)."""
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            self.default_id_fixture(work)
            (work / 'scripts/firmware-lock.json').unlink()
            result = self.make_default_id(work)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('FileNotFoundError', result.stderr)
            self.assertFalse((work / 'build/build_id.h').exists())
            self.assertFalse((work / 'build/runtime/device-rotate1/runtime.elf').exists())
            self.assertEqual(self.packages(work), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
