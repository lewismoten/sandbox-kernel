# SPDX-License-Identifier: MIT
"""Exercise the runtime's incremental build with a host compiler."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

# The runtime uses one ARM compile/link command. Compile its renderer input with
# the supplied rotation flag and log each successful call. With HOLD set, stop
# before compiling until the test creates `release`, so a second Make can run
# to completion in the middle of this one.
COMPILE_RENDERER = """
import os, pathlib, subprocess, sys, time
args = sys.argv[1:]
inputs = [arg for arg in args if arg == 'core/render.c' or arg.startswith('-DPANEL_ROTATE_180=')]
output = args[args.index('-o') + 1]
if os.environ.get('HOLD'):
    pathlib.Path('entered').touch()
    deadline = time.monotonic() + 60
    while not pathlib.Path('release').exists():
        if time.monotonic() > deadline:
            sys.exit('compile_renderer: never released')
        time.sleep(0.02)
subprocess.run(['cc', '-DHOST_TEST', '-Iinclude', '-c', *inputs, '-o', output], check=True)
with open('compiles', 'a') as log:
    print(*inputs, file=log)
"""

# Stand-ins for the ARM link and objcopy: the "runtime" records its USB role,
# so the packed image shows which role produced it.
LINK_ROLE = """
import sys
args = sys.argv[1:]
role = 'host' if '-DUSB_ROLE_HOST=1' in args else 'device'
open(args[args.index('-o') + 1], 'w').write('runtime payload, USB_ROLE=%s\\n' % role)
"""
COPY = """
import shutil, sys
shutil.copyfile(sys.argv[-2], sys.argv[-1])
"""


def make_env(**extra):
    # A parent `make test` must not leak its flags (for example -B) into the fixture.
    env = {k: v for k, v in os.environ.items() if k not in ('MAKEFLAGS', 'MFLAGS', 'MAKEFILES', 'MAKELEVEL')}
    env.update(extra)
    return env


class RuntimeBuild(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.work = work = Path(self._dir.name)
        for name in ('Makefile', 'arch', 'core', 'drivers', 'include'):
            (work / name).symlink_to(ROOT / name)
        (work / 'scripts').mkdir()
        for name in ('build_id.py', 'fetch.py', 'image.py'):
            shutil.copy2(ROOT / 'scripts' / name, work / 'scripts' / name)
        (work / 'tinyusb.ready').touch()
        (work / 'compile_renderer.py').write_text(COMPILE_RENDERER)
        (work / 'link_role.py').write_text(LINK_ROLE)
        (work / 'copy.py').write_text(COPY)
        self.log = work / 'compiles'

    def tearDown(self):
        self._dir.cleanup()

    def make_args(self, target, rotation=1, role='device', cc='$(PYTHON) compile_renderer.py'):
        return ['make', '-s', target, 'BUILD_ID=fixed', f'USB_ROLE={role}', 'TUSB_STAMP=tinyusb.ready',
                f'CC={cc}', 'OBJCOPY=$(PYTHON) copy.py', 'SIZE=true', f'PANEL_ROTATE_180={rotation}']

    def make(self, target, check=True, **kwargs):
        return subprocess.run(self.make_args(target, **kwargs), cwd=self.work, check=check, env=make_env(),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def elf(self):
        return (self.work / 'build/runtime.elf').read_bytes()

    def test_panel_rotation_rebuilds_renderer_only_on_change(self):
        for rotation, should_compile in [(1, True), (0, True), (0, False)]:
            with self.subTest(rotation=rotation, should_compile=should_compile):
                self.log.write_text('')
                self.make('build/runtime.elf', rotation=rotation)
                invocation = f'-DPANEL_ROTATE_180={rotation} core/render.c'
                self.assertEqual(self.log.read_text().splitlines(), [invocation] if should_compile else [])

    def wait_for(self, path, process):
        deadline = time.monotonic() + 60
        while not path.exists():
            self.assertIsNone(process.poll(), 'held build exited before compiling')
            self.assertLess(time.monotonic(), deadline, 'held build never reached the compiler')
            time.sleep(0.02)

    def test_overlapping_builds_leave_the_requested_rotation(self):
        """Review 2026-12-26-8f7cd60 #1: build A (rotation 1) pauses in the compiler while
        build B (rotation 0) runs to completion; A then finishes. A later rotation-0 build
        must leave the rotation-0 runtime, not trust A's newer file."""
        self.make('build/runtime.elf', rotation=1)
        one = self.elf()
        self.make('build/runtime.elf', rotation=0)
        zero = self.elf()
        self.assertNotEqual(one, zero)
        # Make B's rotation-0 output stale, so B compiles while A is held.
        (self.work / 'build/runtime/device-rotate0/runtime.elf').unlink(missing_ok=True)
        (self.work / 'build/runtime/device-rotate1/runtime.elf').unlink(missing_ok=True)

        held = subprocess.Popen(self.make_args('build/runtime.elf', rotation=1), cwd=self.work,
                                env=make_env(HOLD='1'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.wait_for(self.work / 'entered', held)
            self.make('build/runtime.elf', rotation=0)
            self.assertEqual(self.elf(), zero)
        finally:
            (self.work / 'release').touch()
            self.assertEqual(held.wait(timeout=120), 0)
        self.assertEqual(self.elf(), one)  # the last build to finish published its own rotation

        self.log.write_text('')
        self.make('build/runtime.elf', rotation=0)
        self.assertEqual(self.log.read_text(), '')  # nothing to recompile: rotation 0 is current
        self.assertEqual(self.elf(), zero)
        self.make('build/runtime.elf', rotation=1)
        self.assertEqual(self.elf(), one)

    def test_failed_role_switch_keeps_refusing_the_host_image(self):
        """Review 2026-12-26-8f7cd60 #2: after a host build, a device rebuild that fails
        before packing must not make the assembler accept the surviving host image."""
        import assemble_boot
        ski = self.work / 'build/runtime.ski'
        link = '$(PYTHON) link_role.py'

        def refused():
            with self.assertRaises(SystemExit) as caught:
                assemble_boot.refuse_host_role(ski)
            return str(caught.exception)

        self.make('build/runtime.ski', role='host', cc=link)
        self.assertIn(b'USB_ROLE=host', ski.read_bytes())
        self.assertIn('USB_ROLE=host', refused())
        host = ski.read_bytes()

        failed = self.make('build/runtime.ski', check=False, role='device', cc='false')
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(ski.read_bytes(), host)
        self.assertIn('USB_ROLE=host', refused())
        self.assertEqual(list((self.work / 'build/runtime').glob('*/*.tmp*')), [])  # no half-written output

        self.make('build/runtime.ski', role='device', cc=link)
        self.assertIn(b'USB_ROLE=device', ski.read_bytes())
        self.assertEqual(assemble_boot.refuse_host_role(ski), ski.read_bytes())

        # Switching back reuses the host build and its record follows the bytes.
        self.make('build/runtime.ski', role='host', cc='false')
        self.assertEqual(ski.read_bytes(), host)
        self.assertIn('USB_ROLE=host', refused())


if __name__ == '__main__':
    unittest.main(verbosity=2)
