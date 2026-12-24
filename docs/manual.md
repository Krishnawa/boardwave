# BoardWave user manual

BoardWave 0.4.0 beta 1 for Linux. It opens a KiCad board and shows how signals, power and fields behave on it, in 3D and 2D. All screenshots come from the program itself, running the demo board in `examples/` unless the text says otherwise.

## 1. What it does

| You want to see | Open this analysis | Solver | Typical time |
|---|---|---|---|
| What is still missing before you can trust a result | Missing data | KiSI | a few s |
| Every signal track against its target impedance | Impedance of every track | KiSI | seconds, 2 to 6 minutes on a dense board |
| Impedance, length, skew and loss of differential pairs | Differential pairs | KiSI | seconds to a few minutes |
| Who feeds whom, and where power is lost | Power tree | KiSI | a few s |
| Voltage at every chip, through all supplies | Voltage drop on all supplies | KiSI and fast | seconds |
| Which capacitors help one chip | Supply impedance at a chip | KiSI | seconds |
| Trace impedance over frequency, microstrip electric field | Trace impedance | Fast | 1 s |
| A real trace's impedance, live while you change its size | Live trace impedance | Fast | under 1 s |
| Wave propagation and delay | Wave propagation and delay | Fast | 1 s |
| Where and why a signal reflects | Reflections (openEMS) | openEMS | 20 s and up |
| Impedance along a net | TDR impedance | Fast | 1 s |
| Crosstalk heat map | Crosstalk map | Fast | 1 to 25 s |
| Voltage drop, current density, DC resistance | DC drop and current density | Fast | a few s |
| Supply impedance and decoupling capacitors | Supply impedance and capacitors | Fast | a few s |
| The real filter on your board, with common mode chokes | Filter on the board | Fast | 1 s |
| Filter capacitor behaviour, without a board | Filter calculator | Fast | instant |
| Ground bounce | Ground bounce | Fast | instant |
| Heat map and part temperatures | Heat and temperature | Fast | 1 s |
| Near-field E and H, radiated emission estimate | Near field and emissions | Fast | a few s |
| Real-time wave, S-parameters, E-field, H-field | Full wave (openEMS) | openEMS | 10 s to several minutes |
| Antenna size, match, gain and pattern | Antenna design (openEMS) | openEMS | 1 to 4 minutes |
| Sizes and values without a board: width, gap, via, resistor, capacitor and more | Calculators | Fast | instant |

The **fast** solvers use formulas and field solves on the board's cross-section and copper. Use them first, on every net. **openEMS** solves Maxwell's equations on the real geometry. Use it to confirm the few nets that matter. **KiSI** is a separate open-source checker that goes through the whole board at once.

## 2. Install

You need Ubuntu 24.04, or a similar Debian-based system, about 3 GB of free disk space and an internet connection.

```
git clone --depth 1 https://github.com/Krishnawa/boardwave.git
cd boardwave
./install.sh
```

The script asks for your password once, to install system packages. It then builds openEMS, which takes 5 to 15 minutes, and downloads KiSI at a fixed version. If your computer has no Node.js 18 or newer, which KiSI needs, a copy only for BoardWave is added. Everything else goes into your home folder. Start the program with `boardwave`, or from the applications menu.

To update an installed copy, get the new version and run `./install.sh` again. openEMS is already built, so this takes about a minute and asks for no password.

To remove it, run `./uninstall.sh`.

**KiCad button.** The installer adds a BoardWave button to every KiCad version you have already started. If KiCad was new, start it once and run `install.sh` again. In the PCB editor, choose **Tools > External Plugins > BoardWave**. The button hands over a copy of the board, so your project file is never changed.

KiCad from Flathub works too. It runs in a sandbox and can't start other programs, so the installer adds a small user service, `boardwave-kicad`. It watches one folder, `~/.cache/boardwave/requests`, and opens the board when the button puts a request there.

**You don't need the button.** BoardWave opens `.kicad_pcb` files directly.

## 3. What BoardWave needs from you

BoardWave reads tracks, vias, zones, pads and the stackup from the KiCad file. These things aren't in the file, so check or enter them:

| Input | Where to find it | Why it matters |
|---|---|---|
| Layer thickness, εr and loss tangent | Your board maker's stackup sheet | Sets every impedance and delay. This is the most important one. |
| Rise time of the driver | Chip datasheet or IBIS file | Sets crosstalk, reflections and emissions, more than clock frequency does |
| Driver and load impedance | Chip datasheet | Sets reflections. Enter `1e6` for a CMOS input. |
| Load current for each supply pin | Chip datasheet | Voltage drop and current density |
| Allowed ripple and load step | Chip datasheet | Target supply impedance |
| Capacitance at your supply voltage | Capacitor maker's curves | A ceramic part can lose more than half its value under DC voltage |
| Package inductance per pin | Datasheet or IBIS file | Ground bounce |
| Current, on-resistance and thermal resistance of parts | Datasheets, typed in **Part data** or as KiCad fields | Heat map |
| Leakage or coupling of a common mode choke | Choke datasheet | Filter on the board |

