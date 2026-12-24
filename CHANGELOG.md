# Changes

## 0.4.0 beta 1 (25 December 2026)

A beta: it is ready to try, but some results have not been compared with real measurements. Please check anything important in another way too, and [report problems](https://github.com/Krishnawa/boardwave/issues).

### New

- **Learn:** nine short EMI and EMC lessons with animations. Their experiments fill in the tools for you.
- **Calculators:** 13 small tools that work without a board, such as track width, vias, pads, termination, capacitors and antennas.
- **Whole board:**
  - *Power and signal report* runs all the checks and lists the worst findings first.
  - *Interface check* covers USB, PCIe, DDR, HDMI, Ethernet, LVDS and MIPI.
  - *Return path check* finds plane gaps and layer changes without a ground via.
  - *Vias and their stubs* looks at every via on fast nets.
  - *Try a fix* changes a copy of the board and compares before and after.
- **Signals:** eye diagram, termination helper (also with an IBIS file), and export to SPICE and Touchstone.
- **Power:** supply dip over time.
- **Pads and ground cuts:** TDR and Reflections now show small pads, and the effect of a cut in the ground below them.
- **Blender:** realistic and futuristic looks, solder joints, and an animation that loops.

### Known limits

- Linux only, tested on Ubuntu 24.04.
- The checks find problems early. They are not compliance tests, and nothing has been compared with lab measurements yet.
- The copy that *Try a fix* saves has not been opened in KiCad itself during testing. Fill its zones again (press B) before you use it.
- An IBIS file gives only the driver's resistance, edge time and voltage.
- The report takes about 4 minutes on a board with 429 nets.
- *Filter on the board* leaves out a capacitor from the return wire to the case.
- The KiCad button was tested with KiCad's Python, not by clicking it in KiCad.

## 0.3.0

Whole-board checks with KiSI: missing data, impedance of every track, differential pairs, power tree, voltage drop on all supplies, supply impedance at a chip.

## 0.2.0

Picking on the board, part data, heat, reflections, filters on the board, and Blender animations.

## 0.1.0

First version.
