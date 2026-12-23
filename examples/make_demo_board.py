"""Builds demo_board.kicad_pcb with KiCad's own Python (run with /usr/bin/python3).

80 x 50 mm, four layers: signals, GND plane, 3V3 plane, bottom signals.
"""
import sys
import pcbnew as k

MM = k.FromMM
P = lambda x, y: k.VECTOR2I(MM(x), MM(y))
LIB = "/usr/share/kicad/footprints"

STACK = '''(stackup
      (layer "F.SilkS" (type "Top Silk Screen"))
      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
      (layer "F.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 1" (type "prepreg") (thickness 0.2) (material "FR4") (epsilon_r 4.3) (loss_tangent 0.02))
      (layer "In1.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 2" (type "core") (thickness 1.06) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
      (layer "In2.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 3" (type "prepreg") (thickness 0.2) (material "FR4") (epsilon_r 4.3) (loss_tangent 0.02))
      (layer "B.Cu" (type "copper") (thickness 0.035))
      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
      (copper_finish "None") (dielectric_constraints no))'''


def main(out):
    b = k.NewBoard(out)
    b.SetCopperLayerCount(4)
    b.GetDesignSettings().SetBoardThickness(MM(1.62))
    nets = {}
    for n in ("GND", "+3V3", "VIN", "RF_50R", "CLK", "DATA0", "DATA1", "SLOT_NET"):
        nets[n] = k.NETINFO_ITEM(b, n)
        b.Add(nets[n])
    F, B, G, V = k.F_Cu, k.B_Cu, k.In1_Cu, k.In2_Cu

    edge = [(0, 0), (80, 0), (80, 50), (0, 50)]
    for a, c in zip(edge, edge[1:] + edge[:1]):
        s = k.PCB_SHAPE(b)
        s.SetShape(k.SHAPE_T_SEGMENT)
        s.SetLayer(k.Edge_Cuts)
        s.SetStart(P(*a)); s.SetEnd(P(*c)); s.SetWidth(MM(0.1))
        b.Add(s)

    def track(net, pts, w, layer=F):
        for a, c in zip(pts, pts[1:]):
            t = k.PCB_TRACK(b)
            t.SetStart(P(*a)); t.SetEnd(P(*c)); t.SetWidth(MM(w)); t.SetLayer(layer); t.SetNet(nets[net])
            b.Add(t)

    def via(net, x, y, size=0.6, drill=0.3):
        v = k.PCB_VIA(b)
        v.SetPosition(P(x, y)); v.SetWidth(MM(size)); v.SetDrill(MM(drill)); v.SetNet(nets[net])
        b.Add(v)

    def part(lib, name, ref, value, x, y, rot, conn):
        fp = k.FootprintLoad(f"{LIB}/{lib}.pretty", name)
        fp.SetReference(ref); fp.SetValue(value)
        fp.SetPosition(P(x, y)); fp.SetOrientationDegrees(rot)
        for p in fp.Pads():
            if p.GetNumber() in conn:
                p.SetNet(nets[conn[p.GetNumber()]])
        b.Add(fp)
        return {p.GetNumber(): (k.ToMM(p.GetPosition().x), k.ToMM(p.GetPosition().y)) for p in fp.Pads()}

    R, C = "Resistor_SMD", "Capacitor_SMD"
    r0, c0, c8 = "R_0402_1005Metric", "C_0402_1005Metric", "C_0805_2012Metric"

    def line(net, y, w, ref, x0=8, x1=62, mid=None):
        """A net with a source resistor pad on the left and a load on the right."""
        a = part(R, r0, f"R{ref}", "50", x0, y, 180, {"1": net, "2": "GND"})
        c = part(R, r0, f"R{ref + 1}", "50", x1, y, 0, {"1": net, "2": "GND"})
        track(net, [a["1"], *(mid or []), c["1"]], w)
        for q, dx in ((a["2"], -0.9), (c["2"], 0.9)):
            track("GND", [q, (q[0] + dx, q[1])], 0.4)
            via("GND", q[0] + dx, q[1])

    line("RF_50R", 5, 0.36, 1)                      # clean 50 ohm line
    line("DATA0", 10, 0.2, 3)                       # aggressor
    line("DATA1", 12, 0.2, 5, mid=[(12, 12), (13.6, 10.4), (56.4, 10.4), (58, 12)])   # victim, 0.2 mm gap
    line("SLOT_NET", 17, 0.36, 7, mid=[(28, 17), (28.0001, 17), (36, 17)])            # crosses plane slot
    # clock: neck-down, layer change, two vias
    a = part(R, r0, "R9", "33", 8, 22, 180, {"1": "CLK", "2": "GND"})
    c = part(R, r0, "R10", "50", 62, 22, 0, {"1": "CLK", "2": "GND"})
    track("CLK", [a["1"], (22, 22)], 0.36); track("CLK", [(22, 22), (30, 22)], 0.15)
    track("CLK", [(30, 22), (50, 22)], 0.36, B); track("CLK", [(50, 22), c["1"]], 0.36)
    via("CLK", 30, 22); via("CLK", 50, 22)
    for q, dx in ((a["2"], -0.9), (c["2"], 0.9)):
        track("GND", [q, (q[0] + dx, q[1])], 0.4); via("GND", q[0] + dx, q[1])

    # power: J1 -> VIN track -> neck -> U1 (regulator, SOT-223), 3V3 plane, load U2
    j = part("Connector_PinHeader_2.54mm", "PinHeader_1x02_P2.54mm_Vertical", "J1", "PWR IN", 6, 38, 0,
             {"1": "VIN", "2": "GND"})
    u1 = part("Package_TO_SOT_SMD", "SOT-223-3_TabPin2", "U1", "AMS1117-3.3", 24, 38, 0,
              {"1": "GND", "2": "+3V3", "3": "VIN"})
    v1 = u1["3"]
    track("VIN", [j["1"], (14, 38)], 2.0); track("VIN", [(14, 38), (18, 38)], 0.6)
    track("VIN", [(18, 38), (v1[0] - 1.5, v1[1]), v1], 2.0)
    track("GND", [u1["1"], (u1["1"][0] - 2, u1["1"][1])], 1.0)
    for dy in (-0.4, 0.4):
        via("GND", u1["1"][0] - 2, u1["1"][1] + dy)
    x, y = 27.15, 38
    track("+3V3", [(x, y), (x + 3.2, y)], 3.0)
    for dy in (-1, 0, 1):
        via("+3V3", x + 3.2, y + dy)
    u2 = part("Package_SO", "SOIC-8_3.9x4.9mm_P1.27mm", "U2", "LOAD IC", 62, 38, 0,
              {"8": "+3V3", "4": "GND", "7": "+3V3", "5": "GND"})
    for n, net in (("8", "+3V3"), ("7", "+3V3"), ("5", "GND"), ("4", "GND")):
        qx, qy = u2[n]
        dx = -1.8 if n == "4" else 1.8
        track(net, [(qx, qy), (qx + dx, qy)], 0.5); via(net, qx + dx, qy)
    for i, (cx, cy, val, fpn) in enumerate([(56, 33, "100nF", c0), (60, 32, "100nF", c0), (66, 32, "1uF", c0),
                                             (52, 42, "10uF", c8), (34, 42, "22uF", c8), (56, 44, "10nF", c0)], 1):
        q = part(C, fpn, f"C{i}", val, cx, cy, 0, {"1": "+3V3", "2": "GND"})
        d = 0.8 if fpn == c0 else 1.2
        track("+3V3", [q["1"], (q["1"][0] - d, cy)], 0.4); via("+3V3", q["1"][0] - d, cy)
        track("GND", [q["2"], (q["2"][0] + d, cy)], 0.4); via("GND", q["2"][0] + d, cy)

    def zone(net, layer, pts):
        z = k.ZONE(b)
        z.SetLayer(layer); z.SetNet(nets[net])
        z.SetLocalClearance(MM(0.25)); z.SetMinThickness(MM(0.2))
        z.SetPadConnection(k.ZONE_CONNECTION_FULL)
        o = z.Outline(); o.NewOutline()
        for q in pts:
            o.Append(P(*q))
        b.Add(z)

    # GND plane has a 2 x 8 mm slot under SLOT_NET
    zone("GND", G, [(0.5, 0.5), (79.5, 0.5), (79.5, 49.5), (0.5, 49.5)])
    slot = k.ZONE(b)
    slot.SetIsRuleArea(True); slot.SetDoNotAllowCopperPour(True); slot.SetDoNotAllowTracks(False)
    slot.SetDoNotAllowVias(False); slot.SetDoNotAllowPads(False); slot.SetDoNotAllowFootprints(False)
    slot.SetLayer(G)
    o = slot.Outline(); o.NewOutline()
    for q in [(30, 13.5), (33, 13.5), (33, 20.5), (30, 20.5)]:
        o.Append(P(*q))
    b.Add(slot)
    zone("+3V3", V, [(0.5, 28), (79.5, 28), (79.5, 49.5), (0.5, 49.5)])
    zone("GND", V, [(0.5, 0.5), (79.5, 0.5), (79.5, 27.5), (0.5, 27.5)])
    k.ZONE_FILLER(b).Fill(b.Zones())
    b.Save(out)
    text = open(out).read()
    if "(stackup" not in text:
        text = text.replace("(setup", "(setup\n    " + STACK, 1)
        open(out, "w").write(text)


main(sys.argv[1] if len(sys.argv) > 1 else "demo_board.kicad_pcb")
