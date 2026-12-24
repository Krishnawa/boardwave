# KiCad fields BoardWave reads

Add these fields to a symbol in KiCad (**Edit Symbol Fields**, or **Tools > Bulk Edit Symbol Fields** for many at once), then run **Tools > Update PCB from Schematic** with *Update footprint fields* ticked. BoardWave reads them from the board file. You can also press **Part data** in BoardWave, which fills in most of this for you.

- Type only the number, always in the unit shown. `28`, not `28 mΩ`.
- Resistance, capacitance and inductance come from KiCad's normal **Value** field.
- If you know how much heat a part makes, fill in `BW_Power` and skip its other heat fields.
- **Needed for** says which result can't be worked out without the field. Everything else is optional.

This page is made from `boardwave/parts.py`. Change the names there, then run `python tools/fields_page.py`.

## Fields for any part

| Field | Meaning | Unit | Example |
|---|---|---|---|
| `BW_Type` | What the part is. Always wins over BoardWave's own guess |  | `CMC` |
| `BW_Value` | Resistance, capacitance or inductance, when KiCad's Value field holds a part number |  | `15uH` |
| `BW_Power` | Heat the part makes. When this is filled in, the other heat fields are not needed | W | `0.5` |
| `BW_RthJA` | Thermal resistance, junction to air | °C/W | `62` |
| `BW_RthJC` | Thermal resistance, junction to case or pad | °C/W | `1.5` |
| `BW_TjMax` | Highest allowed junction temperature | °C | `150` |

## Fields by type

### Resistor (`BW_Type` = `R`)

One of `BW_Current` and `BW_Voltage` is enough.

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_Voltage` | Voltage across it, instead of the current | V | `5` | heat |
| `BW_PowerRating` | Rated power | W | `0.1` |  |

### Capacitor (`BW_Type` = `C`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_ESR` | Series resistance | Ω | `0.01` |  |
| `BW_ESL` | Series inductance | nH | `0.5` |  |
| `BW_RippleCurrent` | Ripple current | A | `0.8` |  |
| `BW_VoltageRating` | Rated voltage | V | `25` |  |
| `BW_Dielectric` | Ceramic type. X5R and X7R lose capacitance with voltage |  | `X7R` |  |

### Inductor (`BW_Type` = `L`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_DCR` | Winding resistance | Ω | `0.05` | heat |
| `BW_SatCurrent` | Saturation current | A | `3` |  |
| `BW_Cpar` | Stray capacitance | pF | `5` |  |

### Ferrite bead (`BW_Type` = `FB`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_DCR` | Winding resistance | Ω | `0.1` | heat |
| `BW_Z100M` | Impedance at 100 MHz | Ω | `600` | filter graph |
| `BW_SatCurrent` | Rated current | A | `1` |  |

### Common mode choke (`BW_Type` = `CMC`)

The filter graph needs `BW_Lcm` with either `BW_Lleak` or `BW_K`, or an S-parameter file on its own. BoardWave works out the leakage from K and the other way round: leakage = 2 × Lcm × (1 − K).

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Lcm` | Common mode inductance of each winding | µH | `1000` | filter graph |
| `BW_Lleak` | Leakage inductance, through both windings in series | µH | `8` | filter graph |
| `BW_K` | Coupling factor, instead of the leakage | 0 to 1 | `0.996` | filter graph |
| `BW_Windings` | Which pads each winding joins, when BoardWave can't tell |  | `1-4 2-3` |  |
| `BW_DCR` | Resistance of each winding | Ω | `0.04` |  |
| `BW_Cpar` | Stray capacitance of each winding | pF | `10` |  |
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_SParam` | The maker's 4-port S-parameter file, instead of the values above |  | `choke.s4p` |  |

### Diode (`BW_Type` = `D`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_Vf` | Forward voltage | V | `0.45` | heat |

### LED (`BW_Type` = `LED`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_Vf` | Forward voltage | V | `2.1` | heat |

### Bipolar transistor (`BW_Type` = `BJT`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_VceSat` | Saturation voltage | V | `0.2` | heat |

