"""The Learn window: short EMI and EMC lessons, each with experiments that fill in the main window."""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from matplotlib import mathtext, rc_context
from matplotlib.font_manager import FontProperties
from PySide6 import QtCore, QtGui, QtWidgets as W

from .analyses import defaults, pad_default

FILES = Path(__file__).with_name("learn")
MORE = "https://krishnawa.github.io/posts/EMI-EMC-Basics-with-BoardWave/"


@dataclass
class Try:
    label: str
    tool: str                       # key of the analysis
    values: dict
    look: str                       # what to look at in the result
    expect: tuple = ()              # (line of the summary, start of its value), checked by tests/test_learn.py
    board: str = "demo_board"


@dataclass
class Lesson:
    name: str
    parts: list                     # str: text. ("gif", file). ("math", formula). Try


LESSONS = [
    Lesson("1. Fast edges make the noise", [
        "Lower a big stone into a pond slowly, and you get one gentle swell. Drop it, and quick little ripples race out as well. The sudden move made the ripples.",
        "A signal does the same. A clock looks square, but it is many smooth waves added together. The extra waves are called <b>harmonics</b>.",
        ("gif", "harmonics-add-up"),
        "A small rise time is a fast edge, and it makes more noise. The harmonics stay strong up to the <b>knee</b>, and then they fade fast:",
        ("math", r"f_{\mathrm{knee}} \approx \dfrac{0.35}{t_{\mathrm{rise}}}"),
        ("gif", "rise-time-and-knee"),
        Try("CLK with a 1 ns edge", "nearfield", dict(net="CLK", rise=1), "Closest to limit: 12 dB. In the graph, blue should stay below orange.", ("Closest to limit", "12 dB")),
        Try("The same clock with a 5 ns edge", "nearfield", dict(net="CLK", rise=5), "Closest to limit: 22 dB. The slower edge gained 10 dB, and no track moved.", ("Closest to limit", "22 dB")),
        "<b>On your board:</b> use the slowest edge that still works. Lower the drive strength, or add a small series resistor at the driver."]),
    Lesson("2. Current always comes back", [
        "A pump pushes water out through one pipe. The water must come back through another, or the flow stops. If the return pipe is blocked, the water takes a long detour.",
        ("gif", "loop-water"),
        "On a board, the way out is the track, and the way back is the ground right under it. A gap in the ground makes the loop big. A small loop is quiet, and a big loop works like an antenna.",
        ("gif", "loop-board"),
        Try("A track that crosses a gap", "tdr", dict(net="SLOT_NET"), "Highest reading: about 85 Ω, right above the gap.", ("Highest reading", "84.6")),
        Try("A track over whole ground", "tdr", dict(net="RF_50R"), "It stays near 48 Ω all the way. The graph is only zoomed in.", ("Highest reading", "48.0")),
        "<b>On your board:</b> don't route fast tracks across gaps. Where a fast signal changes layer, put a ground via right beside its via."]),
    Lesson("3. Impedance and reflections", [
        "A fast signal travels like a wave in a pipe. Where the pipe changes size, part of the wave bounces back. The size of the pipe is the <b>impedance</b>.",
        ("gif", "wave-reflection"),
        ("math", r"\Gamma = \dfrac{Z_L - Z_0}{Z_L + Z_0}"),
        "An echo that goes back and forth is ringing. A curtain soaks it up. On a board, the curtain is a resistor: in series at the driver, or in parallel at the far end.",
        ("gif", "echo-and-curtain"),
        Try("No resistor", "delay", dict(net="CLK", zs=15, zl=1e6), "Overshoot: about 48 %. The orange line rings.", ("Overshoot at load", "48")),
        Try("33 Ω in series: 15 + 33 = 48", "delay", dict(net="CLK", zs=48, zl=1e6), "Overshoot: about 2 %. The ringing is gone.", ("Overshoot at load", "2.")),
        Try("50 Ω at the far end", "delay", dict(net="CLK", zs=15, zl=50), "No overshoot, but the chip gets only about 2.5 V.", ("Settled level", "2.5")),
        "<b>On your board:</b> for one driver and one receiver, start with a series resistor right beside the driver."]),
    Lesson("Practical trick: cut under a wide pad", [
        "A capacitor pad that is wider than a 50 Ω track is a wide piece of pipe, so its impedance is low. Cut away the ground right under the pad, and the nearest ground is one layer deeper. The impedance comes back up.",
        ("gif", "pad-ground-cut"),
        Try("Whole ground under the pad", "tdr", dict(net="SIG"), "Lowest reading: about 42 Ω, at the pad.", ("Lowest reading", "41."), "pad-no-cut"),
        Try("A cut 1.3 times the pad", "tdr", dict(net="SIG"), "It stays between 50 and 52 Ω.", ("Highest reading", "51."), "pad-cut-1.3x"),
        "Start with 1.3 times the pad, then simulate and adjust, because the right size depends on your layers. Keep whole ground on the next layer, put ground vias close by, and let no other track cross the cut."]),
    Lesson("4. Crosstalk", [
        "Two boats float side by side. One rocks, and its waves rock the other one too. In shallow water the bottom calms the waves. The ground layer is the bottom of the lake.",
        ("gif", "boats-and-ground"),
        Try("The whole board, 0.5 ns edge", "crosstalk", dict(rise=0.5), "DATA1 puts 256 mV on DATA0.", ("Near-end noise", "256")),
        Try("The same with a 2 ns edge", "crosstalk", dict(rise=2), "The noise falls to 76 mV.", ("Near-end noise", "76")),
        "<b>On your board:</b> leave about 3 times the height above ground between fast tracks, keep the side-by-side part short, and keep the ground whole."]),
    Lesson("5. Capacitors keep the supply quiet", [
        "The town's pump is far away, so houses have a small tank on the roof. A capacitor beside a chip is such a tank.",
        "Its impedance makes a V. It works best at the bottom, the self-resonance. Two different values can make a peak between their Vs.",
        ("math", r"f_0 = \dfrac{1}{2\pi\sqrt{LC}}"),
        ("gif", "capacitor-v-curves"),
        Try("The demo board's supply", "pdn", {}, "Meets target up to 6.4 MHz. The tab Each capacitor on its own shows the Vs.", ("Meets target up to", "6.39")),
        Try("Without C3 and C6", "pdn", dict(skip="C3, C6"), "Only up to 5 MHz now, so those two did useful work.", ("Meets target up to", "4.99")),
        "<b>On your board:</b> put small capacitors right beside the supply pins, with short, wide tracks and their own ground vias."]),
    Lesson("6. Ground bounce", [
        "Four people empty their sinks into one thin drain at the same moment. The water backs up, even in a sink nobody used. The sinks are a chip's outputs, and the drain is its ground pin.",
        ("gif", "ground-bounce-sinks"),
        ("math", r"V = L \times \dfrac{\Delta I}{\Delta t}"),
        Try("8 outputs, 1 ns edge", "bounce", dict(component="U2", outputs=8, rise=1), "Peak: 1.08 V, above the 0.8 V where a low can be read as a high.", ("Peak bounce", "1084")),
        Try("Only 4 at a time", "bounce", dict(component="U2", outputs=4, rise=1), "Peak: 0.66 V.", ("Peak bounce", "662")),
        Try("8 outputs, 3 ns edge", "bounce", dict(component="U2", outputs=8, rise=3), "Peak: about 0.38 V. The slower edge helps most.", ("Peak bounce", "375")),
        "<b>On your board:</b> use slow drive settings, about 33 Ω in series with fast outputs, and a via of its own for every ground pin."]),
    Lesson("7. Cables and filters", [
        "Your board is a tank with a little dirt in the water. A long hose spreads the dirt all over the garden. So put a strainer exactly where the hose leaves the tank: a filter at the connector.",
        ("gif", "hose-and-strainer"),
        "<b>Differential mode</b> goes out on one wire and back on the other, so its fields cancel. <b>Common mode</b> goes the same way on both wires and comes home through the space around the cable. That loop is huge.",
        ("gif", "two-hoses-common-mode"),
        Try("One 100 nF capacitor", "filter", dict(kind="C", C=100), "More than 20 dB from 0.65 to 658 MHz.", ("More than 20 dB", "647 kHz")),
        Try("One 1 µF capacitor", "filter", dict(kind="C", C=1000), "Better at low frequency. The upper end stays at 658 MHz, because only the inductance counts there.", ("More than 20 dB", "64.9 kHz"))]),
    Lesson("Design a filter", [
        "Example: a vehicle input of 9 to 32 V, 1 A at 9 V, switching at 1 MHz, limit CISPR 25 Class 5. Put in your own values.",
        "A <b>pi filter</b> is two tanks with a heavy water wheel between them. It takes away differential noise.",
        ("gif", "pi-filter-tanks"),
        "Below its resonance it does nothing, at the resonance noise gets stronger, and above it the filter works, until the parts reach their own self-resonance.",
        ("gif", "pi-filter-sweep"),
        "1. The noise is 89 dBµV, the limit is 34, and 6 dB are for safety. So you need 61 dB.<br>2. Choose the resonance, then the inductor:",
        ("math", r"f_0 = \dfrac{f}{10^{A/40}} \approx 30\ \mathrm{kHz} \qquad L = \dfrac{1}{(2\pi f_0)^2 C} \approx 5\ \mathrm{\mu H}"),
        "3. Take 6.8 µH, and capacitors that still have 5.6 µF at 32 V.",
        Try("Check the design", "filter", dict(kind="LC", C=5600, L=6.8, esr=3, esl=1.2, dcr=0.03, cpar=5, rs=0.01, rl=50), "At 1 MHz the orange line, perfect parts, removes about 63 dB. Blue is the real filter.", ("Capacitor self-resonance", "1.94")),
        "4. Add damping, or the filter rings when you plug it in:",
        ("gif", "filter-damping"),
        "A <b>common mode choke</b> is a gate. Opposite flows pass, equal flows are held back. Two capacitors to the case lead the noise home.",
        ("gif", "common-mode-choke"),
        "At a vehicle input, the order is: connector, fuse, TVS diode, choke, pi filter, converter. Mains filters need safety rated X and Y capacitors, so have them checked by someone qualified."]),
]


