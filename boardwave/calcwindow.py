"""The Calculators section: the list, the inputs with Auto, the live drawing and the graphs."""
from __future__ import annotations

import csv
import re
import traceback
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets as W
from pyvistaqt import QtInteractor

from . import calculators as K, draw, scene, sketch
from .app import Canvas
from .power import PACKAGES, parse_value
from .result import eng
from .sketch import MIL

FOUND = "border-color: #338ced; color: #8cc0f5;"
TWO = {"mm": 1.0, "mil": MIL}


class Job(QtCore.QThread):
    """Works away from the window, so that the sliders never wait."""
    drawn, solved, found, failed = QtCore.Signal(object), QtCore.Signal(object), QtCore.Signal(object), QtCore.Signal(str)

    def __init__(self, calc, values, base, again=None):
        super().__init__()
        self.args = calc, values, base, again

    def run(self):
        calc, v, base, again = self.args
        try:
            if again is not None:
                self.found.emit(K.auto(calc, v, base, again))
                return
            self.drawn.emit(K.draw(calc, v, base))
            self.solved.emit(K.run(calc, v))
        except ValueError as e:
            self.failed.emit(str(e))
        except Exception as e:
            traceback.print_exc()
            self.failed.emit(f"Unexpected error: {type(e).__name__}: {e}")


class NumberRow(W.QWidget):
    """A box and a slider for one number. The box may be empty."""
    changed = QtCore.Signal()

    def __init__(self, f, unit="mm"):
        super().__init__()
        self.f, self.value, self.unit = f, None, unit
        lay = W.QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        self.box = W.QLineEdit(); self.box.setMaximumWidth(68); self.box.setPlaceholderText("empty")
        self.bar = W.QSlider(QtCore.Qt.Horizontal); self.bar.setRange(0, 1000); self.bar.setMinimumWidth(60)
        for w in (self.box, self.bar):
            w.setAccessibleName(f.label); w.setToolTip(f.tip)
        lay.addWidget(self.box); lay.addWidget(self.bar, 1)
        self.box.textEdited.connect(self._typed); self.bar.valueChanged.connect(self._slid)

    @property
    def scale(self):
        return TWO[self.unit] if self.f.kind == "len" else 1.0

    def set(self, v, found=False):
        self.value = v
        self.box.setText("" if v is None else f"{v / self.scale:.4g}")
        self._place(); self.mark(found)

    def mark(self, found):
        self.box.setStyleSheet(FOUND if found else "")
        self.box.setToolTip("Found by Auto. Press Auto again after a change to find it again" if found else self.f.tip)

    def _place(self):
        f, v = self.f, self.value
        self.bar.blockSignals(True)
        self.bar.setValue(0 if not v or v <= f.lo else round(1000 * np.log(min(v, f.hi) / f.lo) / np.log(f.hi / f.lo)))
        self.bar.blockSignals(False)

    def _typed(self, text):
        m = re.fullmatch(r"\s*(\d*[.,]?\d+|\d+[.,])\s*(mm|mils?|)\s*", text)
        if m:
            k = {"mm": 1.0, "mi": MIL}.get(m[2][:2], self.scale) if self.f.kind == "len" else 1.0
            self.value = float(m[1].replace(",", ".")) * k
        elif text.strip():
            self.value = float("nan")
        else:
            self.value = None
        self.box.setStyleSheet("border-color: #ff8f8f;" if self.value is not None and np.isnan(self.value) else "")
        if self.value is None or np.isfinite(self.value):
            self._place()
        self.changed.emit()

    def _slid(self, k):
        f = self.f
        self.value = 0.0 if f.zero and k == 0 else float(f"{f.lo * (f.hi / f.lo) ** (k / 1000):.3g}")
        self.box.setText(f"{self.value / self.scale:.4g}")
        self.mark(False)
        self.changed.emit()


