"""KiCad toolbar button: opens the current board in BoardWave.

A copy is saved to a separate folder, so unsaved edits are included and the
project's own file is never touched.

KiCad from Flathub runs in a sandbox and can't start other programs. There the
button leaves a request in ~/.cache/boardwave/requests, and the small systemd
unit that install.sh adds (boardwave-kicad.path) opens BoardWave.
"""
import json
import os
import shutil
import subprocess
import tempfile
import uuid

import pcbnew

HOME = os.path.expanduser("~/.cache/boardwave")


def find_program():
    for p in (os.environ.get("BOARDWAVE"), shutil.which("boardwave"), os.path.expanduser("~/.local/bin/boardwave")):
        if p and os.path.exists(p):
            return p
    return None


def export_copy(board):
    name = os.path.basename(board.GetFileName()) or "board.kicad_pcb"
    os.makedirs(os.path.join(HOME, "kicad"), exist_ok=True)
    path = os.path.join(tempfile.mkdtemp(dir=os.path.join(HOME, "kicad")), name)
    try:
        pcbnew.SaveBoard(path, board, True)      # True: do not write project settings
    except TypeError:
        pcbnew.SaveBoard(path, board)
    return path


def sandboxed():
    return os.path.exists("/.flatpak-info")


def request(copy, original):
    """Asks the program outside the sandbox to open a board. The file appears in one step, so it is never read half written."""
    folder = os.path.join(HOME, "requests")
    if not os.path.isdir(folder):
        return False                # install.sh makes this folder together with the unit that watches it
    name = os.path.join(HOME, uuid.uuid4().hex)
    with open(name, "w") as f:
        json.dump({"board": copy, "original": original}, f)
    os.replace(name, os.path.join(folder, os.path.basename(name) + ".json"))
    return True


def open_board(board):
    """Returns a message when it did not work."""
    original = board.GetFileName()
    if sandboxed():
        if request(export_copy(board), original):
            return None
        return "BoardWave is not set up for this KiCad yet. Run install.sh from the BoardWave folder, then restart KiCad."
    program = find_program()
    if not program:
        return "BoardWave was not found. Run install.sh from the BoardWave folder first."
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
    subprocess.Popen([program, export_copy(board), "--original", original], env=env, start_new_session=True)
    return None


class BoardWaveAction(pcbnew.ActionPlugin):
    def defaults(self):
        self.name = "BoardWave"
        self.category = "Simulation"
        self.description = "Open this board in BoardWave: signal, power and field simulation"
        self.show_toolbar_button = True
        self.icon_file_name = os.path.join(os.path.dirname(__file__), "icon.png")

    def Run(self):
        problem = open_board(pcbnew.GetBoard())
        if problem:
            import wx
            wx.MessageBox(problem, "BoardWave")
