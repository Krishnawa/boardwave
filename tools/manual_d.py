def show(text):
    w.map_box.setCurrentIndex(next(i for i in range(w.map_box.count()) if text in w.map_box.itemText(i)))
    spin(0.3)


go("antenna", kind="Patch", view=0)
show("Surface current"); shot("antenna")
from boardwave.draw import save_result
from pathlib import Path as P
save_result(w.result, None, "/tmp/run/out/ant")
P("/tmp/run/ant_summary.txt").write_text(str(w.result.summary) + str(w.result.data["history"]))
for i in range(w.plots.count()):
    if w.plots.tabText(i) == "Radiation pattern":
        w.plots.setCurrentIndex(i)
w.center.setSizes([330, 580]); spin(0.4); shot("antenna-pattern")
