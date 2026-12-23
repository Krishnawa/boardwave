"""Draws docs/images/banner.svg: a scientist and an engineer testing a board in an EMC chamber.

The README shows banner.png, so that the lettering looks the same everywhere. Export it from the SVG at 3200 px wide.
"""
import math
from pathlib import Path

W, H, FLOOR = 1600, 520, 452
o = []
add = o.append


def line(pts, color, w, extra=""):
    add(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in pts)}" fill="none" stroke="{color}" stroke-width="{w}" '
        f'stroke-linecap="round" stroke-linejoin="round" {extra}/>')


def poly(pts, fill, extra=""):
    add(f'<polygon points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in pts)}" fill="{fill}" {extra}/>')


def rect(x, y, w, h, fill, r=0, extra=""):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" {extra}/>')


def circle(x, y, r, fill, extra=""):
    add(f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" {extra}/>')


add(f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img"
 aria-label="BoardWave: a scientist and an engineer test a circuit board in an EMC chamber">
<defs>
<linearGradient id="fade" x1="0" x2="1"><stop offset="0.27" stop-color="#0b1626"/><stop offset="0.5" stop-color="#0b1626" stop-opacity="0"/></linearGradient>
<linearGradient id="floor" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#22405c"/><stop offset="1" stop-color="#132a40"/></linearGradient>
<radialGradient id="glow"><stop offset="0" stop-color="#ffb347" stop-opacity="0.75"/><stop offset="1" stop-color="#ffb347" stop-opacity="0"/></radialGradient>
</defs>''')
rect(0, 0, W, H, "#0b1626")

# absorber wall: pyramids seen from the front, lit from the upper left
s = 44
for r in range(-1, FLOOR // s + 1):
    for c in range(9, W // s + 1):
        x, y = c * s, FLOOR - (r + 1) * s
        m = (x + s / 2, y + s / 2)
        for pts, f in (([(x, y), (x + s, y)], "#2a4d70"), ([(x, y), (x, y + s)], "#234362"),
                       ([(x + s, y), (x + s, y + s)], "#1a344f"), ([(x, y + s), (x + s, y + s)], "#142a42")):
            poly([*pts, m], f)
rect(0, FLOOR, W, H - FLOOR, "url(#floor)")
rect(0, 0, W, H, "url(#fade)")

# waves from the board to the antenna
bx, by = 925, 318
for k in range(8):
    r = 62 + k * 29
    a0, a1 = math.radians(-52), math.radians(8)
    line([(bx + r * math.cos(a0 + (a1 - a0) * t / 30), by + r * math.sin(a0 + (a1 - a0) * t / 30)) for t in range(31)],
         "#ff9d3c" if k % 2 == 0 else "#4aa8ff", 3.5, f'opacity="{0.95 - k * 0.075:.2f}"')

# turntable and table
rect(800, FLOOR - 8, 250, 14, "#0f2236", 7)
rect(908, 350, 34, FLOOR - 354, "#8a6b48")
rect(792, 338, 266, 15, "#c9a26f", 4)
# the board
add(f'<ellipse cx="{bx}" cy="{by}" rx="120" ry="46" fill="url(#glow)"/>')
poly([(850, 306), (1000, 306), (1030, 334), (820, 334)], "#1f8a56")
poly([(820, 334), (1030, 334), (1030, 339), (820, 339)], "#14613b")
for y, d in ((311, 0), (328, 14)):
    line([(866 - d, y), (984 + d, y)], "#e3a857", 2)
line([(860, 319), (905, 319), (914, 324), (950, 324)], "#ffdf7e", 3.5)
poly([(950, 313), (985, 313), (992, 325), (953, 325)], "#16202b")
rect(985, 303, 12, 9, "#d7dde4", 1)

# log-periodic antenna on a tripod, pointing at the board
line([(1232, 262), (1232, 372)], "#9fb0c0", 7)
for x in (1196, 1232, 1268):
    line([(1232, 368), (x, FLOOR)], "#9fb0c0", 5)
line([(1178, 256), (1282, 256)], "#e8eef4", 7)
for i in range(7):
    x, h = 1184 + i * 15.5, 20 + i * 11.5
    line([(x, 256 - h), (x, 256 + h)], "#e8eef4", 3.5)
line([(1282, 256), (1300, 262), (1306, 330), (1312, 360), (1345, 366)], "#0a121c", 4)

# bench with a spectrum analyser
rect(1318, 362, 172, 12, "#c9d3dd", 4)
for x in (1330, 1472):
    rect(x, 374, 8, FLOOR - 374, "#8d9cab")
rect(1326, 236, 156, 112, "#e6ebf0", 8)
rect(1390, 346, 28, 18, "#aab6c2")
rect(1335, 245, 138, 94, "#0a1420", 4)
for i in range(1, 5):
    line([(1335 + i * 27.6, 247), (1335 + i * 27.6, 337)], "#1d3247", 1)
    line([(1337, 245 + i * 18.8), (1471, 245 + i * 18.8)], "#1d3247", 1)
line([(1337, 276), (1385, 276), (1393, 268), (1471, 268)], "#ff5f57", 2.5)
sp = [(1337 + i, 328 - 4 * math.sin(i * 1.7) - sum(a * math.exp(-((i - c) / 2.6) ** 2) for c, a in
      ((18, 38), (38, 30), (58, 44), (78, 24), (98, 32), (118, 16)))) for i in range(0, 135)]
line(sp, "#46d6a0", 2)


def person(x, skin, hair, top, legs, shoes, long_coat, face, hand1, hand2, elbow1, elbow2):
    """Standing figure with its feet on the floor. `face` is 1 looking right, -1 looking left."""
    f = FLOOR + 14
    line([(x - 13, 352), (x - 16, f - 6)], legs, 23)
    line([(x + 13, 352), (x + 16, f - 6)], legs, 23)
    for d in (-16, 16):
        line([(x + d - 3, f), (x + d + 9 * face, f)], shoes, 12)
    line([(x + 24 * face, 246), elbow2, hand2], top[1], 19)
    circle(*hand2, 9, skin)
    line([(x, 214), (x, 236)], skin, 18)
    if long_coat:
        add(f'<path d="M{x-34} 250 Q{x-32} 232 {x-12} 229 L{x+12} 229 Q{x+32} 232 {x+34} 250 L{x+42} 408 L{x-42} 408 Z" fill="{top[0]}"/>')
        poly([(x - 11, 229), (x + 11, 229), (x + 2, 262)], "#3f79b8")
        line([(x + 2, 264), (x + 2, 406)], "#b9c6d3", 2)
        rect(x + 12, 338, 19, 20, "none", 2, 'stroke="#b9c6d3" stroke-width="2"')
    else:
        add(f'<path d="M{x-34} 250 Q{x-32} 232 {x-12} 229 L{x+12} 229 Q{x+32} 232 {x+34} 250 L{x+29} 356 L{x-29} 356 Z" fill="{top[0]}"/>')
        rect(x - 29, 348, 58, 9, "#1b2530")
        rect(x + (6 if face < 0 else -24), 268, 18, 20, "none", 2, f'stroke="{top[1]}" stroke-width="2.5"')
    line([(x - 24 * face, 248), elbow1, hand1], top[1], 19)
    circle(*hand1, 9, skin)
    circle(x, 190, 28, skin)
    circle(x + 27 * face, 194, 5, skin)
    circle(x - 7 * face, 193, 5.5, skin, 'stroke="#00000022" stroke-width="1.5"')


# scientist: lab coat, bun, probe over the board
X = 742
circle(X - 25, 160, 13, "#3b2417")
person(X, "#c68a5e", "", ("#f3f6f9", "#dde5ec"), "#33475b", "#16202b", True, 1, (846, 288), (838, 262), (762, 306), (800, 292))
add(f'<path d="M{X-29} 196 Q{X-33} 158 {X+2} 157 Q{X+28} 159 {X+29} 183 Q{X+8} 183 {X-4} 176 Q{X-12} 188 {X-16} 206 Q{X-26} 206 {X-29} 196 Z" fill="#3b2417"/>')
rect(X + 7, 184, 21, 13, "#bfe6ff", 5, 'stroke="#1c2a38" stroke-width="3" fill-opacity="0.85"')
line([(X + 7, 189), (X - 9, 189)], "#1c2a38", 3)
line([(846, 288), (884, 300)], "#101a25", 6)
circle(893, 303, 8, "none", 'stroke="#ffcf5a" stroke-width="4"')

# engineer: work shirt, headset, pointing at the peaks
X = 1540
person(X, "#8d5a3a", "", ("#e07b39", "#c96a2c"), "#27405a", "#0d151e", False, -1, (1484, 340), (1484, 278), (1528, 318), (1500, 300))
add(f'<path d="M{X+28} 196 Q{X+33} 160 {X} 159 Q{X-27} 160 {X-28} 180 Q{X-10} 180 {X+10} 178 Q{X+17} 190 {X+18} 200 Z" fill="#15100d"/>')
rect(X - 28, 184, 21, 13, "#bfe6ff", 5, 'stroke="#0b1118" stroke-width="3" fill-opacity="0.85"')
line([(X - 7, 189), (X + 9, 189)], "#0b1118", 3)

# title
font = 'font-family="Inter, Helvetica, Arial, sans-serif"'
add(f'<text x="70" y="222" {font} font-size="92" font-weight="800" fill="#ffffff" letter-spacing="-2">BoardWave</text>')
add(f'<text x="74" y="280" {font} font-size="29" font-weight="500" fill="#a9c4de">Signal, power and field simulation</text>')
add(f'<text x="74" y="318" {font} font-size="29" font-weight="500" fill="#a9c4de">for KiCad boards</text>')
wave = [(74 + i, 366 - 17 * math.sin(i / 15) * math.exp(-((i - 215) / 115) ** 2)) for i in range(0, 431)]
line(wave, "#ff9d3c", 4)
add("</svg>")

if __name__ == "__main__":
    out = Path(__file__).parents[1] / "docs/images/banner.svg"
    out.write_text("\n".join(o))
    print(out)