**Before you open a board:** fill the zones in KiCad (press **B**) and save. Unfilled zones are missing planes.

## 4. The window

![The main window with the demo board open](images/open.png)

- **Left:** the list of analyses, the inputs for the chosen one, and **Run** (Ctrl+Enter).
- **Centre:** the board. Switch between **3D view** and **2D view**. **Show** chooses which result is painted on it, and **Copper** shows one layer at a time.
- **Below the board:** plots. Move the mouse over a curve to read its values.
- **Right:** the main numbers, warnings in yellow, and tables.

The board always opens centred, wherever it sits on KiCad's sheet. In 3D, drag to turn it about its own middle, scroll to zoom, and hold Shift while dragging to move. In 2D, scroll to zoom. **Fit** (F) centres the board again.

### Pick on the board

Every net, pad and part box has a small eyedropper beside it. Press it, then click a trace, pad or part in the 2D or 3D view. It is selected in the box. If you click a pad on another net, the net box follows. Press Esc to cancel.

### Part data

**Part data** lists every part, its type and what BoardWave knows about it.

![The Part data window](images/part-data.png)

- Plain values come from KiCad. **Yellow** values are guesses from the package, value or net names. **Red** ones are missing, and only you can fill them in.
- Double-click a value to change it. Identical parts are filled together unless you untick that.
- **My prefixes** is for your own designators, for example `LF` for a common mode choke. A `BW_Type` field on a part always wins.
- **Use these values** keeps them for this session. **Save to KiCad files** writes them into the project and backs up the old files first. Close the file in KiCad before you do this.
- Saving to the **schematic** is the normal way. Then run **Update PCB from Schematic** (F8) in KiCad. If you save to the **board file** instead, run **Update Schematic from PCB** and tick *Other fields*.

You can also add the fields in KiCad yourself. [This page](kicad-fields.md) lists every name.

### Learn

**Learn** opens short lessons on EMI and EMC, for anyone who is new to it: fast edges, return current, reflections, crosstalk, capacitors, ground bounce, cables and filters. Each one starts with an everyday picture, then shows the same thing on a board.

![A lesson with its experiments](images/learn.png)

Every lesson has a few **Try it** boxes. **Fill in** opens the lesson's own small board, chooses the tool and puts in the values, so you can look at them first and press **Run** yourself. **Fill in and run** does all of it. The box says which number to look for. The Learn window stays open beside the main window. To go back to your own board, use **Open board**.

### Check the stackup first

Click **Stackup**. If KiCad's values don't match your board maker's sheet, change them here. The change lasts until you close the board and doesn't alter the KiCad file. To make it permanent, change it in KiCad under **Board Setup > Physical Stackup**.

![The stackup window](images/stackup.png)

## 5. Whole board

These tools check the complete board in one go. Use them first to find the nets and supplies that need a closer look, then open those in the other tools.

### Missing data

Start here. The list shows what the board file doesn't say, how much it matters, where to find it and where to enter it. **First** means a tool can't run without it. **Better** and **Detail** improve the numbers.

![The list of missing data](images/missing.png)

### Power and signal report

Runs all the checks of this group, one after the other, and puts the worst problems first. **Save results** stores it as `report.html`, a page you can print or send. It follows the reader's light or dark setting.

![The report on the demo board](images/report.png)

- **Serious** breaks a limit you gave or the limit of a standard. **Look at it** is close to one, or a weak spot on a clock or a known interface. **Note** only matters if that signal is fast.
- Type where power comes in and what the chips draw. Without that, the supply checks can't run, and the report says so.
- A real PCIe board with 429 nets took 4 minutes. A small board takes seconds.

### Impedance of every track

Every signal track is coloured by its distance from the target. White is on target, red is too high and blue is too low. The worst nets are at the top of the table.

![Tracks coloured by their distance from 50 Ω](images/allimpedance.png)

- **Target, single tracks** and **Target, pairs** apply to all nets. **Targets of your own** wins over both, for example `CLK=60, ETH_*=100`.
- A net class in KiCad with the impedance in its name, for example `90Z_Diff`, keeps its own target.
- Slow signals, such as buttons and LEDs, don't need a controlled impedance. Ignore their colour.
- Only the path between a net's two end pads is coloured, not side branches.

### Differential pairs

Pairs are found by their names: `_P` and `_N`, `+` and `-`, `DP` and `DN`. The table has impedance, length difference, skew, how much of the length runs coupled, and loss. The text says where most of the length difference is made.

![A pair with a detour in one line](images/pairs.png)

The picture shows a small test board whose lower line takes a 2 mm detour. The impedance jumps there, and the detour causes the 11.7 ps of skew. Take the allowed skew from your interface's standard.

