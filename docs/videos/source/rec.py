"""Runs the real BoardWave app and works it with the real mouse and keyboard of the X display, while ffmpeg records.
usage: rec.py <episode.py> <outdir>"""
import sys, os, time, json, threading, queue, subprocess, signal, math, wave
from pathlib import Path
sys.path.insert(0, '/root/vid')
from boardwave import app as A
from PySide6 import QtCore, QtGui, QtWidgets as W
from Xlib import X, display as xd
from Xlib.ext import xtest
EP, OUT = Path(sys.argv[1]), Path(sys.argv[2]); OUT.mkdir(parents=True, exist_ok=True)
SW, SH, FPS = 2560, 1440, 30
TTS = Path('/root/vid/tts')
DEMO = '/home/user/Projects/demo_board/demo_board.kicad_pcb'
import tts
log = []
now = time.time
def ev(kind, **k): log.append(dict(t=now(), kind=kind, **k))

class Bridge(QtCore.QObject):
    sig = QtCore.Signal(object)
    def __init__(s):
        super().__init__(); s.sig.connect(s.do)
    def do(s, job):
        fn, q = job
        try: q.put((fn(), None))
        except Exception as e: q.put((None, e))
def ui(fn):
    q = queue.Queue(); bridge.sig.emit((fn, q)); r, e = q.get(timeout=60)
    if e: raise e
    return r

D = xd.Display()
pos = [1500., 900.]
def raw(x, y): xtest.fake_input(D, X.MotionNotify, x=int(x), y=int(y)); D.sync()
def glide(x, y, sec=None):
    x0, y0 = pos; d = math.hypot(x - x0, y - y0)
    if d < 2: return
    sec = sec or min(1.0, 0.35 + d / 2600)
    t0 = now()
    while True:
        u = min(1, (now() - t0) / sec); e = u * u * u * (u * (6 * u - 15) + 10)
        raw(x0 + (x - x0) * e, y0 + (y - y0) * e)
        if u >= 1: break
        time.sleep(1 / 60)
    pos[:] = [x, y]
def button(b, down): xtest.fake_input(D, X.ButtonPress if down else X.ButtonRelease, b); D.sync()
def key(name): subprocess.run(['xdotool', 'key', name], check=True)
def typ(s): subprocess.run(['xdotool', 'type', '--delay', '70', '--', s], check=True)
def click(p=None, dbl=False):
    if p: glide(*p)
    time.sleep(.12); ev('click', x=pos[0], y=pos[1])
    for _ in range(2 if dbl else 1):
        button(1, 1); time.sleep(.07); button(1, 0); time.sleep(.07)
    time.sleep(.2)

# --- geometry, always physical pixels
def rect(w):
    def f():
        g = w.mapToGlobal(QtCore.QPoint(0, 0)); r = w.devicePixelRatioF()
        return [g.x() * r, g.y() * r, w.width() * r, w.height() * r]
    return ui(f)
def at(w, fx=.5, fy=.5):
    r = rect(w); return r[0] + r[2] * fx, r[1] + r[3] * fy
def item_pt(view, idx_fn):
    def f():
        i = idx_fn(); view.scrollTo(i); r = view.visualRect(i); k = view.devicePixelRatioF()
        g = view.viewport().mapToGlobal(QtCore.QPoint(min(r.center().x(), 120), r.center().y())); return g.x() * k, g.y() * k
    return ui(f)

# --- app actions
def tool(name):       # selects an analysis in the left list
    click(item_pt(w.menu, lambda: w.menu.model().index(w.row_of[name], 0)))
    t = now()
    while ui(lambda: w.current.key) != name:
        time.sleep(.1); assert now() - t < 15, 'tool not selected'
    time.sleep(.3)
def pick(box, text):  # opens a drop-down and picks the entry holding the text
    r = rect(box); click((r[0] + r[2] - 16, r[1] + r[3] / 2)); time.sleep(.45)
    row = ui(lambda: next((i for i in range(box.count()) if box.itemText(i) == text), None))
    if row is None: row = ui(lambda: next(i for i in range(box.count()) if text in box.itemText(i)))
    v = ui(lambda: box.view()); click(item_pt(v, lambda: v.model().index(row, 0))); time.sleep(.3)
    t = now()
    while text not in ui(lambda: box.currentText()):
        time.sleep(.1); assert now() - t < 4, (text, ui(lambda: box.currentText()))
def field(k, text):
    f = ui(lambda: w.inputs[k])
    if ui(lambda: isinstance(f, W.QComboBox)): return pick(f, text)
    ui(lambda: w.form_host.parent().parent().ensureWidgetVisible(f)); 
    click(at(f, .55)); key('ctrl+a'); time.sleep(.15); typ(text); time.sleep(.2)
    t = now()
    while ui(lambda: f.text()) != text:
        time.sleep(.1); assert now() - t < 4, (text, ui(lambda: f.text()))
