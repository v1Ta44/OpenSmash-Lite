"""Execute the preview decoder's lifted NEON operations on synthetic lanes."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from lift_simd import SimdMixin


class PreviewTests(unittest.TestCase):
    def test_halving_and_saturating_products(self):
        lift = SimdMixin().simd
        source = f'''
#include "recomp.h"
#include <assert.h>
int main(void) {{
    Cpu cpu = {{0}}, *c = &cpu;
    c->v[1].ib[0] = -5; c->v[2].ib[0] = 2;
    {lift(0x4e220420)} /* shadd */
    assert(c->v[0].ib[0] == -2);
    {lift(0x6e220420)} /* uhadd */
    assert(c->v[0].b[0] == 126);
    {lift(0x4e221420)} /* srhadd */
    assert(c->v[0].ib[0] == -1);
    {lift(0x4e222420)} /* shsub */
    assert(c->v[0].ib[0] == -4);
    c->v[1].is[0] = c->v[2].is[0] = INT32_MIN;
    {lift(0x4ea2b420)} /* sqdmulh */
    assert(c->v[0].is[0] == INT32_MAX);
    c->v[1].ih[0] = 3; c->v[2].ih[1] = 16384;
    {lift(0x4f52c020)} /* sqdmulh by element */
    assert(c->v[0].ih[0] == 1);
    {lift(0x4f52d020)} /* sqrdmulh by element */
    assert(c->v[0].ih[0] == 2);
    return 0;
}}
'''
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'simd.c'
            exe = Path(tmp) / ('simd.exe' if os.name == 'nt' else 'simd')
            src.write_text(source, encoding='utf-8')
            if os.name == 'nt':
                import cc
                cmd = [cc.CLANG, *cc.CFLAGS, *cc.LINK_FLAGS, str(src), '/Fe' + str(exe), '/link', *cc.LINK_OPTIONS]
            else:
                cmd = ['clang', '-I', str(ROOT / 'runtime'), str(src), '-o', str(exe)]
            if not shutil.which(cmd[0]):
                self.skipTest(f'{cmd[0]} unavailable')
            subprocess.run(cmd, cwd=tmp, check=True)
            subprocess.run([str(exe)], cwd=tmp, check=True)
