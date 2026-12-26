# SPDX-License-Identifier: MIT
"""Exercise the runtime's incremental build with a host compiler."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class RuntimeBuild(unittest.TestCase):
    def test_panel_rotation_rebuilds_renderer_only_on_change(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name in ('Makefile', 'arch', 'core', 'drivers', 'include'):
                (work / name).symlink_to(ROOT / name)
            (work / 'scripts').mkdir()
            for name in ('build_id.py', 'fetch.py'):
                shutil.copy2(ROOT / 'scripts' / name, work / 'scripts' / name)
            (work / 'tinyusb.ready').touch()

            # The runtime uses one ARM compile/link command. Compile its renderer
            # input with the supplied rotation flag and log each successful call.
            (work / 'compile_renderer.py').write_text("""
import subprocess, sys
args = sys.argv[1:]
inputs = [arg for arg in args if arg == 'core/render.c' or arg.startswith('-DPANEL_ROTATE_180=')]
output = args[args.index('-o') + 1]
subprocess.run(['cc', '-DHOST_TEST', '-Iinclude', '-c', *inputs, '-o', output], check=True)
with open('compiles', 'a') as log:
    print(*inputs, file=log)
""")
            log = work / 'compiles'
            for rotation, should_compile in [(1, True), (0, True), (0, False)]:
                with self.subTest(rotation=rotation, should_compile=should_compile):
                    log.write_text('')
                    subprocess.run(['make', 'build/runtime.elf', 'BUILD_ID=fixed', 'USB_ROLE=device',
                                    'TUSB_STAMP=tinyusb.ready', 'CC=$(PYTHON) compile_renderer.py',
                                    f'PANEL_ROTATE_180={rotation}'], cwd=work, check=True,
                                   stdout=subprocess.DEVNULL)
                    invocation = f'-DPANEL_ROTATE_180={rotation} core/render.c'
                    self.assertEqual(log.read_text().splitlines(), [invocation] if should_compile else [])
