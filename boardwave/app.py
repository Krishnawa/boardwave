"""The desktop app."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

os.environ.setdefault("QT_API", "pyside6")
if sys.platform.startswith("linux") and "QT_QPA_PLATFORM" not in os.environ and os.environ.get("DISPLAY"):
    os.environ["QT_QPA_PLATFORM"] = "xcb"          # VTK needs an X window, also under Wayland

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6 import QtCore, QtGui, QtWidgets as W
from pyvistaqt import QtInteractor

from . import __version__, draw, scene
from .analyses import ALL, BY_KEY, Context, defaults, pad_default
from .board import load_board
from .fdtd import movie_files, read_frame
from .result import FieldMovie, Section

QSS = """
* { font-size: 13px; }
QWidget { background: #202123; color: #efefef; }
QMainWindow::separator, QSplitter::handle { background: #2c2d30; width: 5px; height: 5px; }
QToolBar { background: #191919; border: none; padding: 5px; spacing: 6px; }
QToolButton { padding: 6px 11px; border-radius: 6px; }
QToolButton:hover { background: #303236; }
QToolButton:focus, QPushButton:focus, QListWidget:focus, QTableWidget:focus { border: 1px solid #338ced; }
QLineEdit, QComboBox, QDoubleSpinBox { background: #2b2d31; border: 1px solid #3c3f44; border-radius: 5px; padding: 4px 6px; min-height: 18px; }
QLineEdit:focus, QComboBox:focus { border-color: #338ced; }
QComboBox QAbstractItemView { background: #2b2d31; selection-background-color: #1b64be; }
QPushButton { background: #303236; border: 1px solid #3c3f44; border-radius: 6px; padding: 7px 14px; }
QPushButton:hover { background: #3a3d42; }
QPushButton:disabled { color: #7a7a7a; }
QPushButton#run { background: #1b64be; border-color: #1b64be; font-weight: 600; }
QPushButton#run:hover { background: #2370cd; }
QPushButton#run:disabled { background: #2b3a4d; border-color: #2b3a4d; }
QListWidget { background: #191919; border: 1px solid transparent; outline: 0; }
QListWidget::item { padding: 6px 12px; }
QListWidget::item:selected { background: #1b4a86; color: #ffffff; }
QListWidget::item:disabled { color: #9c9c9c; padding-top: 11px; }
QTabWidget::pane { border: none; }
QTabBar::tab { padding: 7px 14px; background: transparent; color: #9c9c9c; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #efefef; border-bottom-color: #338ced; }
QTableWidget { background: #191919; gridline-color: #303030; border: 1px solid transparent; }
QHeaderView::section { background: #26282b; color: #b5b5b5; border: none; padding: 5px; }
QLabel#title { font-size: 16px; font-weight: 600; }
QLabel#soft { color: #a8a8a8; }
QLabel#warn { background: #3a2f16; color: #f3d28a; border-radius: 6px; padding: 8px; }
QProgressBar { background: #2b2d31; border: none; border-radius: 4px; max-height: 8px; }
QProgressBar::chunk { background: #338ced; border-radius: 4px; }
QScrollBar:vertical { background: transparent; width: 10px; } QScrollBar:horizontal { background: transparent; height: 10px; }
QScrollBar::handle { background: #4a4d52; border-radius: 4px; min-height: 24px; min-width: 24px; margin: 1px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QStatusBar { background: #191919; color: #a8a8a8; }
"""


class Worker(QtCore.QThread):
    done = QtCore.Signal(object)
    failed = QtCore.Signal(str)
    line = QtCore.Signal(str)

    def __init__(self, analysis, board, values, folder):
        super().__init__()
        self.args = analysis, board, values, folder

    def run(self):
        a, b, v, folder = self.args
        try:
            self.done.emit(a.run(b, v, Context(folder, self.line.emit)))
        except (ValueError, KeyError, RuntimeError, OSError) as e:
            self.failed.emit(str(e.args[0] if e.args else e))
        except Exception as e:
            traceback.print_exc()
            self.failed.emit(f"Unexpected error: {type(e).__name__}: {e}")


class Canvas(FigureCanvasQTAgg):
    def __init__(self):
        super().__init__(Figure(dpi=96, layout="constrained"))
        self.figure.set_facecolor("#191919")
        self.setMinimumSize(200, 120)


class StackupDialog(W.QDialog):
    def __init__(self, board, parent):
        super().__init__(parent)
        self.setWindowTitle("Stackup")
        self.board = board
        lay = W.QVBoxLayout(self)
        note = W.QLabel("Values come from KiCad's Board Setup. Change them here to match your fab. "
                        "Changes apply to this session and do not alter the KiCad file.")
        note.setWordWrap(True)
        lay.addWidget(note)
        rows = [("Copper", c) for c in board.copper] + [("Dielectric", d) for d in board.dielectrics]
        rows.sort(key=lambda r: -r[1].z0)
        self.table = t = W.QTableWidget(len(rows), 5)
        t.setHorizontalHeaderLabels(["Layer", "Type", "Thickness (mm)", "εr at 1 GHz", "Loss tangent"])
        t.verticalHeader().hide()
        self.rows = rows
        for i, (kind, o) in enumerate(rows):
            thick = o.thickness if kind == "Copper" else o.z1 - o.z0
            vals = [o.name, kind, f"{thick:.4g}"] + ([f"{o.er:g}", f"{o.tand:g}"] if kind == "Dielectric" else ["", ""])
            for j, v in enumerate(vals):
                it = W.QTableWidgetItem(v)
                if j < 2 or v == "":
                    it.setFlags(QtCore.Qt.ItemIsEnabled)
                t.setItem(i, j, it)
        t.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch)
        lay.addWidget(t)
        box = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
        box.accepted.connect(self.apply); box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.resize(620, 420)

    def apply(self):
        try:
            new = []
            for i, (kind, _) in enumerate(self.rows):
                vals = [float(self.table.item(i, j).text()) for j in ((2,) if kind == "Copper" else (2, 3, 4))]
                if vals[0] <= 0 or (len(vals) > 1 and (vals[1] < 1 or not 0 <= vals[2] < 1)):
                    raise ValueError
                new.append(vals)
        except ValueError:
            W.QMessageBox.warning(self, "Stackup", "Thickness must be above 0, εr at least 1, and loss tangent between 0 and 1.")
            return
        z = 0.0
        for (kind, o), v in zip(reversed(self.rows), reversed(new)):
            o.z0 = round(z, 6)
            z += v[0]
            if kind == "Copper":
                o.thickness = v[0]
            else:
                o.z1, o.er, o.tand = round(z, 6), v[1], v[2]
        self.accept()


class Main(W.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"BoardWave {__version__}")
        self.resize(1560, 940)
        self.board = None
        self.result = None
        self.worker = None
        self.cache = {}
        self.values = {}
        self.current = ALL[0]
        self.step2 = self.step3 = None
        self.nframes = 0
        self.work = Path(tempfile.mkdtemp(prefix="boardwave-"))
        self._toolbar(); self._left(); self._center(); self._right()
        split = W.QSplitter()
        for w, s in ((self.left, 0), (self.center, 1), (self.right, 0)):
            split.addWidget(w); split.setStretchFactor(split.count() - 1, s)
        split.setSizes([330, 890, 340])
        self.setCentralWidget(split)
        self.progress = W.QProgressBar(); self.progress.setMaximumWidth(220); self.progress.setTextVisible(False)
        self.statusBar().addPermanentWidget(self.progress); self.progress.hide()
        self.timer = QtCore.QTimer(self); self.timer.timeout.connect(self._tick)
        self.live = QtCore.QTimer(self); self.live.timeout.connect(self._live)
        self.menu.setCurrentRow(1)
        self.statusBar().showMessage("Open a .kicad_pcb file to start")

    # ---- layout --------------------------------------------------------
    def _toolbar(self):
        bar = self.addToolBar("Main")
        bar.setMovable(False)

        def act(text, tip, fn, key=None):
            a = QtGui.QAction(text, self)
            a.setToolTip(tip); a.triggered.connect(fn)
            if key:
                a.setShortcut(key)
            bar.addAction(a)
            return a
        act("Open board", "Open a .kicad_pcb file (Ctrl+O)", self.open_dialog, "Ctrl+O")
        self.a_reload = act("Reload", "Read the board again after saving in KiCad (F5)", self.reload, "F5")
        self.a_stack = act("Stackup", "Thickness, εr and loss tangent", self.edit_stackup)
        bar.addSeparator()
        self.a_save = act("Save results", "All images and CSV data (Ctrl+S)", self.save_results, "Ctrl+S")
        self.a_movie = act("Save movie", "Animated GIF of the moving wave", self.save_movie)
        self.a_foot = act("Save footprint", "Antenna as a KiCad footprint", self.save_footprint)
        bar.addSeparator()
        self.a_blend = act("Export to Blender", "3D board and field, with a script that opens them", self.export_blender)
        self.a_step = act("Export to FreeCAD", "STEP file of the board", self.export_step)
        self._enable()

    def _left(self):
        self.left = W.QWidget()
        lay = W.QVBoxLayout(self.left); lay.setContentsMargins(0, 0, 0, 10); lay.setSpacing(8)
        self.menu = W.QListWidget()
        self.menu.setAccessibleName("Analyses")
        group = None
        self.row_of = {}
        for a in ALL:
            if a.group != group:
                group = a.group
                it = W.QListWidgetItem(group); it.setFlags(QtCore.Qt.NoItemFlags)
                self.menu.addItem(it)
            it = W.QListWidgetItem("  " + a.name); it.setData(QtCore.Qt.UserRole, a.key)
            self.menu.addItem(it)
            self.row_of[a.key] = self.menu.count() - 1
        self.menu.setFixedHeight(sum(self.menu.sizeHintForRow(i) for i in range(self.menu.count())) + 8)
        self.menu.currentItemChanged.connect(self._pick)
        lay.addWidget(self.menu, 0)
        self.about = W.QLabel(); self.about.setWordWrap(True); self.about.setObjectName("soft")
        self.about.setContentsMargins(12, 0, 12, 0)
        lay.addWidget(self.about)
        area = W.QScrollArea(); area.setWidgetResizable(True); area.setFrameShape(W.QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.form_host = W.QWidget(); area.setWidget(self.form_host)
        self.form = W.QFormLayout(self.form_host)
        self.form.setContentsMargins(12, 4, 12, 4)
        self.form.setRowWrapPolicy(W.QFormLayout.DontWrapRows)
        self.form.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        lay.addWidget(area, 1)
        row = W.QHBoxLayout(); row.setContentsMargins(12, 0, 12, 0)
        self.run_btn = W.QPushButton("Run"); self.run_btn.setObjectName("run"); self.run_btn.clicked.connect(self.run)
        self.run_btn.setShortcut("Ctrl+Return"); self.run_btn.setToolTip("Run this analysis (Ctrl+Enter)")
        self.stop_btn = W.QPushButton("Stop"); self.stop_btn.clicked.connect(self.stop); self.stop_btn.hide()
        row.addWidget(self.run_btn, 1); row.addWidget(self.stop_btn)
        lay.addLayout(row)

    def _center(self):
        self.center = W.QSplitter(QtCore.Qt.Vertical)
        top = W.QWidget(); lay = W.QVBoxLayout(top); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(4)
        self.views = W.QTabWidget()
        self.pl = QtInteractor(self.views)
        self.pl.set_background("#191919")
        self.views.addTab(self.pl, "3D view")
        self.flat = Canvas()
        self.flat.mpl_connect("button_press_event", self._click)
        self.flat.mpl_connect("scroll_event", self._zoom)
        self.views.addTab(self.flat, "2D view")
        lay.addWidget(self.views, 1)
        row = W.QHBoxLayout(); row.setContentsMargins(10, 0, 10, 4)
        row.addWidget(W.QLabel("Show"))
        self.map_box = W.QComboBox(); self.map_box.setMinimumWidth(300); self.map_box.currentIndexChanged.connect(self._draw_map)
        row.addWidget(self.map_box, 1)
        row.addWidget(W.QLabel("Copper"))
        self.layer_box = W.QComboBox(); self.layer_box.addItem("All layers"); self.layer_box.currentIndexChanged.connect(self._draw_map)
        row.addWidget(self.layer_box)
        self.play = W.QPushButton("Pause"); self.play.clicked.connect(self._toggle)
        self.slider = W.QSlider(QtCore.Qt.Horizontal); self.slider.valueChanged.connect(self._frame)
        self.slider.setAccessibleName("Time")
        row.addWidget(self.play); row.addWidget(self.slider, 1)
        lay.addLayout(row)
        self.play.hide(); self.slider.hide()
        self.center.addWidget(top)
        self.plots = W.QTabWidget()
        self.center.addWidget(self.plots)
        self.center.setSizes([590, 320])

    def _right(self):
        area = W.QScrollArea(); area.setWidgetResizable(True); area.setFrameShape(W.QFrame.NoFrame)
        self.right = area
        host = W.QWidget(); area.setWidget(host)
        self.info = W.QVBoxLayout(host); self.info.setContentsMargins(14, 12, 14, 12); self.info.setSpacing(8)
        self._welcome()

    # ---- helpers -------------------------------------------------------
    def _enable(self):
        b, r = self.board is not None, self.result is not None
        for a in (self.a_reload, self.a_stack, self.a_blend, self.a_step):
            a.setEnabled(b)
        self.a_save.setEnabled(r)
        self.a_movie.setEnabled(r and any(getattr(m, "times", None) is not None for m in self.result.maps))
        self.a_foot.setEnabled(r and "antenna" in self.result.data)

    def _clear(self, lay):
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().hide(); it.widget().deleteLater()
            elif it.layout():
                self._clear(it.layout())

    def _text(self, s, name=""):
        q = W.QLabel(s); q.setWordWrap(True); q.setObjectName(name)
        q.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.info.addWidget(q)
        return q

    def _table(self, head, rows):
        t = W.QTableWidget(len(rows), len(head))
        t.setHorizontalHeaderLabels(head)
        t.verticalHeader().hide(); t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                it = W.QTableWidgetItem(str(v)); it.setToolTip(str(v))
                t.setItem(i, j, it)
        t.resizeColumnsToContents()
        t.horizontalHeader().setStretchLastSection(True)
        t.setMinimumHeight(min(60 + 30 * len(rows), 330))
        self.info.addWidget(t)

    def _welcome(self):
        self._clear(self.info)
        self._text("No board open", "title")
        self._text("Open a .kicad_pcb file, or press the BoardWave button in KiCad. "
                   "Fill the copper zones first: press B in KiCad, then save.", "soft")
        self.info.addStretch()

    def _board_info(self):
        self._clear(self.info)
        b = self.board
        x0, y0, x1, y1 = b.outline.bounds
        self._text(Path(b.path).stem, "title")
        self._text(f"{x1 - x0:.1f} × {y1 - y0:.1f} mm, {len(b.copper)} copper layers, {len(b.components)} parts, {len(b.nets)} nets", "soft")
        for n in b.notes:
            self._text(n, "warn")
        self._text("Longest signal nets")
        self._table(["Net", "Length (mm)"], [[n, f"{b.net_length[n]:.1f}"] for n in b.signal_nets()[:12]])
        self.info.addStretch()

    # ---- board ---------------------------------------------------------
    def open_dialog(self):
        f, _ = W.QFileDialog.getOpenFileName(self, "Open board", "", "KiCad board (*.kicad_pcb)")
        if f:
            self.open_board(f)

    def open_board(self, path):
        QtGui.QGuiApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            self.board = load_board(path)
        except (ValueError, OSError, TypeError, IndexError) as e:
            QtGui.QGuiApplication.restoreOverrideCursor()
            W.QMessageBox.warning(self, "Open board", f"Could not read {Path(path).name}.\n\n{e}")
            return
        self.result, self.cache, self.values = None, {}, {}
        self.setWindowTitle(f"{Path(path).name} - BoardWave {__version__}")
        self.layer_box.blockSignals(True)
        self.layer_box.clear(); self.layer_box.addItem("All layers")
        self.layer_box.addItems([c.name for c in self.board.copper])
        self.layer_box.blockSignals(False)
        self._clear_plots()
        self.map_box.clear(); self.map_box.addItem("Board")
        self._board_info(); self._pick(self.menu.currentItem()); self._draw_map(); self._enable()
        scene.camera(self.pl, self.board.outline.bounds)
        QtCore.QTimer.singleShot(50, self.pl.render)       # the first picture is wrong on scaled screens until the view has its size
        QtGui.QGuiApplication.restoreOverrideCursor()
        self.statusBar().showMessage(f"Opened {path}")

    def reload(self):
        self.open_board(self.board.path)

    def edit_stackup(self):
        if StackupDialog(self.board, self).exec():
            self.result = None
            self.map_box.clear(); self.map_box.addItem("Board"); self._clear_plots(); self._board_info(); self._draw_map(); self._enable()
            self.statusBar().showMessage("Stackup changed. Run the analysis again to use it.")

    # ---- forms ---------------------------------------------------------
    def _pick(self, item, *_):
        if item is None or not item.data(QtCore.Qt.UserRole):
            return
        a = self.current = BY_KEY[item.data(QtCore.Qt.UserRole)]
        self.about.setText(a.about)
        vals = self.values.get(a.key) or defaults(a, self.board)
        while self.form.rowCount():
            self.form.removeRow(0)
        self.inputs = {}
        for f in a.fields:
            if f.kind in ("net", "pad", "layer", "choice", "component"):
                w = W.QComboBox(); w.setEditable(f.kind == "net")
                w.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon); w.setMinimumContentsLength(5)
                w.addItems(self._choices(f, vals))
                if f.kind == "net":
                    w.completer().setFilterMode(QtCore.Qt.MatchContains)
                    w.completer().setCompletionMode(W.QCompleter.PopupCompletion)
                shown = vals.get(f.key, "") or (f.choices[0] if f.choices else "")
                w.setCurrentText(str(shown))
                if f.kind == "net":
                    w.currentTextChanged.connect(lambda _, k=f.key: self._net_changed(k))
            else:
                v = vals.get(f.key, "")
                w = W.QLineEdit(f"{v:g}" if isinstance(v, float) or isinstance(v, int) else str(v))
            w.setMinimumWidth(70)
            w.setToolTip(f.tip)
            w.setAccessibleName(f.label)
            self.inputs[f.key] = w
            self.form.addRow(f"{f.label} ({f.unit})" if f.unit else f.label, w)
        self.run_btn.setEnabled(self.worker is None and (self.board is not None or not a.needs_board))

    def _choices(self, f, vals):
        b = self.board
        if f.kind == "choice":
            return f.choices
        if b is None:
            return []
        if f.kind == "layer":
            return [c.name for c in b.copper]
        if f.kind == "component":
            return sorted({c.ref for c in b.components if len(c.pads) > 1})
        if f.kind == "net":
            sig = b.signal_nets()
            return f.choices + (sig + [n for n in b.nets if n not in set(sig)])
        return list(dict.fromkeys(p.name for p in b.pads_of(vals.get(f.of, ""))))

    def _net_changed(self, key):
        net = self.inputs[key].currentText()
        if not self.board or net not in self.board.nets:
            return
        for f in self.current.fields:
            if f.kind == "pad" and f.of == key:
                w = self.inputs[f.key]
                w.clear(); w.addItems(self._choices(f, {key: net}))
                try:
                    w.setCurrentText(pad_default(self.board, self.current, f, net))
                except ValueError:
                    pass

    def read_form(self):
        out = {}
        for f in self.current.fields:
            w = self.inputs[f.key]
            v = w.currentText() if isinstance(w, W.QComboBox) else w.text()
            if f.kind == "number":
                try:
                    v = float(v.replace(",", "."))
                except ValueError:
                    raise ValueError(f"{f.label} needs a number") from None
            elif f.kind == "net":
                if f.choices and v in (*f.choices, ""):
                    v = ""
                elif v not in self.board.nets:
                    raise ValueError(f"There is no net called '{v}' on this board")
            out[f.key] = v
        return out

    # ---- running -------------------------------------------------------
    def run(self):
        if self.worker:
            return
        try:
            v = self.read_form()
        except ValueError as e:
            W.QMessageBox.information(self, self.current.name, str(e))
            return
        a = self.current
        self.values[a.key] = v
        self.folder = self.work / f"{a.key}-{int(time.time())}"
        self.worker = Worker(a, self.board, v, self.folder)
        self.worker.done.connect(self._done); self.worker.failed.connect(self._failed); self.worker.line.connect(self._say)
        self.run_btn.setEnabled(False); self.stop_btn.setVisible(a.slow)
        self.progress.setRange(0, 0); self.progress.show()
        self.statusBar().showMessage(f"Running {a.name.lower()}…")
        self.live_state = None
        if a.slow:
            self.timer.stop(); self.live.start(600)
        self.worker.start()

    def stop(self):
        import subprocess
        self.stopped = True
        subprocess.run(["pkill", "-TERM", "-f", f"boardwave.fdtd {self.folder}"], check=False) if sys.platform != "win32" else None
        self.statusBar().showMessage("Stopping…")

    def _end(self):
        self.live.stop()
        self.worker.wait()
        self.worker = None
        self.run_btn.setEnabled(True); self.stop_btn.hide(); self.progress.hide()

    def _failed(self, msg):
        self._end()
        if getattr(self, "stopped", False):
            self.stopped = False
            self.statusBar().showMessage("Stopped")
            self._draw_map()
            return
        self.statusBar().showMessage("The run did not finish")
        W.QMessageBox.warning(self, self.current.name, msg)

    def _done(self, res):
        self._end()
        self.stopped = False
        self.show_result(res)
        self.statusBar().showMessage(f"{res.name} finished")

    def _say(self, line):
        if "Timestep" in line or "BOARDWAVE" in line:
            self.statusBar().showMessage(line.replace("BOARDWAVE ", "openEMS: ").strip())

    def _live(self):
        """Shows the newest time step openEMS has written while it is still running."""
        files = sorted(self.folder.glob("**/Et_*.vtr"), key=lambda p: p.stat().st_mtime)[:-1]
        if not files:
            return
        try:
            x, y, v = read_frame(files[-1])
        except Exception:
            return                      # still being written
        ez = v[..., int(np.argmax(abs(v).max((0, 1))))]
        st = self.live_state
        if st is None or st["shape"] != ez.shape or st["dir"] != files[-1].parent:
            st = self.live_state = {"shape": ez.shape, "dir": files[-1].parent, "top": 0.0}
        st["top"] = max(st["top"], float(abs(ez).max()))
        if st["top"] <= 0:
            return
        h = self.board.thickness if self.board and self.current.needs_board else 1.6
        m = FieldMovie(f"Live from openEMS, step {files[-1].stem.split('_')[-1].lstrip('0') or 0}", "V/m", x, y, h,
                       np.stack([ez, np.where(np.arange(ez.size).reshape(ez.shape) < ez.size // 50, st["top"], 0)]), np.zeros(2))
        self._paint(m, animate=False, keep_view=True)

    # ---- results -------------------------------------------------------
    def _clear_plots(self):
        while self.plots.count():
            w = self.plots.widget(0)
            self.plots.removeTab(0); w.deleteLater()

    def show_result(self, res):
        self.result = res
        self._clear(self.info)
        self._text(res.name, "title")
        g = W.QGridLayout(); g.setHorizontalSpacing(12); g.setVerticalSpacing(6); g.setColumnStretch(1, 1)
        for i, (k, v) in enumerate(res.summary):
            a, b = W.QLabel(k), W.QLabel(v)
            a.setObjectName("soft"); a.setWordWrap(True); b.setWordWrap(True)
            b.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            g.addWidget(a, i, 0, QtCore.Qt.AlignTop); g.addWidget(b, i, 1, QtCore.Qt.AlignTop)
        self.info.addLayout(g)
        for n in res.warnings:
            self._text(n, "warn")
        if res.table:
            self._table(*res.table)
        self.info.addStretch()
        self._clear_plots()
        for p in res.plots:
            c = Canvas()
            if p.title == "Radiation pattern":
                draw.polar(c.figure, res)
            else:
                draw.line_plot(c.figure.add_subplot(), p)
                self._readout(c, p)
            self.plots.addTab(c, p.title)
        self.plots.setVisible(self.plots.count() > 0)
        self.map_box.blockSignals(True)
        self.map_box.clear()
        self.maps = list(res.maps)
        self.map_box.addItems([m.title for m in self.maps] or ["Board (this analysis gives plots only)"])
        self.map_box.blockSignals(False)
        self._draw_map(reset="antenna" in res.data)
        self._enable()

    def _readout(self, canvas, p):
        ax = canvas.figure.axes[0]
        line = ax.axvline(p.series[0][1][0], color="#9c9c9c", lw=0.8, visible=False)
        tip = ax.annotate("", (0, 1), xycoords="axes fraction", xytext=(8, -6), textcoords="offset points", va="top",
                          color="#efefef", size=8.5, bbox=dict(boxstyle="round", fc="#26282b", ec="#474747"), visible=False)

        def move(e):
            if e.inaxes is not ax:
                if line.get_visible():
                    line.set_visible(False); tip.set_visible(False); canvas.draw_idle()
                return
            line.set_xdata([e.xdata, e.xdata]); line.set_visible(True)
            rows = [f"{p.xlabel}: {e.xdata:.4g}"]
            for label, x, y in p.series:
                k = int(np.argmin(abs(np.asarray(x, float) - e.xdata)))
                rows.append(f"{label}: {np.asarray(y, float)[k]:.4g}")
            tip.set_text("\n".join(rows)); tip.set_visible(True)
            canvas.draw_idle()
        canvas.mpl_connect("motion_notify_event", move)

    def _layers(self):
        k = self.layer_box.currentIndex()
        return None if k <= 0 else [self.layer_box.currentText()]

    def _draw_map(self, *_, reset=False):
        if self.board is None and self.result is None:
            return
        maps = getattr(self, "maps", []) if self.result else []
        k = self.map_box.currentIndex()
        m = maps[k] if 0 <= k < len(maps) else None
        if isinstance(m, Section):          # a vertical cut has no place on the 3D board
            self._paint(None, reset=reset)
            self.flat.figure.clear()
            draw.section(self.flat.figure.add_subplot(), m)
            self.flat.draw_idle()
            self.views.setCurrentIndex(1)
            return
        self._paint(m, reset=reset)

    def _paint(self, m, animate=True, keep_view=False, reset=False):
        self.timer.stop()
        ant = self.result.data.get("antenna") if self.result and not (self.worker and self.current.needs_board) else None
        if self.worker and not self.current.needs_board:
            ant = "live"
        fig = self.flat.figure
        fig.clear()
        ax = fig.add_subplot()
        if ant == "live":
            draw.style(ax, draw.THEMES["dark"]); ax.set_aspect("equal"); ax.set_xlabel("x (mm)"); ax.set_ylabel("y (mm)")
            if m is not None:
                ax.set_xlim(m.x[0], m.x[-1]); ax.set_ylim(m.y[0], m.y[-1])
        elif ant is not None:
            draw.antenna_base(ax, ant)
        elif self.board:
            draw.board_base(ax, self.board, self._layers(), alpha=0.35 if m is not None else 0.85, cache=self.cache)
        if isinstance(m, FieldMovie) and ant is None and self.board:       # go close to the simulated area
            pad = 2.0
            ax.set_xlim(m.x[0] - pad, m.x[-1] + pad); ax.set_ylim(m.y[0] - pad, m.y[-1] + pad)
        self.step2 = draw.overlay(ax, m) if m is not None else None
        self.flat.draw_idle()
        cam = None if reset else self.pl.camera_position
        if not keep_view or not getattr(self, "_live_scene", False):
            self.pl.clear()
            if ant not in (None, "live"):
                scene.add_scene(self.pl, None, antenna=ant)
            elif self.board and ant is None:
                scene.add_scene(self.pl, self.board, self._layers(), parts=m is None or not isinstance(m, FieldMovie))
        self._live_scene = keep_view
        top = ant.h if ant not in (None, "live") else self.board.thickness if self.board else 1.6
        self.step3 = scene.add_overlay(self.pl, m, top=top) if m is not None else None
        if reset and ant not in (None, "live"):
            scene.camera(self.pl, ant.board)
        elif cam is not None:
            self.pl.camera_position = cam
        self.pl.render()
        times = getattr(m, "times", None) if m is not None and animate else None
        self.nframes = len(times) if times is not None else 0
        self.play.setVisible(self.nframes > 1); self.slider.setVisible(self.nframes > 1)
        if self.nframes > 1:
            self.slider.blockSignals(True); self.slider.setRange(0, self.nframes - 1); self.slider.setValue(0); self.slider.blockSignals(False)
            self.play.setText("Pause"); self.timer.start(70)

    def _tick(self):
        if self.nframes:
            self.slider.setValue((self.slider.value() + 1) % self.nframes)

    def _toggle(self):
        if self.timer.isActive():
            self.timer.stop(); self.play.setText("Play")
        else:
            self.timer.start(70); self.play.setText("Pause")

    def _frame(self, k):
        if self.views.currentIndex() == 0 and self.step3:
            self.step3(k); self.pl.render()
        elif self.step2:
            self.step2(k); self.flat.draw_idle()

    # ---- 2D view -------------------------------------------------------
    def _click(self, e):
        if e.inaxes is None or not self.board or e.button != 1 or not self.current.needs_board:
            return
        if self.result and self.maps and isinstance(self.maps[self.map_box.currentIndex()], Section):
            return
        from shapely.geometry import Point
        p = Point(e.xdata, e.ydata)
        layers = self._layers()
        near = [(t.line.distance(p) - t.width / 2, t.net) for t in self.board.tracks if t.net and (not layers or t.layer in layers)]
        d, net = min(near, default=(9, ""))
        if d > 0.8:
            return
        w = self.inputs.get("net")
        self.statusBar().showMessage(f"{net}, {self.board.net_length.get(net, 0):.1f} mm of track")
        if isinstance(w, W.QComboBox):
            w.setCurrentText(net)

    def _zoom(self, e):
        if e.inaxes is None:
            return
        k = 0.8 if e.button == "up" else 1.25
        ax = e.inaxes
        ax.set_xlim(*(e.xdata + (v - e.xdata) * k for v in ax.get_xlim()))
        ax.set_ylim(*(e.ydata + (v - e.ydata) * k for v in ax.get_ylim()))
        self.flat.draw_idle()

    # ---- saving --------------------------------------------------------
    def _saved(self, what, fn):
        QtGui.QGuiApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            out = fn()
            self.statusBar().showMessage(f"{what} saved: {out}")
        except (RuntimeError, OSError, ValueError) as e:
            QtGui.QGuiApplication.restoreOverrideCursor()
            W.QMessageBox.warning(self, what, str(e))
            return
        QtGui.QGuiApplication.restoreOverrideCursor()

    def save_results(self):
        d = W.QFileDialog.getExistingDirectory(self, "Folder for images and CSV data")
        if d:
            self._saved("Results", lambda: (draw.save_result(self.result, self.board, d), d)[1])

    def save_movie(self):
        f, _ = W.QFileDialog.getSaveFileName(self, "Save movie", "wave.gif", "Animated GIF (*.gif)")
        if f:
            k = max(self.map_box.currentIndex(), 0)
            m = self.maps[k] if getattr(self.maps[k], "times", None) is not None else next(
                q for q in self.maps if getattr(q, "times", None) is not None)
            self._saved("Movie", lambda: (draw.save_movie(m, self.board, f, antenna=self.result.data.get("antenna")), f)[1])

    def save_footprint(self):
        from .antenna import footprint
        a = self.result.data["antenna"]
        f, _ = W.QFileDialog.getSaveFileName(self, "Save footprint", f"{a.kind.replace(' ', '')}.kicad_mod", "KiCad footprint (*.kicad_mod)")
        if f:
            self._saved("Footprint", lambda: (Path(f).write_text(footprint(a)), f)[1])

    def export_blender(self):
        d = W.QFileDialog.getExistingDirectory(self, "Folder for the Blender export")
        if d:
            m = self.maps[self.map_box.currentIndex()] if self.result and self.maps and "antenna" not in self.result.data else None
            m = None if isinstance(m, Section) else m
            self._saved("Blender export", lambda: scene.export_blender(self.board, d, m, self.slider.value()))

    def export_step(self):
        f, _ = W.QFileDialog.getSaveFileName(self, "Save STEP", Path(self.board.path).stem + ".step", "STEP (*.step)")
        if f:
            self._saved("STEP file", lambda: scene.export_step(self.board, f))

    def closeEvent(self, e):
        if self.worker:
            self.stop()
            self.worker.wait(5000)
        self.pl.close()
        import shutil
        shutil.rmtree(self.work, ignore_errors=True)
        super().closeEvent(e)


def start(board=None):
    app = W.QApplication.instance() or W.QApplication(sys.argv[:1])
    app.setApplicationName("BoardWave")
    app.setStyle("Fusion"); app.setStyleSheet(QSS)
    icon = Path(__file__).with_name("icon.svg")
    if icon.exists():
        app.setWindowIcon(QtGui.QIcon(str(icon)))
    w = Main()
    w.show()
    if board:
        w.open_board(board)
    return app.exec()
