"""Materialize only the seven pinned preset providers. Never mirror the source mods tree."""
import hashlib
import json
from pathlib import Path
import shutil

from .split import ROOT, OUT
import lite_presets
import skyline
import std_plugins

CORE = ("nro_hook", "arcropolis", "one_slot_eff", "smashline", "the_csk_collection")
ALL = (CORE[0], "param_hook", *CORE[1:], "training_modpack")
TRAINING = Path("mods", lite_presets.NAME, lite_presets.PREFIX)
WORK = OUT / "preset"


def training_paths():
    return {(TRAINING / name).as_posix().lower() for name in lite_presets.FILES}


def inputs(root):
    for name in CORE:
        file = "lib" + ("smashline_plugin" if name == "smashline" else name) + ".nro"
        path = Path("skyline/plugins", file)
        if not std_plugins.verified(root / path, file):
            raise ValueError(f"Unverified standard plugin {file}")
        yield name, path
    for file, digest in lite_presets.FILES.items():
        path = TRAINING / file
        lite_presets.verify(file, (root / path).read_bytes(), digest)
        yield file[3:-4], path


def prepare(root=ROOT, jobs=4):
    """Isolated cache. The linked game library must contain only game modules."""
    files = list(inputs(root))
    records = {}
    for name, rel in files:
        path = root / rel
        if path.name == lite_presets.NRO and rel.parent == TRAINING:
            continue
        standard = name in CORE
        records[skyline.nro_build_id(str(path))] = dict(
            module=name, mod="(standard) " + path.name if standard else lite_presets.NAME,
            file=str(rel), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    if {r["module"] for r in records.values()} != set(ALL):
        raise ValueError("Missing or duplicate plugin build IDs")
    bases = (root / "dump/nro/bases.txt").read_text().splitlines()
    keep = {r.split()[0] for r in bases if r.startswith("lua2cpp_")} | set(ALL)
    bases = "\n".join(r for r in bases if r and r.split()[0] in keep) + "\n"
    def put(rel, data):
        target = WORK / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data, encoding="utf-8")
    def copy(rel):
        target = WORK / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, target)
    put("dump/nro/bases.txt", bases)
    put("dump/skyline/plugins.json", json.dumps(records, indent=1))
    put("mods/mods.json", json.dumps({"mods": {lite_presets.NAME: {"enabled": True}},
                                      "order": [lite_presets.NAME], "code_patches": True}))
    for _, rel in files:
        copy(rel)
    copy("dump/exefs/main")
    for name in ALL:
        copy(f"dump/nro/{name}.nro")
        folder = Path("build/nro", name)
        for path in (root / folder).iterdir():
            if path.suffix in (".c", ".tsv", ".txt", ".sha256"):
                copy(folder / path.name)
        stamp = (WORK / folder / "translation.sha256").read_text().strip()
        if stamp != skyline.translation_key(skyline.Paths(WORK), name, name in CORE):
            raise ValueError(f"Re-prepare {name} with tools/lite_presets.py before packaging")
    ready = skyline.cache_mod_plugins(str(WORK), jobs)
    if set(ready) != set(ALL):
        raise ValueError(f"Unexpected plugins {ready}")
    return records, bases, files


def training_targets(root):
    import nso
    tree = str(root)
    sources = [(name, str(root / rel)) for name, rel in inputs(root) if rel.parent == TRAINING]
    lite_presets.check_training(tree, sources)
    module = nso.Module(str(root / "dump/exefs/main"))
    return lite_presets.training_targets(module.image[:module.rodata.mem],
                                         (root / TRAINING / lite_presets.TRAINING).read_bytes())


if __name__ == "__main__":
    prepare()
