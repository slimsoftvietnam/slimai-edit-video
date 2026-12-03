"""Sound effects from files, from a folder of pops, whooshes, risers and booms, in place of the synthesised cues.
First used on tập 17 phần 5, when the user said "dùng sound effect trong folder này" about her folder
"Sound effect Video". The synth pops sounded thin there and sat 25-30 dB under the voice, so on a phone they were barely
heard; the files at the levels below came through.

Where the files are: project.json "sfx_dir", else the environment variable EDIT_SFX_DIR, else a folder called
"Sound effect Video" next to the projects folder (<working dir>/Sound effect Video).

In design.py:
  import sfx_folder as SF
  SF.use(pop="pop", whoosh="swoosh")         every cue() of these kinds becomes that sound, the automatic whooshes at
                                             speaker changes too; a cue's gain keeps the loudness its synth had
  SF.use_score(boom="boom", swell="riser")   every score() event of these kinds becomes that sound, in the hits stem
  SF.cue(t, "ting", lufs=-27)                one sound at t, levelled to `lufs` (or like="pop": as loud as that synth)
  score("sample", t, name="boom_hit", like="boom", gain=0.9)   one sound in the hits stem
A sound is a name in LIB (the files of the user's folder, cut by hand) or the file name of any other file in the folder,
which is then cut by measuring it (start and end where it is audible, the anchor where it first comes within 3 dB of its
loudest). The anchor (the transient, or a whoosh's peak) lands on t. Options: semis=N shifts the pitch, flip=True swaps
left and right (a whoosh with direction=-1 does too), until= (typing: where it stops), synth=True keeps one cue
synthesised.

Levels are BS.1770 K-weighted, the loudest momentary value over 100 ms (typing and booms: 400 ms) as the sound goes into
the mix. The voice sits at -16 LUFS integrated there, about -12 momentary. Levels that worked on tập 17: the opening pop
about -23, interface pops -27 to -29, swooshes -28 to -31. The folder's booms are mostly sub-bass: keep a synthesised
crash or cymbal on top so a phone hears the hit, and use a boom cut short (its held body raises the hits stem's
loudness, and the stem's levelling then takes the punch away).

audio_mix.py mixes them with the usual command; a picture render never touches any of this.
python sfx_folder.py [DIR]       lists the folder: each file, what LIB calls it, its length, anchor and loudness
"""
import json
import os
import subprocess
import sys

import numpy as np
from scipy import signal

SR = 48000
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", "")

# name: file, start, end, anchor (seconds in the file; the anchor lands on the cue's t), fade in, fade out
LIB = {
    "pop":      ("pop-402324.mp3",                0.184, 0.400, 0.190, 0.002, 0.06),
    "click":    ("click chuột.mp3",               0.040, 0.240, 0.044, 0.002, 0.03),
    "tick":     ("tick-sfx-chu.wav",              0.000, 0.020, 0.000, 0.000, 0.004),
    "ting":     ("ting.mp3",                      0.150, 0.940, 0.157, 0.002, 0.25),
    "unlock":   ("digital-unlock-tach-tu-video",  0.046, 0.400, 0.052, 0.002, 0.06),
    "swoosh":   ("universfield-swoosh-ngắn.mp3",  0.080, 0.800, 0.299, 0.030, 0.15),
    "riser":    ("swoosh-riser-dài.mp3",          1.300, 1.895, 1.865, 0.060, 0.025),
    "boom":     ("cinematic-boom-02-414571.mp3",  0.900, 2.400, 1.560, 0.100, 0.55),   # the body fades like a boom:
    #                                                 held 0.85 s, it raised the hits stem 2 dB and lost its punch
    "boom_hit": ("cinematic-boom-02-414571.mp3",  1.500, 2.400, 1.500, 0.004, 0.55),   # the same boom from the top
    #                                                 of its rise: full strength at once, for a boom on the first frame
    "thud":     ("thud-sound-effect-405470.mp3",  0.300, 3.100, 0.325, 0.002, 0.80),
    "typing":   ("go-phim-typing-keyboard.mp3",   0.255, 8.000, 0.255, 0.005, 0.06),
    "beep":     ("censor-beep-1-372459.mp3",      0.078, 0.260, 0.080, 0.004, 0.03),
}
# the synthesised sound a file stands in for: its loudness at gain 1 (measured on the skill's generators and the mix of
# tập 17 phần 5, 2026-12-02) and the window it is measured over
BASE = {"pop": (-26.3, 0.1), "whoosh": (-23.5, 0.1), "typing": (-28.8, 0.4), "glitch": (-22.3, 0.1)}
BASE_HITS = {"boom": (-10.1, 0.4), "swell": (-15.2, 0.1)}
WIN = {"typing": 0.4, "boom": 0.4, "boom_hit": 0.4, "thud": 0.4}
MONO = {"typing"}           # recorded hard left: centred

USE, USE_SCORE = {}, {}
_CACHE, _AUTO = {}, {}
_DIR = [None]
_K1 = ([1.53512485958697, -2.69169618940638, 1.19839281085285], [1, -1.69065929318241, 0.73248077421585])
_K2 = ([1.0, -2.0, 1.0], [1, -1.99004745483398, 0.99007225036621])


