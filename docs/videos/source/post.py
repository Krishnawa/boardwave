"""post.py <ep> : edits raw/<ep> into out/<ep>.mp4 with titles, camera moves, highlights, captions."""
import sys, json, subprocess, wave, math
from pathlib import Path
import numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont
R = Path('/root/vid'); E = sys.argv[1]; SRT = '--srt' in sys.argv; STILL = [float(a) for a in sys.argv[2:] if a != '--srt']
SW, SH, OW, OH, FPS = 2560, 1440, 1920, 1080, 30
META = json.loads((R / 'episodes.json').read_text()); T = META[E]
log = json.loads((R / 'raw' / E / 'log.json').read_text())
F = lambda s, w='SemiBold': ImageFont.truetype(f'/usr/share/fonts/opentype/inter/Inter{"Display" if s > 40 else ""}-{w}.otf', s)
INK, SOFT, BLUE, BG = (239, 239, 239), (176, 180, 186), (51, 140, 237), (17, 18, 20)
CARD, END = 3.6, 5.0
t0 = next(e['t'] for e in log if e['kind'] == 'start'); t1 = next(e['t'] for e in log if e['kind'] == 'end')

# ---- timeline: raw time -> output time, with sped-up stretches
cuts = []
for i, e in enumerate(log):
    if e['kind'] == 'fast':
        z = next(q for q in log[i:] if q['kind'] == 'fast_end'); cuts.append((e['t'], z['t'], max(1.0, (z['t'] - e['t']) / (e['dur'] + .5))))
talk = [(e['t'], e['t'] + e['dur']) if e['kind'] == 'say' else (e['t'], next(q['t'] for q in log[i:] if q['kind'] == 'fast_end')) for i, e in enumerate(log) if e['kind'] in ('say', 'fast')] + [(t1, t1)]
for (_, a), (b, _) in zip(talk, talk[1:]):          # nobody speaks: tighten long gaps
    gap = b - a
    if gap > 3.2: a, b = a + .25, b - .25; cuts.append((a, b, (b - a) / (max(2.8, gap / 3) - .5)))
segs, cur = [], t0
for a, b, s in sorted(cuts): segs += [(cur, a, 1.0), (a, b, s)]; cur = b
segs.append((cur, t1, 1.0))
def out_t(t):
    o = CARD
    for a, b, s in segs:
        if t <= b: return o + max(0, t - a) / s
        o += (b - a) / s
    return o
BODY_END = out_t(t1); TOTAL = BODY_END + END
def raw_t(o):
    o -= CARD
    for a, b, s in segs:
        if o <= (b - a) / s: return a + o * s, s
        o -= (b - a) / s
    return t1, 1.0

# ---- camera
def cam_of(r):
    if r is None: return SW / 2, SH / 2, 1.0
    x, y, w, h = r; k = min(1.85, SW / (w * 1.1), SH / (h * 1.14)); k = max(1.0, k)
    if k < 1.06: return SW / 2, SH / 2, 1.0
    hw, hh = SW / k / 2, SH / k / 2
    return min(max(x + w / 2, hw), SW - hw), min(max(y + h / 2, hh), SH - hh), k
keys = [(out_t(e['t']), cam_of(e['rect'])) for e in log if e['kind'] == 'zoom']
MOVE = .9
def camera(o):
    c = (SW / 2, SH / 2, 1.0)
    for i, (t, k) in enumerate(keys):
        if o < t: break
        u = min(1, (o - t) / MOVE); u = u * u * u * (u * (6 * u - 15) + 10)
        z = c[2] * (k[2] / c[2]) ** u
        # move so that the picture glides instead of swinging: blend the view edges
        a = [c[0] - SW / c[2] / 2, c[1] - SH / c[2] / 2]; b = [k[0] - SW / k[2] / 2, k[1] - SH / k[2] / 2]
        q = 0 if abs(1 / c[2] - 1 / k[2]) < 1e-6 else (1 / c[2] - 1 / z) / (1 / c[2] - 1 / k[2])
        q = u if abs(1 / c[2] - 1 / k[2]) < 1e-6 else q
        x, y = a[0] + (b[0] - a[0]) * q, a[1] + (b[1] - a[1]) * q
        c = (x + SW / z / 2, y + SH / z / 2, z)
    return c
