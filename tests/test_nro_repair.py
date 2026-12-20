"""Fighter repair keeps addresses and leaves plugins alone."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import arc          # noqa: E402
import nro_repair   # noqa: E402


class FakeArc:
    def __init__(self, *_a):
        self.asked = []

    def get(self, path):
        self.asked.append(path)
        return b"NRO0" + path.encode()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


class ExtractNros(unittest.TestCase):
    def test_listed_but_missing_is_taken_out_again(self):
        with tempfile.TemporaryDirectory() as d:
            write(os.path.join(d, "bases.txt"), "lua2cpp_bayonetta 7200000000 7200100000 abcd\n")
            with mock.patch.object(arc, "NRO_NAMES", ("bayonetta", "mario")):
                n = arc.extract_nros(FakeArc(), d)
                self.assertEqual(n, 2)
                self.assertTrue(os.path.isfile(os.path.join(d, "lua2cpp_bayonetta.nro")))
                self.assertEqual(arc.extract_nros(FakeArc(), d), 0)   # (there now: nothing again)
            self.assertFalse(any(f.endswith(".tmp") for f in os.listdir(d)))


class Repair(unittest.TestCase):
    def tree(self, d, bases, files):
        nro = os.path.join(d, "dump", "nro")
        write(os.path.join(nro, "bases.txt"), "".join(f"{n} 71 72 {i:032x}\n" for i, n in enumerate(bases)))
        for f in files:
            write(os.path.join(nro, f + ".nro"), "x")
        write(os.path.join(d, "dump", "modules", "romfs.cfg"), "x")
        return nro

    def test_fighters_back_plugin_row_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            nro = self.tree(d, ["lua2cpp_bayonetta", "lua2cpp_mario", "smashline_x"], ["lua2cpp_mario"])
            self.assertEqual(nro_repair.missing(nro), ["lua2cpp_bayonetta"])
            before = Path(nro, "bases.txt").read_bytes()
            with mock.patch.object(arc, "Arc", FakeArc), mock.patch.object(arc, "NRO_NAMES", ("bayonetta", "mario")):
                self.assertEqual(nro_repair.fix(d, log=lambda *_: None), [])
            self.assertEqual(nro_repair.missing(nro), [])
            self.assertEqual(Path(nro, "bases.txt").read_bytes(), before)
            self.assertEqual(Path(nro, "lua2cpp_mario.nro").read_bytes(), b"x")

    def test_empty_fighter_is_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            nro = self.tree(d, ["lua2cpp_mario"], [])
            fighter = Path(nro, "lua2cpp_mario.nro")
            fighter.touch()
            with mock.patch.object(arc, "Arc", FakeArc), mock.patch.object(arc, "NRO_NAMES", ("mario",)):
                self.assertEqual(nro_repair.fix(d, log=lambda *_: None), [])
            self.assertTrue(fighter.read_bytes().startswith(b"NRO0"))

    def test_no_game_data_says_verify(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d, ["lua2cpp_bayonetta"], [])
            def no_data(*_a):
                raise SystemExit("cannot read")
            with mock.patch.object(arc, "Arc", no_data):
                still = nro_repair.fix(d, log=lambda *_: None)
            self.assertEqual(still, ["lua2cpp_bayonetta"])
            self.assertIn("Verify files", nro_repair.message(still))

    def test_whole_is_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            nro = self.tree(d, ["lua2cpp_mario"], ["lua2cpp_mario"])
            before = Path(nro, "bases.txt").read_bytes()
            self.assertEqual(nro_repair.fix(d, log=lambda *_: None), [])
            self.assertEqual(Path(nro, "bases.txt").read_bytes(), before)

    def test_verify_detects_missing_fighter_even_when_built(self):
        import skyline
        with tempfile.TemporaryDirectory() as d, mock.patch("build_commit.reason", return_value=None):
            self.tree(d, ["lua2cpp_mario"], [])
            write(os.path.join(d, "build", "ssbu.exe"), "fixture")
            self.assertIn("lua2cpp_mario.nro is missing", skyline.needs_build(d))


if __name__ == "__main__":
    unittest.main()
