![BoardWave: a scientist and an engineer test a circuit board in an EMC chamber](docs/images/banner.png)

# BoardWave

Signal, power and field simulation for KiCad boards, in 3D and 2D, on Linux. It opens `.kicad_pcb` files directly and uses openEMS for full-wave runs.

![A wave moving along two coupled tracks, simulated with openEMS](docs/images/wave.gif)

It covers trace impedance, delay, TDR, crosstalk, DC drop and current density, supply impedance and capacitors, filters, ground bounce, near field and emissions, live full-wave runs, and antenna design.

![Crosstalk map of the demo board](docs/images/crosstalk.png)

## Install and run

    git clone --depth 1 https://github.com/Krishnawa/boardwave.git
    cd boardwave
    ./install.sh                             # Ubuntu 24.04 or similar, builds openEMS (5 to 15 minutes)
    boardwave examples/demo_board.kicad_pcb  # open the demo board
    boardwave --list                         # every analysis and its inputs, for use without the window
    ./uninstall.sh

The user manual covers the inputs, how to read each result, accuracy and limits: [read it here](docs/manual.md) or as a [PDF](docs/BoardWave-manual.pdf). The [plan](docs/plan.md) lists what comes next. There are also [tutorial videos](docs/videos/README.md) for every tool.

Results have been checked against known formulas and openEMS, not against lab measurements.

## What is in here

| Folder | Contents |
|---|---|
| `boardwave/` | The program. `analyses.py` lists the analyses; both the window and the command line are built from it. |
| `kicad_plugin/` | The KiCad toolbar button |
| `examples/` | The demo board and the script that makes it |
| `tests/` | Checks against known formulas: `python -m pytest tests` |
| `tools/` | Scripts that retake the manual's screenshots and rebuild the PDF |

Licence: GPL-3.0-or-later.
