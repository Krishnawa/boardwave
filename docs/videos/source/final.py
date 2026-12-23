"""Joins the episodes into one video, and writes the YouTube text."""
import json, subprocess
from pathlib import Path
R = Path('/root/vid'); O = R / 'out'; META = json.loads((R / 'episodes.json').read_text()); eps = sorted(META)
(O / 'list.txt').write_text(''.join(f"file '{O}/{e}.mp4'\n" for e in eps))
subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', str(O / 'list.txt'), '-c', 'copy', '-movflags', '+faststart', str(O / 'full.mp4')], check=True)
dur = lambda p: float(subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(p)], capture_output=True, text=True).stdout)
mm = lambda t: f'{int(t // 60)}:{int(t % 60):02}'
import re
def shift(s, by):
    def f(m):
        h, mi, se, ms = map(int, m.groups()); t = h * 3600 + mi * 60 + se + ms / 1000 + by
        return f'{int(t // 3600):02}:{int(t // 60 % 60):02}:{int(t % 60):02},{int(t % 1 * 1000):03}'
    return re.sub(r'(\d\d):(\d\d):(\d\d),(\d\d\d)', f, s)
at, chap, srt, n = 0, [], [], 0
for e in eps:
    chap.append(f"{mm(at)} {META[e]['title']}")
    for block in (O / f'{e}.srt').read_text().strip().split('\n\n'): n += 1; srt.append(f'{n}\n' + shift(block.split('\n', 1)[1], at))
    at += dur(O / f'{e}.mp4')
(O / 'full.srt').write_text('\n\n'.join(srt) + '\n')
foot = ("Everything on screen is a real recording of BoardWave 0.1.0, running the demo board that comes with it.\n"
        "BoardWave runs on Ubuntu 24.04 and similar Linux systems. Install it with ./install.sh, then start it with: boardwave\n\nDownload: [add your link here]\nUser manual: [add your link here]\n\n"
        "The results have been compared with textbook formulas and with openEMS, but not with lab measurements. Don't use them as the only check for safety or approval.\n")
tags = 'BoardWave, KiCad, PCB design, signal integrity, power integrity, EMC, EMI, openEMS, electronics, open source, Linux'
own = {'01': '', '02': 'trace impedance, 50 ohm, microstrip', '03': 'propagation delay, termination, reflections', '04': 'TDR, S-parameters, ground plane slot', '05': 'crosstalk', '06': 'voltage drop, IR drop, current density',
 '07': 'decoupling capacitors, PDN, supply impedance', '08': 'filter capacitor, pi filter, ESL, ESR', '09': 'ground bounce, simultaneous switching noise', '10': 'near field, emissions, CISPR 32', '11': 'FDTD, full wave simulation, S-parameters',
 '12': 'antenna design, 2.4 GHz antenna, dipole', '13': 'Blender, FreeCAD, STEP, CSV'}
md = ['# YouTube upload text\n', 'Upload each video with its `.srt` file as English captions and its thumbnail. Replace the two "[add your link here]" lines before you publish.\n',
      '## Full tutorial\n', '**Title:** BoardWave full tutorial: simulate your KiCad board in 3D and 2D\n', '**Files:** `BoardWave-full-tutorial.mp4`, `BoardWave-full-tutorial.srt`, `thumbnails/01.png`\n', '**Description:**\n', '```\nLearn every tool in BoardWave, a free and open source PCB simulator for KiCad boards on Linux.\n\n' + '\n'.join(chap) + '\n\n' + foot + '```\n', f'**Tags:** {tags}\n']
for e in eps:
    m = META[e]; j = json.loads((O / f'{e}.json').read_text()); st = [(t, s) for t, s in j['steps'] if t >= 10]
    ch = ['0:00 Introduction']; last = 0
    for i, (t, s) in enumerate(st):
        if t - last >= 10 and j['total'] - t >= 10: ch.append(f'{mm(t)} {s}'); last = t
    md += [f"## Episode {int(e)}: {m['title']}\n", f"**Title:** {m['title']} | BoardWave tutorial {int(e)}\n", f"**Files:** `{name(e)}.mp4`, `{name(e)}.srt`, `thumbnails/{e}.png`\n" if (name := lambda e: f"{e}-{re.sub('[^a-z0-9]+', '-', META[e]['title'].lower()).strip('-')}") else '',
           '**Description:**\n', '```\n' + m['sub'] + '.\n\n' + '\n'.join(ch) + '\n\n' + foot + '```\n', f"**Tags:** {', '.join(x for x in (own[e], tags) if x)}\n"]
(O / 'youtube.md').write_text('\n'.join(md)); print(mm(at)); print('\n'.join(chap))
D = Path('/mnt/project-files/boardwave/videos'); (D / 'thumbnails').mkdir(parents=True, exist_ok=True)
import shutil
for e in eps:
    for x in ('mp4', 'srt'): shutil.copyfile(O / f'{e}.{x}', D / f'{name(e)}.{x}')
    shutil.copyfile(O / f'thumb-{e}.png', D / 'thumbnails' / f'{e}.png')
for x in ('mp4', 'srt'): shutil.copyfile(O / f'full.{x}', D / f'BoardWave-full-tutorial.{x}')
shutil.copyfile(O / 'youtube.md', D / 'YouTube-titles-and-descriptions.md')
