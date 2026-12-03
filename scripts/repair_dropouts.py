"""Find and conceal a wireless mic's dropouts: the receiver loses packets and leaves holes of near-silence (a dither of
+-3 LSB, 1-60 ms) inside words, heard as crackle and stutter. On tập 13 they started about two minutes into the take
and grew worse (408 holes in 194 s); Whisper misheard the damaged words and heard the repaired ones cleanly.

python repair_dropouts.py PROJECT --check        read-only: holes per 10 s, and the stretches too damaged to keep
python repair_dropouts.py PROJECT [--max-ms 60]  fill every hole that has speech on both sides

A hole is found on the peak envelope (max |x| over 0.5 ms) at or under 32 LSB (about -60 dBFS) for at least 1 ms;
room noise between words peaks well above that, so natural pauses do not count, and a hole with silence on one side
(a noise gate in a pause) is left alone. Each hole is filled the way a phone call hides a lost packet: the waveform
before it is continued period by period at its own pitch, the waveform after it is continued backwards, and the two
are crossfaded across the hole, with 2 ms blends into the good audio. Holes longer than --max-ms are left and listed.

The repair writes audio48k_repaired.wav, copies it to audio48k.wav and makes audio16k.wav from it for Whisper; the
recording stays in audio48k_orig.wav (and audio16k_orig.wav) and every run starts from it. Run it before transcribe.py.
level_voice.py starts from the repaired file; run it again if it ran before this.
A stretch with 100 ms or more of holes per second is beyond repair: cut it and tell its point in text.
"""
import os
import shutil
import sys
import wave

import numpy as np
from scipy.ndimage import maximum_filter1d
from scipy.signal import resample_poly

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

HOLE_LSB = 32          # peak envelope at or under this (16-bit) is a hole
MIN_HOLE = 0.001       # s
BAD_MS_PER_S = 100     # holes per second that make a stretch unusable


def rms_db(v):
    return 20 * np.log10(np.sqrt((v ** 2).mean()) + 1e-12) if len(v) else -120.0


def read_mono16(path):
    w = wave.open(path)
    if w.getnchannels() != 1 or w.getsampwidth() != 2:
        sys.exit(f"{path}: expected 16-bit mono (init_project.py writes it so)")
    sr = w.getframerate()
    x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float64) / 32768
    w.close()
    return sr, x


