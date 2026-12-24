"""Pictures of the Calculators section."""


def settle():
    spin(0.1)
    while c.job or c.next or c.wait.isActive():
        spin(0.05)
    spin(0.3)


def picture(name):
    img = w.grab()
    if c.views.currentIndex() == 0:         # the GL view is drawn by VTK, so paste its own image in
        rgb = c.pl.screenshot(return_img=True)
        h, wd, _ = rgb.shape
        p = QtGui.QPainter(img)
        p.drawImage(QtCore.QRect(c.pl.mapTo(w, QtCore.QPoint(0, 0)), c.pl.size()), QtGui.QImage(rgb.tobytes(), wd, h, 3 * wd, QtGui.QImage.Format_RGB888))
        p.end()
    img.save(str(OUT / f"{name}.png"))
    print("shot", name, flush=True)


w.a_calc.setChecked(True); c = w.calc; settle()
c.views.setCurrentIndex(1)
c.now["w"] = None; c.find(); settle(); picture("calc-2d")
c.views.setCurrentIndex(0)
c.menu.setCurrentRow(c.row_of["padcut"]); settle(); picture("calc-3d")
c.menu.setCurrentRow(c.row_of["capacitors"]); settle(); c.find(); settle(); picture("calc-caps")
