"""Word-level transcript with Whisper (CPU; a 6.5 min file takes about 19 min with the medium model).

python transcribe.py PROJECT [--model medium] [--threads 10]     -> transcript.json, transcript.txt
python transcribe.py PROJECT --range 116 118.5 --prompt "rẽ nhánh"  re-hears one passage with beam search
python transcribe.py PROJECT --range 38.7 62.2 --merge [--span 46 58]   ... and puts what it heard into the transcript
python transcribe.py PROJECT --range 12 15.5 40.2 44 97 101 --no-prompt   several passages, one model load, no prompt

Whisper can drop speech without any error: after a sentence that matches its prompt it may decide that the
rest of the 30 s window is silent. So the result is checked against the audio's own speech envelope, and any
stretch of speech with no words on it is transcribed again on its own, without the prompt.

It can also write a channel outro ("Cảm ơn các bạn đã xem video", "Hãy subscribe cho kênh Ghiền Mì Gõ") over real
speech or over silence, mostly when a 30 s window starts in silence or noise (tập 13, tập 16). Every segment with such
a phrase is heard again on its own, without the prompt: when the phrase does not come back, the new words replace it
(or nothing, over silence). A phrase heard twice stays, since a speaker can really say "đăng ký kênh".

Re-listens use the project's prompt unless --no-prompt. On a long series the prompted re-listens hallucinated words of
the prompt, so try --no-prompt first when a passage is doubtful. With little free memory a full re-listen crawls
(about 6x real time on tập 17): re-hear the doubtful passages only, in one call.

A re-listen only prints its words. Read them against the first pass, then --merge when it is better: it heard a
sentence the first pass skipped, or it places the words where the audio has them. The first-pass words inside the
stretch the re-listen covered (or inside --span) give way to the new ones; transcript_firstpass.json keeps the
original. Words that the --prompt itself contains are the ones to doubt (references/gotchas.md).
"""
import argparse
import json
import os
import shutil
import sys
import time

import numpy as np
import torch
import whisper

SR = 16000
# Vietnamese words must print even when the output goes to a file on a Windows console code page
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def speech_regions(audio):
    """(start, end) seconds of speech from the energy envelope, the same thresholds as build_timeline.py."""
    hop = SR // 50
    n = len(audio) // hop
    db = 10 * np.log10((audio[:n * hop].reshape(n, hop) ** 2).mean(1) + 1e-12)
    thr = max(np.percentile(db, 8) + 9.0, np.percentile(db, 75) - 24.0)
    regions = []
    for i in np.nonzero(db > thr)[0]:
        t = i / 50.0
        if regions and t - regions[-1][1] < 0.4:
            regions[-1][1] = t + 0.02
        else:
            regions.append([t, t + 0.02])
    return [(a, b) for a, b in regions if b - a >= 0.25]


def missing_speech(segments, regions, min_len=1.0):
    """speech with no word within 0.4 s of it; pieces less than 1 s apart are merged so they keep their context."""
    spans = sorted((w["start"] - 0.4, w["end"] + 0.4) for s in segments for w in s.get("words", []))
    out = []
    for a, b in regions:
        cur = a
        for x, y in spans:
            if y <= cur:
                continue
            if x >= b:
                break
            if x > cur:
                out.append([cur, x])
            cur = max(cur, y)
        if cur < b:
            out.append([cur, b])
    merged = []
    for a, b in out:
        if merged and a - merged[-1][1] < 1.0:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged if b - a >= min_len]


def fill_gaps(model, audio, result, language):
    """re-hear what the first pass skipped, at most twice."""
    regions = speech_regions(audio)
    filled = 0.0
    for _ in range(2):
        gaps = missing_speech(result["segments"], regions)
        if not gaps:
            break
        for a, b in gaps:
            a0 = max(0.0, a - 0.3)
            r = model.transcribe(audio[int(a0 * SR):int((b + 0.3) * SR)], language=language, word_timestamps=True,
                                 condition_on_previous_text=False, fp16=False)
            for s in r["segments"]:
                s["start"] += a0
                s["end"] += a0
                for w in s.get("words", []):
                    w["start"] += a0
                    w["end"] += a0
                result["segments"].append(s)
            filled += b - a
    result["segments"].sort(key=lambda s: s["start"])
    left = missing_speech(result["segments"], regions)
    if filled:
        print(f"first pass skipped speech: re-heard {filled:.0f} s without the prompt; check names and jargon there")
    if left:
        print("no words on this speech, listen to it (could be noise, music or a skipped sentence):",
              ", ".join(f"{a:.1f}-{b:.1f}" for a, b in left))


HALLUCINATED = ("cảm ơn các bạn đã xem", "cảm ơn các bạn đã theo dõi", "subscribe", "ghiền mì gõ", "đăng ký kênh",
                "đăng kí kênh", "like và share", "hẹn gặp lại các bạn", "thank you for watching")


def check_outros(model, audio, result, language):
    """re-hear, without the prompt, every segment that reads like a channel outro; replace it when the outro does not
    come back (Whisper's first pass wrote one over real speech on tập 13)"""
    for s in [s for s in result["segments"] if any(p in s["text"].lower() for p in HALLUCINATED)]:
        a, b = s["start"], s["end"]
        a0 = max(0.0, a - 0.3)
        r = model.transcribe(audio[int(a0 * SR):int((b + 0.3) * SR)], language=language, word_timestamps=True,
                             beam_size=5, condition_on_previous_text=False, fp16=False)
        words = [dict(w, start=round(w["start"] + a0, 2), end=round(w["end"] + a0, 2))
                 for seg in r["segments"] for w in seg.get("words", [])]
        words = [w for w in drop_stacks(words) if a - 0.05 <= w["start"] < b]
        heard = "".join(w["word"] for w in words)
        if any(p in heard.lower() for p in HALLUCINATED):
            print(f"kept {a:.1f}-{b:.1f}, heard again without the prompt: {s['text'].strip()}")
            continue
        result["segments"].remove(s)
        if words:
            result["segments"].append({"start": words[0]["start"], "end": words[-1]["end"], "text": heard,
                                       "words": words, "relisten": [round(a, 2), round(b, 2)]})
        print(f"outro hallucination at {a:.1f}-{b:.1f}: \"{s['text'].strip()}\" -> "
              f"\"{heard.strip() or '(nothing: silence)'}\"")
    result["segments"].sort(key=lambda s: s["start"])


