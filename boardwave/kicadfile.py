"""Finds KiCad's command line, and writes BW_ fields into schematics and boards.

Files are edited as text, one inserted or changed property at a time, so everything else in
them stays exactly as KiCad wrote it.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

FLATPAK = "org.kicad.KiCad"
_MODELS = "/app/extensions/Library/3dmodels"


# ---- KiCad's own program -------------------------------------------------

@lru_cache(maxsize=1)
def kicad_cli():
    """The start of a kicad-cli command line, or None. Finds a normal install and Flathub's."""
    if shutil.which("kicad-cli"):
        return ["kicad-cli"]
    if shutil.which("flatpak") and subprocess.run(["flatpak", "info", FLATPAK], capture_output=True).returncode == 0:
        return ["flatpak", "run", "--command=kicad-cli", FLATPAK]
    return None


def run_cli(*args, env=None, folders=(), timeout=600):
    """Runs kicad-cli and returns (exit code, output)."""
    cmd = kicad_cli()
    if not cmd:
        raise RuntimeError("KiCad 9 or newer is needed for this (kicad-cli was not found)")
    env = env or {}
    if cmd[0] == "flatpak":             # the sandbox needs to be told about folders and variables
        extra = [f"--filesystem={Path(f).resolve()}" for f in folders] + [f"--env={k}={v}" for k, v in env.items()]
        cmd = [*cmd[:2], *extra, *cmd[2:]]
    p = subprocess.run([*cmd, *map(str, args)], capture_output=True, text=True, timeout=timeout, env={**os.environ, **env})
    return p.returncode, p.stdout + p.stderr


@lru_cache(maxsize=1)
def model_folder():
    """(folder as KiCad sees it, the .step files in it as relative names)."""
    cmd = kicad_cli()
    if cmd and cmd[0] == "flatpak":
        p = subprocess.run(["flatpak", "run", "--command=find", FLATPAK, "-L", _MODELS, "-name", "*.step", "-printf", "%P\n"],
                           capture_output=True, text=True)
        return _MODELS, frozenset(p.stdout.split("\n"))
    for d in ("/usr/share/kicad/3dmodels", "/usr/local/share/kicad/3dmodels"):
        if os.path.isdir(d):
            return d, frozenset(str(f.relative_to(d)) for f in Path(d).glob("*/*.step"))
    return "", frozenset()


@contextmanager
def board_copy(board_file, project=None):
    """A copy of a board with every 3D model path pointing at a file that exists here. Gives (copy, folders KiCad must see)."""
    src = Path(board_file).resolve()
    project = Path(project).resolve() if project else src.parent
    folder, have = model_folder()

    def path_of(m):
        p = m[2].replace("${KIPRJMOD}", str(project))
        lib = re.match(r"\$\{(?:KICAD\d*_3DMODEL_DIR|KISYS3DMOD)\}/(.+)$", p)
        if lib and folder:                      # newer libraries hold only .step files, older boards ask for .wrl
            rel = re.sub(r"\.(wrl|stp|step)$", ".step", lib[1], flags=re.I)
            if rel in have:
                p = f"{folder}/{rel}"
        elif p.endswith(".wrl") and Path(p).with_suffix(".step").exists():
            p = str(Path(p).with_suffix(".step"))
        return m[1] + p + '"'
    text = re.sub(r'(\(model\s+")([^"]*)"', path_of, src.read_text(encoding="utf-8"))
    cache = Path.home() / ".cache" / "boardwave"        # Flatpak programs can't see /tmp
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        copy = Path(tmp, src.name)
        copy.write_text(text, encoding="utf-8")
        yield copy, [project, Path(tmp)]


# ---- reading blocks with their place in the text ---------------------------

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]')


def blocks(text, start=0, end=None):
    """(begin, end) of every list directly inside the list that opens at `start`."""
    depth, opened, out = 0, 0, []
    for m in _TOKEN.finditer(text, start, len(text) if end is None else end):
        c = m[0]
        if c == "(":
            depth += 1
            if depth == 2:
                opened = m.start()
        elif c == ")":
            depth -= 1
            if depth == 1:
                out.append((opened, m.end()))
            elif depth == 0:
                break
    return out


def _head(text, a):
    return re.match(r"\(\s*([^\s()]+)", text[a:a + 60])[1]


def _unquote(s):
    return re.sub(r"\\(.)", r"\1", s)


