D = "examples/demo_board.kicad_pcb"


def show(text):
    w.map_box.setCurrentIndex(next(i for i in range(w.map_box.count()) if text in w.map_box.itemText(i)))
    spin(0.3)


w.open_board(D); spin(0.6)
go("dc", view=1, net="+3V3", start="U1.2", loads="U2.8=1, U2.7=1", ret_source="U1.1", ret_loads="U2.4=1, U2.5=1")
show("Current density on +3V3, In2.Cu"); shot("dc")
go("pdn", net="+3V3", view=1); shot("pdn", 0.62)
go("filter"); shot("filter")
go("bounce", component="U2"); shot("bounce", 0.25)
go("nearfield", net="CLK"); show("H-field"); shot("nearfield")