def drop_stacks(words, n=3):
    """drop runs of n or more words piled on one timestamp: Whisper's hallucinated tails ("Hãy subscribe cho kênh…")
    come out like that over silence."""
    out, i = [], 0
    while i < len(words):
        j = i
        while j + 1 < len(words) and abs(words[j + 1]["start"] - words[i]["start"]) < 0.011:
            j += 1
        if j - i + 1 < n:
            out.extend(words[i:j + 1])
        i = j + 1
    return out


def write_transcript(project, result):
    with open(os.path.join(project, "transcript.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    with open(os.path.join(project, "transcript.txt"), "w", encoding="utf-8") as f:
        for s in result["segments"]:
            f.write(f"[{s['start']:7.2f}-{s['end']:7.2f}] {s['text'].strip()}\n")


def merge_relistened(project, words, span=None):
    """put re-heard words into transcript.json in place of the first-pass words inside the span: --span, else the
    stretch the re-listen actually covered (its first word to its last)."""
    words = drop_stacks(words)
    if span:
        words = [w for w in words if span[0] <= w["start"] < span[1]]
    if not words:
        print("nothing to merge")
        return
    a, b = span or (words[0]["start"], words[-1]["end"])
    first = os.path.join(project, "transcript_firstpass.json")
    if not os.path.exists(first):
        shutil.copy(os.path.join(project, "transcript.json"), first)
    d = json.load(open(os.path.join(project, "transcript.json"), encoding="utf-8"))
    old = [w for s in d["segments"] for w in s.get("words", []) if a <= w["start"] < b]
    for s in d["segments"]:
        kept = [w for w in s.get("words", []) if not (a <= w["start"] < b)]
        if len(kept) != len(s.get("words", [])):
            s["words"] = kept
            s["text"] = "".join(w["word"] for w in kept)
    d["segments"] = [s for s in d["segments"] if s.get("words")]
    d["segments"].append({"start": words[0]["start"], "end": words[-1]["end"],
                          "text": "".join(w["word"] for w in words), "words": words, "relisten": [round(a, 2), round(b, 2)]})
    d["segments"].sort(key=lambda s: s["start"])
    write_transcript(project, d)
    print(f"merged {len(words)} words over {a:.2f}-{b:.2f} in place of {len(old)}")
    print("  was: " + " ".join(w["word"].strip() for w in old))
    print("  now: " + " ".join(w["word"].strip() for w in words))


ap = argparse.ArgumentParser()
ap.add_argument("project")
ap.add_argument("--model", default="medium")
ap.add_argument("--threads", type=int, default=10)
ap.add_argument("--range", nargs="+", type=float, help="a b [a b ...]: re-hear these passages (source seconds)")
ap.add_argument("--prompt", default=None)
ap.add_argument("--no-prompt", action="store_true", help="with --range: no prompt at all (not even the project's)")
ap.add_argument("--merge", action="store_true", help="with --range: put the re-heard words into transcript.json")
ap.add_argument("--span", nargs=2, type=float, help="with --merge: only the words starting inside this stretch")
args = ap.parse_args()
if (args.merge or args.span or args.no_prompt) and not args.range:
    ap.error("--merge, --span and --no-prompt go with --range")
if args.range and len(args.range) % 2:
    ap.error("--range takes pairs: a b [a b ...]")
if args.span and len(args.range) != 2:
    ap.error("--span goes with a single range")

cfg = json.load(open(os.path.join(args.project, "project.json"), encoding="utf-8"))
lang = cfg.get("language", "vi")
torch.set_num_threads(args.threads)
t0 = time.time()
model = whisper.load_model(args.model, device="cpu")
audio = whisper.load_audio(os.path.join(args.project, "audio16k.wav"))
if args.range:
    prompt = None if args.no_prompt else (args.prompt or cfg.get("whisper_prompt"))
    for a, b in zip(args.range[0::2], args.range[1::2]):
        r = model.transcribe(audio[int(a * SR):int(b * SR)], language=lang, word_timestamps=True, beam_size=5,
                             initial_prompt=prompt, fp16=False)
        if len(args.range) > 2:
            print(f"== {a:.2f}-{b:.2f}")
        heard = []
        for s in r["segments"]:
            for w in s.get("words", []):
                print(f"{a + w['start']:8.2f} {a + w['end']:8.2f} {w['word']}")
                heard.append({"word": w["word"], "start": round(a + w["start"], 2), "end": round(a + w["end"], 2),
                              "probability": w.get("probability", 1.0)})
        if args.merge:
            merge_relistened(args.project, heard, args.span)
else:
    r = model.transcribe(audio, language=lang, word_timestamps=True, verbose=None,
                         condition_on_previous_text=True, initial_prompt=cfg.get("whisper_prompt"), fp16=False)
    check_outros(model, audio, r, lang)
    fill_gaps(model, audio, r, lang)
    write_transcript(args.project, r)
print(f"done in {time.time() - t0:.0f} s")
