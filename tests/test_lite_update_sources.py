"""Migration and source fallback checks using synthetic installs and signed fixtures."""
import base64
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zipfile

from Cryptodome.Hash import SHA256
from Cryptodome.PublicKey import RSA
from Cryptodome.Signature import pkcs1_15

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.packager import portable_update as update


def historical_updater():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    return subprocess.check_output(["git", "show", "d2a553b8:tools/packager/portable_update.py"], cwd=ROOT, env=env)


def record(name, data, mutable=False):
    return dict(path=name, sha256=update.sha(data), bytes=len(data), mutable=mutable)


class SourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = RSA.generate(2048)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.work = self.root / "portable/updates"
        self.work.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, OPENSMASH_RELEASE_DIR="", OPENSMASH_REPO="", OPENSMASH_UPDATE=""))
        self.enterContext(patch.object(update, "PUBLIC_KEY", self.key.public_key().export_key()))
        payload = b"new launcher"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr(update.LAUNCHER, payload)
        self.zip = buf.getvalue()
        member = record(update.LAUNCHER, payload)
        member.pop("mutable")
        self.manifest = dict(schema=2, product="OpenSmash-Lite", version="2.1.0", channel="testing", isa="avx2",
                             commit="a" * 40, assets={"launcher": dict(file="lite-launcher.zip", bytes=len(self.zip),
                             sha256=update.sha(self.zip), files=[member])})
        self.raw = json.dumps(self.manifest).encode()
        self.signature = base64.b64encode(pkcs1_15.new(self.key).sign(SHA256.new(self.raw)))
        self.put("build/isa.txt", b"avx2")
        self.put(update.LAUNCHER, b"old")
        self.config = dict(repo=update.DEFAULT_REPO, channel="testing", sources=update.default_sources(), require_signature=True)
        self.save_config()
        update.write(self.root / update.LOCAL, dict(schema=1, version="2.0.4", files=[record(update.LAUNCHER, b"old")]))

    def put(self, name, data):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def save_config(self):
        update.write(self.root / "portable/update.json", self.config)

    def network(self, url, limit):
        if "/releases?" in url:
            host = "gitee.com" if "gitee.com/api/" in url else "github.com"
            repo = update.GITEE_REPO if host == "gitee.com" else update.DEFAULT_REPO
            return json.dumps([dict(tag_name="v2.1.0", prerelease=True, assets=[
                dict(name=name, browser_download_url=f"https://{host}/{repo}/releases/download/v2.1.0/{name}")
                for name in (update.MANIFEST, update.SIGNATURE, "lite-launcher.zip")])]).encode()
        return {update.MANIFEST: self.raw, update.SIGNATURE: self.signature, "lite-launcher.zip": self.zip}[url.rsplit("/", 1)[-1]]

    def test_gitee_first_missing_github_draft_field(self):
        with patch.object(update, "download", side_effect=self.network) as fetch:
            self.assertIn("Available 2.1.0", update.stage(self.root, self.work, False))
        self.assertTrue(all("gitee.com" in call.args[0] for call in fetch.call_args_list))

    def test_gitee_unreachable_falls_back(self):
        def fetch(url, limit):
            if "gitee.com" in url:
                raise urllib.error.URLError("offline")
            return self.network(url, limit)
        with patch.object(update, "download", side_effect=fetch):
            self.assertIn("Available", update.stage(self.root, self.work, False))

    def test_asset_fallback_requires_identical_manifest(self):
        def fetch(url, limit):
            if "gitee.com" in url and url.endswith(".zip"):
                raise urllib.error.URLError("asset offline")
            return self.network(url, limit)
        with patch.object(update, "download", side_effect=fetch):
            update.stage(self.root, self.work, False)
        self.assertEqual((self.work / "lite-launcher.zip").read_bytes(), self.zip)

    def test_invalid_signature_fails_closed(self):
        self.signature = base64.b64encode(b"invalid")
        with patch.object(update, "download", side_effect=self.network), self.assertRaisesRegex(ValueError, "signature"):
            update.stage(self.root, self.work, False)
        self.assertFalse((self.work / "pending.json").exists())

    def test_missing_signature_fails_closed(self):
        self.signature = b""
        with patch.object(update, "download", side_effect=self.network), self.assertRaisesRegex(ValueError, "signature"):
            update.stage(self.root, self.work, False)

    def test_signed_staging_rechecked_before_apply(self):
        with patch.object(update, "download", side_effect=self.network):
            update.stage(self.root, self.work, False)
        pending = update.read(self.work / "pending.json")
        pending["commit"] = "b" * 40
        update.write(self.work / "pending.json", pending)
        with self.assertRaisesRegex(ValueError, "signed release"):
            update.apply(self.root, self.work, lambda root: None)
        self.assertEqual((self.root / update.LAUNCHER).read_bytes(), b"old")

    def test_signed_apply_and_no_network(self):
        with patch.object(update, "download", side_effect=self.network):
            update.stage(self.root, self.work, False)
        with patch.object(update, "download", side_effect=AssertionError("network during apply")):
            update.apply(self.root, self.work, lambda root: None)
        self.assertEqual((self.root / update.LAUNCHER).read_bytes(), b"new launcher")

    def test_local_signed_release(self):
        folder = self.root / "release"
        folder.mkdir()
        for name, raw in ((update.MANIFEST, self.raw), (update.SIGNATURE, self.signature), ("lite-launcher.zip", self.zip)):
            (folder / name).write_bytes(raw)
        with patch.dict(os.environ, OPENSMASH_RELEASE_DIR=str(folder)):
            self.assertIn("Available", update.stage(self.root, self.work, False))

    def test_cross_version_mirror_is_rejected(self):
        def fetch(url, limit):
            if "gitee.com" in url and url.endswith(".zip"):
                raise urllib.error.URLError("offline")
            if "github.com" in url and url.endswith(update.MANIFEST):
                other = copy.deepcopy(self.manifest)
                other["version"] = "2.1.1"
                return json.dumps(other).encode()
            if "github.com" in url and url.endswith(update.SIGNATURE):
                other = copy.deepcopy(self.manifest)
                other["version"] = "2.1.1"
                return base64.b64encode(pkcs1_15.new(self.key).sign(SHA256.new(json.dumps(other).encode())))
            return self.network(url, limit)
        with patch.object(update, "download", side_effect=fetch), self.assertRaisesRegex(OSError, "matching"):
            update.stage(self.root, self.work, False)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / "portable").mkdir()
        self.files = {"portable/update.py": b"old updater", update.SHELL: b"MZold bootstrap",
                      "portable/update.json": json.dumps(dict(repo=update.DEFAULT_REPO, channel="testing")).encode()}
        for name, raw in self.files.items():
            (self.root / name).write_bytes(raw)
        (self.root / "save").mkdir()
        (self.root / "save/player").write_bytes(b"player save")
        self.installed = dict(schema=1, version="2.0.4", files=[record(name, raw, name.endswith("update.json")) for name, raw in self.files.items()])
        update.write(self.root / update.LOCAL, self.installed)

    def test_all_supported_versions_and_idempotence(self):
        for old in range(4, 9):
            for name, raw in self.files.items():
                (self.root / name).write_bytes(raw)
            self.installed["version"] = f"2.0.{old}"
            update.write(self.root / update.LOCAL, self.installed)
            self.assertIn("migrated", update.migrate(self.root, b"new updater", b"MZnew bootstrap"))
            self.assertIn("already", update.migrate(self.root, b"new updater", b"MZnew bootstrap"))
            self.assertEqual(update.read(self.root / update.LOCAL)["version"], f"2.0.{old}")
            self.assertTrue(update.read(self.root / "portable/update.json")["require_signature"])
            self.assertEqual((self.root / "save/player").read_bytes(), b"player save")

    def test_modified_updater_rejected(self):
        (self.root / "portable/update.py").write_bytes(b"local edit")
        with self.assertRaisesRegex(ValueError, "Modified"):
            update.migrate(self.root, b"new updater")

    def test_older_embedded_migrator_preserves_newer_updater(self):
        newer = b'UPDATER_VERSION = "2.2.0"\n'
        (self.root / "portable/update.py").write_bytes(newer)
        self.installed["files"][0] = record("portable/update.py", newer)
        update.write(self.root / update.LOCAL, self.installed)
        self.assertIn("Newer", update.migrate(self.root, b"old embedded updater", b"MZold shell"))
        self.assertEqual((self.root / "portable/update.py").read_bytes(), newer)

    def test_original_update_then_embedded_migration(self):
        original = historical_updater()
        ns = {"__name__": "original_updater", "__package__": "tools.packager"}
        exec(compile(original, "original-updater", "exec"), ns)
        release = self.root / "release"
        release.mkdir()
        assets = {}
        for kind, name, payload in (("bootstrap", update.SHELL, b"MZbridge shell"),
                                    ("launcher", update.LAUNCHER, b"bridge GUI")):
            archive = release / f"lite-{kind}.zip"
            with zipfile.ZipFile(archive, "w") as zip:
                zip.writestr(name, payload)
            member = record(name, payload)
            member.pop("mutable")
            assets[kind] = dict(file=archive.name, bytes=archive.stat().st_size,
                                sha256=update.sha(archive.read_bytes()), files=[member])
        update.write(release / update.MANIFEST, dict(schema=2, product="OpenSmash-Lite", version="2.1.0",
                     channel="testing", isa="avx2", commit="a" * 40, assets=assets))
        (self.root / "build").mkdir()
        (self.root / "build/isa.txt").write_text("avx2")
        for old in range(4, 9):
            for name, raw in self.files.items():
                (self.root / name).write_bytes(raw)
            (self.root / update.LAUNCHER).write_bytes(b"old GUI")
            installed = copy.deepcopy(self.installed)
            installed["version"] = f"2.0.{old}"
            installed["files"].append(record(update.LAUNCHER, b"old GUI"))
            update.write(self.root / update.LOCAL, installed)
            work = self.root / "portable/updates"
            work.mkdir(exist_ok=True)
            with patch.dict(os.environ, OPENSMASH_RELEASE_DIR=str(release), OPENSMASH_UPDATE=""):
                self.assertIn("Available 2.1.0", ns["stage"](self.root, work, False))
                self.assertIn("Installed 2.1.0", ns["apply"](self.root, work, lambda root: None))
            self.assertEqual((self.root / "portable/update.py").read_bytes(), b"old updater")
            self.assertIn("migrated", update.migrate(self.root, b"new updater"))
            self.assertTrue(update.read(self.root / "portable/update.json")["require_signature"])
            self.assertEqual(update.read(self.root / update.LOCAL)["version"], "2.1.0")
            self.assertEqual((self.root / "save/player").read_bytes(), b"player save")

    def test_pending_old_update_rejected(self):
        work = self.root / "portable/updates"
        work.mkdir()
        (work / "pending.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "pending"):
            update.migrate(self.root, b"new updater")

    def test_failure_restores_manifest_and_files(self):
        replace = os.replace
        failed = False
        def injected(src, dest):
            nonlocal failed
            if not failed and str(src).endswith("update.json.new"):
                failed = True
                raise OSError("injected interruption")
            return replace(src, dest)
        with patch.object(os, "replace", side_effect=injected), self.assertRaises(OSError):
            update.migrate(self.root, b"new updater", b"MZnew bootstrap")
        for name, raw in self.files.items():
            self.assertEqual((self.root / name).read_bytes(), raw)
        self.assertEqual(update.read(self.root / update.LOCAL), self.installed)

    def test_custom_repository_preserved(self):
        update.write(self.root / "portable/update.json", dict(repo="someone/Other", channel="testing"))
        with self.assertRaisesRegex(ValueError, "Custom"):
            update.migrate(self.root, b"new updater")

    def test_original_updater_can_stage_bridge(self):
        original = historical_updater()
        ns = {"__name__": "original_updater"}
        exec(compile(original, "original-updater", "exec"), ns)
        self.assertEqual(ns["group"](update.SHELL), "bootstrap")
        self.assertEqual(ns["group"](update.LAUNCHER), "launcher")
        with self.assertRaises(ValueError):
            ns["group"]("portable/update.py")


if __name__ == "__main__":
    unittest.main()
