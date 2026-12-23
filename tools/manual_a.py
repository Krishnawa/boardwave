D = "examples/demo_board.kicad_pcb"


def show(text):
    w.map_box.setCurrentIndex(next(i for i in range(w.map_box.count()) if text in w.map_box.itemText(i)))
    spin(0.3)


w.open_board(D); spin(0.6); shot("open")
dlg = A.StackupDialog(w.board, w); dlg.show(); spin(0.4); dlg.grab().save(str(OUT / "stackup.png")); dlg.close()
go("impedance", view=1, width="0.36", plot="Impedance against width"); shot("impedance")
go("delay", net="CLK"); shot("delay", 0.33)
go("tdr", net="SLOT_NET"); shot("tdr")
go("crosstalk", view=1); shot("crosstalk")
