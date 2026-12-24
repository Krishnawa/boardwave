"""A small four-layer board: a 50 Ω trace runs over the 0.95 x 0.9 mm pad of C1, with an optional cut in the ground below it."""


def board_text(cut=0.0, core=1.06):
    """cut: size of the ground cut as a multiple of the pad, 0 for none. core: distance from the first to the second ground, mm."""
    pads = "".join(f'''
  (footprint "T:{ref}" (layer "F.Cu") (at {x} 10) (property "Reference" "{ref}") (property "Value" "{ref}")
    (pad "1" smd rect (at 0 0) (size {w} {h}) (layers "F.Cu" "F.Mask") (net 2 "SIG")))''' for ref, x, w, h in (("J1", 3, 0.4, 0.33), ("C1", 18, 0.95, 0.9), ("J2", 33, 0.4, 0.33)))
    hx, hy = 0.95 / 2 * cut, 0.45 * cut
    whole = ["(xy 0.5 0.5) (xy 35.5 0.5) (xy 35.5 19.5) (xy 0.5 19.5)"]
    halves = [f"(xy {e} 0.5) (xy 18 0.5) (xy 18 {10 - hy}) (xy {18 + s * hx} {10 - hy}) (xy {18 + s * hx} {10 + hy}) (xy 18 {10 + hy}) (xy 18 19.5) (xy {e} 19.5)"
              for e, s in ((0.5, -1), (35.5, 1))]

    def zone(layer, polys):
        return (f'(zone (net 1) (net_name "GND") (layer "{layer}") (polygon (pts {whole[0]}))'
                + "".join(f'(filled_polygon (layer "{layer}") (pts {p}))' for p in polys) + ")")
    vias = "".join(f'(via (at {x} {y}) (size 0.5) (drill 0.25) (layers "F.Cu" "B.Cu") (net 1))\n' for x in range(3, 34, 5) for y in (8, 12))
    return f'''(kicad_pcb (version 20221018) (generator pcbnew) (general (thickness {0.56 + core}))
  (layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
  (setup (stackup
    (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
    (layer "F.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 1" (type "prepreg") (thickness 0.2) (epsilon_r 4.3) (loss_tangent 0.02))
    (layer "In1.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 2" (type "core") (thickness {core}) (epsilon_r 4.5) (loss_tangent 0.02))
    (layer "In2.Cu" (type "copper") (thickness 0.035))
    (layer "dielectric 3" (type "prepreg") (thickness 0.2) (epsilon_r 4.3) (loss_tangent 0.02))
    (layer "B.Cu" (type "copper") (thickness 0.035))
    (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))))
  (net 0 "") (net 1 "GND") (net 2 "SIG"){pads}
  (segment (start 3 10) (end 33 10) (width 0.33) (layer "F.Cu") (net 2))
  {vias}
  {zone("In1.Cu", halves if cut else whole)}
  {zone("In2.Cu", whole)}
  (gr_rect (start 0 0) (end 36 20) (stroke (width 0.1) (type solid)) (fill none) (layer "Edge.Cuts"))
)'''
