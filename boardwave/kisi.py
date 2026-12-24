"""Runs KiSI, a signal and power integrity checker for KiCad boards, and reads its answers.

KiSI (https://github.com/riehlies/kisi, GPL-3.0-only) is a separate program. install.sh puts its command line
beside BoardWave. It is started once per question, reads a copy of the board and prints JSON.
"""
from __future__ import annotations

import fnmatch
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VERSION = "0.3.4"
ASSUMED = {"kind": "assumption", "note": "entered in BoardWave"}
GUESSED = {"kind": "estimate", "note": "guessed by BoardWave"}


def home():
    return Path(os.environ.get("BOARDWAVE_HOME") or Path.home() / ".local/share/boardwave")


def program():
    """[node, kisi.mjs]. Raises RuntimeError with what to do when one of them is not there."""
    script = Path(os.environ.get("BOARDWAVE_KISI") or home() / "kisi" / "kisi.mjs")
    if not script.is_file():
        raise RuntimeError("KiSI is not installed. Run install.sh from the BoardWave folder again to add it.")
    own = home() / "node" / "bin" / "node"
    node = str(own) if own.is_file() else shutil.which("node")
    if not node:
        raise RuntimeError("Node.js is not installed, and KiSI needs it. Run install.sh from the BoardWave folder again to add it.")
    return [node, str(script)]


def available():
    try:
        return bool(program())
    except RuntimeError:
        return False


def plain(path):
    """The text of a KiCad file with the slashes in net names as BoardWave reads them. KiSI keeps KiCad's {slash}."""
    return Path(path).read_text(encoding="utf-8", errors="replace").replace("{slash}", "/")


def quoted(net):
    return f'"{net}"'


class Project:
    """A copy of the board with the values KiSI needs written beside it. The user's own files are only read."""

    def __init__(self, board, folder, classes=None, fields=None, say=None):
        self.cmd = program()
        source = Path(board.file or board.path)
        if not source.is_file():
            raise RuntimeError("KiSI reads the board file itself, and it is not there any more. Open the board again.")
        self.stop_file = Path(folder) / "stop"
        self.folder = Path(folder) / "kisi"
        shutil.rmtree(self.folder, ignore_errors=True)
        self.folder.mkdir(parents=True)
        self.say = say or (lambda line: None)
        self.board = self.folder / "board.kicad_pcb"
        self.board.write_text(plain(source), encoding="utf-8")
        original = Path(board.path)
        if original.with_suffix(".kicad_pro").is_file():
            self.board.with_suffix(".kicad_pro").write_text(plain(original.with_suffix(".kicad_pro")), encoding="utf-8")
        self.config = self._config(board, original, classes or {}, fields or [])
        self.board.with_suffix(".kisi.json").write_text(json.dumps(self.config, indent=1))

    def _config(self, board, original, classes, fields):
        out = {"kisi_config": 1}
        own = original.with_suffix(".kisi.json")
        if own.is_file():
            try:
                out = json.loads(plain(own))
            except ValueError:
                raise ValueError(f"{own.name} beside the board is not valid JSON, so KiSI can't read it") from None
            for f in original.parent.iterdir():             # files a kisi.json can name
                if f.suffix.lower() == ".csv" or f.suffix.lower().startswith(".s") and f.suffix.lower().endswith("p"):
                    shutil.copyfile(f, self.folder / f.name)
        out["board"] = self.board.name
        theirs = [p for c in out.get("net_classes", {}).values() for p in c.get("nets", [])]
        theirs = [p.replace("[", "[[]") for p in theirs]                # KiSI knows only * and ?
        free = lambda n: not any(fnmatch.fnmatchcase(n, p) or fnmatch.fnmatchcase(n.split("/")[-1], p) for p in theirs)
        classes = {k: {**c, "nets": [n for n in c["nets"] if free(n)]} for k, c in classes.items()}
        out["net_classes"] = {**{k: c for k, c in classes.items() if c["nets"]}, **out.get("net_classes", {})}
        given = {(f.get("ref"), str(f.get("name")).upper()) for f in out.get("fields", [])}
        out["fields"] = out.get("fields", []) + [f for f in fields if (f["ref"], f["name"]) not in given]
        if getattr(board, "stackup_edited", False):         # typed into the Stackup window
            die = []
            for i, (upper, lower) in enumerate(zip(board.copper, board.copper[1:])):
                part = [d for d in board.dielectrics if lower.z1 - 1e-6 <= d.z0 and d.z1 <= upper.z0 + 1e-6]
                h = sum(d.z1 - d.z0 for d in part)
                die.append({"index": i, "thickness": round(h, 6), "epsilon_r": round(h / sum((d.z1 - d.z0) / d.er for d in part), 4),
                            "loss_tangent": round(sum(d.tand * (d.z1 - d.z0) for d in part) / h, 5), "source": ASSUMED})
            out["stackup"] = {**out.get("stackup", {}), "dielectrics": die,
                              "copper": [{"index": i, "thickness": c.thickness, "source": ASSUMED} for i, c in enumerate(board.copper)]}
        return out

    def ask(self, command, *args, timeout=900):
        """The answer to one KiSI command, as a dictionary."""
        if self.stop_file.exists():
            raise RuntimeError("Stopped")
        q = subprocess.run([*self.cmd, command, *([] if command == "profiles" else [str(self.board)]), *map(str, args)], capture_output=True, text=True, timeout=timeout, check=False)
        try:
            out = json.loads(q.stdout)
        except ValueError:
            if self.stop_file.exists() or q.returncode < 0:
                raise RuntimeError("Stopped") from None
            raise RuntimeError(f"KiSI could not read this board. {(q.stderr or q.stdout).strip()[-400:]}") from None
        if "error" in out and len(out) == 1:
            raise RuntimeError(f"KiSI could not do this: {out['error']}")
        bad = (out.get("config") or {}).get("errors") if isinstance(out.get("config"), dict) else None
        if bad:
            raise RuntimeError("KiSI did not accept these values: " + "; ".join(map(str, bad[:4])))
        return out

    def ask_each(self, jobs, workers=None):
        """Runs [(key, command, args...)] side by side. Returns {key: answer or RuntimeError}."""
        out, done = {}, 0
        pool = ThreadPoolExecutor(workers or max(1, min(4, (os.cpu_count() or 2) - 1)))

        def one(job):
            try:
                return job[0], self.ask(*job[1:])
            except RuntimeError as e:
                if str(e) == "Stopped":
                    raise
                return job[0], e
        try:
            for key, answer in pool.map(one, jobs):
                out[key] = answer
                done += 1
                self.say(f"KISI {done} of {len(jobs)} nets")
        finally:
            pool.shutdown(cancel_futures=True)
        return out

    def close(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
