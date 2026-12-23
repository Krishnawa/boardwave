D = "examples/demo_board.kicad_pcb"
from boardwave import dialogs


def show(text):
    w.map_box.setCurrentIndex(next(i for i in range(w.map_box.count()) if text in w.map_box.itemText(i)))
    spin(0.3)


w.open_board(D); spin(0.6)
go("live", net="CLK"); show("Electric field"); shot("trace-live")
go("reflect", net="SLOT_NET"); shot("reflect", 0.35)
go("thermal", heat="U1=0.6, U2=0.4"); shot("thermal", 0.7)
d = dialogs.PartData(w.board, w); d.show(); d.tree.topLevelItem(3).setExpanded(True); spin(0.4); d.grab().save(str(OUT / "part-data.png")); d.close()
d = dialogs.BlenderDialog(w.board, w.result, w.maps[0], w); d.folder.setText("/home/me/projects/demo"); d.show(); spin(0.4); d.grab().save(str(OUT / "blender-export.png")); d.close()