# ----------------------------------------------------------------------------
# what design.py calls
# ----------------------------------------------------------------------------
def use(**kinds):
    """every cue() of these kinds becomes this sound: use(pop="pop", whoosh="swoosh")"""
    for k, name in kinds.items():
        check(name)
        USE[k] = name


def use_score(**kinds):
    """every score() event of these kinds becomes this sound, in the hits stem: use_score(boom="boom")"""
    for k, name in kinds.items():
        check(name)
        USE_SCORE[k] = name
    _register()


def cue(t, name, gain=1.0, lufs=None, like=None, **kw):
    """one sound at t (its anchor lands on t), levelled to `lufs`, or else to the loudness of the synthesised `like`
    at this gain. Options: semis, flip, until (typing: where it stops)."""
    check(name)
    import story
    story.cue(t, "file", gain, name=name, lufs=lufs, like=like, **kw)


def set_dir(path):
    """use this folder instead of the one project.json / EDIT_SFX_DIR / the default name the module finds"""
    _DIR[0] = path


# ----------------------------------------------------------------------------
# the folder and its files
# ----------------------------------------------------------------------------
def folder():
    if _DIR[0]:
        return _DIR[0]
    proj = os.environ.get("EDIT_PROJECT")
    if proj and os.path.exists(os.path.join(proj, "project.json")):
        d = json.load(open(os.path.join(proj, "project.json"), encoding="utf-8")).get("sfx_dir")
        if d:
            return d
    if os.environ.get("EDIT_SFX_DIR"):
        return os.environ["EDIT_SFX_DIR"]
    if proj:
        return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(proj))), "Sound effect Video")
    return "Sound effect Video"


def check(name):
    """a LIB name, or a file that exists in the folder (nothing is decoded: a picture render loads the design too)"""
    if name not in LIB and not os.path.exists(os.path.join(folder(), name)):
        raise SystemExit(f"sfx_folder: no sound {name!r}: not in LIB and no such file in {folder()}")


def entry(name):
    """(file, start, end, anchor, fade in, fade out) of a LIB name or of a file of the folder, measured"""
    if name in LIB:
        return LIB[name]
    if name not in _AUTO:
        path = os.path.join(folder(), name)
        if not os.path.exists(path):
            raise SystemExit(f"sfx_folder: no sound {name!r}: not in LIB and no such file in {folder()}")
        _AUTO[name] = measure(name)
    return _AUTO[name]


def decode(fname):
    """the whole file, 48 kHz stereo float32 (decoded once)"""
    if fname not in _CACHE:
        path = os.path.join(folder(), fname)
        if not os.path.exists(path):
            raise SystemExit(f"sfx_folder: missing {path}: put the folder of sound effects in project.json as "
                             f"\"sfx_dir\" (or EDIT_SFX_DIR)")
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"],
                           capture_output=True, check=True)
        _CACHE[fname] = np.frombuffer(r.stdout, np.float32).reshape(-1, 2).copy()
    return _CACHE[fname]


