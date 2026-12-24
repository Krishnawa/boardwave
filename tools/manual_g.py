"""Pictures of the Whole board tools. Needs KiSI, see install.sh."""
import tempfile

sys.path.insert(0, "tests")
from make_pair_board import board_text

w.open_board("examples/demo_board.kicad_pcb"); spin(0.6)
go("missing"); shot("missing")
go("allimpedance", 1); shot("allimpedance")
go("chip", 1, inputs="J1.1=12", loads="U2=2"); shot("chip")
pair = Path(tempfile.mkdtemp()) / "pair.kicad_pcb"
pair.write_text(board_text())
w.open_board(str(pair)); spin(0.6)
go("pairs", 1, net="USB_DP"); shot("pairs")
go("tree", inputs="J1.1=5", loads="U2=1, U3=0.1"); shot("tree")
go("rails", inputs="J1.1=5", loads="U2=1, U3=0.1"); shot("rails")