def ease(o, a, b, fade=.3): return float(np.clip(min((o - a) / fade, (b - o) / fade), 0, 1))
marks = [(out_t(e['t']), out_t(e['t']) + e['dur'], e['rect']) for e in log if e['kind'] == 'mark']
clicks = [(out_t(e['t']), e['x'], e['y']) for e in log if e['kind'] == 'click']
steps = [(out_t(e['t']), e['text']) for e in log if e['kind'] == 'step']
fasts = [(CARD + sum((b - a) / s for a, b, s in segs[:i]), (segs[i][1] - segs[i][0]) / segs[i][2], segs[i][2]) for i in range(len(segs)) if any(e['kind'] == 'fast' and abs(e['t'] - segs[i][0]) < .01 for e in log)]
ins = [(out_t(e['t']), out_t(next(q['t'] for q in log[i:] if q['kind'] == 'insert_end')), e['name']) for i, e in enumerate(log) if e['kind'] == 'insert']

# ---- drawn pieces
def rgba(w, h): return Image.new('RGBA', (w, h), (0, 0, 0, 0))
def lower(text):
    f = F(34); w = int(f.getlength(text)) + 74; im = rgba(w, 74); d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w - 1, 73), 12, fill=(15, 16, 18, 238), outline=(70, 74, 80, 255), width=1)
    d.text((37, 37), text, font=f, fill=INK, anchor='lm'); return np.array(im)
def pill(text): return lower(text)
def blend(img, ov, x, y, a=1.0):
    x, y = int(round(x)), int(round(y)); h, w = ov.shape[:2]; al = ov[..., 3:].astype(np.float32) / 255 * a
    s = img[y:y + h, x:x + w]; s[:] = (s * (1 - al) + ov[..., 2::-1].astype(np.float32) * al + .5).astype(np.uint8)
steps_im = [(t, lower(s)) for t, s in steps]; fast_im = [(t, d, pill(f'Sped up {s:.0f}×')) for t, d, s in fasts]
ins_im = {n: cv2.imread(str(R / f'{n}.png')) for *_, n in ins}
def grab_raw(t):
    p = subprocess.run(['ffmpeg', '-loglevel', 'error', '-ss', f'{t - RAW0:.3f}', '-i', str(R / 'raw' / E / 'raw.mkv'), '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'], capture_output=True).stdout
    return np.frombuffer(p, np.uint8).reshape(SH, SW, 3)
RAW0 = float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=start_time', '-of', 'csv=p=0', str(R / 'raw' / E / 'raw.mkv')], capture_output=True, text=True).stdout)
def wrap(text, f, width):
    out = ['']
    for word in text.split():
        if f.getlength(out[-1] + ' ' + word) > width and out[-1]: out.append(word)
        else: out[-1] = (out[-1] + ' ' + word).strip()
    return out
def card(kind, size=(OW, OH)):
    """Title and end cards: text on the left, a crop of this episode's own screen on the right."""
    im = Image.new('RGB', (OW, OH), BG); e = next(e for e in log if e['kind'] == 'start')
    hero = R / 'hero' / f'{E}.png'; h = Image.open(hero).convert('RGB'); hw = 1060; k = max(hw / h.width, OH / h.height)
    h = h.resize((int(h.width * k + 1), int(h.height * k + 1)), Image.LANCZOS); ox, oy = (h.width - hw) // 2, (h.height - OH) // 2
    im.paste(h.crop((ox, oy, ox + hw, oy + OH)), (OW - hw, 0)); d = ImageDraw.Draw(im)
    d.rectangle((0, 0, OW - hw, OH), fill=BG); d.rectangle((OW - hw - 6, 0, OW - hw - 1, OH), fill=BLUE)
    icon = Image.open(R / 'icon.png').convert('RGBA').resize((72, 72), Image.LANCZOS); im.paste(icon, (90, 90), icon)
    d.text((182, 126), 'BoardWave', font=F(38), fill=INK, anchor='lm')
    if kind == 'title': head, sub = T['title'], T['sub']
    elif kind == 'thumb': head, sub = T['title'], ''
    else: head, sub = 'Next: ' + META[T['next']]['title'] if T.get('next') else 'Thanks for watching', T['end']
    fs = 104 if kind == 'thumb' else 88; f = F(fs, 'Bold')
    while max(f.getlength(x) for x in head.split()) > 700: fs -= 6; f = F(fs, 'Bold')
    y = 330
    for ln in wrap(head, f, 710): d.text((90, y), ln, font=f, fill=INK); y += int(fs * 1.12)
    y += 34
    for ln in wrap(sub, F(36, 'Medium'), 690): d.text((90, y), ln, font=F(36, 'Medium'), fill=SOFT); y += 52
    d.text((90, 960), f'Episode {int(E)} of 13', font=F(32, 'Medium'), fill=SOFT, anchor='lm')
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
A0, A1 = card('title'), card('end')
cv2.imwrite(str(R / 'out' / f'thumb-{E}.png'), cv2.resize(card('thumb'), (1280, 720), interpolation=cv2.INTER_AREA))

