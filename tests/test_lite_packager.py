"""Synthetic portable installations. No network, Nintendo files, or game executable needed."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.packager import core, portable_support as support, portable_update as update, release


class PortableTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / "portable/updates"
        self.work.mkdir(parents=True)
        self.assets = self.root / "release"
        self.assets.mkdir()
        self.enterContext(patch.dict(os.environ, OPENSMASH_RELEASE_DIR=str(self.assets),
                                     OPENSMASH_REPO="", OPENSMASH_UPDATE=""))
        self.put("portable/update.json", b'{"repo":"","channel":"testing"}')
        self.user = ["save/slot", "config/launcher.ini", "config/display.ini", "config/controllers.ini",
                     "config/yuzu_client.json", "config/online_delay.txt", "online_server.txt", "portable/settings/profile",
                     "portable/webview-profile/cookie", "mods/mine/plugin.nro", "dump/shadercache/test.spv",
                     "build/ssbu_game.dll", "build/plugins/training_modpack.dll", update.SHELL]
        for name in self.user:
            self.put(name, b"mine")
        self.files = {name: b"new" for name in update.RUNTIME | update.PRESETS | {update.LAUNCHER, "tools/skyline.py"}}
        self.files["build/isa.txt"] = b"avx2\n"
        self.files[update.CATALOG] = json.dumps(dict(schema=1, version="2.0.0", dlls={})).encode()
        records = []
        for name in self.files:
            old = self.files[name] if name == "build/isa.txt" else b"old"
            self.put(name, old)
            records.append(dict(path=name, mutable=False, **release.record(old)))
        update.write(self.root / update.LOCAL, dict(schema=1, version="1.0.0", files=records))
        self.manifest = dict(schema=2, product="OpenSmash-Lite", commit="a"*40, isa="avx2",
                             version="2.0.0", channel="testing", assets={})
        self.publish()

    def put(self, name, data):
        file = self.root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return file

    def publish(self):
        for kind in ("launcher", "runtime", "presets"):
            buf = io.BytesIO()
            members = []
            with zipfile.ZipFile(buf, "w") as z:
                for name, data in self.files.items():
                    if update.group(name) == kind:
                        z.writestr(name, data)
                        members.append(dict(path=name, **release.record(data)))
            filename = f"lite-{kind}.zip"
            self.manifest["assets"][kind] = dict(file=filename, files=members, **release.record(buf.getvalue()))
            (self.assets / filename).write_bytes(buf.getvalue())
        self.save()

    def save(self):
        update.write(self.assets / update.MANIFEST, self.manifest)

    def stage(self):
        return update.stage(self.root, self.work, False)

    def assert_protected(self):
        for name in self.user:
            self.assertEqual((self.root / name).read_bytes(), b"mine", name)
        self.assertTrue(support.verify(self.root)["ok"])

    def test_staged_restart_updates_all_groups_and_verify(self):
        self.assertIn("Available", self.stage())
        self.assertEqual((self.root / update.LAUNCHER).read_bytes(), b"old")
        with patch.dict(os.environ, OPENSMASH_RELEASE_DIR="missing"):
            result = update.apply(self.root, self.work, lambda r: self.assertEqual((r/"build/ssbu.exe").read_bytes(), b"new"))
        self.assertEqual(result, "Installed 2.0.0")
        self.assertEqual(self.stage(), "Up to date")
        for name, data in self.files.items():
            self.assertEqual((self.root / name).read_bytes(), data)
        self.assert_protected()

    def test_wrong_abi_rolls_back_everything(self):
        def reject(root):
            self.assertEqual((root / "build/ssbu.exe").read_bytes(), b"new")
            raise RuntimeError("ABI mismatch")
        self.stage()
        with self.assertRaisesRegex(RuntimeError, "ABI"):
            update.apply(self.root, self.work, reject)
        self.assertEqual((self.root / update.LAUNCHER).read_bytes(), b"old")
        self.assertEqual((self.root / "build/ssbu.exe").read_bytes(), b"old")
        self.assertEqual(update.read(self.root / update.LOCAL)["version"], "1.0.0")
        self.assert_protected()

    def test_interrupted_swap_recovers_before_replay(self):
        self.stage()
        update.write(self.work / "rollback.json", [update.LAUNCHER])
        self.put("portable/updates/" + update.LAUNCHER + ".old", b"old")
        self.put(update.LAUNCHER, b"interrupted")
        update.apply(self.root, self.work, lambda _: None)
        self.assert_protected()

    def test_unchanged_group_not_downloaded(self):
        for name in update.PRESETS:
            self.files[name] = b"old"
        self.publish()
        (self.assets / "lite-presets.zip").unlink()
        self.assertNotIn("presets", self.stage())
        update.apply(self.root, self.work, lambda _: None)
        self.assert_protected()

    def test_verified_local_plugin_only(self):
        mod = "training_modpack"
        dll = f"build/plugins/{mod}.dll"
        self.user.remove(dll)
        payload = b"MZ...ssbu_plugin_module"
        digest = update.sha(payload)
        stamp = "b"*64
        self.put(f"build/nro/{mod}/translation.sha256", stamp.encode())
        self.put("portable/plugin-cache/" + digest + ".dll", payload)
        self.put(dll + ".portable", b"mine")
        m = update.read(self.root / update.LOCAL)
        m["files"].extend(dict(path=name, mutable=False, **release.record(b"mine")) for name in (dll, dll + ".portable"))
        update.write(self.root / update.LOCAL, m)
        spec = dict(sha256=digest, translation=stamp)
        self.files[update.CATALOG] = json.dumps(dict(schema=1, version="2.0.0", dlls={mod: spec})).encode()
        self.publish()
        self.stage()
        update.apply(self.root, self.work, lambda _: None)
        self.assertEqual((self.root / dll).read_bytes(), payload)
        self.assert_protected()

    def test_modified_or_extra_data_fails_closed(self):
        with zipfile.ZipFile(self.assets / "lite-launcher.zip", "a") as z:
            z.writestr("save/slot", b"lost")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.stage()
        self.manifest["assets"]["launcher"].update(release.record((self.assets / "lite-launcher.zip").read_bytes()))
        self.save()
        with self.assertRaisesRegex(ValueError, "ZIP entries"):
            self.stage()
        self.assert_protected()

    def test_bad_targets_rejected_even_if_manifest_is_consistent(self):
        for name in self.user + ["dump/exefs/main", "keys/prod.keys", "tools/../save/x", "tools/con.py",
                                 "build/plugins/arcropolis.dll", "tools/a.py:stream", "tools/modmanager/installed.json"]:
            self.manifest["assets"]["launcher"]["files"][0]["path"] = name
            self.save()
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.stage()
        self.assert_protected()

    def test_wrong_channel_isa_and_upstream(self):
        for key, val in (("channel", "stable"), ("isa", "x86-64-v2")):
            with patch.dict(self.manifest, {key: val}):
                self.save()
                with self.assertRaises(ValueError):
                    self.stage()
        with patch.dict(os.environ, OPENSMASH_RELEASE_DIR=""), patch.object(update, "download", side_effect=AssertionError):
            self.assertIn("Configure", self.stage())
            for repo in ("OpenSmash-Ultimate/OpenSmash-Ultimate", "https://example.org", "../foo"):
                with patch.dict(os.environ, OPENSMASH_REPO=repo), self.assertRaises(ValueError):
                    self.stage()

    def test_git_hub_releases_without_network(self):
        url = "https://github.com/test/Lite/releases/download/v2/"
        releases = [{"draft": False, "prerelease": True, "assets": [
            {"name": p.name, "browser_download_url": url+p.name} for p in self.assets.iterdir()]}]
        def download(address, limit):
            if address.startswith("https://api.github.com/repos/test/Lite/"):
                return json.dumps(releases).encode()
            self.assertTrue(address.startswith(url))
            return (self.assets / address.split("/")[-1]).read_bytes()
        with patch.dict(os.environ, OPENSMASH_RELEASE_DIR="", OPENSMASH_REPO="test/Lite"), patch.object(update, "download", download):
            self.stage()
            update.apply(self.root, self.work, lambda _: None)
        self.assert_protected()

    def test_git_hub_atom_fallback_on_rate_limit(self):
        url = "https://github.com/test/Lite/releases/download/v2.0.0/"
        atom = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><link rel="alternate" type="text/html" '
            'href="https://github.com/test/Lite/releases/tag/v2.0.0"/></entry>'
            '</feed>'
        ).encode("utf-8")
        def download(address, limit):
            if address.startswith("https://api.github.com/repos/test/Lite/"):
                raise urllib.error.HTTPError(address, 403, "rate limit exceeded", {}, None)
            if address == "https://github.com/test/Lite/releases.atom":
                return atom
            self.assertTrue(address.startswith(url), address)
            return (self.assets / address.split("/")[-1]).read_bytes()
        with patch.dict(os.environ, OPENSMASH_RELEASE_DIR="", OPENSMASH_REPO="test/Lite"), patch.object(update, "download", download):
            self.assertIn("Available 2.0.0", self.stage())
            update.apply(self.root, self.work, lambda _: None)
        self.assert_protected()

    def test_stage_emits_progress_lines_only_when_enabled(self):
        stderr = io.StringIO()
        with patch.dict(os.environ, OPENSMASH_UPDATE_PROGRESS="1"), patch.object(sys, "stderr", stderr):
            result = self.stage()
        self.assertIn("Available", result)
        lines = [line for line in stderr.getvalue().splitlines() if line]
        self.assertTrue(all(line.startswith("PROGRESS ") for line in lines))
        events = [json.loads(line[len("PROGRESS "):]) for line in lines]
        phases = [e["phase"] for e in events]
        percents = [e["percent"] for e in events]
        self.assertIn("checking", phases)
        self.assertIn("downloading", phases)
        self.assertIn("verifying", phases)
        self.assertEqual(phases[-1], "finalizing")
        self.assertEqual(percents[-1], 100)
        self.assertEqual(percents, sorted(percents))

        (self.work / "pending.json").unlink(missing_ok=True)
        quiet_err = io.StringIO()
        with patch.dict(os.environ, OPENSMASH_UPDATE_PROGRESS=""), patch.object(sys, "stderr", quiet_err):
            self.assertIn("Available", self.stage())
        self.assertEqual(quiet_err.getvalue(), "")

    def test_private_plan_independent_copy_and_resume(self):
        home = self.root / "private"
        plan = core.Plan(core.Options(self.root, home, toolchain=False))
        original = self.put("input", b"original")
        shell = self.put("shell", b"bootstrap")
        core.add(plan, original, "tools/skyline.py")
        core.generated(plan, "online_server.txt", core.DEFAULT_ONLINE_SERVER_TXT)
        with patch.object(core, "compile_launcher", return_value=shell):
            with patch.object(core, "verify", side_effect=RuntimeError("interrupted")), self.assertRaises(RuntimeError):
                core.build(plan, log=lambda _: None)
            self.put("private.partial/tools/skyline.py", b"tampered")
            core.build(plan, log=lambda _: None)
        original.write_bytes(b"changed")
        self.assertEqual((home / "tools/skyline.py").read_bytes(), b"original")
        self.assertEqual((home / "online_server.txt").read_bytes().strip(), b"off")
        self.assertTrue(support.verify(home, strict=True)["ok"])

    def test_private_and_public_audits(self):
        for name in ("keys/title.keys", "save/x", "config/controllers.ini", "mods/mine/file", "netplay_id.txt"):
            plan = core.Plan(core.Options(self.root, self.root / "dest"))
            core.generated(plan, name, "secret")
            with self.assertRaises(core.PackError):
                core.audit_privacy(plan)
        for data in (b"NSO0", b"0"*16+b"NRO0", b"header_key = "+b"0"*32, b"PK\x03\x04", b"abc\0", b"0"*512+b"NCA3"):
            with self.assertRaises(ValueError):
                release.audit_file("tools/skyline.py", data)
        for name in ("build/ssbu_game.dll", "dump/game.nca", "keys/title.keys", "build/plugins/nro_hook.dll"):
            with self.assertRaises(ValueError):
                release.audit_file(name, b"data")
        pe_head = b"MZ" + b"\0" * 58 + (64).to_bytes(4, "little") + b"PE\0\0" + b".NETCoreApp"
        release.audit_file(update.LAUNCHER, pe_head + b"2.0.8")
        for bad in (b"0.0.0-dev", "0.0.0-dev".encode("utf-16le")):
            with self.assertRaisesRegex(ValueError, "0.0.0-dev"):
                release.audit_file(update.LAUNCHER, pe_head + bad)

    def test_bootstrap_update_and_rollback(self):
        self.user.remove(update.SHELL)
        self.put(update.SHELL, b"mine")
        m = update.read(self.root / update.LOCAL)
        m["files"].append(dict(path=update.SHELL, mutable=False, **release.record(b"mine")))
        update.write(self.root / update.LOCAL, m)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(update.SHELL, b"new-shell")
        raw = buf.getvalue()
        (self.assets / "lite-bootstrap.zip").write_bytes(raw)
        self.manifest["assets"]["bootstrap"] = dict(
            file="lite-bootstrap.zip",
            files=[dict(path=update.SHELL, **release.record(b"new-shell"))],
            **release.record(raw),
        )
        self.save()

        self.stage()
        def reject(root):
            self.assertEqual((root / update.SHELL).read_bytes(), b"new-shell")
            raise RuntimeError("ABI mismatch")
        with self.assertRaisesRegex(RuntimeError, "ABI"):
            update.apply(self.root, self.work, reject)
        self.assertEqual((self.root / update.SHELL).read_bytes(), b"mine")
        self.assertEqual(update.read(self.root / update.LOCAL)["version"], "1.0.0")
        self.assert_protected()

        self.stage()
        result = update.apply(self.root, self.work, lambda _: None)
        self.assertEqual(result, "Installed 2.0.0")
        self.assertEqual((self.root / update.SHELL).read_bytes(), b"new-shell")
        self.assertEqual(update.read(self.root / update.LOCAL)["version"], "2.0.0")
        self.assert_protected()
        self.assertTrue(list(self.work.glob("running-*.exe")))
        self.assertEqual(update.apply(self.root, self.work, lambda _: None), "No pending update")
        self.assertEqual(list(self.work.glob("running-*.exe")), [])

    def test_portable_cache_mod_plugins_without_manifest_and_training_badge(self):
        import hashlib
        from unittest import mock
        import os_mods
        import skyline
        sys.path.insert(0, str(ROOT / "tools/modmanager"))
        import packs

        tree = self.root / "portable_tree"
        (tree / "portable-manifest.json").parent.mkdir(parents=True, exist_ok=True)
        (tree / "portable-manifest.json").write_text("{}", encoding="utf-8")
        plug_src = tree / "skyline/plugins/libnro_hook.nro"
        plug_src.parent.mkdir(parents=True, exist_ok=True)
        plug_src.write_bytes(b"fake-nro")
        dll = tree / "build/plugins/nro_hook.dll"
        dll.parent.mkdir(parents=True, exist_ok=True)
        dll.write_bytes(b"fake-dll")
        (tree / "build/plugins/nro_hook.dll.portable").write_text(
            hashlib.sha256(b"fake-dll").hexdigest(), encoding="utf-8")
        nro_dir = tree / "build/nro/nro_hook"
        nro_dir.mkdir(parents=True, exist_ok=True)
        (nro_dir / "g_module.c").write_text("// ok\n", encoding="utf-8")
        (nro_dir / "translation.sha256").write_text("stamp", encoding="utf-8")
        (tree / "dump/skyline").mkdir(parents=True, exist_ok=True)
        (tree / "dump/skyline/plugins.json").write_text(json.dumps({
            "BID1": {"module": "nro_hook", "mod": "(standard) libnro_hook.nro",
                     "file": "skyline/plugins/libnro_hook.nro"}
        }), encoding="utf-8")

        with mock.patch.object(skyline, "turned_on", return_value=[("(standard) libnro_hook.nro", str(plug_src))]), \
             mock.patch.object(skyline, "nro_build_id", return_value="BID1"), \
             mock.patch.object(skyline, "built_in", return_value=False), \
             mock.patch.object(skyline, "dll_current", return_value=True):
            ready = skyline.cache_mod_plugins(str(tree), jobs=1, quiet=True)
        self.assertEqual(ready, ["nro_hook"])
        self.assertEqual((tree / "dump/skyline/plugin_dlls.txt").read_text(encoding="utf-8"),
                         "build/plugins/nro_hook.dll\n")

        # TrainingModpack should have no "online unsafe" badge.
        tmod = tree / "mods/TrainingModpack"
        (tmod / "atmosphere/contents/01006A800016E000/romfs/skyline/plugins").mkdir(parents=True, exist_ok=True)
        (tmod / "atmosphere/contents/01006A800016E000/romfs/skyline/plugins/libtraining_modpack.nro").write_bytes(b"nro")
        self.assertEqual(packs.online_safety(str(tmod))["level"], "unknown")
        info = {"name": "TrainingModpack"}
        import mods
        os_mods.annotate(mods.Tree(str(tree)), info)
        self.assertEqual(info["online"], "")

    def test_portable_training_runtime_hooks_and_enable_rollback(self):
        from unittest import mock
        import lite_presets
        import mods
        import os_mods
        import skyline

        tree = self.root / "portable_hooks"
        (tree / "portable-manifest.json").parent.mkdir(parents=True, exist_ok=True)
        (tree / "portable-manifest.json").write_text("{}", encoding="utf-8")
        (tree / "build").mkdir(parents=True, exist_ok=True)
        (tree / "build/ssbu_game.dll").write_bytes(b"MZ")
        (tree / "build/training-targets.json").write_text(
            json.dumps({"hooks.txt": [], "patches.txt": []}), encoding="utf-8")
        (tree / "dump/skyline").mkdir(parents=True, exist_ok=True)
        hook_lines = [
            " ".join((m, f"{a:x}", *rest))
            for m, a, *rest in lite_presets.TRAINING_RUNTIME_HOOKS
        ]
        (tree / "dump/skyline/hooks.txt").write_text("\n".join(hook_lines) + "\n", encoding="utf-8")
        self.assertEqual(skyline.missing_targets(str(tree), include_seed=True), [])

        # An invalid offset and an incomplete installation still require a guard.
        with open(tree / "dump/skyline/hooks.txt", "a", encoding="utf-8") as f:
            f.write("main deadbeef\n")
        self.assertEqual(skyline.missing_targets(str(tree), include_seed=True), ["hook main+0xdeadbeef"])

        # Enabling a mod must roll back mods.json when mods.apply fails.
        skin = tree / "mods/SkinMod"
        skin.mkdir(parents=True, exist_ok=True)
        state_path = tree / "mods/mods.json"
        initial = {"order": ["SkinMod"], "mods": {"SkinMod": {"enabled": False}}, "code_patches": True}
        state_path.write_text(json.dumps(initial), encoding="utf-8")
        with mock.patch.object(os_mods, "ROOT", str(tree)), \
             mock.patch.object(mods, "apply", side_effect=mods.Error("relink blocked")):
            rc = os_mods.main(["os_mods.py", "enable", "SkinMod"])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["mods"]["SkinMod"]["enabled"], False)

    def test_msvc_deps_whitelisted_and_missing_compiler_error(self):
        from unittest import mock
        import cc
        import skyline

        self.assertIn("tools/msvc_deps.py", release.SCRIPTS)
        self.assertEqual(update.group("tools/msvc_deps.py"), "launcher")

        tree = self.root / "missing_compiler_tree"
        (tree / "dump/skyline").mkdir(parents=True, exist_ok=True)
        plug_src = tree / "mods/NewPlugin/plugin.nro"
        plug_src.parent.mkdir(parents=True, exist_ok=True)
        plug_src.write_bytes(b"fake-nro")
        nro_dir = tree / "build/nro/new_plug"
        nro_dir.mkdir(parents=True, exist_ok=True)
        (nro_dir / "manifest.tsv").write_text("", encoding="utf-8")
        (tree / "dump/skyline/plugins.json").write_text(json.dumps({
            "BID2": {"module": "new_plug", "mod": "NewPlugin", "file": "mods/NewPlugin/plugin.nro"}
        }), encoding="utf-8")

        with mock.patch.object(skyline, "turned_on", return_value=[("NewPlugin", str(plug_src))]), \
             mock.patch.object(skyline, "nro_build_id", return_value="BID2"), \
             mock.patch.object(skyline, "dll_current", return_value=False), \
             mock.patch.object(cc, "CLANG", str(tree / "no-such-clang-cl.exe")), \
             mock.patch.object(skyline.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "COMPILER_MISSING"):
                skyline.cache_mod_plugins(str(tree), jobs=1, quiet=True)


if __name__ == "__main__":
    unittest.main()
