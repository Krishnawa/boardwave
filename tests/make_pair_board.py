"""A small board for the signal and power integrity tests: one USB pair, and a supply that runs through a
switching regulator, its inductor and a ferrite bead. Written by hand, so the tests need no KiCad."""

NETS = ["", "GND", "VBUS", "SW", "+3V3", "+3V3A", "USB_DP", "USB_DN"]


def board_text():
    n = {k: i for i, k in enumerate(NETS)}
    out = ['(kicad_pcb (version 20221018) (generator pcbnew) (general (thickness 1.6)) (paper "A4")',
           '(layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))',
           '(setup (stackup (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01)) (layer "F.Cu" (type "copper") (thickness 0.035))',
           '(layer "dielectric 1" (type "prepreg") (thickness 0.2) (material "7628") (epsilon_r 4.3) (loss_tangent 0.018))',
           '(layer "In1.Cu" (type "copper") (thickness 0.035)) (layer "dielectric 2" (type "core") (thickness 1.06) (material "FR4") (epsilon_r 4.4) (loss_tangent 0.018))',
           '(layer "In2.Cu" (type "copper") (thickness 0.035)) (layer "dielectric 3" (type "prepreg") (thickness 0.2) (material "7628") (epsilon_r 4.3) (loss_tangent 0.018))',
           '(layer "B.Cu" (type "copper") (thickness 0.035)) (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))))']
    out += [f'(net {i} "{k}")' for k, i in n.items()]
    out.append('(gr_rect (start 0 0) (end 60 40) (stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts"))')

    def part(ref, value, name, x, y, pads, props=None):
        q = [f'(footprint "{name}" (layer "F.Cu") (at {x} {y}) (property "Reference" "{ref}") (property "Value" "{value}")']
        q += [f'(property "{k}" "{v}")' for k, v in (props or {}).items()]
        q += [f'(pad "{num}" smd rect (at {dx} {dy}) (size {w} {h}) (layers "F.Cu") (net {n[net]} "{net}"))' for num, dx, dy, w, h, net in pads]
        out.append(" ".join(q) + ")")

    def track(net, w, *pts):
        for a, b in zip(pts, pts[1:]):
            out.append(f'(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {w}) (layer "F.Cu") (net {n[net]}))')

    def via(net, x, y):
        out.append(f'(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net {n[net]}))')

    def zone(net, layer, x0, y0, x1, y1):
        pts = f"(pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))"
        out.append(f'(zone (net {n[net]}) (net_name "{net}") (layer "{layer}") (hatch edge 0.5) (connect_pads (clearance 0.2)) (min_thickness 0.2) '
                   f'(fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3)) (polygon {pts}) (filled_polygon (layer "{layer}") {pts}))')

    # the pair: 0.2 mm tracks, 0.15 mm apart, the second with a 2 mm detour
    part("J2", "USB", "Conn", 5, 6, [("1", 0, 0, 0.3, 0.2, "USB_DP"), ("2", 0, 0.35, 0.3, 0.2, "USB_DN")])
    part("U3", "HUB", "QFN-8", 50, 6, [("1", 0, 0, 0.3, 0.2, "USB_DP"), ("2", 0, 0.35, 0.3, 0.2, "USB_DN"), ("3", 0, 2, 0.4, 0.4, "+3V3A"), ("4", 2, 2, 0.4, 0.4, "GND")],
         {"BW_Current": "0.1"})
    track("USB_DP", 0.2, (5, 6), (50, 6))
    track("USB_DN", 0.2, (5, 6.35), (40, 6.35), (40, 7.35), (42, 7.35), (42, 6.35), (50, 6.35))
    # J1 5 V -> U1 buck -> L1 -> +3V3 -> FB1 -> +3V3A
    part("J1", "5V IN", "Conn", 5, 20, [("1", 0, 0, 1.5, 1.5, "VBUS"), ("2", 0, 4, 1.5, 1.5, "GND")])
    part("U1", "TPS54331 buck", "SOIC-8", 20, 20, [("1", 0, 0, 1, 1, "VBUS"), ("2", 3, 0, 1, 1, "SW"), ("3", 0, 4, 1, 1, "GND")],
         {"BW_Type": "DCDC", "BW_Vout": "3.3", "BW_Efficiency": "90", "BW_MaxCurrent": "3"})
    part("L1", "4.7uH", "L_1210", 27, 20, [("1", 0, 0, 1.2, 1.2, "SW"), ("2", 3, 0, 1.2, 1.2, "+3V3")], {"BW_DCR": "0.03"})
    part("U2", "MCU", "QFP-32", 45, 20, [("1", 0, 0, 0.6, 0.6, "+3V3"), ("2", 0, 3, 0.6, 0.6, "GND")], {"BW_Current": "1", "BW_Vdd": "3.3"})
    part("FB1", "600R", "L_0402_1005Metric", 45, 14, [("1", 0, 0, 0.5, 0.5, "+3V3"), ("2", 1, 0, 0.5, 0.5, "+3V3A")], {"BW_DCR": "0.2", "BW_Z100M": "600"})
    part("C1", "10uF", "C_0805_2012Metric", 40, 24, [("1", 0, 0, 1, 1, "+3V3"), ("2", 2, 0, 1, 1, "GND")], {"BW_VoltageRating": "10"})
    part("C2", "100nF", "C_0402_1005Metric", 47, 24, [("1", 0, 0, 0.5, 0.5, "+3V3"), ("2", 1, 0, 0.5, 0.5, "GND")])
    track("VBUS", 1.0, (5, 20), (20, 20)); track("SW", 1.0, (23, 20), (27, 20)); track("+3V3", 1.0, (30, 20), (45, 20))
    track("+3V3", 0.5, (45, 20), (45, 14)); track("+3V3A", 0.3, (46, 14), (50, 14), (50, 8))
    track("+3V3", 0.5, (40, 20), (40, 24)); track("+3V3", 0.3, (45, 20), (47, 20), (47, 24))
    for x, y in ((5, 24), (20, 24), (45, 23), (42, 24), (48, 24), (52, 8)):
        track("GND", 0.4, (x, y), (x + 1, y)); via("GND", x + 1, y)
    for layer in ("In1.Cu", "In2.Cu"):
        zone("GND", layer, 0.5, 0.5, 59.5, 39.5)
    return "\n".join(out) + ")\n"