### Interface check

Compares USB, PCIe, DDR, HDMI, Ethernet, LVDS and MIPI connections with the main limits of their standard: impedance, loss, reflections, skew, via stubs and, where both chips are on the board, the eye. It follows a signal through series resistors and capacitors from chip to chip.

![The USB pair of the test board passes](images/interfaces.png)

- **by name** reads the standard from the net name or its class in KiCad. Check in the table that it is right.
- For other names, pick the net and its **Standard**, or type a list such as `CAM_*=mipi_dphy, USB_D*=usb2` under **Standards by net**.
- It is an early check, not a compliance test.

### Return path check

The current of a fast signal comes back in the plane right beside its track. This tool lists the places where it can't: tracks that cross a gap in the plane, and layer changes without a ground via nearby.

![The slot under SLOT_NET, and two CLK vias far from the next ground via](images/returns.png)

**Ground via within** is worked out from the rise time: 3.8 mm at 0.5 ns. Between two different planes, such as ground and 3.3 V, it looks for a capacitor that joins them. The planes are often left out on purpose under the contacts of an edge connector, so you can ignore those places.

### Vias and their stubs

A via that is used only part of the way down leaves an unused end, called a stub. The stub swallows the signal at one frequency. The table shows that frequency for every signal via, and the distance to the next ground via. A stub is marked when it can matter for the rise time you typed.

### Power tree

Type where power comes in, for example `J1.1=5`, and what each chip draws, for example `U2=1, U3=0.1`. BoardWave follows regulators, coils, beads, fuses and small resistors from there.

![Power from the input to each chip](images/tree.png)

- Values from **Part data** are used on their own: output voltage, efficiency, input and output net, and current limit. A regulator above its limit gives a warning.
- Chips on a supply that nothing feeds are left out, and a note says which. Type a pad on that supply and its voltage to include them.
- Diodes and transistors are not followed. Type the pad behind them as another input.

### Voltage drop on all supplies

Solves every supply in the tree, one after the other, so the drop in front of a bead counts for the chips behind it.

![Voltage drop on all supplies](images/rails.png)

- The table shows the voltage that arrives at each chip and the way it took.
- **Busiest vias** under **Show** compares each via's current with an estimated limit.
- The rise of the ground is shown separately and comes on top.

### Supply impedance at a chip

Shows the supply as one chip sees it, with the inductance from each capacitor to its pins. The text names the frequencies above the target and the capacitors that would help.

![Inductance from each capacitor to the chip](images/chip.png)

**Supply impedance and capacitors** in the Power group answers a different question: how the whole plane behaves. It needs copper planes. This tool works with tracks too. The curve shows the frequencies that KiSI reports, so its corners are not sharp in reality.

### Try a fix

Tests a change before you make it in KiCad. BoardWave changes a copy of the board and shows the result before and after. Your file is only read.

![Moving C2 closer to the chip and adding a capacitor](images/tryfix.png)

Write one or more changes, with `;` between them. Places are in mm, as KiCad shows them:

| Write | It does |
|---|---|
| `move C5 62,38` | Moves a part with two pads. Add an angle to turn it: `move C5 62,38 90` |
| `add 100nF 0402 64,35 +3V3` | Adds a capacitor between this supply and ground |
| `C3=1uF` | Changes a value |
| `remove C6` | Leaves a part out |
| `via GND 40,22` | Adds a via |
| `width CLK 0.3` | Changes the width of a net's tracks |

- **Compare** chooses what to look at: the supply at a chip, or the signal on a net.
- A moved part gets new vias to its planes, or a straight track to the nearest copper of its net. The notes say when there is no free room.
- **Save results** also stores the changed copy. Open it in KiCad, fill the zones (press **B**) and run the design rule check before you use any of it.

## 6. Signals

### Trace impedance

Choose a layer, a trace width and the impedance you want.

![Electric field around a 0.36 mm trace, and impedance against width](images/impedance.png)

The top picture is the electric field around the trace. Bright means strong, and the arrows show direction. The field is strongest at the trace edges.

The plots show impedance over frequency, loss over frequency, and impedance against width. Here a 0.36 mm trace is 47.6 Ω, and **Width for 50 Ω** says 0.328 mm would hit the target.

If there is a ground pour beside the trace on the same layer, enter the gap. It lowers the impedance.

### Live trace impedance

Pick a real trace and press **Run**. The trace is coloured by its impedance along its length.

![The electric field cut moving along CLK](images/trace-live.png)

- Move **Try width**, **Try gap** and **Try height**. The impedance, field and plots change as you drag. They start at the sizes on the board, and **Back to the board's sizes** returns there.
- Choose **Electric field around…** under **Show** to see the field around the trace. Drag the slider to move the cut along it. The 2D view shows the same cut with arrows.
- Your board file is never changed. When you like a size, make the change in KiCad.

### Wave propagation and delay