class CapRows(W.QWidget):
    """The list of capacitors. ESR and ESL may stay empty."""
    changed = QtCore.Signal()
    HEAD = ["Value", "Size", "Count", "ESR (mΩ)", "ESL (nH)"]

    def __init__(self):
        super().__init__()
        lay = W.QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(4)
        self.table = t = W.QTableWidget(0, 5); t.setHorizontalHeaderLabels(self.HEAD); t.verticalHeader().hide()
        t.horizontalHeader().setSectionResizeMode(W.QHeaderView.Stretch); t.setAccessibleName("Capacitors")
        t.setFixedHeight(176)
        t.setToolTip("Write a value such as 100nF or 4.7uF. Leave ESR and ESL empty for typical values")
        t.itemChanged.connect(self._edited)
        lay.addWidget(t)
        row = W.QHBoxLayout()
        more, less = W.QPushButton("Add"), W.QPushButton("Remove")
        more.clicked.connect(self._add); less.clicked.connect(self._remove)
        row.addWidget(more); row.addWidget(less); row.addStretch(); lay.addLayout(row)
        self.value = []

    def set(self, rows, found=False):
        self.value = [dict(r) for r in rows]
        t = self.table
        t.blockSignals(True)
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            cells = [eng(r["C"], "F").replace(" ", "") if r["C"] else "", None, str(r["n"] or ""), f"{r['ESR'] * 1e3:.3g}" if r.get("ESR") else "", f"{r['ESL'] * 1e9:.3g}" if r.get("ESL") else ""]
            for j, text in enumerate(cells):
                if text is not None:
                    it = W.QTableWidgetItem(text)
                    if found:
                        it.setForeground(QtGui.QColor("#8cc0f5"))
                    t.setItem(i, j, it)
            c = W.QComboBox(); c.addItems(list(PACKAGES)); c.setCurrentText(r["size"]); c.setAccessibleName("Size")
            c.activated.connect(lambda _, i=i, c=c: self._size(i, c.currentText()))
            t.setCellWidget(i, 1, c)
        t.blockSignals(False)

    def _size(self, i, size):
        self.value[i].update(size=size, ESR=None, ESL=None)      # these belong to the old size
        self.set(self.value); self.changed.emit()

    def _edited(self, it):
        r, text, j = self.value[it.row()], it.text().strip().replace(",", "."), it.column()
        ok = True
        if j == 0:
            r["C"] = parse_value(text)
            ok = bool(r["C"])
        else:
            try:
                x = float(text) if text else None
                ok = x is None or x > 0
            except ValueError:
                x, ok = None, False
            x = x if ok else None
            if j == 2:
                r["n"] = int(x) if x else 0
            else:
                r["ESR" if j == 3 else "ESL"] = x * (1e-3 if j == 3 else 1e-9) if x else None
        self.table.blockSignals(True)
        it.setForeground(QtGui.QColor("#efefef" if ok else "#ff8f8f"))
        self.table.blockSignals(False)
        self.changed.emit()

    def _add(self):
        self.set(self.value + [{"C": 1e-6, "size": "0603", "n": 1, "ESR": None, "ESL": None}]); self.changed.emit()

    def _remove(self):
        i = self.table.currentRow() if self.table.currentRow() >= 0 else len(self.value) - 1
        if self.value:
            self.set(self.value[:i] + self.value[i + 1:]); self.changed.emit()


class Graphs(W.QTabWidget):
    """One tab for each graph. Redrawn in place, so the open tab stays open."""

    def fill(self, graphs):
        while self.count() > len(graphs):
            w = self.widget(self.count() - 1); self.removeTab(self.count() - 1); w.deleteLater()
        for i, g in enumerate(graphs):
            if i >= self.count():
                c = Canvas(); c.mpl_connect("motion_notify_event", lambda e, c=c: self._hover(c, e))
                self.addTab(c, g.title)
            c = self.widget(i)
            self.setTabText(i, g.title)
            c.figure.clear()
            ax = c.figure.add_subplot()
            sketch.graph(ax, g)
            c.graph = g
            c.line = ax.axvline(np.asarray(g.series[0][1])[0], color="#9c9c9c", lw=0.8, visible=False)
            c.tip = ax.annotate("", (0, 1), xycoords="axes fraction", xytext=(8, -6), textcoords="offset points", va="top", color="#efefef", size=8.5,
                                bbox=dict(boxstyle="round", fc="#26282b", ec="#474747"), visible=False, zorder=30)
            c.draw_idle()

    @staticmethod
    def _hover(c, e):
        on = e.inaxes is not None
        if on:
            rows = [f"{c.graph.xlabel}: {eng(e.xdata, 'Hz').strip() if '(Hz)' in c.graph.xlabel else f'{e.xdata:.4g}'}"]
            for name, x, y in c.graph.series:
                rows.append(f"{name}: {np.asarray(y, float)[int(np.argmin(abs(np.asarray(x, float) - e.xdata)))]:.4g}")
            c.line.set_xdata([e.xdata] * 2); c.tip.set_text("\n".join(rows))
        if on or c.line.get_visible():
            c.line.set_visible(on); c.tip.set_visible(on); c.draw_idle()


