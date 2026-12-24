![BoardWave: a scientist and an engineer test a circuit board in an EMC chamber](docs/images/banner.png)

# BoardWave

Signal, power and field simulation for KiCad boards, in 3D and 2D, on Linux. It opens `.kicad_pcb` files directly and uses openEMS for full-wave runs.

![A wave moving along two coupled tracks, simulated with openEMS](docs/images/wave.gif)

It checks the whole board for impedance, differential pairs, USB, PCIe, DDR and other interfaces, return paths, via stubs, power tree, voltage drop and missing data, and puts the worst problems first in one report. **Try a fix** moves a capacitor or adds a via on a copy and compares before and after. For single nets it covers trace impedance (live, while you change the size), delay, TDR, reflections, eye diagram, termination, export to SPICE and Touchstone, crosstalk, supply dip, DC drop and current density, supply impedance and capacitors, filters with common mode chokes, ground bounce, heat, near field and emissions, live full-wave runs, and antenna design.

The **Calculators** section works without a board: 13 small tools for track width, vias, pads, termination, crosstalk, capacitors, current and antennas. Each has a live 3D and 2D drawing with dimensions, graphs, and an Auto button that finds the values you don't know.

![The capacitor calculator](docs/images/calc-caps.png)

Every result can be exported to Blender as an animation, in a realistic and a futuristic look.

![A reflection on the demo board, rendered in Blender in both looks](docs/images/blender.png)

![Crosstalk map of the demo board](docs/images/crosstalk.png)

## Install and run

The current version is **0.4.0 beta 1**. [What is new](CHANGELOG.md)

    git clone --depth 1 https://github.com/Krishnawa/boardwave.git
    cd boardwave
    ./install.sh                             # Ubuntu 24.04 or similar, builds openEMS (5 to 15 minutes)
    boardwave examples/demo_board.kicad_pcb  # open the demo board
    boardwave --list                         # every analysis and its inputs, for use without the window
    ./uninstall.sh

To update later: `git pull`, then `./install.sh` again. It skips openEMS and asks for no password.

The user manual covers the inputs, how to read each result, accuracy and limits: [read it here](docs/manual.md) or as a [PDF](docs/BoardWave-manual.pdf). The [plan](docs/plan.md) lists what comes next. [KiCad fields](docs/kicad-fields.md) lists the part data BoardWave reads from your project. New to EMI and EMC? The **Learn** button in the app opens short lessons that fill in the experiments for you. There are also [tutorial videos](docs/videos/README.md) for every tool.

Results have been checked against known formulas and openEMS, not against lab measurements.

## What is in here

| Folder | Contents |
|---|---|
| `boardwave/` | The program. `analyses.py` lists the analyses; both the window and the command line are built from it. |
| `kicad_plugin/` | The KiCad toolbar button |
| `examples/` | The demo board and the script that makes it |
| `tests/` | Checks against known formulas: `python -m pytest tests` |
| `tools/` | Scripts that retake the manual's screenshots and rebuild the PDF |

Licence: GPL-3.0-or-later. The whole-board tools run [KiSI](https://github.com/riehlies/kisi), a separate program under GPL-3.0-only that `install.sh` downloads.
