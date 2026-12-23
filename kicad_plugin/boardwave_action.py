"""KiCad toolbar button: opens the current board in BoardWave.

A copy is saved to a temporary folder, so unsaved edits are included and the
project's own file is never touched.
"""
import os
import shutil
import subprocess
import tempfile

import pcbnew


def find_program():
    for p in (os.environ.get("BOARDWAVE"), shutil.which("boardwave"), os.path.expanduser("~/.local/bin/boardwave")):
        if p and os.path.exists(p):
            return p
    return None


def export_copy(board):
    name = os.path.basename(board.GetFileName()) or "board.kicad_pcb"
    path = os.path.join(tempfile.mkdtemp(prefix="boardwave-kicad-"), name)
    try:
        pcbnew.SaveBoard(path, board, True)      # True: do not write project settings
    except TypeError:
        pcbnew.SaveBoard(path, board)
    return path


class BoardWaveAction(pcbnew.ActionPlugin):
    def defaults(self):
        self.name = "BoardWave"
        self.category = "Simulation"
        self.description = "Open this board in BoardWave: signal, power and field simulation"
        self.show_toolbar_button = True
        self.icon_file_name = os.path.join(os.path.dirname(__file__), "icon.png")

    def Run(self):
        program = find_program()
        if not program:
            import wx
            wx.MessageBox("BoardWave was not found. Run install.sh from the BoardWave folder first.", "BoardWave")
            return
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
        subprocess.Popen([program, export_copy(pcbnew.GetBoard())], env=env, start_new_session=True)
