"""Where the sound really is around a few moments, to check a cut's edges before trusting Whisper's word times.

python sound_runs.py PROJECT t0 t1 [t0 t1 ...]       (source seconds)

For each stretch it prints the runs of sound on the 30 ms envelope of audio48k.wav, with the pause finder's threshold
(build_timeline.py: its speech threshold + 4 dB), a level strip with one character per 20 ms (" ._-=+#@", quiet to
loud), and the three quietest 10 ms frames: the safest places for a hard cut.

Whisper can put a word's start 0.2-0.3 s late ("Tất" of "Tất nhiên" on tập 16), and it glues a short first word said
before a pause ("Thì...", "Vậy thì...") to the next phrase, 0.5-0.9 s late (tập 17; beat_fit.py then says "no sound
near a"). A hard cut on such a time clips the word. Read the run that holds the word: its edges are where the sound
starts and ends. Then fix the times in transcript.json, set `hard` edges in select.json inside the silence, or start
the clip after the filler word.
"""
import os
import sys

import numpy as np
from scipy.io import wavfile

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")


def main():
    if len(sys.argv) < 4 or len(sys.argv) % 2:
        sys.exit(__doc__)
    proj = sys.argv[1]
    sr, a = wavfile.read(os.path.join(proj, "audio48k.wav"))
    a = a.astype(np.float64)
    if a.ndim > 1:
        a = a.mean(1)
    a /= max(1e-12, np.abs(a).max())          # as build_timeline.py reads it
    hop = sr // 100
    n = len(a) // hop
    p10 = (a[: n * hop].reshape(n, hop) ** 2).mean(1)
    db10 = 10 * np.log10(p10 + 1e-12)
    db30 = 10 * np.log10(np.convolve(p10, np.ones(3) / 3, mode="same") + 1e-12)
    thr = max(np.percentile(db10, 8) + 9.0, np.percentile(db10, 75) - 24.0) + 4.0
    print(f"sound = 30 ms level over {thr:.1f} dB (relative to the file's peak)")
    times = [float(x) for x in sys.argv[2:]]
    for t0, t1 in zip(times[0::2], times[1::2]):
        i0, i1 = max(0, int(t0 * 100)), min(n, int(t1 * 100))
        snd = db30[i0:i1] > thr
        runs, i = [], 0
        while i < len(snd):
            if snd[i]:
                j = i
                while j < len(snd) and snd[j]:
                    j += 1
                runs.append(f"{(i0 + i) / 100:.2f}-{(i0 + j) / 100:.2f}")
                i = j
            else:
                i += 1
        print(f"== {t0:.2f}-{t1:.2f}  sound: {' '.join(runs) or 'none'}")
        strip = "".join(" ._-=+#@"[min(7, max(0, int((db30[k] + 60) / 7)))] for k in range(i0, i1, 2))
        print(f"   |{strip}|")
        lows = sorted(range(i0, i1), key=lambda k: db10[k])[:3]
        print("   quietest 10 ms: " + ", ".join(f"{k / 100:.2f} ({db10[k]:.0f} dB)" for k in sorted(lows)))


if __name__ == "__main__":
    main()
