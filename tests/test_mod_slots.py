"""Exercise the launcher commands on disposable folders only."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import mods
import os_mods


class Library(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tree = mods.Tree(temp.name)
        self.base = Path(self.tree.mods)
        self.enterContext(patch.object(os_mods, "ROOT", temp.name))
        self.apply = self.enterContext(patch.object(mods, "apply"))

    def put(self, path, data=b"test"):
        file = self.base / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return file

    def cli(self, *args, names=None):
        output = io.StringIO()
        with patch("sys.stdin", io.StringIO(json.dumps(names))), contextlib.redirect_stdout(output):
            code = os_mods.main(["os_mods.py", *args])
        result = json.loads(output.getvalue().split("RESULT ")[-1])
        self.assertEqual(result["ok"], code == 0)
        return result

    def test_batch(self):
        names = ["皮肤 A", "B", "C", "Style - Red", "Style - Blue"]
        for name in names:
            self.put(name + "/ui/image")
        self.assertTrue(self.cli("batch", "enable", names=names)["ok"])
        self.apply.assert_called_once()
        rows = self.cli("inventory")["mods"]
        self.assertEqual(sum(m["enabled"] for m in rows), 4)  # only one style per pack
        self.assertTrue(self.cli("batch", "disable", names=names[:2])["ok"])
        self.assertEqual(self.apply.call_count, 2)
        state = self.tree.load()
        self.assertTrue(state["mods"]["C"]["enabled"])
        self.assertFalse(state["mods"]["皮肤 A"]["enabled"])
        for invalid in ([], ["--all"], [":code_patches"], ["C", "gone"]):
            self.assertFalse(self.cli("batch", "disable", names=invalid)["ok"])
        self.apply.side_effect = mods.Error("failed")
        self.assertFalse(self.cli("batch", "disable", names=["C"])["ok"])
        self.assertEqual(state, self.tree.load())

    def test_move_model_effects_ui_and_config(self):
        paths = ["fighter/roy/model/body/c02/tex_c02.nutexb", "fighter/roy/motion/body/c02/swing.prc",
                 "sound/bank/fighter_voice/vc_roy_c02.nus3audio", "effect/fighter/roy/ef_roy_c02.eff",
                 "effect/fighter/roy/trail_c02/a", "ui/replace_patch/chara/chara_1/chara_1_roy_02.bntx"]
        for p in paths:
            self.put("Skin/" + p)
        cfg = self.put("Skin/config.json", json.dumps({"new-dir-files": {"fighter/roy/c02": paths}}).encode())
        label = self.put("Skin/ui/message/msg_name.xmsbt", '<entry label="nam_chr1_02_roy"/>'.encode("utf-16"))
        db = self.put("Skin/ui/param/database/ui_chara_db.prcxml", b'<byte hash="n02_index">2</byte>')
        self.put("Skin/fighter/roy/model/body/c01/other")
        result = self.cli("reslot", "Skin", "c02", "c05")
        self.assertTrue(result["ok"], result)
        self.apply.assert_not_called()  # disabled mod stays disabled
        for p in paths:
            self.assertTrue((Path(result["backup"]) / p).exists())
            self.assertTrue((self.base / "Skin" / p.replace("02", "05", 1)).exists())
        self.assertIn("fighter/roy/c05", json.loads(cfg.read_text())["new-dir-files"])
        self.assertIn("nam_chr1_05_roy", label.read_text(encoding="utf-16"))
        self.assertIn(b'n05_index">5<', db.read_bytes())
        rows = self.cli("inventory")["mods"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["slots"], {"roy": ["c01", "c05"]})

    def test_occupied_linked_and_rollback(self):
        for who in ("eflame", "elight"):
            self.put(f"A/fighter/{who}/model/body/c00/a")
        self.put("B/fighter/elight/model/body/c02/b")
        self.cli("batch", "enable", names=["A", "B"])
        self.apply.reset_mock()
        for target in ("c00", "c02", "c08", "../"):
            self.assertFalse(self.cli("reslot", "A", "c00", target)["ok"])
        self.apply.assert_not_called()
        self.apply.side_effect = mods.Error("failed")
        self.assertFalse(self.cli("reslot", "A", "c00", "c03")["ok"])
        for who in ("eflame", "elight"):
            self.assertTrue((self.base / f"A/fighter/{who}/model/body/c00/a").exists())
        self.apply.side_effect = None
        os_mods.move_costume(self.tree, "A", "c00", "c03", print)
        self.assertEqual(self.apply.call_count, 2)
        self.assertEqual(self.cli("inventory")["mods"][0]["slots"], {"eflame": ["c03"], "elight": ["c03"]})

    def test_unsupported_and_collision_leave_original(self):
        old = self.put("A/fighter/roy/model/body/c01/a")
        cfg = self.put("A/config.json", b'{"new-dir-infos":{"x":[]}}')
        self.assertFalse(self.cli("reslot", "A", "c01", "c03")["ok"])
        cfg.unlink()
        self.put("A/ui/replace/chara/chara_0/chara_0_roy_01.bntx")
        self.put("A/ui/replace/chara/chara_0/chara_0_roy_03.bntx")
        self.assertFalse(self.cli("reslot", "A", "c01", "c03")["ok"])
        self.assertTrue(old.exists())