def write_mono16(path, sr, y):
    wo = wave.open(path, "wb")
    wo.setnchannels(1)
    wo.setsampwidth(2)
    wo.setframerate(sr)
    wo.writeframes((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())
    wo.close()


def period(seg, sr):
    """pitch period (samples) of seg by normalised autocorrelation (FFT); 8 ms when nothing is periodic"""
    lo, hi = int(sr / 400), int(sr / 75)
    seg = seg - seg.mean()
    m = len(seg)
    hi = min(hi, m // 2)
    if hi <= lo:
        return int(0.008 * sr)
    f = np.fft.rfft(seg, 2 * m)
    r = np.fft.irfft(f * np.conj(f))[:m]
    e = np.cumsum(seg[::-1] ** 2)[::-1]           # energy of seg[p:]
    e2 = np.cumsum(seg ** 2)                       # energy of seg[:m-p] = e2[m-p-1]
    lags = np.arange(lo, hi)
    c = r[lags] / (np.sqrt(e[lags] * e2[m - lags - 1]) + 1e-12)
    k = int(np.argmax(c))
    return int(lags[k]) if c[k] > 0.3 else int(0.008 * sr)


def extend_forward(buf, i, n, sr):
    """n samples continuing buf[:i] at its pitch period"""
    ctx = buf[max(0, i - int(0.04 * sr)):i]
    p = max(1, min(period(ctx, sr), len(ctx)))
    return np.tile(buf[i - p:i], int(np.ceil(n / p)) + 1)[:n]


def extend_backward(head, n):
    """the period `head` repeated so that it ends exactly where head starts (continuing backwards in time)"""
    seq = np.tile(head, int(np.ceil(n / len(head))) + 1)
    return seq[-n:]


def find_holes(x, sr, max_ms):
    """(start, length) in samples of the holes with speech on both sides, and the longer ones left alone"""
    ix = np.abs(np.round(x * 32768)).astype(np.int32)
    zero = maximum_filter1d(ix, size=int(0.0005 * sr), mode="nearest") <= HOLE_LSB
    holes, long_ = [], []
    i, end = int(1.0 * sr), len(x) - int(0.05 * sr)
    while i < end:
        if not zero[i]:
            i += 1
            continue
        j = i
        while j < end and zero[j]:
            j += 1
        n = j - i
        if n >= int(MIN_HOLE * sr):
            pre, post = x[max(0, i - int(0.015 * sr)):i], x[j:j + int(0.015 * sr)]
            if min(rms_db(pre), rms_db(post)) > -45:
                (long_ if n > max_ms / 1000 * sr else holes).append((i, n))
        i = j
    return holes, long_


def fill(y, holes, sr):
    edge = int(0.002 * sr)
    ramp = 0.5 - 0.5 * np.cos(np.pi * np.linspace(0, 1, edge))
    for i, n in holes:
        a0, b0 = i - edge, i + n + edge
        L = b0 - a0
        fw = extend_forward(y, a0, L, sr)
        head = y[b0:b0 + max(1, period(y[b0:b0 + int(0.04 * sr)], sr))]
        bw = extend_backward(head, L) if len(head) else fw
        t = np.linspace(0, 1, L)
        cf = 0.5 - 0.5 * np.cos(np.pi * t)        # forward -> backward across the hole
        patch = fw * (1 - cf) + bw * cf
        if n > 0.025 * sr:                        # long holes: dip a little so the repetition does not buzz
            patch *= 1 - 0.18 * np.sin(np.pi * t)
        blend = np.ones(L)
        blend[:edge], blend[-edge:] = ramp, ramp[::-1]
        y[a0:b0] = y[a0:b0] * (1 - blend) + patch * blend


def report(holes, long_, sr, dur):
    allh = sorted(holes + long_)
    tot = sum(n for _, n in allh) / sr * 1000
    print(f"{len(allh)} holes inside speech, {tot:.0f} ms in all ({len(long_)} longer than the repair limit)")
    if not allh:
        return
    per = np.zeros(int(dur // 10) + 1)
    for i, n in allh:
        per[int(i / sr // 10)] += n / sr * 1000
    print("ms of holes per 10 s: " + " ".join(f"{k * 10}s:{v:.0f}" for k, v in enumerate(per) if v > 0))
    sec = np.zeros(int(dur) + 1)
    for i, n in allh:
        sec[int(i / sr)] += n / sr * 1000
    bad = [k for k, v in enumerate(sec) if v >= BAD_MS_PER_S]
    if bad:
        runs, s0 = [], bad[0]
        for a, b in zip(bad, bad[1:] + [None]):
            if b is None or b != a + 1:
                runs.append((s0, a + 1))
                s0 = b
        print(f"beyond repair ({BAD_MS_PER_S}+ ms of holes per second), cut and tell in text: "
              + ", ".join(f"{a}-{b} s" for a, b in runs))


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    proj = sys.argv[1]
    max_ms = float(sys.argv[sys.argv.index("--max-ms") + 1]) if "--max-ms" in sys.argv else 60.0
    cur48, orig48 = os.path.join(proj, "audio48k.wav"), os.path.join(proj, "audio48k_orig.wav")
    src = orig48 if os.path.exists(orig48) else cur48
    sr, x = read_mono16(src)
    holes, long_ = find_holes(x, sr, max_ms)
    report(holes, long_, sr, len(x) / sr)
    if "--check" in sys.argv:
        print("read-only (--check)")
        return
    if not os.path.exists(orig48):
        shutil.copy2(cur48, orig48)
    y = x.copy()
    fill(y, holes, sr)
    write_mono16(os.path.join(proj, "audio48k_repaired.wav"), sr, y)
    shutil.copy2(os.path.join(proj, "audio48k_repaired.wav"), cur48)
    cur16, orig16 = os.path.join(proj, "audio16k.wav"), os.path.join(proj, "audio16k_orig.wav")
    if os.path.exists(cur16) and not os.path.exists(orig16):
        shutil.copy2(cur16, orig16)
    write_mono16(cur16, 16000, resample_poly(y, 16000, sr))
    print(f"filled {len(holes)} holes; wrote audio48k_repaired.wav, audio48k.wav and audio16k.wav (the recording "
          f"stays in audio48k_orig.wav). Run level_voice.py again if it ran before this.")


if __name__ == "__main__":
    main()
