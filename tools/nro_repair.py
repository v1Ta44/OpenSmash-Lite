"""Check or restore missing and empty fighters without changing bases.txt or plugin files."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)


def missing(nro_dir):
    """Only fighter modules listed in the build manifest belong to this repair."""
    path = os.path.join(nro_dir, "bases.txt")
    if not os.path.isfile(path):
        return []
    gone = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            row = line.split()
            if len(row) != 4 or not row[0].startswith("lua2cpp_") or not row[0].isidentifier():
                continue
            file = os.path.join(nro_dir, row[0] + ".nro")
            if not os.path.isfile(file) or not os.path.getsize(file):
                gone.append(row[0])
    return gone


def fix(tree=ROOT, log=print):
    """Return the fighters still missing after re-extraction under their original names."""
    nro_dir = os.path.join(tree, "dump", "nro")
    if not missing(nro_dir):
        return []
    import arc
    try:
        cfg = os.path.join(tree, "dump", "modules", "romfs.cfg")
        written = arc.extract_nros(arc.Arc(cfg), nro_dir)
        log(f"  {written} fighter(s) restored from the game data")
    except (SystemExit, Exception) as e:  # arc.py reports unreadable data with SystemExit
        log(f"  Could not restore fighters from the game data: {e}")
    return missing(nro_dir)


def message(fighters):
    return (f"dump\\nro: {len(fighters)} fighter file(s) are missing ({', '.join(fighters[:4])}{', ...' if len(fighters) > 4 else ''}) "
            "and could not be taken out of the game data again. Press Verify files in OpenSmash-Lite (or run the setup again "
            "with your game files), then retry.")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "fix":
        still = fix()
        if still:
            print(message(still))
            sys.exit(1)
    else:
        gone = missing(os.path.join(ROOT, "dump", "nro"))
        print("dump/nro: " + (", ".join(gone) + " missing" if gone else "every listed fighter is there"))
        sys.exit(1 if gone else 0)
