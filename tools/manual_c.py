D = "examples/demo_board.kicad_pcb"
state = {}


def show(text):
    w.map_box.setCurrentIndex(next(i for i in range(w.map_box.count()) if text in w.map_box.itemText(i)))
    spin(0.3)


def live(t):
    st = getattr(w, "live_state", None)
    if st and st["top"] and "live" not in state and len(list(w.folder.glob("**/Et_*.vtr"))) > 48:
        state["live"] = 1
        shot("live")


w.open_board(D); spin(0.6)
go("fullwave", view=1, net="DATA0", net2="DATA1", during=live)
shot("fullwave", 0.3)
show("Near H"); shot("fullwave-nearfield")
from boardwave.draw import save_movie
save_movie(w.maps[0], w.board, str(OUT / "wave.gif"), fps=18)