def _quote(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


_PROP = re.compile(r'\(\s*property\s+(?:private\s+)?"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"')


def _properties(text, a, b):
    """{name: (begin, end, value begin, value end)} for one symbol or footprint."""
    out = {}
    for p, q in blocks(text, a, b):
        m = _PROP.match(text, p, q)
        if m:
            out[_unquote(m[1])] = (p, q, m.start(2) - 1, m.end(2) + 1)
    return out


def _references(text, a, b, props):
    """Every reference a schematic symbol has. A sheet used twice gives its symbols two."""
    refs = set(re.findall(r'\(reference\s+"((?:[^"\\]|\\.)*)"\)', text[a:b]))
    if not refs and "Reference" in props:
        refs = {text[props["Reference"][2] + 1:props["Reference"][3] - 1]}
    return {_unquote(r) for r in refs}


def _edits(text, a, b, props, fields):
    """[(begin, end, new text)] that give one symbol or footprint these fields."""
    out, new = [], []
    pattern = next((props[k] for k in ("Datasheet", "Description", "Footprint", "Value") if k in props), None)
    for name, value in fields.items():
        if name in props:
            _, _, p, q = props[name]
            if text[p:q] != _quote(value):
                out.append((p, q, _quote(value)))
        elif str(value).strip() and pattern:
            p, q, *_ = pattern
            block = text[p:q]
            block = _PROP.sub(lambda m: f"(property {_quote(name)} {_quote(value)}", block, count=1)
            block = re.sub(r'\(uuid\s+"?[0-9a-fA-F-]+"?\)', lambda m: f'(uuid "{uuid.uuid4()}")', block)
            if not re.search(r"\bhide\b", block):
                block = re.sub(r"\n(\s*)\(effects", r"\n\1(hide yes)\n\1(effects", block, count=1) if "(uuid" in block \
                    else re.sub(r"\)(\s*)\)$", r")\1(hide yes)\1)\1)", block, count=1)
            indent = re.search(r"[ \t]*$", text[:p])[0]
            new.append("\n" + indent + block)
        elif str(value).strip():        # KiCad 6 and 7 boards keep footprint fields as bare name and value
            new.append(f"\n    (property {_quote(name)} {_quote(value)})")
    if new:
        end = max((v[1] for v in props.values()), default=0) or next(q for p, q in blocks(text, a, b) if _head(text, p) == "at")
        out.append((end, end, "".join(new)))
    return out


def _apply(text, edits):
    for p, q, s in sorted(edits, reverse=True):
        text = text[:p] + s + text[q:]
    return text


# ---- writing ---------------------------------------------------------------

def project_schematics(board_path):
    """The schematic files of the project a board belongs to, sub-sheets included."""
    root = Path(board_path).with_suffix(".kicad_sch")
    todo, found = [root], []
    while todo:
        f = todo.pop(0)
        if f in found or not f.exists():
            continue
        found.append(f)
        for name in re.findall(r'\(property\s+"Sheet ?file"\s+"((?:[^"\\]|\\.)*)"', f.read_text(encoding="utf-8")):
            todo.append((f.parent / _unquote(name)).resolve())
    return found


def open_in_kicad(path):
    """KiCad keeps a lock file beside a file it has open."""
    path = Path(path)
    return any((path.parent / n).exists() for n in (f"~{path.name}.lck", f"~{path.with_suffix('.kicad_pro').name}.lck"))


def _write(files):
    """Backs every file up, then replaces them. files: {path: new text}. Returns the backup folder."""
    first = next(iter(files))
    folder = first.parent / "boardwave-backups" / time.strftime("%Y-%m-%d_%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    for f in files:
        shutil.copy2(f, folder / f.name)
    for f, text in files.items():
        tmp = f.with_name(f.name + ".boardwave-tmp")
        with open(tmp, "w", encoding="utf-8", newline="") as h:
            h.write(text)
        shutil.copymode(f, tmp)
        os.replace(tmp, f)
    return folder


def _read(f):
    with open(f, encoding="utf-8", newline="") as h:
        return h.read()


def _check(files):
    busy = [f.name for f in files if open_in_kicad(f)]
    if busy:
        raise RuntimeError(f"KiCad has {busy[0]} open. Save and close it there first, so that neither program "
                           "overwrites the other's changes.")


def save_to_schematic(board_path, fields):
    """fields: {reference: {BW_ name: text}}. Returns (parts written, references not found, backup folder)."""
    files = project_schematics(board_path)
    if not files:
        raise RuntimeError(f"There is no {Path(board_path).with_suffix('.kicad_sch').name} next to the board. "
                           "Save to the board file instead.")
    _check(files)
    done, changed = set(), {}
    for f in files:
        text = _read(f)
        edits = []
        for a, b in blocks(text):
            if _head(text, a) != "symbol":
                continue
            props = _properties(text, a, b)
            refs = _references(text, a, b, props) & fields.keys()
            for ref in refs:
                edits += _edits(text, a, b, props, fields[ref])
                done.add(ref)
                break                   # one symbol holds one set of fields, whatever sheet copy it is in
        if edits:
            changed[f] = _apply(text, edits)
    folder = _write(changed) if changed else None
    return len(done), sorted(fields.keys() - done), folder


def save_to_board(board_path, fields):
    """The same for the footprints in the board file."""
    f = Path(board_path)
    _check([f])
    text = _read(f)
    edits, done = [], set()
    for a, b in blocks(text):
        if _head(text, a) not in ("footprint", "module"):
            continue
        props = _properties(text, a, b)
        old = re.search(r'\(fp_text\s+reference\s+"?((?:[^"\\\s]|\\.)*)', text[a:b])
        if "Reference" not in props and not old:
            continue
        ref = _unquote(text[props["Reference"][2] + 1:props["Reference"][3] - 1] if "Reference" in props else old[1])
        if ref in fields:
            edits += _edits(text, a, b, props, fields[ref])
            done.add(ref)
    folder = _write({f: _apply(text, edits)}) if edits else None
    return len(done), sorted(fields.keys() - done), folder