def tab(tabs, text):
    def f():
        b = tabs.tabBar(); i = next(i for i in range(tabs.count()) if text in tabs.tabText(i)); c = b.tabRect(i).center(); k = b.devicePixelRatioF()
        g = b.mapToGlobal(c); return g.x() * k, g.y() * k
    click(ui(f)); time.sleep(.3)
def view(n): tab(w.views, n)
def plot(n): tab(w.plots, n)
def run(wait=True):
    click(at(ui(lambda: w.run_btn)))
    if wait: done()
def done(limit=900):
    t = now()
    while ui(lambda: w.worker is not None):
        time.sleep(.1)
        if now() - t > limit: raise TimeoutError
    time.sleep(.6)
def drag(x0, y0, x1, y1, sec=2.5, shift=False):
    glide(x0, y0); ev('dragstart', x=x0, y=y0)
    if shift: subprocess.run(['xdotool', 'keydown', 'shift'])
    button(1, 1); time.sleep(.1); glide(x1, y1, sec); time.sleep(.1); button(1, 0)
    if shift: subprocess.run(['xdotool', 'keyup', 'shift'])
    time.sleep(.2)
def orbit(dx=.2, dy=0, sec=3, fx=.5, fy=.55, shift=False):
    r = rect(w.pl); drag(r[0] + r[2] * fx, r[1] + r[3] * fy, r[0] + r[2] * (fx + dx), r[1] + r[3] * (fy + dy), sec, shift)
def wheel(n, target=None, fx=.5, fy=.5, gap=.16):
    if target is not None: glide(*at(target, fx, fy))
    for _ in range(abs(n)): button(4 if n > 0 else 5, 1); button(4 if n > 0 else 5, 0); time.sleep(gap)
    time.sleep(.2)
def data_pt(x, y):    # board millimetres in the 2D view -> screen
    def f():
        w.flat.figure.draw_without_rendering(); ax = w.flat.figure.axes[0]; px, py = ax.transData.transform((x, -y)); h = w.flat.figure.bbox.height
        k = w.flat.devicePixelRatioF(); g = w.flat.mapToGlobal(QtCore.QPoint(0, 0)); 
        assert 0 < px < w.flat.figure.bbox.width and 0 < py < h, (px, py)
        return g.x() * k + px, g.y() * k + (h - py)
    return ui(f)
def plot_pt(fx, fy=.5):   # fraction of the current plot's axes -> screen
    def f():
        c = w.plots.currentWidget(); c.figure.draw_without_rendering(); bb = c.figure.axes[0].get_window_extent(); h = c.figure.bbox.height
        k = c.devicePixelRatioF(); g = c.mapToGlobal(QtCore.QPoint(0, 0))
        return g.x() * k + bb.x0 + bb.width * fx, g.y() * k + h - (bb.y0 + bb.height * fy)
    return ui(f)
def plot_x(v, fy=.5):     # data x of the current plot
    def f():
        a = w.plots.currentWidget().figure.axes[0]; bb = a.get_window_extent()
        return (a.transData.transform((v, a.get_ylim()[0]))[0] - bb.x0) / bb.width
    return plot_pt(ui(f), fy)
def slide(frac, sec=2):
    r = rect(w.slider)
    cur = ui(lambda: w.slider.value() / max(1, w.slider.maximum()))
    y = r[1] + r[3] / 2; m = 9
    drag(r[0] + m + (r[2] - 2 * m) * cur, y, r[0] + m + (r[2] - 2 * m) * frac, y, sec)

# --- narration and camera marks
last_end = [0.]
def say(text, wait=False):
    """Starts a line once the one before has ended, and returns; actions then run under it."""
    hush(); f, dur = tts.line(text); ev('say', file=str(f), dur=dur, text=text)
    last_end[0] = now() + dur + .35
    if wait: hush()
def hush(extra=0):
    d = last_end[0] - now()
    if d > 0: time.sleep(d)
    if extra: time.sleep(extra)
def fast(text):
    """What follows is shown sped up to last as long as this line. Close with fast_end()."""
    hush(); f, dur = tts.line(text); ev('fast', file=str(f), dur=dur, text=text)
def fast_end(): ev('fast_end')
def union(*ws):
    rs = [r if isinstance(r, (list, tuple)) else rect(r) for r in ws]
    x0, y0 = min(r[0] for r in rs), min(r[1] for r in rs); x1, y1 = max(r[0] + r[2] for r in rs), max(r[1] + r[3] for r in rs)
    return [x0, y0, x1 - x0, y1 - y0]
def zoom(*ws): ev('zoom', rect=union(*ws) if ws else None)
def mark(*ws, dur=3.0, pad=6): r = union(*ws); ev('mark', rect=[r[0] - pad, r[1] - pad, r[2] + 2 * pad, r[3] + 2 * pad], dur=dur)
def step(text): ev('step', text=text)
def summary(i=None):   # the numbers at the right; one row, or the block
    def f():
        g = next(w.info.itemAt(j).layout() for j in range(w.info.count()) if w.info.itemAt(j).layout())
        k = w.devicePixelRatioF(); out = []
        for r in ([i] if i is not None else range(g.rowCount())):
            for c in (0, 1):
                q = g.itemAtPosition(r, c).widget(); p = q.mapToGlobal(QtCore.QPoint(0, 0)); out.append([p.x() * k, p.y() * k, q.width() * k, q.height() * k])
        return out
    return union(*ui(f))
