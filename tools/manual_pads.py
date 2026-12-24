import tempfile
sys.path.insert(0, str(Path("tests").resolve()))
from make_pad_board import board_text

f = Path(tempfile.mkdtemp()) / "pad-board.kicad_pcb"
f.write_text(board_text(cut=1.3))
w.open_board(str(f)); spin(0.6)
go("tdr", net="SIG"); shot("tdr-pad")