def values_for(t: Try, a, board):
    """Everything the form needs: the experiment's own values, and defaults for the rest."""
    v = {**defaults(a, board), **t.values}
    for f in a.fields:
        if f.kind == "pad" and f.of in t.values and f.key not in t.values:      # a new net needs matching pads
            v[f.key] = pad_default(board, a, f, v[f.of])
    return v


def formula(tex, color="#efefef", scale=2.0):
    """A formula as a picture, drawn by matplotlib."""
    buf = io.BytesIO()
    with rc_context({"mathtext.fontset": "cm", "savefig.transparent": True}):
        mathtext.math_to_image(f"${tex}$", buf, prop=FontProperties(size=17), dpi=72 * scale, format="png", color=color)
    pm = QtGui.QPixmap(); pm.loadFromData(buf.getvalue()); pm.setDevicePixelRatio(scale)
    return pm


class LearnWindow(W.QDialog):
    """Stays open beside the main window, which it fills in."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Learn EMI and EMC basics")
        self.resize(880, 820)
        lay = W.QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        self.list = W.QListWidget(); self.list.setAccessibleName("Lessons"); self.list.setFixedWidth(290)
        self.list.addItems([x.name for x in LESSONS])
        self.area = W.QScrollArea(); self.area.setWidgetResizable(True); self.area.setFrameShape(W.QFrame.NoFrame)
        self.area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        lay.addWidget(self.list); lay.addWidget(self.area, 1)
        self.list.currentRowChanged.connect(self.show_lesson)
        self.list.setCurrentRow(0)

    def show_lesson(self, i):
        host = W.QWidget(); lay = W.QVBoxLayout(host); lay.setContentsMargins(20, 16, 20, 20); lay.setSpacing(12)
        title = W.QLabel(LESSONS[i].name); title.setObjectName("title"); title.setWordWrap(True); lay.addWidget(title)
        self.buttons = []
        for p in LESSONS[i].parts:
            if isinstance(p, Try):
                lay.addWidget(self._try(p))
                continue
            q = W.QLabel()
            if isinstance(p, str):
                q.setText(p); q.setWordWrap(True); q.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            elif p[0] == "math":
                q.setPixmap(formula(p[1])); q.setAlignment(QtCore.Qt.AlignCenter)
            else:
                m = QtGui.QMovie(str(FILES / f"{p[1]}.gif"), parent=q)
                m.jumpToFrame(0); s = m.currentPixmap().size()
                m.setScaledSize(s.scaled(440, 460, QtCore.Qt.KeepAspectRatio))
                q.setMovie(m); q.setAlignment(QtCore.Qt.AlignCenter); m.start()
            lay.addWidget(q)
        more = W.QLabel(f'<a style="color:#8cc0f5" href="{MORE}">Read the full lesson, with every step and formula</a>')
        more.setOpenExternalLinks(True); lay.addWidget(more)
        lay.addStretch()
        self.area.setWidget(host)

    def _try(self, t):
        box = W.QGroupBox("Try it"); lay = W.QVBoxLayout(box)
        head = W.QLabel(f"<b>{t.label}</b>"); head.setWordWrap(True); lay.addWidget(head)
        look = W.QLabel(t.look); look.setWordWrap(True); look.setObjectName("soft"); lay.addWidget(look)
        row = W.QHBoxLayout()
        fill, run = W.QPushButton("Fill in"), W.QPushButton("Fill in and run")
        fill.setToolTip("Opens the lesson's board and puts the values into the main window. Then press Run there")
        fill.setAccessibleName(f"Fill in: {t.label}"); run.setAccessibleName(f"Fill in and run: {t.label}")
        fill.clicked.connect(lambda: self.main.set_up(t)); run.clicked.connect(lambda: self.main.set_up(t, run=True))
        row.addWidget(fill); row.addWidget(run); row.addStretch(); lay.addLayout(row)
        self.buttons.append((fill, run))
        return box