def compose(raw, o):
    cx, cy, k = camera(o); s = k * OW / SW; x0, y0 = cx - SW / k / 2, cy - SH / k / 2
    if k == 1.0: img = cv2.resize(raw, (OW, OH), interpolation=cv2.INTER_AREA)
    else: img = cv2.warpAffine(raw, np.float32([[s, 0, -x0 * s], [0, s, -y0 * s]]), (OW, OH), flags=cv2.INTER_LINEAR)
    for a, b, r in marks:
        if a <= o <= b:
            al = ease(o, a, b); p = [(r[0] - x0) * s, (r[1] - y0) * s, (r[0] + r[2] - x0) * s, (r[1] + r[3] - y0) * s]
            p = [max(3, p[0]), max(3, p[1]), min(OW - 4, p[2]), min(OH - 4, p[3])]
            if p[2] - p[0] < 8 or p[3] - p[1] < 8: continue
            xa, ya, xb, yb = [int(v) for v in p]; ov = img.copy()
            cv2.rectangle(ov, (xa, ya), (xb, yb), (60, 190, 255), 4, cv2.LINE_AA); cv2.addWeighted(ov, al, img, 1 - al, 0, img)
    for t, x, y in clicks:
        if 0 <= o - t <= .45:
            u = (o - t) / .45; ov = img.copy(); cv2.circle(ov, (int((x - x0) * s), int((y - y0) * s)), int(10 + 30 * u), (255, 255, 255), 3, cv2.LINE_AA)
            cv2.addWeighted(ov, .8 * (1 - u), img, 1 - .8 * (1 - u), 0, img)
    for a, b, n in ins:
        if a <= o < b:
            lo = min(1, (o - a) / .4) if not any(abs(q[1] - a) < .1 for q in ins) else 1        # cut between pictures, fade at the ends
            hi = min(1, (b - o) / .4) if not any(abs(q[0] - b) < .1 for q in ins) else 1; al = min(lo, hi); im = cv2.resize(ins_im[n], (OW, OH), interpolation=cv2.INTER_AREA); cv2.addWeighted(im, al, img, 1 - al, 0, img)
    for i, (t, im) in enumerate(steps_im):
        end = min(t + 4.2, steps_im[i + 1][0] if i + 1 < len(steps_im) else 1e9)
        if t <= o <= end: a = ease(o, t, end); blend(img, im, OW - im.shape[1] - 60 + 24 * (1 - min(1, (o - t) / .3)), OH - 130, a)
    for t, d, im in fast_im:
        if t <= o <= t + d: blend(img, im, OW - im.shape[1] - 60, OH - 222, ease(o, t, t + d))
    return img
def frame(o, raw):
    if o < CARD:
        if o < CARD - .5: return A0
        u = (o - CARD + .5) / .5; return cv2.addWeighted(A0, 1 - u, compose(raw, CARD), u, 0)
    if o > BODY_END:
        u = min(1, (o - BODY_END) / .5); base = compose(raw, BODY_END) if u < 1 else A1; img = cv2.addWeighted(base, 1 - u, A1, u, 0)
        return img
    return compose(raw, o)
if STILL:
    for o in STILL:
        o = min(o, TOTAL - .1); cv2.imwrite(str(R / 'chk' / f'{E}-{o:05.1f}.png'), frame(o, grab_raw(min(raw_t(max(o, CARD))[0], t1 - .1))))
    print(E, 'length', round(TOTAL, 1), 'fast', [(round(a), round(b), round(c, 1)) for a, b, c in fasts]); sys.exit()

# ---- sound: each line exactly where it was spoken during the recording
SR = 48000; snd = np.zeros(int(TOTAL * SR) + SR, np.float32); srt = []
def chime(notes, dur):
    t = np.arange(int(dur * SR)) / SR; x = 0
    for i, f in enumerate(notes):
        u = np.clip(t - i * .11, 0, None); x = x + (np.sin(2 * np.pi * f * u) + .25 * np.sin(4 * np.pi * f * u) * np.exp(-3 * u)) * np.exp(-1.6 * u) * np.clip(u / .012, 0, 1)
    return x * np.clip((dur - t) / .6, 0, 1) * .045