Choose a net, the two pads, and the driver's rise time. Press **Play** to watch the edge travel, or drag the slider.

![A signal edge travelling along CLK](images/delay.png)

- **Delay** is the one-way travel time. CLK takes 371 ps for 56 mm.
- **Needs termination above** is the length where reflections begin to matter for this rise time. If your net is longer, terminate it or slow the edge.
- **Overshoot at load** shows ringing. Set the load impedance to `1e6` to see an unterminated input.

### TDR impedance

This does what a TDR instrument does: it sends a fast step and reads the impedance from the echo.

![TDR of a net that crosses a slot in the ground plane](images/tdr.png)

The demo net SLOT_NET crosses a 3 mm slot in the ground plane. The orange line is the impedance of each section and the blue line is what the instrument would read. The slot is really 109 Ω, but a 35 ps edge blurs it to 85 Ω. **Smallest feature this edge resolves** tells you when to expect blurring.

The other tabs show S-parameters and input impedance over frequency.

**How to use it:** flat is good. A bump upwards is a narrow section or a missing plane. A dip is a wide section or extra capacitance.

**Pads and ground cuts.** A pad wider than the trace has a lower impedance. Many designers cut the ground away under it to bring the impedance back up. BoardWave measures the real copper at every point, so the table has a row for each such pad and for the cut below it.

![TDR of a trace with a capacitor pad and a cut in the ground below it](images/tdr-pad.png)

This small board has a 50 Ω trace with a 0.95 × 0.9 mm pad, 0.2 mm above the ground. The second ground is 1.3 mm below the trace layer, except in the last row.

| Ground under the pad | BoardWave reads | openEMS |
|---|---|---|
| Solid | 41.7 Ω | 40 Ω |
| Cut 1.3 times the pad | 51.8 Ω | 51 Ω |
| Cut 2 times the pad | 62.4 Ω | 62 Ω |
| Cut 1.3 times the pad, second ground 0.2 mm below the first | 48.6 Ω | 47 Ω |

The right size of the cut depends on your stackup, so try it on your own board. Only the pad itself is counted, not the part that sits on it. Round holes that only keep the ground away from a via or a pin are ignored.

### Reflections (openEMS)

openEMS sends a pulse down the trace, and you watch it bounce.

![A pulse meeting a gap in the ground plane](images/reflect.png)

- The table lists each place that reflects, how much, and why: a missing plane, a change of width, a via, or the load.
- **Where the signal reflects** under **Show** marks the same places on the board.
- The plot shows the echo against distance, from openEMS and from the fast line model. Places closer together than the distance in the yellow note blur into one bump.
- A pad or a small ground cut is one row in the table. It counts with what it sends back at the highest frequency you entered. Its two ends send back opposite echoes that nearly cancel.
- **The net is well matched** appears only when openEMS agrees, and it gives the largest echo openEMS saw. If openEMS shows an echo that the net's shape can't explain, BoardWave says so.
- The openEMS grid is finer around pads and ground cuts, so a run on a net with pads takes two to three times as long as in version 0.3.0.

### Eye diagram

Lays all bits on top of each other as the receiver sees them. A wide open middle means that the data can be read.

