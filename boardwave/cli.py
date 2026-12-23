"""Command line: open the app, or run one analysis without it."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def open_requests(home=None, start=None):
    """Opens the boards that KiCad's button asked for from inside its Flatpak sandbox. Run by boardwave-kicad.service."""
    import json
    import shutil
    import subprocess
    import time
    home = Path(home or Path.home() / ".cache/boardwave").resolve()
    start = start or (lambda args: subprocess.Popen([sys.executable, "-m", "boardwave", *args], start_new_session=True))
    copies = home / "kicad"
    for old in copies.glob("*"):                # copies from the button, a week old
        if old.is_dir() and time.time() - old.stat().st_mtime > 7 * 86400:
            shutil.rmtree(old, ignore_errors=True)
    for f in sorted((home / "requests").glob("*")):
        try:
            q = json.loads(f.read_text())
            board = Path(q["board"]).resolve()
            ok = board.suffix == ".kicad_pcb" and board.is_file() and copies in board.parents      # only what the button wrote
            original = str(q.get("original") or "")
        except (ValueError, KeyError, TypeError, OSError):
            ok = False
        f.unlink(missing_ok=True)
        if ok:
            start([str(board)] + (["--original", original] if original.endswith(".kicad_pcb") else []))
    return 0


def main(argv=None):
    from .analyses import ALL, BY_KEY, Context, defaults
    p = argparse.ArgumentParser(prog="boardwave", description="Signal, power and field simulation for KiCad boards")
    p.add_argument("board", nargs="?", help="a .kicad_pcb file")
    p.add_argument("--run", metavar="ANALYSIS", choices=list(BY_KEY), help="run without the window: " + ", ".join(BY_KEY))
    p.add_argument("--set", nargs="*", default=[], metavar="KEY=VALUE", help="inputs, for example net=CLK rise=0.3")
    p.add_argument("--out", default="boardwave-results", help="folder for images and CSV files")
    p.add_argument("--list", action="store_true", help="show every analysis and its inputs")
    p.add_argument("--original", metavar="FILE", help=argparse.SUPPRESS)      # from the KiCad button: the project's own board file
    p.add_argument("--from-kicad", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--blender", metavar="FOLDER", help="with --run: also export the first map for Blender")
    a = p.parse_args(argv)
    if a.from_kicad:
        return open_requests()
    if a.list:
        for an in ALL:
            print(f"{an.key:11} {an.name}")
            print("            " + ", ".join(f"{f.key} ({f.unit})" if f.unit else f.key for f in an.fields))
        return 0
    if not a.run:
        from .app import start
        return start(a.board, a.original)
    from .board import load_board
    from .draw import save_result
    an = BY_KEY[a.run]
    try:
        board = load_board(a.board) if a.board else None
        if an.needs_board and board is None:
            p.error(f"{an.name} needs a board file")
        values = defaults(an, board)
        given = dict(s.split("=", 1) for s in a.set if "=" in s)
        kinds = {f.key: f for f in an.fields}
        for k, v in given.items():
            if k not in kinds:
                p.error(f"{an.name} has no input called {k}. It takes: {', '.join(kinds)}")
            values[k] = float(v) if kinds[k].kind == "number" else v
        for f in an.fields:             # a new net needs matching pads
            if f.kind == "pad" and f.key not in given and f.of in given:
                from .analyses import pad_default
                values[f.key] = pad_default(board, an, f, values[f.of])
        for n in board.notes if board else []:
            print("Note:", n)
        res = an.run(board, values, Context(Path(a.out).resolve() / "openems", lambda s: print(s) if "Timestep" in s or "BOARDWAVE" in s else None))
    except (ValueError, KeyError, RuntimeError, OSError) as e:
        print(f"Could not run: {e.args[0] if e.args else e}", file=sys.stderr)
        return 1
    print(res.name)
    for k, v in res.summary:
        print(f"  {k:36} {v}")
    if res.table:
        rows = [res.table[0], *res.table[1]]
        w = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
        for r in rows:
            print("  " + "  ".join(str(c).ljust(n) for c, n in zip(r, w)))
    for n in res.warnings:
        print("Note:", n)
    files = save_result(res, board, a.out)
    print(f"Saved {len(files)} images and their CSV data in {a.out}")
    if a.blender and (board or "antenna" in res.data):
        from . import blender
        print("Blender:", blender.export(board, a.blender, res, res.maps[0] if res.maps else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