def row(label):
    n = ui(lambda: next(i for i, (k, _) in enumerate(w.result.summary) if label in k)); return summary(n)
def table_of(): return ui(lambda: next(q for q in w.right.findChildren(W.QTableWidget) if q.isVisible()))
def warns(): return ui(lambda: [q for q in w.right.findChildren(W.QLabel) if q.isVisible() and q.objectName() == 'warn'])
def open_demo():
    """Before recording starts, for every episode after the first."""
    ui(lambda: w.open_board(DEMO)); time.sleep(.8); ui(lambda: w.views.setCurrentIndex(1)); time.sleep(.4); ui(lambda: w.views.setCurrentIndex(0)); time.sleep(.4); ui(lambda: w.pl.render()); time.sleep(.4); ui(lambda: w.statusBar().showMessage('Opened demo_board.kicad_pcb'))
def tbtn(text):
    def f():
        b = next(b for b in w.findChildren(W.QToolButton) if b.text() == text and b.isVisible()); k = b.devicePixelRatioF()
        g = b.mapToGlobal(b.rect().center()); return g.x() * k, g.y() * k
    return ui(f)
def dialog_name(path):
    """Types a path into the open file dialog and accepts it."""
    t = now()
    while ui(lambda: qa.activeModalWidget()) is None:
        time.sleep(.1); assert now() - t < 10
    time.sleep(.6); d = ui(lambda: qa.activeModalWidget())
    zoom(d); e = ui(lambda: d.findChild(W.QLineEdit)); click(at(e, .5)); key('ctrl+a'); typ(path); time.sleep(.5)
    bb = ui(lambda: next(b for b in d.findChild(W.QDialogButtonBox).buttons() if d.findChild(W.QDialogButtonBox).buttonRole(b) == W.QDialogButtonBox.AcceptRole))
    click(at(bb)); t = now(); again = 0
    while ui(lambda: qa.activeModalWidget()) is not None:
        time.sleep(.1); assert now() - t < 60, 'dialog still open'
        if now() - t > 1.2 and ui(lambda: qa.activeModalWidget()) is d and not again: again = 1; click(at(bb))
    zoom(); time.sleep(.8)
ff = None
def start():
    global ff
    glide(1500, 900, .1); time.sleep(.5)
    ff = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'x11grab', '-framerate', str(FPS), '-video_size', f'{SW}x{SH}', '-draw_mouse', '1',
        '-thread_queue_size', '64', '-i', os.environ['DISPLAY'], '-copyts', '-fps_mode', 'passthrough', '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '14', '-threads', '2',
        '-pix_fmt', 'yuv420p', '-copyts', str(OUT / 'raw.mkv')], stdin=subprocess.PIPE)
    time.sleep(1.5); ev('start')
def form(): return ui(lambda: list(w.inputs.values()))
def z_form(): zoom(rect(w.about), *form())
def z_nums(): zoom(union(summary(), [rect(w.right)[0], rect(w.right)[1], rect(w.right)[2], 60]))
def play_pause(): click(at(w.play))
def hero(flat=False):
    """Keeps a clean picture of the current view for the title card."""
    p = f'/root/vid/hero/{EP.stem}.png'
    ui(lambda: w.flat.grab().save(p) if flat else w.pl.screenshot(p))
def look(fx=.3, fy=.5, sec=None): glide(*at(w.views, fx, fy), sec)
def sweep(a, b, sec, fy=.5):
    glide(*plot_pt(a, fy)); glide(*plot_pt(b, fy), sec)
def finish(): hush(.8); ev('end')

def script():
    try:
        time.sleep(1.5)
        exec(compile(EP.read_text(), str(EP), 'exec'), globals())
        ok = True
    except BaseException as e:
        import traceback; traceback.print_exc(); ok = False
        subprocess.run(['import', '-window', 'root', str(OUT / 'error.png')]) if False else subprocess.run(['ffmpeg','-y','-loglevel','error','-f','x11grab','-video_size',f'{SW}x{SH}','-i',os.environ['DISPLAY'],'-frames:v','1',str(OUT/'error.png')])
    time.sleep(.6)
    if ff: ff.communicate(b'q', timeout=60)
    (OUT / 'log.json').write_text(json.dumps(log, indent=1, ensure_ascii=False))
    print(EP.stem, 'OK' if ok else 'FAILED', flush=True); os._exit(0 if ok else 1)

qa = W.QApplication(['boardwave']); qa.setApplicationName('BoardWave'); qa.setStyle('Fusion'); qa.setStyleSheet(A.QSS)   # same steps as boardwave.app.start()
qa.setWindowIcon(QtGui.QIcon('/root/.local/share/boardwave/icon.svg'))
bridge = Bridge(); w = A.Main(); w.showMaximized()
threading.Thread(target=script, daemon=True).start()
qa.exec()