![The eye of the test board's USB pair at 5 Gbit/s](images/eye.png)

- Enter the data rate, the rise time and the values of the driver and the receiver. For a net with a partner, such as `USB_DP`, the pair is worked out together and all values count per line.
- **Eye height** is the opening in the middle of the bit, as a share of the full swing. An eye is called open from 65 % height and 50 % width. Your receiver's own limit is in its datasheet.
- Noise from other nets, clock jitter and equalisers inside the chips are not included.

### Termination helper

Shows how much a net rings, and suggests a resistor against it.

![CLK with and without its series resistor](images/termination.png)

- It compares the net as it is with a series resistor at the driver and with two kinds of resistor at the end. If there is a series resistor on the board already, it also shows the net without it.
- The series value is the line impedance minus the driver impedance. **Driver impedance** is in the chip's datasheet or its IBIS file.
- With an IBIS file, type its path under **IBIS file**, for example `/home/me/mcu.ibs::PIO_8MA`. The part after `::` picks one output. BoardWave reads the resistance, edge time and voltage of that output, not its full curves.

### Export to SPICE and Touchstone

Writes nets as files for other simulators. Press **Save results** to store them.

![Two nets of the demo board, ready to export](images/export.png)

- A single net gives a Touchstone file (`.s2p`), a SPICE model (`.lib`) and a small test circuit (`-bench.cir`) for ngspice or LTspice.
- A pair gives a `.s4p` file, models and test circuits for ngspice, Xyce and LTspice, and a KiCad schematic.

### Crosstalk map

Leave both nets on **any** to check the whole board.

![Crosstalk map with DATA0 and DATA1 as the worst pair](images/crosstalk.png)

Bright tracks receive the most noise from the tracks beside them. The table lists pairs from worst to best, and the plot shows the noise on the worst victim. In the demo, DATA1 puts 256 mV on DATA0.

- **Near end** noise appears at the end next to the driver, and **far end** noise at the other end.
- To reduce it, widen the gap, move the plane closer, shorten the parallel run, or slow the edge.
- The map colours show coupling strength at each place. The table shows the noise in millivolts, which also depends on length and rise time.

## 7. Power

### DC drop and current density

Choose the supply net and the pad that feeds it. Write each load as `PAD=AMPS`, for example `U2.8=1, U2.7=1`. Fill in the return fields as well to include the ground path.

![Current density in the 3.3 V plane](images/dc.png)

- The heat map shows current density. **Show** also offers voltage, for each copper layer.
- **Supply path resistance** is the DC resistance from source to load.
- **Total drop at the load** includes the ground side when you fill it in. Here it is 10.8 mV at 2 A.

A yellow warning appears when current density passes 35 A/mm², a common guide for outer layers. Short narrow parts can go higher safely, so use it as a place to look, not as a failure.

### Supply impedance and capacitors

BoardWave finds the capacitors between the supply and ground, reads their values, and combines them with the planes.

![Supply impedance with and without capacitors](images/pdn.png)

- Keep the blue curve below the dashed **target** line. The target is allowed ripple divided by load step.
- **Meets target up to** is the frequency where the curve first crosses it. Above roughly 50 to 100 MHz the chip's own package and die capacitance take over.
- Try changes without editing the board. **Leave out** `C3, C6` removes parts. **Change values** `C1=1uF` replaces a value.
- ESR and ESL come from typical values for the part size, not from your exact part.

### Supply dip over time

A chip that wakes up draws more current within nanoseconds. This tool shows how far its supply falls, when, and which capacitor delivers the current at each moment.

![The supply of U2 after a step of 0.5 A](images/dip.png)

- The first dip depends on the inductance between the pins and the nearest small capacitors. A later dip comes from too little capacitance, or from the regulator.
- Type the regulator's values from its datasheet if you can. Without them, a typical 2 mΩ and 20 nH are used, without the regulator's control loop.
- **Chip's own capacitance** softens the first nanoseconds. Leave it at 0 for the worst case.
- **Save results** stores the same circuit as a SPICE file.

### Filter on the board

Pick the pad where power comes in and the pad where it is used. BoardWave follows the parts between them and adds the inductance of the tracks and vias.

- The map shows how much noise is left at each place, as the frequency rises.
- With a common mode choke you get two graphs, **common mode** and **differential**.
- A choke needs `BW_Lcm`, and either `BW_Lleak` or `BW_K`. BoardWave asks for them and does not guess, because the differential result depends on them completely. You can also name the maker's S-parameter file in `BW_SParam`.
- **Try values** tests a change, for example `C1=1uF LF1.Lcm=1000`.

It stops at chips and transistors. Core loss and noise that jumps past the filter through the air are not included.

### Filter calculator

This one doesn't need a board. Choose C, LC, or CLC (a pi filter) and enter the parts.

![Filter with real parts compared with ideal parts](images/filter.png)

The orange line is the textbook filter. The blue line includes the parts' stray inductance, resistance and capacitance. Above its self-resonance (20.5 MHz here), a capacitor behaves like an inductor, so more capacitance no longer helps. Lower ESL does.

### Ground bounce

Choose the chip, and how many outputs switch at the same moment.

![Ground bounce with eight outputs switching](images/bounce.png)

When outputs switch low together, their current lifts the chip's ground above the board's ground. If the peak passes 0.8 V, quiet outputs can look high to other chips. In the demo, eight outputs through two ground pins reach 1.08 V.

The chip's ground pins, their tracks and vias light up as the ground lifts. To see what another via would do, press the eyedropper beside **Try more vias at**, click the places, and run again. The plot compares before and after.

To reduce it, add ground vias close to the pins, use slower drive settings, add series resistors, or stagger the outputs.

### Heat and temperature

BoardWave works out the heat of each part from its data, spreads it through the copper, and shows the board warming up.

![Heat spreading from the regulator and the chip](images/thermal.png)

- **Inside** is the temperature of the part itself. It is compared with the part's limit.
- A warning appears when a resistor carries more than its size normally allows.
- Parts with missing data are left out and named. Fill them in under **Part data**, or type watts under **Heat by hand**, for example `U1=0.6`.
- The board is taken as flat in open air. A closed case is hotter. Heatsinks are not included.

## 8. Fields

### Near field and emissions

Choose a clock net, its frequency and its rise time.

![Magnetic field 1 mm above the CLK net](images/nearfield.png)

The map is what a near-field probe would see at the chosen height. **Show** switches between H-field and E-field. The field disappears where the track goes to an inner layer behind a plane.

The plot estimates radiation at 3 m against the CISPR 32 class B limit. **It covers this net only.** Cables usually radiate more than tracks do, so being below the line doesn't mean the product will pass a lab test. Use it to compare layouts and find the worst net.

### Full wave (openEMS)

Choose a net. Add a second net to get crosstalk as well. BoardWave cuts out the area around them, builds the mesh, and runs openEMS.

![The wave while openEMS is still running](images/live.png)

**You see the wave live while it runs.** The status bar shows progress, and **Stop** ends the run early.

![The finished run, with S-parameters](images/fullwave.png)

When it finishes, press **Play** to replay the wave. **Save movie** writes it as an animated GIF.

- **S11** is the part reflected. Below −10 dB is acceptable for most uses, and below −20 dB is good.
- **S21** is the part that arrives. Closer to 0 dB is better.
- **S31** and **S41** are near-end and far-end crosstalk into the second net.

![Magnetic field 1 mm above the board, from openEMS](images/fullwave-nearfield.png)

**Show** also offers the near E-field, the near H-field and the surface current.

A run takes 10 to 25 seconds for one net on the demo board with four processor cores, and about 90 seconds for two. Time grows quickly with area, small gaps and high frequency. To shorten a run, lower **Highest frequency** or **Board around the net**.

### Antenna design (openEMS)

Choose **Patch**, **Dipole** or **Inverted F**, the frequency, and your board material.

![Surface current on a 2.45 GHz patch antenna](images/antenna.png)

- **Sizes only** gives textbook sizes at once.
- **Simulate once** checks them.
- **Simulate and tune** changes the length and repeats, up to three rounds.

![Radiation pattern of the patch](images/antenna-pattern.png)

These are the results at 2.45 GHz on 1.6 mm FR-4:

| Antenna | Frequency in each round | Match | Gain | Efficiency |
|---|---|---|---|---|
| Patch | 2.438 GHz | −21.3 dB | 3.2 dBi | 43 % |
| Dipole | 2.211, 2.419, 2.450 GHz | −14.9 dB | 1.8 dBi | 95 % |
| Inverted F | 2.689, 2.536, 2.474 GHz | −24.6 dB | 2.8 dBi | 92 % |

The patch loses more than half its power in the FR-4. A low-loss material fixes that.

**Save footprint** writes a `.kicad_mod` file for your KiCad library. A case, a battery or a hand nearby shifts the frequency, so leave room for a matching network on the first board.

## 9. Calculators

Press **Calculators** in the toolbar (Ctrl+K). These answer small questions and don't need a board. Press **Back to the board** to return.

![Pad with a ground cut, in 3D with its dimensions](images/calc-3d.png)

| Calculator | Answers | Graphs |
|---|---|---|
| Track on an outer layer, on an inner layer, or with ground beside it | Impedance, delay, loss | Impedance against width, loss against frequency |
| Differential pair | Differential and common mode impedance | Impedance against gap and width |
| Via | Impedance, inductance, capacitance | Impedance and reflection against frequency |
| Pad with a ground cut | How big the cut must be | Impedance against cut size |
| Delay | Travel time, and when termination is needed | Delay against length |
| Reflection and termination | Ringing, and the resistor that stops it | Voltage over time with and without the resistor |
| Knee frequency | How high a signal reaches | Harmonics with the knee marked |
| Crosstalk | Noise on the track beside it | Noise against gap, and over time |
| Capacitors | Several capacitors on one supply | Each V, all together, and the anti-resonance peaks |
| Track current | Temperature rise and voltage drop | Rise against current and width |
| Simple antennas | Sizes for your frequency | Match against frequency |

- **The drawing** changes while you move a slider. The **3D view** and the **2D view** show the sizes with arrows, in mm and in mils. A note says what is not drawn to scale.
- **Units** chooses mm or mil for the inputs. You can also type the unit, for example `8mil` in a mm box.
- **Auto** finds what you don't know. Clear a box, then press Auto. With a target, it searches for the value that reaches it, for example the track width for 50 Ω. Other empty boxes get typical values. Values found by Auto are blue. Press Auto again after a change to find them again.
- **If nothing is empty**, Auto changes the first size that matters, usually the track width.
- **Target** is optional. It is the dashed line in the graphs.
- **Use my board's layers** takes the heights, copper thickness and εr from the open board.
- **Electric field** shows the field around the tracks, for the calculators that have a cross-section.
- **Save results** saves the drawing, the graphs, the curves as CSV, and the numbers.

![A track width found by Auto, in the 2D view](images/calc-2d.png)

In **Capacitors**, add a row for each value. Leave ESR and ESL empty for typical values. With a target impedance, Auto adds capacitors until the curve stays below it up to **Needed up to**.

![Capacitors with their Vs and the peaks between them](images/calc-caps.png)

The impedance calculators solve the field in the cross-section, so they also hold for wide tracks and pads, where simple formulas fail. The others use simpler rules, and the page says which:

- **Via** and the match of an **antenna** are estimates. Check them with openEMS before you order.
- **Pad with a ground cut** treats the pad as long. With the next plane about 1 mm lower, it agreed with openEMS within 2 Ω. With that plane only 0.2 mm lower, openEMS was about 6 Ω higher.
- **Track current** is the IPC-2221 rule.

## 10. Saving and exporting

| Button | What you get |
|---|---|
| Save results | Every map and plot as an image, every curve as CSV, and a summary |
| Save movie | Any moving result as a GIF |
| Save footprint | The antenna as a KiCad footprint |
| Export to Blender | The board with its real 3D parts and the current result, as an animation |
| Export to FreeCAD | The board body as a STEP file |

### Export to Blender

Run a tool, choose what to look at under **Show**, then press **Export to Blender**. The window lists every file it will save. Choose the folder and press **Export**.

![The export window](images/blender-export.png)

You get two looks as two scenes in one `.blend` file: **Realistic**, with glossy solder mask, copper under it, solder joints, KiCad's own 3D parts and studio lighting, and **Futuristic**, a dark board with a glowing field.

In the Futuristic look, blue is the lowest value and orange is the highest. When a result has a negative and a positive side, zero is dark between them. Other results change from blue through violet and red to orange. The scale at the left shows the lowest, middle and highest value.

![The reflection on SLOT_NET in both looks](images/blender.png)

- Open the `.blend` file and press the space bar. Change the scene at the top right of Blender.
- The movement and brightness come from the simulation. The camera and timing are set for you, and you can change them.
- The animation lasts 24 seconds and repeats without a jump: the result fades out, and the camera ends where it started. A cut through a trace travels to the far end and back. Set **Length of the animation** for a faster or slower one.
- Waves play slowed down. The supply impedance and filter tools sweep the frequency, and the caption says so. Steady results build up while the camera moves.
- Tick **Also make the video files** to get an MP4 for each look. A 24 second Realistic video took about 11 minutes on a laptop with an RTX 3060. A shorter animation is faster. To repeat a video, turn on repeat in your video player.

You need Blender 4.2 or newer. It was tested with 5.3 only. If BoardWave can't find Blender, it still saves the export. Then run the script yourself, with its **full path** if your Blender is a Flatpak:

```
blender --python /full/path/to/open_in_blender.py
```

Parts without a 3D model in KiCad get a simple body. Without KiCad on the computer, all parts do.

## 11. Worked example: a real watch board

This is BEEWATCH MK2, a four-layer board with an ESP32 and a GNSS receiver.

![BEEWATCH MK2 opened in BoardWave](images/watch-open.png)

**Step 1, read the warnings.** BoardWave reports that the board edge isn't closed, so it uses the area around the copper. The results are not affected, but the outline should be fixed in KiCad before ordering.

**Step 2, check the antenna feed.** The net from the ESP32's antenna pin (`Net-(U1-LNA_IN)`) is partly 0.16 mm wide and partly 0.508 mm wide. The file says the plane is 0.1 mm below, with εr 4.5.

![Impedance of a 0.508 mm trace on the watch stackup](images/watch-impedance.png)

At 0.508 mm the trace is **23.6 Ω, not 50 Ω**. The 0.16 mm part is about 47 Ω, and 0.141 mm would give 50 Ω. TDR also reports a 0.5 mm gap in the plane under this net.

The net is only 5 mm long, which softens the effect. A full-wave run gives S11 of −11.7 dB and S21 of −0.41 dB at 2.45 GHz. So most of the power still gets through, but the feed adds a mismatch that the matching network has to absorb.

**This depends on the 0.1 mm spacing in the file.** Ask your board maker for the real figure before changing the layout.

**Step 3, check crosstalk.**

![Crosstalk on the watch board](images/watch-crosstalk.png)

The GNSS serial lines `RXD` and `TXD` run side by side for 24.6 mm with a 0.15 mm gap. With 0.5 ns edges the noise is about 590 mV, or 18 % of the swing. That is below what a 3.3 V input normally reacts to, and slower edges reduce it. If you revise the board, a wider gap costs nothing.

## 12. Command line

Every analysis also runs without the window, which is useful for scripts:

```
boardwave --list
boardwave board.kicad_pcb --run tdr --set net=CLK --out results
boardwave board.kicad_pcb --run dc --set net=+3V3 loads="U2.8=1, U2.7=1" --out results
```

`--list` shows each analysis and its inputs. Inputs you leave out get the same defaults as in the window.

## 13. How accurate is it?

BoardWave has been compared with known formulas and with openEMS. It has **not** been compared with lab measurements.

| Check | Compared with | Difference |
|---|---|---|
| Microstrip impedance | Hammerstad's formula | within 1.5 % |
| Stripline impedance | Exact solution | within 1.5 % |
| DC resistance of a track, straight and diagonal | Hand calculation | within 5 % |
| Plane resonance | Cavity formula | within 2 % |
| Magnetic field over a plane | Image-current formula | within 8 % |
| Far field of a short dipole | Textbook formula | 1 % |
| Delay of RF_50R | openEMS, 325 ps | 324 ps |
| Loss of RF_50R at 3 GHz | openEMS, −0.68 dB | −0.65 dB |
| Far-end crosstalk at 1, 3 and 5 GHz | openEMS, −24.8, −16.7, −11.3 dB | −23.5, −15.9, −11.9 dB |
| Impedance of the demo board's tracks, BoardWave | KiSI, 49.1, 64.7 and 73.2 Ω | 47.7, 63.0 and 70.3 Ω |
| Voltage drop on the demo board's two supplies, BoardWave | KiSI, 2.6 and 1.58 mV | 2.6 and 1.5 mV |
| Near-end crosstalk, peak | openEMS, −18.3 dB | −16.3 dB |
| Supply dip, two capacitors and a regulator | ngspice | within 1.5 mV of 58 mV |
| Overshoot of CLK without its series resistor | ngspice, running the exported files | 31 % against 28 % |
| Via stub resonance on a real PCIe board | KiSI, 20.9 GHz | 22.4 GHz |
| Coupled stripline and coplanar calculators | Exact formulas | within 3 % |
| Patch calculator, bandwidth below −10 dB | openEMS, 67 MHz | within 25 % |

Loss agrees best at 3 GHz. At 1 GHz openEMS gives −0.59 dB against −0.26 dB, because the openEMS model fixes the dielectric loss at one frequency. Trust the fast solver for loss at low frequency.

Real boards usually vary more than these differences. Board makers normally hold impedance to ±10 %.

## 14. Limits

- **Heat:** still air or a fan is a single cooling figure over the whole board. Good for finding hot spots, not for a final temperature. It has been compared with hand calculations only.
- **Crosstalk map:** side-by-side tracks on one layer only. Use a full-wave run for coupling between layers. Tracks with no plane beneath get a rough estimate, and a warning says so.
- **Full wave:** copper has no thickness in the model, and solder mask is left out.
- **Vias:** the fast solvers include the unused end and the ground vias nearby, but not the exact shape of the clearance holes. Check nets above about 10 GHz with openEMS.
- **Try a fix:** the copper zones of the changed copy are not filled again, so holes around new vias are missing until you do that in KiCad.
- **Ground bounce:** a lumped circuit model that depends on the package inductance you enter.
- **Whole board tools:** two pads must be joined by tracks for a net to be measured. Nets that pass through a resistor or connector are measured up to it.
- **Power tree:** diodes and transistors are not followed. Type the pad behind them as an input.
- **Boards without nets:** some converted boards contain copper but no net names. They open, but nets can't be analysed.
- **KiCad versions:** the reader handles file formats from KiCad 6 to 10. The button was tested with KiCad 7's Python and inside the KiCad 10 Flatpak's Python, not by clicking it in KiCad. KiCad plans to replace this plugin type in version 11.
- **FreeCAD:** the STEP file was not opened in FreeCAD itself during testing.
- **Not a certified tool.** Don't use it as the only check for safety or for regulatory approval.

## 15. Troubleshooting

| Problem | What to do |
|---|---|
| Planes are missing | Fill the zones in KiCad (press **B**), save, then click **Reload** |
| "No closed board edge found" | Close the outline on Edge.Cuts in KiCad |
| Impedance looks wrong | Click **Stackup** and compare with your board maker's sheet |
| No path between two pads | The net may be unrouted there, or go through a resistor. Analyse each side separately. |
| A full-wave run is very slow | Lower the highest frequency, or the board area around the net |
| The button in Flatpak KiCad does nothing | Run `systemctl --user status boardwave-kicad.path`. If it isn't active, run `./install.sh` again. |
| The KiCad button is missing | Start KiCad once, run `./install.sh` again, then restart KiCad |
| "KiSI is not installed" | Run `./install.sh` again with an internet connection. The other tools work without it. |
| Opening a dense board takes long | The 3D copper is built once, up to a minute on a board with thousands of vias. Later views are quick. |
| openEMS doesn't build | Read `~/.local/share/boardwave/build.log`. The last lines show what failed, often a missing package. |
| The 3D view is black | Update your graphics driver, or start with `LIBGL_ALWAYS_SOFTWARE=1 boardwave` |

## 16. Licence

BoardWave is free software under the GPL, version 3 or later. It uses openEMS, CSXCAD, PyVista, Matplotlib, Qt for Python, NumPy, SciPy and Shapely.

The Whole board tools run [KiSI](https://github.com/riehlies/kisi) 0.3.4, a separate program under GPL-3.0-only. BoardWave starts it and reads its answers. The installer puts it, with its licence and the address of its source code, in `~/.local/share/boardwave/kisi`.
