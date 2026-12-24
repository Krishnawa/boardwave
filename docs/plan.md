# BoardWave plan

BoardWave is a Linux desktop program that opens a KiCad board and shows its signal, power and field behaviour in 2D and 3D. The first version covers every item you listed at least in basic form. The working name can change.

## Inputs needed from you

Only the board file is required to start. Everything else has a default, and results are only as good as the defaults you replace.

| Input | Where it comes from | Default if missing | Used by |
| --- | --- | --- | --- |
| `.kicad_pcb` file with zones filled (press B in KiCad) | Your KiCad project | None, required | Everything |
| Stackup: copper and dielectric thickness, εr, loss tangent | KiCad Board Setup, or your fab’s stackup sheet | FR-4, εr 4.5, tan δ 0.02, 35 µm copper | Impedance, crosstalk, TDR, full wave |
| Nets to study: aggressor, victim, clock, RF feed | You pick them in the app | Longest nets | Crosstalk, TDR, full wave |
| Signal rise time and voltage swing | Driver IC datasheet or IBIS file | 0.5 ns, 3.3 V | Delay, crosstalk, TDR, ground bounce |
| Driver and load impedance | IC datasheet | 50 Ω | TDR, full wave |
| Supply net, source pad, load pads and load current | Your power budget | None, you enter it | DC drop, current density |
| Capacitor value, ESR, ESL and quantity | Capacitor datasheet or vendor SPICE model | Typical values by package size | Filter and decoupling simulation |
| Allowed supply ripple and transient current | Load IC datasheet | 5 % and 1 A | Target impedance |
| Highest frequency of interest | Fastest edge: about 0.35 ÷ rise time | 6 GHz | Full wave mesh |
| Antenna frequency, type and board material | Your radio specification | 2.45 GHz patch on FR-4 | Antenna tools |

## How it is built

One Linux desktop app reads the KiCad board directly and chooses between two kinds of solver. Fast solvers answer in seconds on the whole board. openEMS solves the full Maxwell equations on a small region you select, which takes minutes to hours.

| Tool | Role |
| --- | --- |
| KiCad | Source of the board. The app reads `.kicad_pcb` itself, and a toolbar button in KiCad saves the board and opens it in the app. |
| openEMS | Full wave solver: moving waves, E-field, H-field, S-parameters, near field, far field, antennas. |
| Built-in fast solvers | Impedance, delay, crosstalk, TDR, DC drop, current density, capacitors, ground bounce. |
| KiSI | Separate checker for the whole board: impedance of every track, differential pairs, power tree, supply impedance at a chip. |
| Blender | Optional. Receives a 3D model of the board and fields for presentation images and films. |
| FreeCAD | Optional. Receives the board as STEP for enclosure and mechanical work. |

Blender and FreeCAD are export targets, not part of the solving. The app has its own 3D view, so you do not need either one to see results.

## Features and how each one is calculated

| You asked for | Method in version 0.1 | What you see |
| --- | --- | --- |
| Wave propagation and delay | Line model of the whole net, or openEMS for a region | Moving edge on the 2D and 3D board, delay in ps |
| Real time wave propagation | openEMS writes each time step while it runs | The wave appears on the board during the run |
| Crosstalk heat map | 2D field solve of every parallel pair | Tracks coloured by coupling, table of worst pairs in mV |
| Trace impedance over frequency | 2D field solve with skin effect, dielectric loss and dispersion | Impedance, loss and width plots |
| Impedance by TDR | Chain of line sections along the net, including plane gaps and vias | TDR curve in ohms, S-parameters |
| Microstrip electric field | Same 2D field solve | Cross-section with field arrows |
| Near field, E-field, H-field | Current and charge model of a net, or openEMS | Heat map at a chosen height above the board |
| Radiated emission estimate | Far field of one net against the CISPR 32 class B limit | Spectrum plot |
| Filter and decoupling capacitors | Plane pair grid with each capacitor’s ESR, ESL and mounting | Impedance against target, filter attenuation |
| Current density, voltage drop, DC resistance | Sheet conductor grid on every copper layer with vias | Heat maps per layer, table per load |
| Ground bounce | Switching circuit with inductance taken from the ground vias | Voltage against time and against output count |
| Antenna design | Textbook sizes, then openEMS runs that tune the length | Match, gain, pattern, KiCad footprint |

## Phases

1. **Version 0.1, Linux:** all features above, KiCad toolbar button, export to Blender and FreeCAD, user manual.
2. **Version 0.2, accuracy on your boards:** compare against a board you have measured, coupling between layers.
3. **Version 0.3, whole board:** missing data, impedance of every track, differential pairs, power tree, voltage drop on all supplies, supply impedance at a chip. Done with KiSI.
4. **Version 0.4, signal and power depth:** interface check, eye diagram, via stubs, return paths, termination with IBIS files, supply dip, SPICE and Touchstone export, try a fix, one report. Done.
5. **Later, EMC depth:** cable and enclosure radiation, connector models, plane edge radiation.
6. **Windows:** the app itself is portable Python and Qt. The work is packaging openEMS and an installer.

## Limits to know about

- Simulation finds problems early. It does not replace a lab EMC test, because cables and enclosures often dominate emissions.
- Full wave runs cover a region, not a whole dense board. Memory and time grow quickly with detail.
- KiCad 11 is planned to remove the plugin interface that today’s toolbar button uses, so the button will need a rewrite for KiCad 11. Opening board files directly is not affected ([KiCad developer docs](https://dev-docs.kicad.org/en/apis-and-binding/pcbnew/)).
- openEMS is under the GPL licence, so BoardWave is planned as GPL version 3 too.
