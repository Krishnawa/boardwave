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

from . import __version__, draw, live, pick, scene
from .analyses import ALL, BY_KEY, Context, defaults, pad_default
from .board import load_board
from .dialogs import BlenderDialog, PartData, Task
from .fdtd import movie_files, read_frame
from .learn import FILES, LearnWindow, values_for
from .result import FieldMovie, Section, SliceMap, frame_count, frame_label

QSS = """
* { font-size: 13px; }
QWidget { background: #202123; color: #efefef; }
QMainWindow::separator, QSplitter::handle { background: #2c2d30; width: 5px; height: 5px; }
QToolBar { background: #191919; border: none; padding: 5px; spacing: 6px; }
QToolButton { padding: 6px 11px; border-radius: 6px; }
QToolButton:hover { background: #303236; }
QToolButton:checked { background: #1b64be; }
QToolButton#pick { padding: 4px; border: 1px solid #3c3f44; background: #303236; }
QToolButton#pick:checked { background: #1b64be; border-color: #338ced; }
QTreeWidget { background: #191919; border: 1px solid transparent; }
QTreeWidget::item { padding: 3px 0; }
QTreeWidget::item:selected { background: #1b4a86; color: #ffffff; }
QCheckBox::indicator, QRadioButton::indicator, QTreeView::indicator { width: 13px; height: 13px; border: 1px solid #7a7d82; background: #2b2d31; border-radius: 3px; }
QRadioButton::indicator { border-radius: 7px; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked { background: #338ced; border-color: #8cc0f5; }
QCheckBox:focus, QRadioButton:focus { color: #8cc0f5; }
QGroupBox { border: 1px solid #3c3f44; border-radius: 6px; margin-top: 10px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; color: #a8a8a8; }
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
QListWidget::item { padding: 4px 12px; }
QListWidget::item:selected { background: #1b4a86; color: #ffffff; }
QListWidget::item:disabled { color: #9c9c9c; padding-top: 8px; }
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


def pick_icon():
    """An eyedropper, drawn here so it follows the screen's scaling."""
    out = QtGui.QIcon()
    for size in (16, 32, 48):
        pm = QtGui.QPixmap(size, size); pm.fill(QtCore.Qt.transparent)
        q = QtGui.QPainter(pm); q.setRenderHint(QtGui.QPainter.Antialiasing); q.scale(size / 16, size / 16)
        q.translate(8, 8); q.rotate(45); q.translate(-8, -8)
        ink = QtGui.QColor("#efefef")
        q.setPen(QtCore.Qt.NoPen); q.setBrush(ink)
        q.drawRoundedRect(QtCore.QRectF(6, -1.5, 4, 5.5), 1.6, 1.6)
        q.drawRoundedRect(QtCore.QRectF(4, 4, 8, 1.8), 0.7, 0.7)
        q.setPen(QtGui.QPen(ink, 1.1)); q.setBrush(QtCore.Qt.NoBrush)
        q.drawPolyline([QtCore.QPointF(6.2, 5.8), QtCore.QPointF(6.2, 13), QtCore.QPointF(8, 16.5), QtCore.QPointF(9.8, 13), QtCore.QPointF(9.8, 5.8)])
        q.end()
        out.addPixmap(pm)
    return out


