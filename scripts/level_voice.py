"""Even out a voice said much more softly in places (a head turned away, a sentence trailing off, a guest further from
the mic). audio_mix.py normalises the voice as a whole, so a soft passage stays soft, and the loud parts can hold the
final loudness under -14 LUFS (the 26.11.13 series: one talk swung 15 dB, tập 05 measured -15 LUFS).

python level_voice.py PROJECT                         survey, read-only: every clip of select.json with its speech
                                                      level, the lift it needs and its signal-to-noise
python level_voice.py PROJECT --apply [--target DB] [--under 3] [--max 15]
                                                      lift each clip more than --under dB below the target (default:
                                                      the median clip, weighted by length) up to it, at most --max dB
python level_voice.py PROJECT --spans t0 t1 gain [t0 t1 gain ...]   lifts by hand (source seconds, dB; negative lowers)
python level_voice.py PROJECT --reset                 audio48k.wav back to the recording

It edits audio48k.wav in place. The first run keeps the recording as audio48k_orig.wav, and every run starts again from
it (from audio48k_repaired.wav when repair_dropouts.py made one), so the gains of the last run are the whole story; they
are listed in voice_levels.json. Each gain ramps in and out over 80 ms (raised cosine) just outside its clip; samples
pushed over 90 % of full scale go through a soft knee instead of clipping. build_timeline.py finds pauses on the
untouched recording, because a lift raises the room noise with the voice. Run audio_mix.py after this.

A clip that needs more than 10 dB and has less than 22 dB between its speech and its own pauses comes out noisy when
lifted: the survey marks it NOISY. The user's rule for those: cut the clip and tell its point in text over the music.
"""
import argparse
import json
import os
import shutil
import sys

import numpy as np
from scipy.io import wavfile

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

NOISY_LIFT, NOISY_SNR = 10.0, 22.0
RAMP = 0.08          # s
PAD = 0.10           # s of the gain kept outside a clip on each side


def paths(proj):
    cur = os.path.join(proj, "audio48k.wav")
    orig = os.path.join(proj, "audio48k_orig.wav")
    rep = os.path.join(proj, "audio48k_repaired.wav")
    if not os.path.exists(orig):
        shutil.copy2(cur, orig)
    return cur, (rep if os.path.exists(rep) else orig)


def read(path):
    sr, a = wavfile.read(path)
    full = float(np.iinfo(a.dtype).max) + 1.0 if np.issubdtype(a.dtype, np.integer) else 1.0
    return sr, a, full


def level_db(a, sr, full):
    """10 ms power in dBFS"""
    m = a.astype(np.float64)
    if m.ndim > 1:
        m = m.mean(1)
    hop = sr // 100
    n = len(m) // hop
    return 10 * np.log10(((m[: n * hop] / full).reshape(n, hop) ** 2).mean(1) + 1e-12)


def survey(clips, db, target=None, under=3.0, cap=15.0):
    rows = []
    for c in clips:
        seg = db[int(c["a"] * 100):int(c["b"] * 100)]
        if len(seg) >= 10:
            rows.append({"clip": c, "level": float(np.percentile(seg, 90)), "floor": float(np.percentile(seg, 12)),
                         "len": c["b"] - c["a"]})
    if not rows:
        sys.exit("select.json has no clips to measure")
    if target is None:
        order = sorted(rows, key=lambda r: r["level"])
        half, acc = sum(r["len"] for r in rows) / 2, 0.0
        for r in order:
            acc += r["len"]
            if acc >= half:
                target = r["level"]
                break
    for r in rows:
        need = target - r["level"]
        r["lift"] = float(min(cap, need)) if need > under else 0.0
        r["snr"] = r["level"] - r["floor"]
        r["noisy"] = r["lift"] > NOISY_LIFT and r["snr"] < NOISY_SNR
    return target, rows


def gain_curve(n, sr, spans):
    """per-sample gain in dB: each span's gain with raised-cosine ramps; overlapping lifts take the larger one"""
    g = np.zeros(n)
    r = int(RAMP * sr)
    for t0, t1, gdb in spans:
        i0, i1 = max(0, int(t0 * sr)), min(n, int(t1 * sr))
        if i1 - i0 < 2:
            continue
        env = np.ones(i1 - i0)
        k = min(r, (i1 - i0) // 2)
        if k > 0:
            w = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, k))
            env[:k], env[-k:] = w, w[::-1]
        piece = gdb * env
        g[i0:i1] = np.maximum(g[i0:i1], piece) if gdb >= 0 else np.minimum(g[i0:i1], piece)
    return g


