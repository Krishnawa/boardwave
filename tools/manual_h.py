"""Pictures of the signal checks, the eye, the supply dip and the report. Needs KiSI, see install.sh."""
import tempfile

sys.path.insert(0, "tests")
from make_pair_board import board_text

w.open_board("examples/demo_board.kicad_pcb"); spin(0.6)
go("report", 1, inputs="J1.1=12", loads="U2=2"); shot("report")
go("returns", 1); shot("returns")
go("termination", 1, net="CLK", rise="1"); shot("termination")
go("dip", 1, inputs="J1.1=12", loads="U2=2"); shot("dip")
go("tryfix", 1, changes="move C2 61.0,34.5; add 1uF 0402 63.5,34.5", inputs="J1.1=12", loads="U2=2"); shot("tryfix")
go("export", 1, net="CLK", more="RF_50R"); shot("export")
pair = Path(tempfile.mkdtemp()) / "pair.kicad_pcb"
pair.write_text(board_text())
w.open_board(str(pair)); spin(0.6)
go("interfaces", 1); shot("interfaces")
go("eye", 1, net="USB_DP", rate="5", rise="0.05", swing="1", pf="0.5"); shot("eye")

