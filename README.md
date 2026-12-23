# BoardWave

Signal, power and field simulation for KiCad boards, in 3D and 2D, on Linux. It opens `.kicad_pcb` files directly and uses openEMS for full-wave runs.

    ./install.sh                             # Ubuntu 24.04 or similar, builds openEMS (5 to 15 minutes)
    boardwave examples/demo_board.kicad_pcb  # open the demo board
    boardwave --list                         # every analysis and its inputs, for use without the window
    ./uninstall.sh

Read `docs/BoardWave-manual.pdf` for the inputs, how to read each result, accuracy and limits.

| Folder | Contents |
|---|---|
| `boardwave/` | The program. `analyses.py` lists the analyses; both the window and the command line are built from it. |
| `kicad_plugin/` | The KiCad toolbar button |
| `examples/` | The demo board and the script that makes it |
| `tests/` | Checks against known formulas: `python -m pytest tests` |
| `tools/` | Scripts that retake the manual's screenshots and rebuild the PDF |

Licence: GPL-3.0-or-later.