### MOSFET (`BW_Type` = `MOSFET`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_RdsOn` | On-resistance | mΩ | `28` | heat |
| `BW_Duty` | Share of the time it is on | 0 to 1 | `0.5` |  |
| `BW_Vds` | Voltage it switches | V | `12` |  |
| `BW_FreqSw` | Switching frequency | kHz | `100` |  |
| `BW_RiseTime` | Turn-on time | ns | `20` |  |
| `BW_FallTime` | Turn-off time | ns | `15` |  |

### Linear regulator (`BW_Type` = `LDO`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Vin` | Input voltage | V | `5` | heat |
| `BW_Vout` | Output voltage | V | `3.3` | heat |
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_InNet` | Net it takes power from, when BoardWave picks the wrong one |  | `VIN` |  |
| `BW_OutNet` | Net it feeds, when BoardWave picks the wrong one |  | `+3V3` |  |
| `BW_MaxCurrent` | Highest output current it is made for | A | `1` |  |
| `BW_OutR` | Output resistance, for the supply impedance | mΩ | `5` |  |
| `BW_OutL` | Output inductance, for the supply impedance | nH | `20` |  |

### Switching regulator (`BW_Type` = `DCDC`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Vout` | Output voltage | V | `3.3` | heat |
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_Efficiency` | Efficiency | % | `90` | heat |
| `BW_InNet` | Net it takes power from, when BoardWave picks the wrong one |  | `VIN` |  |
| `BW_OutNet` | Net it feeds, when BoardWave picks the wrong one |  | `+3V3` |  |
| `BW_MaxCurrent` | Highest output current it is made for | A | `1` |  |
| `BW_OutR` | Output resistance, for the supply impedance | mΩ | `5` |  |
| `BW_OutL` | Output inductance, for the supply impedance | nH | `20` |  |

### Processor or logic IC (`BW_Type` = `IC`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Vdd` | Supply voltage | V | `3.3` | heat |
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_RailCurrents` | Current from each supply, for a chip with several | A | `+3V3=0.5 +1V8=0.2` |  |
| `BW_RiseTime` | Output rise time | ns | `1` |  |
| `BW_DriverZ` | Output impedance | Ω | `25` |  |

### Optocoupler (`BW_Type` = `OPTO`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_Vf` | Forward voltage of the LED | V | `1.2` | heat |

### Crystal or oscillator (`BW_Type` = `XTAL`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Freq` | Frequency | MHz | `25` |  |
| `BW_RiseTime` | Output rise time | ns | `2` |  |

### Connector (`BW_Type` = `CONN`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Supply` | Supply that enters the board here, and its voltage | V | `VIN=12` | power tree |
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_ContactR` | Contact resistance | mΩ | `20` | heat |

### Fuse (`BW_Type` = `FUSE`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_ContactR` | Cold resistance | mΩ | `50` | heat |

### Switch or relay contact (`BW_Type` = `SW`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_ContactR` | Contact resistance | mΩ | `50` | heat |

### Transformer (`BW_Type` = `XFMR`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_DCR` | Winding resistance | Ω | `0.2` | heat |

### Battery (`BW_Type` = `BAT`)

| Field | Meaning | Unit | Example | Needed for |
|---|---|---|---|---|
| `BW_Supply` | Supply the battery feeds, and its voltage | V | `VBAT=3.7` | power tree |
| `BW_Current` | Current through the part | A | `1.2` | heat |
| `BW_ESR` | Internal resistance | Ω | `0.1` | heat |

## How BoardWave knows what a part is

1. `BW_Type` on the part. It takes one of `R`, `C`, `L`, `FB`, `CMC`, `D`, `LED`, `BJT`, `MOSFET`, `LDO`, `DCDC`, `IC`, `OPTO`, `XTAL`, `CONN`, `FUSE`, `SW`, `XFMR`, `BAT`, `NONE`.
2. Your own designator prefixes, set under **Part data > My prefixes**. For example `LF` = common mode choke. They apply to every board.
3. Words in the value, footprint and description, such as *common mode* or *AMS1117*.
4. The pads: an `L` part with four pads on four nets is taken as a common mode choke.
5. The designator: `R`, `C`, `L`, `FB`, `D`, `LED`, `Q`, `U`, `J`, `F`, `Y` and so on.

When it isn't sure, the Part data table marks the type so you can correct it.