class Calculators(W.QWidget):
    def __init__(self, say, board=None):
        super().__init__()
        self.say, self.board = say, board
        self.unit, self.values, self.found = "mm", {}, {}
        self.calc = self.answer = self.sketch = None
        self.job, self.next = None, None        # the running work, and what to do after it
        self.old = []
        self.rows, self.moved = {}, False
        split = W.QSplitter(self)
        lay = W.QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.addWidget(split)
        for w, s in ((self._left(), 0), (self._center(), 1), (self._right(), 0)):
            split.addWidget(w); split.setStretchFactor(split.count() - 1, s)
        split.setSizes([380, 840, 340])
        self.wait = QtCore.QTimer(self); self.wait.setSingleShot(True); self.wait.timeout.connect(lambda: self._start(None))
        self.menu.setCurrentRow(1)

    # ---- layout --------------------------------------------------------
    def _left(self):
        host = W.QWidget(); lay = W.QVBoxLayout(host); lay.setContentsMargins(0, 0, 0, 10); lay.setSpacing(8)
        self.menu = W.QListWidget(); self.menu.setAccessibleName("Calculators")
        group, self.row_of = None, {}
        for c in K.ALL:
            if c.group != group:
                group = c.group
                it = W.QListWidgetItem(group); it.setFlags(QtCore.Qt.NoItemFlags); self.menu.addItem(it)
            it = W.QListWidgetItem("  " + c.name); it.setData(QtCore.Qt.UserRole, c.key); self.menu.addItem(it)
            self.row_of[c.key] = self.menu.count() - 1
        self.menu.setMinimumHeight(150)
        self.menu.currentItemChanged.connect(lambda it, _: self.pick(it.data(QtCore.Qt.UserRole)) if it and it.data(QtCore.Qt.UserRole) else None)
        cut = W.QSplitter(QtCore.Qt.Vertical); cut.addWidget(self.menu)
        low = W.QWidget(); col = W.QVBoxLayout(low); col.setContentsMargins(0, 6, 0, 0); col.setSpacing(8)
        self.about = W.QLabel(); self.about.setWordWrap(True); self.about.setObjectName("soft"); self.about.setContentsMargins(12, 0, 12, 0)
        col.addWidget(self.about)
        row = W.QHBoxLayout(); row.setContentsMargins(12, 0, 12, 0)
        row.addWidget(W.QLabel("Units"))
        self.units = W.QComboBox(); self.units.addItems(["mm", "mil"]); self.units.setAccessibleName("Units")
        self.units.currentTextChanged.connect(self._units)
        row.addWidget(self.units)
        self.layers = W.QPushButton("Use my board's layers"); self.layers.clicked.connect(self._layers)
        self.layers.setToolTip("Takes heights, copper thickness and εr from the board that is open")
        row.addWidget(self.layers, 1)
        col.addLayout(row)
        area = W.QScrollArea(); area.setWidgetResizable(True); area.setFrameShape(W.QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        inside = W.QWidget(); area.setWidget(inside)
        self.form = W.QFormLayout(inside); self.form.setContentsMargins(12, 4, 12, 4)
        self.form.setVerticalSpacing(7)
        self.form.setFieldGrowthPolicy(W.QFormLayout.AllNonFixedFieldsGrow)
        col.addWidget(area, 1)
        cut.addWidget(low); cut.setStretchFactor(1, 1); cut.setSizes([410, 480])
        lay.addWidget(cut, 1)
        row = W.QHBoxLayout(); row.setContentsMargins(12, 0, 12, 0)
        self.auto = W.QPushButton("Auto"); self.auto.setObjectName("run"); self.auto.setShortcut("Ctrl+Return")
        self.auto.setToolTip("Clear the values you don't know, then press Auto to find them (Ctrl+Enter)")
        self.auto.clicked.connect(self.find)
        clear = W.QPushButton("Reset"); clear.setToolTip("Back to the starting values"); clear.clicked.connect(self.reset)
        row.addWidget(self.auto, 1); row.addWidget(clear)
        lay.addLayout(row)
        return host

    def _center(self):
        cut = W.QSplitter(QtCore.Qt.Vertical)
        self.views = W.QTabWidget()
        self.pl = QtInteractor(self.views); self.pl.set_background(sketch.SURFACE)
        self.pl.installEventFilter(self)
        self.flat, self.field = Canvas(), Canvas()
        self.flat.figure.set_layout_engine("none")
        self.flat.mpl_connect("resize_event", lambda _: self._draw_2d())
        self.views.addTab(self.pl, "3D view"); self.views.addTab(self.flat, "2D view"); self.views.addTab(self.field, "Electric field")
        self.views.currentChanged.connect(lambda _: self._draw_view())
        self.graphs = Graphs()
        cut.addWidget(self.views); cut.addWidget(self.graphs); cut.setSizes([560, 340])
        return cut

    def _right(self):
        area = W.QScrollArea(); area.setWidgetResizable(True); area.setFrameShape(W.QFrame.NoFrame)
        host = W.QWidget(); area.setWidget(host)
        self.info = W.QVBoxLayout(host); self.info.setContentsMargins(14, 12, 14, 12); self.info.setSpacing(8)
        return area

    # ---- inputs --------------------------------------------------------
    @property
    def now(self):
        return self.values[self.calc.key]

    def pick(self, key):
        self.calc = K.BY_KEY[key]
        self.values.setdefault(key, K.defaults(self.calc, self.board))
        self.found.setdefault(key, set())
        self.about.setText(self.calc.about)
        self.answer, self.moved = None, False
        self.say(self.calc.name)
        self._form(); self._start(None)

    def set_board(self, board):
        self.board = board
        self.layers.setEnabled(board is not None and bool(self.calc and self.calc.board))

    def _form(self):
        while self.form.rowCount():
            self.form.removeRow(0)
        self.rows = {}
        for f in K.visible(self.calc, self.now):
            if f.kind == "choice":
                w = W.QComboBox(); w.addItems(f.choices); w.setCurrentText(self.now[f.key]); w.setToolTip(f.tip); w.setAccessibleName(f.label)
                w.currentTextChanged.connect(lambda t, k=f.key: self._chosen(k, t))
            else:
                w = CapRows() if f.kind == "caps" else NumberRow(f, self.unit)
                w.set(self.now[f.key], f.key in self.found[self.calc.key])
                w.changed.connect(lambda k=f.key, w=w: self._changed(k, w))
            unit = self.unit if f.kind == "len" else f.unit
            text = f"{f.label} ({unit})" if unit else f.label
            if f.kind == "caps":
                self.form.addRow(w)
            else:
                name = W.QLabel(text); name.setWordWrap(True); name.setFixedWidth(138); name.setMinimumHeight(name.heightForWidth(138))
                self.form.addRow(name, w)
            self.rows[f.key] = w
        self.set_board(self.board)

    def _changed(self, key, w):
        self.now[key] = w.value
        self.found[self.calc.key].discard(key)
        self.wait.start(40)

    def _chosen(self, key, text):
        self.now[key] = text
        if key in ("where", "how", "kind", "under"):
            if self.calc.key == "antenna" and self.now.get("target"):       # another type has another length for the same frequency
                self.now["size"] = None
                QtCore.QTimer.singleShot(0, lambda: (self._form(), self.find()))
                return
            QtCore.QTimer.singleShot(0, self._form)
        self.wait.start(40)

    def _units(self, unit):
        self.unit = unit
        self._form(); self._draw_view()
        if self.answer:
            self._graphs()

    def _layers(self):
        self.now.update(self.calc.board(self.board))
        self._form(); self._start(None)
        self.say("Heights, copper thickness and εr now come from your board")

    def reset(self):
        self.values[self.calc.key] = K.defaults(self.calc, self.board)
        self.found[self.calc.key] = set()
        self._form(); self._start(None)

    def find(self):
        self._start(sorted(self.found[self.calc.key]))

    # ---- work ----------------------------------------------------------
    def _start(self, again):
        """again: None to work the values out, or a list of fields for Auto."""
        self.wait.stop()
        if self.job:                    # only the newest request matters, but Auto is never dropped
            if self.next is None or again is not None or self.next[0] is None:
                self.next = (again,)
            return
        v = {k: ([dict(r) for r in x] if isinstance(x, list) else x) for k, x in self.now.items()}
        bad = [f.label for f in K.visible(self.calc, v) if isinstance(v.get(f.key), float) and np.isnan(v[f.key])]
        if bad:
            self._problem(f"{bad[0]} needs a number")
            return
        self.job = j = Job(self.calc, v, K.defaults(self.calc, self.board), again)
        j.drawn.connect(self._drawn); j.solved.connect(self._solved); j.found.connect(self._found); j.failed.connect(self._problem)
        j.finished.connect(self._finished)
        if again is not None:
            self.auto.setText("Working…")
        j.start()

    def _current(self):
        return self.sender() is self.job and self.job.args[0] is self.calc

    def _finished(self):
        self.job.deleteLater()
        self.job, todo, self.next = None, self.next, None
        self.auto.setText("Auto")
        if todo:
            self._start(todo[0])

    def _drawn(self, s):
        if self._current():
            self.sketch = s
            if self.answer is None or not self.moved:
                self._draw_view()

    def _solved(self, a):
        if self._current():
            self.answer = a
            self._draw_view(); self._graphs(); self._results()

    def _found(self, got):
        if not self._current():
            return
        v, found, text = got
        self.values[self.calc.key] = v
        self.found[self.calc.key] |= set(found)
        self._form(); self.say(text)
        self.next = (None,)
        self.told = text

    def _problem(self, text):
        self.answer = None
        self._clear(); self._text(self.calc.name, "title"); self._text(text, "warn"); self.info.addStretch()
        self.graphs.fill([])
        self._draw_view(); self.say(text)

    # ---- pictures ------------------------------------------------------
    def _draw_view(self):
        self.views.setTabVisible(2, bool(self.answer and self.answer.xsection))
        k = self.views.currentIndex()
        if self.sketch is None:
            return
        if k == 0:
            self._draw_3d()
        elif k == 1:
            self._draw_2d()
        elif self.answer:
            fig = self.field.figure
            fig.clear(); draw.section(fig.add_subplot(), K.field_view(self.answer)); self.field.draw_idle()

    @property
    def headline(self):
        return self.answer.headline if self.answer else ""

    def _draw_2d(self):
        if self.sketch is not None and self.views.currentIndex() == 1:
            sketch.draw_2d(self.flat.figure, self.sketch, self.headline, self.unit)
            self.flat.draw_idle()

    def _draw_3d(self):
        cam = self.pl.camera_position if self.moved else None
        self.pl.clear()
        self.pl.enable_lightkit()
        sketch.draw_3d(self.pl, self.sketch, self.headline, self.unit, round(12 * self.pl.devicePixelRatioF()))
        if cam is None:
            self._aim()
        else:
            self.pl.camera_position = cam
            self.pl.renderer.ResetCameraClippingRange()
        self.pl.render()

    def _aim(self):
        b, low, top = sketch.middle(self.sketch)
        scene.fit_camera(self.pl, b, top, sketch.direction(self.sketch))
        pos, focal, up = (np.array(q, float) for q in self.pl.camera_position)
        self.pl.camera_position = [tuple(focal + (pos - focal) * 1.17), tuple(focal), tuple(up)]        # room for the text at the edges
        self.pl.renderer.ResetCameraClippingRange()

    def fit(self):
        self.moved = False
        self._draw_view()

    def eventFilter(self, w, e):
        t = e.type()
        if t in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.Wheel):
            self.moved = True                   # from now on the view stays as the user turned it
        elif t == QtCore.QEvent.Resize and not self.moved and self.sketch is not None:
            QtCore.QTimer.singleShot(0, lambda: None if self.moved or self.sketch is None else (self._aim(), self.pl.render()))
        return super().eventFilter(w, e)

    def _graphs(self):
        self.graphs.fill([sketch.in_unit(g, self.unit) for g in self.answer.graphs])

    # ---- results -------------------------------------------------------
    def _clear(self, lay=None):
        lay = lay or self.info
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().hide(); it.widget().deleteLater()
            elif it.layout():
                self._clear(it.layout())

    def _text(self, s, name=""):
        q = W.QLabel(s); q.setWordWrap(True); q.setObjectName(name); q.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.info.addWidget(q)

    def _results(self):
        a = self.answer
        self._clear()
        self._text(a.headline, "title")
        if getattr(self, "told", None):
            self._text(self.told); self.told = None
        for n in a.warnings:
            self._text(n, "warn")
        g = W.QGridLayout(); g.setHorizontalSpacing(12); g.setVerticalSpacing(6); g.setColumnStretch(1, 1)
        for i, (k, v) in enumerate(a.summary):
            for j, (s, name) in enumerate(((k, "soft"), (v, ""))):
                q = W.QLabel(s); q.setObjectName(name); q.setWordWrap(True)
                q.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
                g.addWidget(q, i, j, QtCore.Qt.AlignTop)
        self.info.addLayout(g)
        if a.table:
            head, rows = a.table
            t = W.QTableWidget(len(rows), len(head)); t.setHorizontalHeaderLabels(head); t.verticalHeader().hide()
            t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
            for i, r in enumerate(rows):
                for j, x in enumerate(r):
                    t.setItem(i, j, W.QTableWidgetItem(x))
            t.resizeColumnsToContents(); t.setMinimumHeight(min(60 + 30 * len(rows), 260))
            self.info.addWidget(t)
        self._text("What this means", "title")
        for n in a.notes:
            self._text(n, "soft")
        self.info.addStretch()

    def save(self, folder):
        """The drawing, the graphs as images and CSV, and the numbers."""
        from matplotlib.figure import Figure
        if not self.answer:
            raise ValueError("There is no result to save yet")
        folder, name = Path(folder), self.calc.key
        fig = Figure(figsize=(12, 7), dpi=150)
        sketch.draw_2d(fig, self.sketch, self.headline, self.unit); fig.savefig(folder / f"{name}-drawing.png")
        self._draw_3d(); self.pl.screenshot(str(folder / f"{name}-3d.png"))
        for g in self.answer.graphs:
            stem = f"{name}-{g.title.lower().replace(' ', '-')}"
            fig = Figure(figsize=(9, 5), dpi=150, layout="constrained")
            sketch.graph(fig.add_subplot(), sketch.in_unit(g, self.unit)); fig.savefig(folder / f"{stem}.png")
            with open(folder / f"{stem}.csv", "w", newline="") as f:
                out = csv.writer(f); out.writerow(["series", g.xlabel, g.ylabel])
                out.writerows((n, float(x), float(y)) for n, xs, ys in g.series for x, y in zip(xs, ys))
        used = [f"{f.label}: {self.now[f.key]} {f.unit}".rstrip() for f in K.visible(self.calc, self.now) if f.kind != "caps"]
        (folder / f"{name}.txt").write_text("\n".join([self.calc.name, "", *used, "", *(f"{k}: {v}" for k, v in self.answer.summary)]) + "\n", encoding="utf-8")

    def close_all(self):
        self.next = None
        if self.job:
            self.job.wait(8000)
        self.pl.close()