def put(x, o): i = int(o * SR); snd[i:i + len(x)] += x[:len(snd) - i]
put(chime([293.66, 440, 587.33, 739.99], 3.4), .15); put(chime([587.33, 440, 293.66], 3.6), BODY_END + .3)
fix = lambda s: s.replace('1 e 6', '1e6').replace('Data zero', 'DATA0').replace('data zero', 'DATA0').replace('Data one', 'DATA1').replace('data one', 'DATA1').replace('epsilon r', 'εr').replace('pad equals amps', 'pad = amps')
for e in log:
    if e['kind'] in ('say', 'fast'):
        with wave.open(e['file']) as f: x = np.frombuffer(f.readframes(f.getnframes()), np.int16).astype(np.float32) / 32768; r = f.getframerate()
        x = np.interp(np.arange(int(len(x) * SR / r)) * r / SR, np.arange(len(x)), x) if SR % r else __import__('scipy.signal', fromlist=['x']).resample_poly(x, SR // r, 1)
        o = out_t(e['t']) if e['kind'] == 'say' else out_t(e['t']) + .05; put(x.astype(np.float32), o); srt.append((o, o + e['dur'], fix(e['text'])))
def ts(t): return f'{int(t // 3600):02}:{int(t // 60 % 60):02}:{int(t % 60):02},{int(t % 1 * 1000):03}'
cues = []
for a, b, text in srt:      # split into two-line captions, timed by length
    import re
    parts = []
    for sen in re.split(r'(?<=[.?!]) (?=[A-Z0-9])', text):      # sentences, long ones in equal pieces, short ones joined
        k = math.ceil(len(sen) / 80); goal = len(sen) / k; cut = ['']
        for word in sen.split():
            if len(cut) < k and cut[-1] and sum(map(len, cut)) + len(word) / 2 > goal * len(cut): cut.append(word)
            else: cut[-1] = (cut[-1] + ' ' + word).strip()
        if parts and len(cut) == 1 and len(parts[-1]) + len(sen) < 80 and min(len(sen), len(parts[-1])) < 26: parts[-1] += ' ' + sen
        else: parts += cut
    n = sum(map(len, parts)); t = a
    for q in parts: d = (b - a) * len(q) / n; cues.append((t, t + d - .02, q)); t += d
def two(q):
    if len(q) <= 42: return q
    m = min((abs(i - len(q) / 2), i) for i, c in enumerate(q) if c == ' ')[1]; return q[:m] + '\n' + q[m + 1:]
(R / 'out' / f'{E}.srt').write_text('\n'.join(f'{i}\n{ts(a)} --> {ts(b)}\n{two(q)}\n' for i, (a, b, q) in enumerate(cues, 1)))
if SRT: sys.exit()
wavf = R / 'out' / f'{E}.wav'; snd = snd[:int(TOTAL * SR)]
with wave.open(str(wavf), 'w') as f: f.setnchannels(1); f.setsampwidth(2); f.setframerate(SR); f.writeframes((np.clip(snd, -1, 1) * 32767).astype(np.int16).tobytes())
(R / 'out' / f'{E}.json').write_text(json.dumps(dict(total=round(TOTAL * FPS) / FPS, steps=[(round(t, 2), s) for t, s in steps])))

# ---- picture: read the recording once at a fixed rate, then edit and encode once
dec = subprocess.Popen(['ffmpeg', '-loglevel', 'error', '-i', str(R / 'raw' / E / 'raw.mkv'), '-vf', f'fps={FPS}:start_time=0', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'], stdout=subprocess.PIPE, bufsize=SW * SH * 3)
enc = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{OW}x{OH}', '-r', str(FPS), '-i', '-', '-i', str(wavf), '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '17', '-threads', '2',
    '-pix_fmt', 'yuv420p', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-vf', 'scale=out_color_matrix=bt709:out_range=tv', '-af', 'loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000', '-c:a', 'aac', '-b:a', '192k', '-ac', '2', '-movflags', '+faststart', '-t', f'{TOTAL:.3f}', str(R / 'out' / f'{E}.mp4')], stdin=subprocess.PIPE)
idx, raw = -1, None; last = None
for n in range(round(TOTAL * FPS)):
    o = n / FPS; want = int(round((raw_t(max(o, CARD))[0] - RAW0) * FPS))
    while idx < want:
        b = dec.stdout.read(SW * SH * 3)
        if len(b) < SW * SH * 3: break
        raw = np.frombuffer(b, np.uint8).reshape(SH, SW, 3); idx += 1
    enc.stdin.write(frame(o, raw).tobytes())
enc.stdin.close(); enc.wait(); dec.kill(); print(E, 'done', round(TOTAL, 1), 's', flush=True)