class SizeSlider(W.QWidget):
    """A slider with a number beside it. text() is 0 until the size differs from the one on the board."""
    moved = QtCore.Signal()

    def __init__(self, label):
        super().__init__()
        lay = W.QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        self.bar = W.QSlider(QtCore.Qt.Horizontal); self.bar.setRange(0, 1000); self.bar.setAccessibleName(label)
        self.box = W.QDoubleSpinBox(); self.box.setDecimals(3); self.box.setSingleStep(0.01); self.box.setAccessibleName(label)
        self.box.setButtonSymbols(W.QAbstractSpinBox.NoButtons); self.box.setMaximumWidth(68)
        lay.addWidget(self.bar, 1); lay.addWidget(self.box)
        self.drawn, self.lo, self.hi, self.none = 0.0, 0.05, 1.0, ""
        self.bar.valueChanged.connect(self._bar); self.box.valueChanged.connect(self._box)
        self.setEnabled(False)

    def set_drawn(self, drawn, lo, hi, none=""):
        """none: the text for a size the board doesn't have, such as the gap when there is no copper beside the trace."""
        self.drawn, self.lo, self.hi, self.none = drawn, lo, max(hi, lo * 2), none
        for w in (self.bar, self.box):
            w.blockSignals(True)
        self.box.setRange(0 if none else lo, self.hi); self.box.setSpecialValueText(none)
        self.box.setValue(drawn); self.bar.setValue(self._place(drawn))
        for w in (self.bar, self.box):
            w.blockSignals(False)
        self.setEnabled(True)

    def _place(self, v):            # equal steps in ratio, so thin traces are as easy to set as wide ones
        return round(1000 * np.log(max(v, self.lo) / self.lo) / np.log(self.hi / self.lo)) if v > 0 else 1000

    def _bar(self, k):
        self.box.setValue(0 if self.none and k >= 1000 else self.lo * (self.hi / self.lo) ** (k / 1000))

    def _box(self, v):
        self.bar.blockSignals(True); self.bar.setValue(self._place(v)); self.bar.blockSignals(False)
        self.moved.emit()

    def text(self):
        v = self.box.value()
        return "0" if abs(v - self.drawn) < 6e-4 else str(v if v > 0 else 99.0)      # 99 mm away is the same as no copper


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
        self.board.stackup_edited = True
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
        self.near = None            # the step a close-up of the field cut is at
        self.picking = None         # the field that waits for a click on the board
        self.job = None             # an export that is running
        self.lessons = None         # the Learn window, once it has been opened
        self.press, self.shown, self.home = None, None, None
        self.moved = False          # the user has turned or zoomed the 3D view
        self.cursors = []
        self.inputs, self.droppers, self.dropper = {}, {}, pick_icon()
        self.work = Path(tempfile.mkdtemp(prefix="boardwave-"))
        self._toolbar(); self._left(); self._center(); self._right()
        split = W.QSplitter()
        for w, s in ((self.left, 0), (self.center, 1), (self.right, 0)):
            split.addWidget(w); split.setStretchFactor(split.count() - 1, s)
        split.setSizes([350, 870, 340])
        self.pages = W.QStackedWidget(); self.pages.addWidget(split)
        self.calc = None            # the Calculators section, made when it is first opened
        self.setCentralWidget(self.pages)
        self.progress = W.QProgressBar(); self.progress.setMaximumWidth(220); self.progress.setTextVisible(False)
        self.statusBar().addPermanentWidget(self.progress); self.progress.hide()
        self.timer = QtCore.QTimer(self); self.timer.timeout.connect(self._tick)
        self.live = QtCore.QTimer(self); self.live.timeout.connect(self._live)
        self.trying = QtCore.QTimer(self); self.trying.setSingleShot(True); self.trying.timeout.connect(self._try_sizes)
        esc = QtGui.QShortcut(QtCore.Qt.Key_Escape, self); esc.activated.connect(lambda: self._pick_mode(None))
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
        self.a_parts = act("Part data", "Part types, currents, ratings and what is missing", self.edit_parts)
        bar.addSeparator()
        self.a_calc = act("Calculators", "Impedance, delay, vias, capacitors, antennas and more, without a board (Ctrl+K)", lambda: None, "Ctrl+K")
        self.a_calc.setCheckable(True); self.a_calc.toggled.connect(self.show_calculators)
        bar.addSeparator()
        self.a_fit = act("Fit", "Centre the board and fit it in the window (F)", self.fit, "F")
        bar.addSeparator()
        self.a_save = act("Save results", "All images and CSV data (Ctrl+S)", self.save_results, "Ctrl+S")
        self.a_movie = act("Save movie", "Animated GIF of the moving wave", self.save_movie)
        self.a_foot = act("Save footprint", "Antenna as a KiCad footprint", self.save_footprint)
        bar.addSeparator()
        self.a_blend = act("Export to Blender", "Animated board and field for Blender, with videos if you like", self.export_blender)
        self.a_step = act("Export to FreeCAD", "STEP file of the board", self.export_step)
        bar.addSeparator()
        act("Learn", "Short EMI and EMC lessons, with experiments that fill in the tools for you", self.open_learn)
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
        self.menu.setMinimumHeight(150)
        self.menu.setMaximumHeight(sum(self.menu.sizeHintForRow(i) for i in range(self.menu.count())) + 8)
        self.menu.currentItemChanged.connect(self._pick)
        lay.addWidget(self.menu, 5)
        self.about = W.QLabel(); self.about.setWordWrap(True); self.about.setObjectName("soft")
        self.about.setContentsMargins(12, 0, 12, 0)
        lay.addWidget(self.about)
        area = W.QScrollArea(); area.setWidgetResizable(True); area.setFrameShape(W.QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.form_host = W.QWidget(); area.setWidget(self.form_host)
        self.form = W.QFormLayout(self.form_host)
        self.form.setContentsMargins(12, 4, 12, 4)
        self.form.setRowWrapPolicy(W.QFormLayout.WrapLongRows)
        self.form.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        lay.addWidget(area, 4)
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
        self.pl.installEventFilter(self)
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
        self.at = W.QLabel(); self.at.setMinimumWidth(130)
        row.addWidget(self.play); row.addWidget(self.slider, 1); row.addWidget(self.at)
        lay.addLayout(row)
        self.play.hide(); self.slider.hide(); self.at.hide()
        self.views.currentChanged.connect(lambda _: self._frame(self.slider.value()) if self.nframes > 1 else None)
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
        for a in (self.a_reload, self.a_stack, self.a_parts, self.a_step):
            a.setEnabled(b)
        self.a_fit.setEnabled(b or r)
        self.a_blend.setEnabled((b or r and "antenna" in self.result.data) and self.job is None)
        self.a_save.setEnabled(r)
        self.a_movie.setEnabled(r and any(self._plays(m) for m in self.result.maps))
        self.a_foot.setEnabled(r and "antenna" in self.result.data)
        if self.a_calc.isChecked():
            for a in (self.a_reload, self.a_stack, self.a_parts, self.a_step, self.a_blend, self.a_movie, self.a_foot):
                a.setEnabled(False)
            self.a_fit.setEnabled(True); self.a_save.setEnabled(True)

    def show_calculators(self, on):
        if on and self.calc is None:
            from .calcwindow import Calculators
            self.calc = Calculators(self.statusBar().showMessage, self.board)
            self.pages.addWidget(self.calc)
        if on:
            self._pick_mode(None)
            if self.timer.isActive():
                self._toggle()              # the moving picture waits
            self.calc.set_board(self.board)
        self.a_calc.setText("Back to the board" if on else "Calculators")
        self.pages.setCurrentIndex(int(on))
        self._enable()

    @staticmethod
    def _plays(m):
        return frame_count(m) > 1 and not isinstance(m, SliceMap)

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

    def open_board(self, path, original=None):
        """original: the project's own file, when path is the copy that KiCad's button made."""
        QtGui.QGuiApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            board = load_board(path)
            if original and Path(original).is_file():
                board.path, board.file = str(original), str(path)
            self.board = board
            self.a_calc.setChecked(False)
        except (ValueError, OSError, TypeError, IndexError) as e:
            QtGui.QGuiApplication.restoreOverrideCursor()
            W.QMessageBox.warning(self, "Open board", f"Could not read {Path(path).name}.\n\n{e}")
            return
        self.result, self.cache, self.values = None, {}, {}
        self._pick_mode(None)
        self.setWindowTitle(f"{Path(path).name} - BoardWave {__version__}")
        self.layer_box.blockSignals(True)
        self.layer_box.clear(); self.layer_box.addItem("All layers")
        self.layer_box.addItems([c.name for c in self.board.copper])
        self.layer_box.blockSignals(False)
        self._clear_plots()
        self.map_box.clear(); self.map_box.addItem("Board")
        self._board_info(); self._pick(self.menu.currentItem()); self._draw_map(); self._enable()
        self.fit()
        QtCore.QTimer.singleShot(50, self.fit)       # the first picture is wrong on scaled screens until the view has its size
        QtGui.QGuiApplication.restoreOverrideCursor()
        self.statusBar().showMessage(f"Opened {self.board.path}")

    def reload(self):
        self.open_board(self.board.path)

    def edit_stackup(self):
        if StackupDialog(self.board, self).exec():
            self._forget("Stackup changed. Run the analysis again to use it.")

    def edit_parts(self):
        if PartData(self.board, self).exec():
            self._forget("Part data updated. Run the analysis again to use it.")

    def _forget(self, text):
        self.result, self.cache = None, {}
        self.map_box.clear(); self.map_box.addItem("Board"); self._clear_plots(); self._board_info(); self._draw_map(); self._enable()
        if self.current.key == "live":
            self._sizes()
        self.statusBar().showMessage(text)

    # ---- forms ---------------------------------------------------------
    def _pick(self, item, *_):
        if item is None or not item.data(QtCore.Qt.UserRole):
            return
        a = self.current = BY_KEY[item.data(QtCore.Qt.UserRole)]
        self.about.setText(a.about)
        vals = self.values.get(a.key) or defaults(a, self.board)
        self._pick_mode(None)
        while self.form.rowCount():
            self.form.removeRow(0)
        self.inputs, self.droppers = {}, {}
        for f in a.fields:
            if a.key == "live" and f.key in ("width", "gap", "height"):
                w = SizeSlider(f.label)
                w.moved.connect(lambda: self.trying.start(90))
            elif f.kind in ("net", "pad", "anypad", "layer", "choice", "component"):
                w = W.QComboBox(); w.setEditable(f.kind in ("net", "anypad"))
                w.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon); w.setMinimumContentsLength(5)
                w.addItems(self._choices(f, vals))
                if w.isEditable():
                    w.completer().setFilterMode(QtCore.Qt.MatchContains)
                    w.completer().setCompletionMode(W.QCompleter.PopupCompletion)
                shown = vals.get(f.key, "") or (f.choices[0] if f.choices else "")
                w.setCurrentText(str(shown))
                if f.kind == "net":
                    w.currentTextChanged.connect(lambda _, k=f.key: self._net_changed(k))
                elif a.key == "live" and f.kind == "pad":
                    w.currentTextChanged.connect(lambda _: self._sizes())
            else:
                v = vals.get(f.key, "")
                w = W.QLineEdit(f"{v:g}" if isinstance(v, float) or isinstance(v, int) else str(v))
            w.setMinimumWidth(70)
            w.setToolTip(f.tip)
            w.setAccessibleName(f.label)
            self.inputs[f.key] = w
            line = w
            if f.kind in ("net", "pad", "anypad", "component", "place"):
                line = W.QWidget(); row = W.QHBoxLayout(line); row.setContentsMargins(0, 0, 0, 0); row.setSpacing(4)
                b = W.QToolButton(); b.setObjectName("pick"); b.setIcon(self.dropper); b.setCheckable(True)
                what = {"net": "a trace or pad", "component": "a part", "place": "a place"}.get(f.kind, "a pad")
                b.setToolTip(f"Pick on the board: press this, then click {what}. Esc cancels")
                b.setAccessibleName(f"Pick {f.label} on the board")
                b.setEnabled(self.board is not None)
                b.clicked.connect(lambda on, f=f: self._pick_mode(f if on else None))
                self.droppers[f.key] = b
                row.addWidget(w, 1); row.addWidget(b)
            self.form.addRow(f"{f.label} ({f.unit})" if f.unit else f.label, line)
        if a.key == "live":
            b = W.QPushButton("Back to the board's sizes"); b.clicked.connect(self._sizes_back)
            self.form.addRow("", b)
            self._sizes()
        self.run_btn.setEnabled(self.worker is None and (self.board is not None or not a.needs_board))

    # ---- picking on the board ------------------------------------------
    def _pick_mode(self, f):
        """Waits for a click on the board that fills field f. None ends it."""
        self.picking = f
        for k, b in self.droppers.items():
            b.setChecked(f is not None and k == f.key)
        for w in (self.pl, self.flat):
            w.setCursor(QtCore.Qt.CrossCursor) if f else w.unsetCursor()
        if f:
            what = {"net": "a trace or a pad", "component": "a part", "place": "each place you want. Press the button again when you are done"}.get(f.kind, "a pad")
            self.statusBar().showMessage(f"{f.label}: click {what}")
            if self.result and self.maps and isinstance(self.maps[max(self.map_box.currentIndex(), 0)], (Section, SliceMap)):
                self.views.setCurrentIndex(0)       # these show a cut in the 2D view, not the board

    def _picked(self, x, y, side="F.Cu"):
        """A click on the board, at board coordinates."""
        if not self.board or not self.current.needs_board or self.worker:
            return
        hit, f, say = pick.at(self.board, x, y, side, self._layers()), self.picking, self.statusBar().showMessage
        if f is None:
            if hit.net and hit.net not in self.board.plane_nets or hit.pad:
                name = f"{hit.pad.name}, " if hit.pad else ""
                say(f"{name}{hit.net or 'no net'}, {self.board.net_length.get(hit.net, 0):.1f} mm of track")
                w = self.inputs.get("net")
                if isinstance(w, W.QComboBox) and hit.net:
                    w.setCurrentText(hit.net)
            return
        w = self.inputs[f.key]
        if f.kind == "place":
            w.setText(" ".join(filter(None, [w.text().strip(), f"{x:.2f},{-y:.2f}"])))
            say(f"Added a place at {x:.2f}, {-y:.2f} mm. Click the next one, or press the button again to finish")
            return
        if f.kind == "net":
            got = hit.net
            missing = "There is no copper with a net there. Click a trace or a pad"
        elif f.kind == "component":
            got = hit.part.ref if hit.part and w.findText(hit.part.ref) >= 0 else ""
            missing = "There is no part with pads there. Click the middle of a part"
        else:
            got = hit.pad.name if hit.pad else ""
            missing = f"There is no pad there. {f.label} needs a pad, so click one"
            if hit.pad and f.kind == "pad":
                if not hit.pad.net:
                    got, missing = "", f"{hit.pad.name} is not connected to a net. Click another pad"
                elif hit.pad.net != self.inputs[f.of].currentText():
                    self.inputs[f.of].setCurrentText(hit.pad.net)       # the net follows the pad
        if not got:
            say(missing)
            return
        w.setCurrentText(got)
        self._pick_mode(None)
        say(f"{f.label}: {got}" + (f", net {hit.net}" if f.kind != "net" and hit.net and f.kind != "component" else ""))

    # ---- live sizes ----------------------------------------------------
    def _sizes(self):
        """Puts the sliders on the sizes the chosen trace has on the board."""
        if self.current.key != "live" or "height" not in self.inputs:
            return
        self.trying.stop()
        q = {k: self.inputs[k] for k in ("net", "start", "end", "width", "gap", "height")}
        try:
            wd, gap, h, layer = live.as_drawn(self.board, q["net"].currentText(), q["start"].currentText() or None, q["end"].currentText() or None)
        except (ValueError, KeyError, AttributeError):
            for k in ("width", "gap", "height"):
                q[k].setEnabled(False)
            return
        q["width"].set_drawn(wd, max(0.05, wd / 5), wd * 5)
        q["gap"].set_drawn(gap, 0.05, max(3.0, gap * 2), "none")
        q["height"].set_drawn(h, max(0.03, h / 5), h * 5)

    def _sizes_back(self):
        self._sizes()
        self._try_sizes()

    def _try_sizes(self):
        """A slider moved: works the trace out again and changes the pictures in place."""
        if self.current.key != "live" or not self.board or self.worker:
            return
        try:
            v = self.read_form()
            res = self.current.run(self.board, v, Context(self.work))
        except (ValueError, KeyError, RuntimeError) as e:
            self.statusBar().showMessage(str(e.args[0] if e.args else e))
            return
        self.values[self.current.key] = v
        before = self.result
        same = before is not None and [m.title for m in before.maps] == [m.title for m in res.maps]
        self.show_result(res, again=same)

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
        if f.kind == "anypad":
            return f.choices + list(dict.fromkeys(p.name for p in b.pads if p.net))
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
        self._sizes()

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
            elif f.kind == "anypad":
                if f.choices and v in (*f.choices, ""):
                    v = ""
                elif not any(p.name == v for p in self.board.pads):
                    raise ValueError(f"There is no pad called '{v}' on this board. Write it as part.pad, for example J1.1")
            out[f.key] = v
        return out

    # ---- lessons -------------------------------------------------------
    def open_learn(self):
        if self.lessons is None:
            self.lessons = LearnWindow(self)
        self.lessons.show(); self.lessons.raise_(); self.lessons.activateWindow()

    def set_up(self, t, run=False):
        """Fills in one experiment of a lesson, on the lesson's own board."""
        if self.worker:
            self.statusBar().showMessage("Wait until this run has finished, then try again")
            return
        a, f = BY_KEY[t.tool], FILES / f"{t.board}.kicad_pcb"
        if a.needs_board and (self.board is None or Path(self.board.path) != f):
            self.open_board(str(f))
            if self.board is None or Path(self.board.path) != f:
                return
        self.values[a.key] = values_for(t, a, self.board)
        item = self.menu.item(self.row_of[a.key])
        if self.menu.currentItem() is item:
            self._pick(item)
        else:
            self.menu.setCurrentItem(item)
        if run:
            self.run()
        else:
            self.statusBar().showMessage(f"{a.name} is filled in. Press Run")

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
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "stop").touch()                      # for work made of many short runs
        subprocess.run(["pkill", "-TERM", "-f", f"(boardwave.fdtd|kisi.mjs [a-z]+) {self.folder}"], check=False) if sys.platform != "win32" else None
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
        elif line.startswith("KISI "):
            self.statusBar().showMessage(line[5:])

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

    def show_result(self, res, again=False):
        """again: the same tool with other sizes. Keeps the view, the tab and the step that are open."""
        tab, shown, step, wide = self.plots.currentIndex(), self.map_box.currentIndex(), self.slider.value(), self.nframes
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
        if res.files:
            names = list(res.files)
            self._text(f"Save results also stores {', '.join(names[:3])}{f' and {len(names) - 3} more files' if len(names) > 3 else ''}.", "soft")
        for n in res.warnings:
            self._text(n, "warn")
        if res.table:
            self._table(*res.table)
        self.info.addStretch()
        self._clear_plots()
        self.cursors = []
        for p in res.plots:
            c = Canvas()
            if p.title == "Radiation pattern":
                draw.polar(c.figure, res)
                self.cursors.append(None)
            else:
                draw.line_plot(c.figure.add_subplot(), p)
                if not p.thin:
                    self._readout(c, p)
                self.cursors.append((c, c.figure.axes[0].axvline(np.asarray(p.series[0][1])[0], color="#efefef", lw=1.2, alpha=0.8, visible=False)))
            self.plots.addTab(c, p.title)
        self.plots.setVisible(self.plots.count() > 0)
        self.map_box.blockSignals(True)
        self.map_box.clear()
        self.maps = list(res.maps)
        self.map_box.addItems([m.title for m in self.maps] or ["Board (this analysis gives plots only)"])
        if again:
            self.map_box.setCurrentIndex(shown); self.plots.setCurrentIndex(tab)
        self.map_box.blockSignals(False)
        self._draw_map(reset="antenna" in res.data, again=again)
        if again and self.nframes == wide:
            self.slider.setValue(step)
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

    def _draw_map(self, *_, reset=False, again=False):
        if self.board is None and self.result is None:
            return
        maps = getattr(self, "maps", []) if self.result else []
        k = self.map_box.currentIndex()
        m = maps[k] if 0 <= k < len(maps) else None
        if isinstance(m, Section):          # a vertical cut has no place on the 3D board
            self._paint(None, reset=reset)
            self._cut(m)
            self.views.setCurrentIndex(1)
            return
        self._paint(m, reset=reset, again=again)

    def _cut(self, s):
        self.flat.figure.clear()
        draw.section(self.flat.figure.add_subplot(), s)
        self.flat.draw_idle()

    def _paint(self, m, animate=True, keep_view=False, reset=False, again=False):
        self.timer.stop()
        ant = self.result.data.get("antenna") if self.result and not (self.worker and self.current.needs_board) else None
        if self.worker and not self.current.needs_board:
            ant = "live"
        fig = self.flat.figure
        old = (fig.axes[0].get_xlim(), fig.axes[0].get_ylim()) if again and fig.axes and not isinstance(m, SliceMap) else None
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
        self.step2, self.cut2 = None, None
        if isinstance(m, SliceMap):
            self.step2 = lambda k: self._slice(m, k)
        elif m is not None:
            self.step2 = draw.overlay(ax, m)
        self.home = None if isinstance(m, SliceMap) else (ax.get_xlim(), ax.get_ylim())
        if old:
            ax.set_xlim(*old[0]); ax.set_ylim(*old[1])
        self.flat.draw_idle()
        cam = None if reset else self.pl.camera_position
        if again:
            for name in ("result", "marks", "unit", *(f"cut{i}" for i in range(400))):
                if name in self.pl.actors:
                    self.pl.remove_actor(name, render=False)
        elif not keep_view or not getattr(self, "_live_scene", False):
            self.pl.clear()
            if ant not in (None, "live"):
                scene.add_scene(self.pl, None, antenna=ant)
            elif self.board and ant is None:
                scene.add_scene(self.pl, self.board, self._layers(), parts=m is None or not isinstance(m, FieldMovie), cache=self.cache)
        self._live_scene = keep_view
        top = ant.h if ant not in (None, "live") else self.board.thickness if self.board else 1.6
        begin = m.start if isinstance(m, SliceMap) else 0
        self.step3 = scene.add_overlay(self.pl, m, frame=begin, top=top) if m is not None else None
        if reset and ant not in (None, "live"):
            self.fit()
        elif cam is not None:
            self.pl.camera_position = cam
        if isinstance(m, SliceMap):
            if not again:
                scene.cut_camera(self.pl, m, begin, top)
                self.near = begin
        elif self.near is not None:         # back from the close-up
            self.near = None
            self.fit()
        self.pl.render()
        self.shown = m
        self.nframes = frame_count(m) if m is not None and animate else 0
        for w in (self.play, self.slider, self.at):
            w.setVisible(self.nframes > 1)
        for c in self.cursors:
            if c:
                c[1].set_visible(False)
        if self.nframes > 1:
            self.slider.blockSignals(True); self.slider.setRange(0, self.nframes - 1); self.slider.setValue(begin); self.slider.blockSignals(False)
            cut = isinstance(m, SliceMap)       # a cut waits for the slider, everything else plays
            self.play.setText("Play" if cut else "Pause")
            if not cut:
                self.timer.start(max(70, min(400, 4000 // self.nframes)))
            self._frame(begin)

    def _slice(self, m, k):
        if self.cut2 != m.which[k]:             # equal cuts are drawn once
            self.cut2 = m.which[k]
            self._cut(m.sections[self.cut2])
        ax = self.flat.figure.axes[0]
        ax.set_title(f"{m.title}, {m.labels[k]}", loc="left", color="#efefef", size=10.5, weight="bold")

    def _tick(self):
        if self.nframes:
            self.slider.setValue((self.slider.value() + 1) % self.nframes)

    def _toggle(self):
        if self.timer.isActive():
            self.timer.stop(); self.play.setText("Play")
        else:
            self.timer.start(max(70, min(400, 4000 // max(self.nframes, 1)))); self.play.setText("Pause")

    def _frame(self, k):
        if self.near is not None and isinstance(self.shown, SliceMap):      # the close-up travels along the trace
            scene.shift_camera(self.pl, scene.cut_centre(self.shown, k) - scene.cut_centre(self.shown, self.near))
            self.near = k
        if self.views.currentIndex() == 0 and self.step3:
            self.step3(k); self.pl.render()
        elif self.step2:
            self.step2(k); self.flat.draw_idle()
        self.at.setText(frame_label(self.shown, k))
        where = (self.result.data.get("cursor") or {}).get(self.shown.title) if self.result else None
        if where and where[0] < len(self.cursors) and self.cursors[where[0]]:
            canvas, line = self.cursors[where[0]]
            line.set_xdata([where[1][k]] * 2); line.set_visible(True)
            canvas.draw_idle()

    # ---- 3D view -------------------------------------------------------
    def _middle(self):
        """(bounds, top) of what the 3D view shows."""
        ant = self.result.data.get("antenna") if self.result else None
        if ant is not None:
            return ant.board, ant.h
        return (self.board.outline.bounds, self.board.thickness) if self.board else ((0, 0, 1, 1), 0)

    def fit(self):
        if self.a_calc.isChecked():
            self.calc.fit()
            return
        self.moved, self.near = False, None
        scene.fit_camera(self.pl, *self._middle())
        self.pl.render()
        if self.flat.figure.axes and self.home:
            ax = self.flat.figure.axes[0]
            ax.set_xlim(*self.home[0]); ax.set_ylim(*self.home[1])
            self.flat.draw_idle()

    def eventFilter(self, w, e):
        """Left drag turns the board about its own centre, a click picks. VTK keeps the wheel and the other buttons."""
        if w is not self.pl:
            return super().eventFilter(w, e)
        t = e.type()
        if t == QtCore.QEvent.Resize and not self.moved and (self.board or self.result):
            QtCore.QTimer.singleShot(0, lambda: None if self.moved or self.near is not None else (scene.fit_camera(self.pl, *self._middle()), self.pl.render()))
        elif t == QtCore.QEvent.Wheel or t == QtCore.QEvent.MouseButtonPress and e.button() != QtCore.Qt.LeftButton:
            self.moved = True
        elif t in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick) and e.button() == QtCore.Qt.LeftButton:
            if e.modifiers() & (QtCore.Qt.ShiftModifier | QtCore.Qt.ControlModifier):
                self.moved = True
                return False            # shift and ctrl keep VTK's own pan and roll
            self.pl.setFocus()
            self.press = [e.position(), e.position(), False]
            return True
        elif t == QtCore.QEvent.MouseMove and self.press:
            p, (start, last, drag) = e.position(), self.press
            if drag or (p - start).manhattanLength() > 5:
                d = p - last
                (x0, y0, x1, y1), top = self._middle()
                if self.near is not None:       # in the close-up, turn about the cut
                    x0, y0 = x1, y1 = self.shown.centre[self.near]
                scene.turn_camera(self.pl, ((x0 + x1) / 2, (y0 + y1) / 2, top / 2), d.x() * 0.4, d.y() * 0.4)
                self.pl.render()
                self.moved, self.press = True, [start, p, True]
            return True
        elif t == QtCore.QEvent.MouseButtonRelease and e.button() == QtCore.Qt.LeftButton and self.press:
            start, _, drag = self.press
            self.press = None
            if not drag and self.board:
                k = self.pl.devicePixelRatioF()
                above = self.pl.camera_position[0][2] > self.board.thickness / 2
                at = scene.board_point(self.pl, start.x() * k, (self.pl.height() - start.y()) * k, self.board.thickness if above else 0.0)
                if at:
                    self._picked(*at, self.board.copper[0 if above else -1].name)
            return True
        return super().eventFilter(w, e)

    # ---- 2D view -------------------------------------------------------
    def _click(self, e):
        if e.inaxes is None or not self.board or e.button != 1 or e.inaxes is not self.flat.figure.axes[0]:
            return
        if isinstance(self.shown, SliceMap) or self.result and self.maps and isinstance(self.maps[max(self.map_box.currentIndex(), 0)], Section):
            return
        layers = self._layers()
        self._picked(e.xdata, e.ydata, layers[0] if layers else self.board.copper[0].name)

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
        if d and self.a_calc.isChecked():
            self._saved("Results", lambda: (self.calc.save(d), d)[1])
        elif d:
            self._saved("Results", lambda: (draw.save_result(self.result, self.board, d), d)[1])

    def save_movie(self):
        f, _ = W.QFileDialog.getSaveFileName(self, "Save movie", "wave.gif", "Animated GIF (*.gif)")
        if f:
            k = max(self.map_box.currentIndex(), 0)
            m = self.maps[k] if self._plays(self.maps[k]) else next(q for q in self.maps if self._plays(q))
            self._saved("Movie", lambda: (draw.save_movie(m, self.board, f, antenna=self.result.data.get("antenna")), f)[1])

    def save_footprint(self):
        from .antenna import footprint
        a = self.result.data["antenna"]
        f, _ = W.QFileDialog.getSaveFileName(self, "Save footprint", f"{a.kind.replace(' ', '')}.kicad_mod", "KiCad footprint (*.kicad_mod)")
        if f:
            self._saved("Footprint", lambda: (Path(f).write_text(footprint(a)), f)[1])

    def export_blender(self):
        k = self.map_box.currentIndex()
        m = self.maps[k] if self.result and 0 <= k < len(self.maps) else None
        ask = BlenderDialog(self.board, self.result, m, self)
        if not ask.exec():
            return
        self._task("Blender export", ask.job(), self._exported)

    def _exported(self, folder):
        box = W.QMessageBox(self)
        box.setWindowTitle("Export to Blender")
        blend = sorted(Path(folder).glob("*.blend"))
        box.setText(f"The Blender export is ready in\n{folder}" + (f"\n\nOpen {blend[0].name} in Blender and press the space bar to play it. "
                    "Pick the scene, Realistic or Futuristic, at the top right." if blend else ""))
        show = box.addButton("Open the folder", W.QMessageBox.ActionRole)
        box.addButton(W.QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is show:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(folder)))

    def export_step(self):
        f, _ = W.QFileDialog.getSaveFileName(self, "Save STEP", str(Path(self.board.path).with_suffix(".step")), "STEP (*.step)")
        if f:
            self._task("STEP file", lambda say, stopped: scene.export_step(self.board, f), lambda out: None)

    def _task(self, what, fn, then):
        """Long exports run beside the window, with a progress bar."""
        if self.job:
            self.statusBar().showMessage("Another export is still running")
            return
        self.job = t = Task(fn)

        def end(text):
            t.wait()
            self.job = None
            if not self.worker:
                self.progress.hide()
            self._enable()
            self.statusBar().showMessage(text)
        t.line.connect(self.statusBar().showMessage)
        t.done.connect(lambda out: (end(f"{what} saved: {out}"), then(out)))
        t.failed.connect(lambda msg: (end(f"{what} was not saved"), W.QMessageBox.warning(self, what, msg)))
        self.progress.setRange(0, 0); self.progress.show()
        self._enable()
        t.start()

    def closeEvent(self, e):
        if self.worker:
            self.stop()
            self.worker.wait(5000)
        if self.job:
            self.job.stopped = True
            self.job.wait(8000)
        self.pl.close()
        if self.calc:
            self.calc.close_all()
        import shutil
        shutil.rmtree(self.work, ignore_errors=True)
        super().closeEvent(e)


def start(board=None, original=None):
    app = W.QApplication.instance() or W.QApplication(sys.argv[:1])
    app.setApplicationName("BoardWave")
    app.setStyle("Fusion"); app.setStyleSheet(QSS)
    icon = Path(__file__).with_name("icon.svg")
    if icon.exists():
        app.setWindowIcon(QtGui.QIcon(str(icon)))
    w = Main()
    w.show()
    if board:
        w.open_board(board, original)
    return app.exec()
