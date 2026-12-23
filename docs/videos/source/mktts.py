"""Speaks every say()/fast() line of the given episodes. Written forms are respelled for the voice only."""
import ast, re, sys, soundfile as sf, numpy as np
from multiprocessing import Pool
import tts
SUB = [('BoardWave','Board Wave'),('KiCad','Key-cad'),('openEMS','open E M S'),('GHz','gigahertz'),('MHz','megahertz'),('Ω','ohms'),('mV','millivolts'),(' mm',' millimetres'),(' ps',' picoseconds'),(' ns',' nanoseconds'),
 ('TDR','T D R'),('S11','S one one'),('S21','S two one'),('S31','S three one'),('S41','S four one'),(' dBi',' d B i'),(' dB',' decibels'),('FreeCAD','Free-cad'),('ESL','E S L'),('ESR','E S R'),('CISPR 32','sisper thirty two'),
 ('H-field','H field'),('E-field','E field'),('FR-4','F R four'),('GIF','gif'),('CSV','C S V'),('CLC','C L C'),('εr','epsilon r'),('GPL','G P L'),('YouTube','YouTube')]
def spoken(t):
    for a, b in SUB: t = t.replace(a, b)
    return t
def lines(f):
    return [n.args[0].value for n in ast.walk(ast.parse(open(f).read())) if isinstance(n, ast.Call) and getattr(n.func, 'id', '') in ('say', 'fast')]
K = None
def one(t):
    global K
    if K is None:
        import onnxruntime as o; from kokoro_onnx import Kokoro
        so = o.SessionOptions(); so.intra_op_num_threads = 1
        K = Kokoro.from_session(o.InferenceSession('/root/tts/kokoro-v1.0.onnx', so, providers=['CPUExecutionProvider']), '/root/tts/voices-v1.0.bin')
    s, r = K.create(spoken(t), voice='af_heart', speed=1.0, lang='en-us')
    nz = np.nonzero(abs(s) > .004)[0]; s = s[max(0, nz[0] - 600):nz[-1] + 2400]
    sf.write(tts.path(t), s, r, subtype='PCM_16'); return len(s) / r
if __name__ == '__main__':
    todo = [t for f in sys.argv[1:] for t in lines(f)]; new = [t for t in dict.fromkeys(todo) if not tts.path(t).exists()]
    with Pool(4) as p: p.map(one, new, chunksize=1)
    for f in sys.argv[1:]: print(f, f'{sum(tts.line(t)[1] + .35 for t in lines(f)):.0f} s of speech')