def write(cur, base, sr, a, full, spans):
    x = a.astype(np.float64)
    g = 10 ** (gain_curve(len(x), sr, spans) / 20)
    y = x * (g[:, None] if x.ndim > 1 else g)
    lim = full - 1.0 if np.issubdtype(a.dtype, np.integer) else 1.0
    k = 0.9 * lim
    over = np.abs(y) > k
    if over.any():
        y[over] = np.sign(y[over]) * (k + 0.1 * lim * np.tanh((np.abs(y[over]) - k) / (0.1 * lim)))
        print(f"{int(over.sum())} samples over 90 % of full scale went through the soft knee")
    wavfile.write(cur, sr, np.clip(y, -lim, lim).astype(a.dtype))
    print(f"wrote {cur} from {os.path.basename(base)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--target", type=float, help="speech level to lift to, dBFS (90th percentile of 10 ms frames)")
    ap.add_argument("--under", type=float, default=3.0, help="lift only clips more than this many dB under the target")
    ap.add_argument("--max", type=float, default=15.0, help="largest lift, dB")
    ap.add_argument("--spans", nargs="+", type=float, help="t0 t1 gain_db ...")
    ap.add_argument("--reset", action="store_true")
    args = ap.parse_args()
    proj = args.project
    cur, base = paths(proj)
    sr, a, full = read(base)
    record = os.path.join(proj, "voice_levels.json")

    if args.reset:
        shutil.copy2(base, cur)
        if os.path.exists(record):
            os.remove(record)
        print(f"audio48k.wav is {os.path.basename(base)} again; run audio_mix.py")
        return
    if args.spans:
        if len(args.spans) % 3:
            sys.exit("--spans takes triples: t0 t1 gain_db")
        spans = [tuple(args.spans[i:i + 3]) for i in range(0, len(args.spans), 3)]
        write(cur, base, sr, a, full, spans)
        json.dump({"spans": spans, "by": "hand"}, open(record, "w", encoding="utf-8"), indent=1)
        for t0, t1, gdb in spans:
            print(f"  {t0:8.2f}-{t1:8.2f}  {gdb:+.1f} dB")
        print("run audio_mix.py next")
        return

    sel = json.load(open(os.path.join(proj, "select.json"), encoding="utf-8"))
    clips = [c for c in sel["clips"] if "a" in c and "b" in c]
    target, rows = survey(clips, level_db(a, sr, full), args.target, args.under, args.max)
    print(f"target {target:.1f} dBFS (speech = 90th percentile of 10 ms frames, floor = 12th, measured on "
          f"{os.path.basename(base)})")
    print(f"{'clip':16s} {'source s':>17s} {'level':>6s} {'floor':>6s} {'snr':>5s} {'lift':>5s}")
    for r in rows:
        c = r["clip"]
        flag = "  NOISY: cut it, tell the point in text" if r["noisy"] else ""
        print(f"{str(c.get('beat', ''))[:16]:16s} {c['a']:8.2f}-{c['b']:8.2f} {r['level']:6.1f} {r['floor']:6.1f} "
              f"{r['snr']:5.1f} {r['lift']:+5.1f}{flag}")
    lifted = [r for r in rows if r["lift"] > 0]
    print(f"{len(lifted)} of {len(rows)} clips need a lift; {sum(r['noisy'] for r in rows)} would come out noisy")
    if not args.apply:
        print("read-only; --apply to lift them")
        return
    spans = [(round(r["clip"]["a"] - PAD, 2), round(r["clip"]["b"] + PAD, 2), round(r["lift"], 1)) for r in lifted]
    write(cur, base, sr, a, full, spans)
    json.dump({"target": target, "spans": spans, "by": "survey"}, open(record, "w", encoding="utf-8"), indent=1)
    print("run audio_mix.py next")


if __name__ == "__main__":
    main()
