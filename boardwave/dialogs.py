"""The Part data and Blender export windows."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets as W

from . import blender, kicadfile, parts

GUESS, MISSING = QtGui.QColor("#f3d28a"), QtGui.QColor("#ff8f8f")


class Task(QtCore.QThread):
    """Runs fn(say, stopped) away from the window."""
    done, failed, line = QtCore.Signal(object), QtCore.Signal(str), QtCore.Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn, self.stopped = fn, False

    def run(self):
        try:
            self.done.emit(self.fn(self.line.emit, lambda: self.stopped))
        except Exception as e:
            self.failed.emit(str(e.args[0]) if e.args else type(e).__name__)


class PrefixDialog(W.QDialog):
    """The user's own designators, for example LF = common mode choke. Kept for every board."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("My prefixes")
        lay = W.QVBoxLayout(self)
        note = W.QLabel("The letters you use in front of the number, and what they stand for. They apply to every board you open. "
                        "A BW_Type field on a part still wins.")
        note.setWordWrap(True); lay.addWidget(note)
        self.table = W.QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Prefix", "Part type"])
        self.table.horizontalHeader().setSectionResizeMode(1, W.QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        lay.addWidget(self.table)
        for k, v in parts.load_settings().get("prefixes", {}).items():
            self.add(k, v)
        row = W.QHBoxLayout()
        more, less = W.QPushButton("Add"), W.QPushButton("Remove")
        more.clicked.connect(lambda: self.add("", "CMC")); less.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        row.addWidget(more); row.addWidget(less); row.addStretch()
        box = W.QDialogButtonBox(W.QDialogButtonBox.Save | W.QDialogButtonBox.Cancel)
        box.accepted.connect(self.store); box.rejected.connect(self.reject)
        row.addWidget(box); lay.addLayout(row)
        self.resize(420, 360)

    def add(self, prefix, kind):
        i = self.table.rowCount()
        self.table.insertRow(i)
        self.table.setItem(i, 0, W.QTableWidgetItem(prefix))
        c = W.QComboBox()
        for k, name in parts.TYPE_NAMES.items():
            c.addItem(name, k)
        c.setCurrentIndex(max(c.findData(kind), 0))
        self.table.setCellWidget(i, 1, c)
        if not prefix:
            self.table.editItem(self.table.item(i, 0))

    def store(self):
        self.table.setCurrentCell(-1, -1)           # ends an edit that is still open
        out = {}
        for i in range(self.table.rowCount()):
            k = self.table.item(i, 0).text().strip().upper()
            if k:
                out[k] = self.table.cellWidget(i, 1).currentData()
        parts.save_settings(prefixes=out)
        self.accept()


class PartData(W.QDialog):
    """Every part with its fields. Values from KiCad are plain, guesses are yellow, missing ones are red."""

    def __init__(self, board, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Part data")
        self.board, self.edits, self.kinds = board, {}, {}
        lay = W.QVBoxLayout(self)
        note = W.QLabel("What BoardWave knows about each part. Double-click a value to change it. "
                        "<span style='color:#f3d28a'>Yellow is a guess</span>, <span style='color:#ff8f8f'>red is missing</span> and is needed for a result.")
        note.setWordWrap(True); lay.addWidget(note)
        row = W.QHBoxLayout()
        self.find = W.QLineEdit(); self.find.setPlaceholderText("Search part, value or type"); self.find.textChanged.connect(self.fill)
        self.group = W.QCheckBox("Fill identical parts together"); self.group.setChecked(True); self.group.toggled.connect(self.fill)
        self.only = W.QCheckBox("Only parts with something missing"); self.only.toggled.connect(self.fill)
        prefixes = W.QPushButton("My prefixes…"); prefixes.clicked.connect(self.prefixes)
        for w in (self.find, self.group, self.only, prefixes):
            row.addWidget(w)
        lay.addLayout(row)
        self.tree = t = W.QTreeWidget()
        t.setHeaderLabels(["Part or field", "Value", "Unit", "Meaning"])
        t.setColumnWidth(0, 250); t.setColumnWidth(1, 210); t.setColumnWidth(2, 60)
        t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        t.itemDoubleClicked.connect(lambda it, c: t.editItem(it, 1) if it.data(0, QtCore.Qt.UserRole) else None)
        t.itemActivated.connect(lambda it, c: t.editItem(it, 1) if it.data(0, QtCore.Qt.UserRole) else None)
        t.itemChanged.connect(self.changed)
        lay.addWidget(t, 1)
        self.state = W.QLabel(); self.state.setObjectName("soft"); self.state.setWordWrap(True); lay.addWidget(self.state)
        box = W.QGroupBox("Save to KiCad"); g = W.QGridLayout(box)
        self.to_sch = W.QRadioButton("Schematic (recommended). Then run Update PCB from Schematic in KiCad")
        self.to_pcb = W.QRadioButton("Board file. Then run Update Schematic from PCB, with Other fields ticked")
        self.guesses = W.QCheckBox("Save the yellow guesses too")
        self.to_sch.setChecked(True)
        save = W.QPushButton("Save to KiCad files"); save.clicked.connect(self.save)
        g.addWidget(self.to_sch, 0, 0); g.addWidget(self.to_pcb, 1, 0); g.addWidget(self.guesses, 0, 1); g.addWidget(save, 1, 1)
        lay.addWidget(box)
        row = W.QHBoxLayout()
        row.addWidget(W.QLabel("Your values are used in this window right away. Saving keeps them in the project."), 1)
        ok, no = W.QPushButton("Use these values"), W.QPushButton("Cancel")
        ok.setObjectName("run"); ok.setDefault(False); ok.setAutoDefault(False)
        ok.clicked.connect(self.use); no.clicked.connect(self.reject)
        row.addWidget(no); row.addWidget(ok); lay.addLayout(row)
        for b in self.findChildren(W.QPushButton):
            b.setAutoDefault(False)
        self.resize(900, 720)
        self.fill()

    def rows(self):
        """parts.review with the edits made in this window."""
        saved = {c.ref: c.props for c in self.board.components}
        try:
            for c in self.board.components:
                c.props = {**c.props, **self.edits.get(c.ref, {})}
            return parts.review(self.board)
        finally:
            for c in self.board.components:
                c.props = saved[c.ref]

    def prefixes(self):
        if PrefixDialog(self).exec():
            self.fill()

    def fill(self, *_):
        bar = self.tree.verticalScrollBar().value()
        open_ = {self.tree.topLevelItem(i).data(1, QtCore.Qt.UserRole) for i in range(self.tree.topLevelItemCount()) if self.tree.topLevelItem(i).isExpanded()}
        self.tree.blockSignals(True)
        self.tree.clear()
        rows, sets = self.rows(), {}
        for r in rows:
            c = r.component
            key = (r.kind, c.value, c.footprint, tuple(sorted(r.given.items()))) if self.group.isChecked() else c.ref
            sets.setdefault(key, []).append(r)
        want = self.find.text().lower()
        self.gaps = 0
        order = lambda rs: (rs[0].kind == "NONE", not rs[0].missing(), rs[0].component.ref)
        natural = lambda ref: (ref.rstrip("0123456789"), int("0" + ref[len(ref.rstrip("0123456789")):]))
        for rs in sorted(sets.values(), key=order):
            r = rs[0]
            refs = sorted((q.component.ref for q in rs), key=natural)
            need = r.missing()
            self.gaps += len(rs) * bool(need)
            label = ", ".join(refs)
            if want and want not in f"{label} {r.component.value} {parts.TYPE_NAMES[r.kind]}".lower() or self.only.isChecked() and not need:
                continue
            top = W.QTreeWidgetItem([label, r.component.value, "", ""])
            top.setToolTip(0, label); top.setToolTip(1, r.component.footprint)
            top.setData(1, QtCore.Qt.UserRole, refs[0])
            f = top.font(0); f.setBold(True); top.setFont(0, f)
            self.tree.addTopLevelItem(top)
            if not r.sure:
                top.setForeground(0, GUESS)
            cell = W.QWidget(); h = W.QHBoxLayout(cell); h.setContentsMargins(0, 1, 0, 1)
            kind = W.QComboBox()
            for k, name in parts.TYPE_NAMES.items():
                kind.addItem(name, k)
            kind.setCurrentIndex(kind.findData(r.kind)); kind.setMaximumWidth(220)
            kind.setToolTip(r.why); kind.installEventFilter(self)
            kind.activated.connect(lambda _, w=kind, refs=refs: self.set(refs, "BW_Type", w.currentData()))
            watts = parts.heat(r)[0]
            h.addWidget(kind)
            told = "" if r.kind == "NONE" else f"needs {', '.join(need)}" if need else f"{watts:.3g} W of heat" if watts else ""
            if not r.sure:
                told = "Type is a guess. " + told
            h.addWidget(W.QLabel(told), 1)
            self.tree.setItemWidget(top, 3, cell)
            for fd in [] if r.kind == "NONE" else parts.fields_for(r.kind):
                given, guess = r.given.get(fd.name, ""), r.guess.get(fd.name, "")
                it = W.QTreeWidgetItem([fd.name, given or guess, fd.unit, fd.label])
                it.setFlags(it.flags() | QtCore.Qt.ItemIsEditable)
                it.setData(0, QtCore.Qt.UserRole, (refs, fd.name))
                if fd.name in need:
                    it.setText(1, "missing"); it.setForeground(1, MISSING); it.setForeground(0, MISSING)
                elif not given and guess:
                    it.setForeground(1, GUESS); it.setToolTip(1, "A guess from the package, value or net names")
                elif not given:
                    it.setToolTip(3, f"{fd.label}. For example {fd.example}")
                top.addChild(it)
            top.setExpanded(refs[0] in open_ or bool(want) and len(sets) < 12)
        self.tree.blockSignals(False)
        self.tree.verticalScrollBar().setValue(bar)
        self.state.setText(f"{self.gaps} of {len(rows)} parts miss something for the heat map. The filter tool tells you when it needs more."
                           if self.gaps else "Nothing is missing for the heat map.")

    def eventFilter(self, w, e):
        if e.type() == QtCore.QEvent.Wheel and isinstance(w, W.QComboBox):      # scrolling the list must not change types
            e.ignore()
            return True
        return super().eventFilter(w, e)

    def changed(self, it, col):
        data = it.data(0, QtCore.Qt.UserRole)
        if data and col == 1:
            refs, name = data
            text = it.text(1).strip()
            self.set(refs, name, "" if text == "missing" else text)

    def set(self, refs, name, text):
        for r in refs:
            self.edits.setdefault(r, {})[name] = text
        QtCore.QTimer.singleShot(0, self.fill)

    def use(self):
        for c in self.board.components:
            c.props = {**c.props, **self.edits.get(c.ref, {})}
        self.accept()

    def to_write(self):
        """{reference: {field: text}} that the files don't have yet."""
        out = {r: dict(f) for r, f in self.edits.items()}
        if self.guesses.isChecked():
            for r in self.rows():
                if r.kind != "NONE":
                    new = {**r.guess, **({} if "BW_Type" in r.given else {"BW_Type": r.kind})}
                    out[r.component.ref] = {**new, **out.get(r.component.ref, {})}
        return {r: f for r, f in out.items() if f}

    def save(self):
        what = self.to_write()
        if not what:
            W.QMessageBox.information(self, "Save to KiCad", "You have not changed anything yet. Tick 'Save the yellow guesses too' if you want those in your project.")
            return
        sch = self.to_sch.isChecked()
        try:
            n, gone, folder = (kicadfile.save_to_schematic if sch else kicadfile.save_to_board)(self.board.path, what)
        except (RuntimeError, OSError, ValueError) as e:
            W.QMessageBox.warning(self, "Save to KiCad", str(e))
            return
        text = f"{n} parts were saved to the {'schematic' if sch else 'board file'}."
        text += "\n\nOpen the board in KiCad and press F8 (Update PCB from Schematic) to copy the fields to the board." if sch else \
            "\n\nOpen the schematic in KiCad and run Tools > Update Schematic from PCB. Tick 'Other fields' in that window, or your values are left out."
        if gone:
            text += f"\n\nNot found there: {', '.join(gone[:15])}."
        if folder:
            text += f"\n\nThe files as they were before: {folder}"
        W.QMessageBox.information(self, "Save to KiCad", text)


class BlenderDialog(W.QDialog):
    """What will be written, where, and one clear Export button."""

    def __init__(self, board, res, m, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export to Blender")
        self.board, self.res, self.m = board, res, m
        self.have = blender.find_blender()
        lay = W.QVBoxLayout(self); form = W.QFormLayout(); lay.addLayout(form)
        shown = W.QLabel(m.title if m is not None else "The board without a result. Run a tool first to get an animation.")
        shown.setWordWrap(True); form.addRow("What is exported", shown)
        row = W.QHBoxLayout()
        base = Path(board.path).resolve().parent if board else Path.home()
        self.folder = W.QLineEdit(str(parts.load_settings().get("blender_folder") or base)); self.folder.textChanged.connect(self.update_list)
        pick = W.QPushButton("Choose…"); pick.clicked.connect(self.choose)
        row.addWidget(self.folder, 1); row.addWidget(pick); form.addRow("Save in folder", row)
        name = blender._stem(board) + ("-" + "".join(q if q.isalnum() else "-" for q in res.name.lower()).strip("-") if res is not None else "")
        while "--" in name:
            name = name.replace("--", "-")
        self.name = W.QLineEdit(name + "-blender"); self.name.textChanged.connect(self.update_list)
        form.addRow("New folder name", self.name)
        self.style_ = W.QComboBox(); self.style_.addItems(["Both looks", "Realistic", "Futuristic"]); self.style_.currentIndexChanged.connect(self.update_list)
        form.addRow("Look", self.style_)
        self.seconds = W.QDoubleSpinBox(); self.seconds.setRange(6, 120); self.seconds.setValue(blender.SECONDS); self.seconds.setSuffix(" s"); self.seconds.setDecimals(0)
        form.addRow("Length of the animation", self.seconds)
        self.video = W.QCheckBox("Also make the video files (MP4, 1920 × 1080). This takes 10 minutes or more for each look")
        self.video.setEnabled(bool(self.have) and m is not None); self.video.toggled.connect(self.update_list)
        form.addRow("", self.video)
        lay.addWidget(W.QLabel("These files will be saved:"))
        self.files = W.QTableWidget(0, 2); self.files.setHorizontalHeaderLabels(["File", "What it is"])
        self.files.verticalHeader().hide(); self.files.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.files.setColumnWidth(0, 210); self.files.horizontalHeader().setStretchLastSection(True); self.files.setWordWrap(True)
        lay.addWidget(self.files, 1)
        self.note = W.QLabel(); self.note.setWordWrap(True); self.note.setObjectName("soft"); lay.addWidget(self.note)
        row = W.QHBoxLayout(); row.addStretch()
        no, self.go = W.QPushButton("Cancel"), W.QPushButton("Export"); self.go.setObjectName("run"); self.go.setDefault(True)
        no.clicked.connect(self.reject); self.go.clicked.connect(self.check)
        row.addWidget(no); row.addWidget(self.go); lay.addLayout(row)
        self.resize(760, 560)
        self.update_list()

    @property
    def target(self):
        return Path(self.folder.text()).expanduser() / self.name.text().strip()

    @property
    def look(self):
        return ("both", "realistic", "futuristic")[self.style_.currentIndex()]

    def choose(self):
        d = W.QFileDialog.getExistingDirectory(self, "Save the Blender export in", self.folder.text())
        if d:
            self.folder.setText(d)

    def update_list(self, *_):
        rows = blender.contents(self.board, self.res, self.m, self.video.isChecked(), self.look)
        self.files.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                it = W.QTableWidgetItem(v); it.setToolTip(v); self.files.setItem(i, j, it)
        self.files.resizeRowsToContents()
        text = f"Everything goes into {self.target}"
        if self.target.exists():
            text += ". This folder exists already, and files with these names in it are replaced."
        if not self.have:
            v = ".".join(map(str, blender.MIN_BLENDER))
            text += f"\nBlender was not found on this computer. Install Blender {v} or newer, then run: blender --python open_in_blender.py"
        self.note.setText(text)
        self.go.setEnabled(bool(self.name.text().strip()))

    def check(self):
        if not Path(self.folder.text()).expanduser().is_dir():
            W.QMessageBox.warning(self, "Export to Blender", "That folder doesn't exist. Press Choose to pick one.")
            return
        parts.save_settings(blender_folder=str(Path(self.folder.text()).expanduser()))
        self.accept()

    def job(self):
        board, res, m, folder, look, secs, video, have = self.board, self.res, self.m, self.target, self.look, self.seconds.value(), self.video.isChecked(), self.have

        def run(say, stopped):
            blender.export(board, folder, res, m, secs, look, say)
            if have and not stopped():
                stem = blender._stem(board)
                args = ["--save", folder / f"{stem}.blend"]
                if video:
                    for s in ("Realistic", "Futuristic") if look == "both" else (look.capitalize(),):
                        args += ["--video", f"{s}={folder / f'{stem}-{s.lower()}.mp4'}"]
                say("Blender is building the scenes…")
                blender.run_blender(folder, args, say, stopped)
            return folder
        return run