def measure(fname):
    """cut points of a file nobody cut by hand: audible from 45 dB under its loudest 5 ms (minus 5 ms) to 50 dB under
    (plus 20 ms); the anchor where it first comes within 3 dB of its loudest"""
    x = decode(fname)
    hop = int(0.005 * SR)
    n = max(1, len(x) // hop)
    p = (x[: n * hop] ** 2).sum(1).reshape(n, hop).mean(1)
    db = 10 * np.log10(p + 1e-12)
    top = db.max()
    above = np.nonzero(db > top - 45)[0]
    a = max(0.0, above[0] * hop / SR - 0.005)
    b = min(len(x) / SR, (np.nonzero(db > top - 50)[0][-1] + 1) * hop / SR + 0.02)
    anchor = np.nonzero(db >= top - 3)[0][0] * hop / SR
    fo = min(0.25, 0.2 * (b - a))
    return (fname, round(a, 3), round(b, 3), round(max(a, anchor), 3), 0.002, round(fo, 3))


def loudness(x, win=0.1):
    """BS.1770 K-weighted, the loudest momentary value over `win` s (LUFS)"""
    y = signal.lfilter(*_K2, signal.lfilter(*_K1, x.astype(np.float64), axis=0), axis=0)
    p = (y ** 2).sum(1)
    n = int(win * SR)
    if len(p) < n:
        p = np.pad(p, (0, n - len(p)))
    c = np.concatenate([[0.0], np.cumsum(p)])
    return -0.691 + 10 * np.log10(((c[n:] - c[:-n]) / n).max() + 1e-12)


def prepare(name, kw):
    """the cut, faded, pitched clip and where its anchor sits in it (s)"""
    fname, a, b, anchor, fi, fo = entry(name)
    like = kw.get("like")
    if like in ("swell", "whoosh_up") and kw.get("length"):
        a = max(0.0, anchor - kw["length"])            # a rise that ends on t: as long as the synth was
    if kw.get("until") is not None and kw.get("t") is not None:
        b = min(b, a + (kw["until"] - kw["t"]) + fo)   # typing: stop where the synth stopped
    x = decode(fname)
    x = x[int(a * SR):int(b * SR)].copy()
    if name in MONO:
        x[:] = x.mean(1, keepdims=True)
    n = len(x)
    if fi > 0:
        k = min(n, int(fi * SR))
        x[:k] *= np.linspace(0, 1, k)[:, None]
    if fo > 0:
        k = min(n, int(fo * SR))
        x[n - k:] *= np.linspace(1, 0, k)[:, None]
    off = anchor - a
    semis = kw.get("semis")
    if semis is None and like == "pop" and kw.get("f1"):
        semis = float(np.clip(12 * np.log2(kw["f1"] / 1100.0), -4, 4))   # the synth's pitch steps, kept
    if semis:
        r = 2 ** (semis / 12.0)
        x = signal.resample(x, max(8, int(round(len(x) / r))), axis=0).astype(np.float32)
        off /= r
    if kw.get("flip") or kw.get("direction", 1) < 0:
        x = x[:, ::-1].copy()
    return x, off


def level(x, target, win):
    return x * np.float32(10 ** ((target - loudness(x, win)) / 20))


def add(buf, x, t0):
    s = int(round(t0 * SR))
    if s < 0:                                          # starts before 0: cut, with a 3 ms ramp so it does not click
        x, s = x[-s:].copy(), 0
        k = min(len(x), int(0.003 * SR))
        x[:k] *= np.linspace(0, 1, k)[:, None]
    n = min(len(x), len(buf) - s)
    if n > 0:
        buf[s:s + n] += x[:n]


def _target(name, gain, kw, base):
    if kw.get("lufs") is not None:
        return kw["lufs"], WIN.get(name, 0.1)
    like = kw.get("like") or name
    if like not in base:
        raise SystemExit(f"sfx_folder: give lufs= for {name!r} (no synth {like!r} to match)")
    lv, win = base[like]
    return lv + 20 * np.log10(max(gain, 1e-6)), win


# ----------------------------------------------------------------------------
# how audio_mix.py and trailer_score.py use it
# ----------------------------------------------------------------------------
def from_file(kind, kw):
    """True when this cue is played from a file (audio_mix.render_sfx then leaves it out of the synth)"""
    return kind == "file" or (kind in USE and not kw.get("synth"))


def add_cues(buf, cues):
    """add every cue that from_file() takes, in time order"""
    mine = []
    for (t, kind, gain, kw) in cues:
        if kind == "file":
            mine.append((t, kw["name"], gain, kw))
        elif kind in USE and not kw.get("synth"):
            mine.append((t, USE[kind], gain, dict(kw, like=kind)))
    count = {}
    for (t, name, gain, kw) in sorted(mine, key=lambda m: m[0]):
        x, off = prepare(name, dict(kw, t=t))
        target, win = _target(name, gain, kw, BASE)
        add(buf, level(x, target, win), t - off)
        count[name] = count.get(name, 0) + 1
    print(f"sfx_folder: {len(mine)} cues from files ({', '.join(f'{k} {v}' for k, v in sorted(count.items()))}), "
          f"{len(cues) - len(mine)} synthesised", flush=True)


def _add_hits(events, mu, hi, pc, light):
    stems = {"music": mu, "hits": hi, "perc": pc}
    for (t, kind, kw) in sorted(events, key=lambda e: e[0]):
        name = kw["name"] if kind == "sample" else USE_SCORE[kind]
        kw = dict(kw, like=kw.get("like", kind))
        x, off = prepare(name, kw)
        target, win = _target(name, kw.get("gain", 1.0), kw, BASE_HITS)
        add(stems[kw.get("stem", "hits")], level(x, target, win), t - off)
    if events:
        print(f"sfx_folder: {len(events)} score events from files", flush=True)


def _register():
    import trailer_score as TS
    TS.register("files", ("sample",) + tuple(USE_SCORE), _add_hits, order=30)


def report(path=None):
    """every audio file of the folder: what LIB calls it, its length, the measured anchor and loudness"""
    if path:
        set_dir(path)
    d = folder()
    names = {}
    for k, v in LIB.items():
        names.setdefault(v[0], []).append(k)
    files = sorted(f for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))
                   and os.path.splitext(f)[1].lower() in AUDIO_EXT)
    print(f"{d}: {len(files)} files")
    for f in files:
        try:
            full = decode(f)
            name = names[f][0] if f in names else f
            fname, a, b, anchor, fi, fo = entry(name)          # LIB's hand cut, or the measured one
            x, off = prepare(name, {})
            print(f"{', '.join(names.get(f, ['-'])):16s} {len(full) / SR:6.2f}s  cut {a:.2f}-{b:.2f} anchor {anchor:.3f}"
                  f"  100ms {loudness(x, 0.1):6.1f}  400ms {loudness(x, 0.4):6.1f} LUFS  {f}")
        except (SystemExit, subprocess.CalledProcessError, ValueError, IndexError) as ex:
            print(f"{'?':16s} could not read: {f} ({ex})")


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    report(sys.argv[1] if len(sys.argv) > 1 else None)
else:
    _register()
