"""Migration and source fallback checks using synthetic installs and signed fixtures."""
import base64
import contextlib
import copy
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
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


@contextlib.contextmanager
def windows_read_lock(path):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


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

    def stage_signed(self):
        with patch.object(update, "download", side_effect=self.network):
            update.stage(self.root, self.work, False)

    def test_failed_signed_download_is_reused_offline(self):
        self.stage_signed()
        (self.work / "pending.json").replace(self.work / "failed.json")
        with patch.object(update, "download", side_effect=AssertionError("network during recovery")):
            self.assertIn("Installed 2.1.0", update.recover(self.root, self.work))
            self.assertEqual(update.recover(self.root, self.work), "No pending update")
        self.assertEqual((self.root / update.LAUNCHER).read_bytes(), b"new launcher")

    def test_recovery_rejects_modified_failed_manifest(self):
        self.stage_signed()
        failed = update.read(self.work / "pending.json")
        failed["commit"] = "b" * 40
        (self.work / "pending.json").unlink()
        update.write(self.work / "failed.json", failed)
        with self.assertRaisesRegex(ValueError, "signed release"):
            update.recover(self.root, self.work)
        self.assertEqual((self.root / update.LAUNCHER).read_bytes(), b"old")

    def test_busy_during_swap_rolls_back_and_keeps_pending(self):
        self.stage_signed()
        replace = update.replace_file
        def busy(source, dest):
            if source.name == update.LAUNCHER + ".new":
                raise update.UpdateFileBusy("locked launcher")
            return replace(source, dest)
        with patch.object(update, "replace_file", side_effect=busy), self.assertRaises(update.UpdateFileBusy):
            update.apply(self.root, self.work)
        self.assertEqual((self.root / update.LAUNCHER).read_bytes(), b"old")
        self.assertEqual(update.read(self.root / update.LOCAL)["version"], "2.0.4")
        self.assertTrue((self.work / "pending.json").exists())
        self.assertFalse((self.work / "rollback.json").exists())
        self.assertIn("Installed", update.apply(self.root, self.work))

    def test_cli_busy_keeps_download_and_returns_actionable_error(self):
        self.stage_signed()
        with patch.object(sys, "argv", ["update.py", "recover", "--root", str(self.root)]), \
             patch.object(update, "check_replaceable", side_effect=update.UpdateFileBusy("请关闭游戏和启动器")), \
             patch.object(sys, "stderr", new_callable=io.StringIO) as stderr, self.assertRaises(SystemExit) as stopped:
            update.main()
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("关闭", stderr.getvalue())
        self.assertTrue((self.work / "pending.json").exists())
        self.assertFalse((self.work / "failed.json").exists())
        self.assertFalse((self.work / "rollback.json").exists())

    def test_transient_access_denial_is_retried(self):
        operation = unittest.mock.Mock(side_effect=[PermissionError("scanner"), "ok"])
        with patch.object(update.time, "sleep") as sleep:
            self.assertEqual(update.retry_file_operation(operation, "file"), "ok")
        self.assertEqual(operation.call_count, 2)
        sleep.assert_called_once()

    def test_unrelated_file_errors_are_not_retried(self):
        operation = unittest.mock.Mock(side_effect=FileNotFoundError("missing"))
        with patch.object(update.time, "sleep") as sleep, self.assertRaises(FileNotFoundError):
            update.retry_file_operation(operation, "file")
        sleep.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows sharing semantics")
    def test_windows_locked_launcher_stops_before_install_changes(self):
        self.stage_signed()
        retry = update.retry_file_operation
        with windows_read_lock(self.root / update.LAUNCHER), \
             patch.object(update, "retry_file_operation", side_effect=lambda op, path: retry(op, path, timeout=0)), \
             self.assertRaisesRegex(update.UpdateFileBusy, "OpenSmash.Launcher.exe"):
            update.apply(self.root, self.work)
        self.assertEqual((self.root / update.LAUNCHER).read_bytes(), b"old")
        self.assertEqual(update.read(self.root / update.LOCAL)["version"], "2.0.4")
        self.assertTrue((self.work / "pending.json").exists())
        self.assertFalse((self.work / "rollback.json").exists())
        self.assertIn("Installed", update.apply(self.root, self.work))

    @unittest.skipUnless(os.name == "nt", "Windows mapped image semantics")
    def test_windows_running_launcher_blocks_apply_until_exit(self):
        source = self.root / "hold.cs"
        source.write_text('class Hold { static void Main() { System.Console.WriteLine("ready"); System.Threading.Thread.Sleep(120000); } }')
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if not csc.is_file():
            self.skipTest("C# compiler unavailable")
        launcher = self.root / update.LAUNCHER
        subprocess.run([str(csc), "/nologo", "/target:exe", "/out:" + str(launcher), str(source)], check=True, capture_output=True)
        installed = update.read(self.root / update.LOCAL)
        installed["files"] = [record(update.LAUNCHER, launcher.read_bytes())]
        update.write(self.root / update.LOCAL, installed)
        baseline = launcher.read_bytes()
        self.stage_signed()
        process = subprocess.Popen([str(launcher)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.assertEqual(process.stdout.readline().strip(), b"ready")
            retry = update.retry_file_operation
            with patch.object(update, "retry_file_operation", side_effect=lambda op, path: retry(op, path, timeout=0)), \
                 self.assertRaises(update.UpdateFileBusy):
                update.apply(self.root, self.work)
            self.assertEqual(launcher.read_bytes(), baseline)
            self.assertTrue((self.work / "pending.json").exists())
        finally:
            process.terminate()
            process.communicate(timeout=10)
        self.assertIn("Installed", update.apply(self.root, self.work))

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


@unittest.skipUnless(os.name == "nt", "Windows native bootstrap")
class NativeBootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.temp.name)
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if not csc.is_file():
            cls.temp.cleanup()
            raise unittest.SkipTest("C# compiler unavailable")
        cls.bootstrap = cls.folder / "bootstrap.exe"
        subprocess.run([str(csc), "/nologo", "/target:winexe", "/platform:x64",
                        "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
                        "/resource:" + str(ROOT / "tools/packager/portable_update.py") + ",OpenSmash.portable_update.py",
                        "/out:" + str(cls.bootstrap), str(ROOT / "tools/packager/native/PortableLauncher.cs")],
                       check=True, capture_output=True)
        stub = cls.folder / "stub.cs"
        stub.write_text('''using System; using System.IO; using System.Threading;
class Stub { static void Main(string[] args) {
  File.AppendAllText("calls.txt", String.Join(" ", args) + "\\n");
  File.AppendAllText("environment.txt", Environment.GetEnvironmentVariable("OPENSMASH_PORTABLE") + "\\n");
  if (File.Exists("hold")) { File.WriteAllText("ready", "1"); while (File.Exists("hold")) Thread.Sleep(50); }
} }''')
        cls.stub = cls.folder / "stub.exe"
        subprocess.run([str(csc), "/nologo", "/target:exe", "/out:" + str(cls.stub), str(stub)], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "deps/python").mkdir(parents=True)
        (self.root / "portable").mkdir()
        (self.root / "portable/support.py").write_text("--no-seed")
        shutil.copy2(self.stub, self.root / "deps/python/python.exe")
        shutil.copy2(self.stub, self.root / update.LAUNCHER)
        self.helper = self.root / "OpenSmash-Migrate-2.1.1.exe"
        shutil.copy2(self.bootstrap, self.helper)

    def test_helper_recovers_before_migrating(self):
        subprocess.run([str(self.helper)], cwd=self.root, check=True, timeout=20)
        calls = (self.root / "calls.txt").read_text().splitlines()
        self.assertIn("recover --root", calls[0])
        self.assertIn("migrate --root", calls[1])
        self.assertIn("--bootstrap", calls[1])
        self.assertTrue(calls[2].endswith(" stage"))
        self.assertTrue(calls[3].endswith(" apply"))
        self.assertIn("recover --root", calls[4])
        self.assertIn("migrate --root", calls[5])
        self.assertEqual(len(calls), 6, "migration must never invoke the old GUI")

    def test_published_helper_invokes_the_installed_gui(self):
        published = ROOT / "dist/releases/2.1.0/OpenSmash-Migrate-2.1.0.exe"
        if not published.is_file():
            self.skipTest("Published 2.1.0 helper unavailable")
        shutil.copy2(published, self.helper)
        subprocess.run([str(self.helper)], cwd=self.root, check=True, timeout=20)
        calls = (self.root / "calls.txt").read_text().splitlines()
        self.assertIn("migrate --root", calls[0])
        self.assertIn("prepare --no-seed", calls[1])
        self.assertEqual(calls[2], "--lite-update")
        self.assertEqual((self.root / "environment.txt").read_text().splitlines(), ["1", "1", "1"])

    def test_duplicate_bootstrap_cannot_start_an_update(self):
        shell = self.root / update.SHELL
        shutil.copy2(self.bootstrap, shell)
        (self.root / "hold").write_text("1")
        first = subprocess.Popen([str(shell), "--lite-check"], cwd=self.root)
        try:
            deadline = time.monotonic() + 10
            while not (self.root / "ready").exists() and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue((self.root / "ready").exists())
            second = subprocess.run([str(shell), "--lite-check"], cwd=self.root, timeout=10)
            self.assertEqual(second.returncode, 2)
            self.assertEqual(len((self.root / "calls.txt").read_text().splitlines()), 1)
        finally:
            (self.root / "hold").unlink()
            first.wait(timeout=20)
        self.assertEqual(first.returncode, 0)


if __name__ == "__main__":
    unittest.main()
