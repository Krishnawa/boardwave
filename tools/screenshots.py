"""Drives the real app and saves the screenshots used in the manual. Run under a display (or xvfb-run)."""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_API", "pyside6")
from PySide6 import QtCore, QtGui, QtWidgets as W

from boardwave import app as A

OUT = Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
qa = W.QApplication([])
qa.setStyle("Fusion"); qa.setStyleSheet(A.QSS)
w = A.Main(); w.show()
errors = []
W.QMessageBox.warning = lambda *a: errors.append(a[-1])
W.QMessageBox.information = lambda *a: errors.append(a[-1])


def spin(sec):
    end = time.time() + sec
    while time.time() < end:
        qa.processEvents(QtCore.QEventLoop.AllEvents, 20)
        time.sleep(0.005)


def shot(name, frame=None):
    if frame is not None and w.nframes:
        w.timer.stop(); w.play.setText("Play"); w.slider.setValue(int(frame * (w.nframes - 1)))
    spin(0.4)
    w.pl.render()
    img = w.grab()
    if w.views.currentIndex() == 0:         # the GL view is drawn by VTK, so paste its own image in
        rgb = w.pl.screenshot(return_img=True)
        h, wd, _ = rgb.shape
        q = QtGui.QImage(rgb.tobytes(), wd, h, 3 * wd, QtGui.QImage.Format_RGB888)
        p = QtGui.QPainter(img)
        p.drawImage(QtCore.QRect(w.pl.mapTo(w, QtCore.QPoint(0, 0)), w.pl.size()), q)
        p.end()
    img.save(str(OUT / f"{name}.png"))
    print("shot", name, flush=True)


def go(key, view=0, plot=None, wait=240, during=None, **inputs):
    w.menu.setCurrentRow(w.row_of[key])
    for k, v in inputs.items():
        q = w.inputs[k]
        q.setCurrentText(v) if isinstance(q, W.QComboBox) else q.setText(v)
    w.views.setCurrentIndex(view)
    w.run()
    t = time.time()
    while w.worker and time.time() - t < wait:
        spin(0.1)
        if during:
            during(time.time() - t)
    if errors:
        print("ERROR", key, errors); errors.clear()
    if plot:
        for i in range(w.plots.count()):
            if w.plots.tabText(i) == plot:
                w.plots.setCurrentIndex(i)
    spin(0.3)


if __name__ == "__main__":
    exec(Path(sys.argv[1]).read_text())
    w.close()
