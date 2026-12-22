"""python -m tools.packager {split,portable,release,audit}"""
import argparse
from pathlib import Path
import sys

from . import core, release, split


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("split", help="compile an isolated game library from local generated C")
    build.add_argument("--jobs", type=int, default=8)
    private = commands.add_parser("portable", help="private test package with game data")
    public = commands.add_parser("release", help="game-free GitHub Release")
    commands.add_parser("audit").add_argument("folder", type=Path)
    commands.add_parser("zip", help="fast hybrid ZIP64 archive of an existing portable folder").add_argument("folder", type=Path)
    for p in (private, public):
        p.add_argument("--version", required=True)
        p.add_argument("--channel", choices=("stable", "testing"), default="testing")
        p.add_argument("--runtime", type=Path, default=split.OUT)
        p.add_argument("--launcher", type=Path, default=split.ROOT / "build/lite-launcher/OpenSmash.exe")
        p.add_argument("--out", type=Path)
    public.add_argument("--plugin-digest", action="append", default=[], choices=sorted(core.updates.PLUGINS),
                        help="pin a locally rebuilt preset DLL by digest only (repeatable)")
    public.add_argument("--bootstrap", action="store_true", help="include a separate bootstrap asset")
    public.add_argument("--sign", action="store_true", help="sign the manifest with the local DPAPI release key")
    public.add_argument("--migration", action="store_true", help="include the one-time offline updater migration executable")
    private.add_argument("--repo", default="")
    private.add_argument("--plan", action="store_true")
    private.add_argument("--no-toolchain", action="store_true")
    private.add_argument("--no-shader-cache", action="store_true")
    private.add_argument("--zip", action="store_true")
    for name in ("python-home", "site-packages", "webview"):
        private.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    if args.command == "split":
        return split.build(args.jobs)
    if args.command == "audit":
        manifest = release.audit(args.folder.resolve())
        print("Verified Lite release", manifest["version"], sorted(manifest["assets"]))
        return
    if args.command == "zip":
        print(core.archive_package(args.folder.resolve()))
        return
    if args.command == "release":
        folder = args.out or split.ROOT / "dist/releases" / args.version
        print(release.export(folder, args.runtime.resolve(), args.launcher.resolve(),
                             args.version, args.channel, args.bootstrap, args.plugin_digest, args.sign, args.migration))
        return
    folder = args.out or split.ROOT / "dist/private" / ("Lite-" + args.version)
    opts = core.Options(split.ROOT, folder, args.python_home, args.site_packages, args.webview,
                        not args.no_toolchain, not args.no_shader_cache, args.zip,
                        args.runtime.resolve(), args.launcher.resolve(), args.repo, args.channel, args.version)
    plan = core.make_plan(opts)
    print(plan.report())
    if not args.plan:
        core.build(plan)


if __name__ == "__main__":
    try:
        main()
    except (core.PackError, OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
