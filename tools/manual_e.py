# Second worked example: a real four-layer watch board (path in BOARDWAVE_WATCH)
w.open_board(os.environ["BOARDWAVE_WATCH"]); spin(0.6)
for q in (w.pl,):
    q.camera.zoom(1.25)
shot("watch-open")
go("impedance", view=1, width="0.508", plot="Impedance against width"); shot("watch-impedance")
go("crosstalk", view=1); shot("watch-crosstalk")
