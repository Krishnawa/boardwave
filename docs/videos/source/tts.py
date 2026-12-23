import hashlib, wave
from pathlib import Path
D = Path('/root/vid/tts')
def path(text): return D / (hashlib.sha1(text.encode()).hexdigest()[:16] + '.wav')
def line(text):
    p = path(text)
    with wave.open(str(p)) as f: return p, f.getnframes() / f.getframerate()
