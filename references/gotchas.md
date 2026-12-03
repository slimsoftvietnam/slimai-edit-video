# Gotchas

Failures that actually happened, and what fixed them.

## Toolchain

- **skia-python must stay on 87.9.** Version 144.x was about 100x slower here on translucent fills. `doctor.py` warns.
- **Translucent solid fills in skia 87.9 are slow**; `engine.fill()` routes them through a 2-stop gradient shader. Heavy per-pixel work uses OpenCV uint8 ops, not numpy floats.
- **`cv2.subtract(array, np.uint8(x))` fails on OpenCV 5.** Use `np.full_like(array, x)`.
- **`cv2.imwrite` fails silently when the folder is missing or the path has some Unicode characters.** Create the folder first and check the result.
- **Windows `open()` defaults to the system code page.** Always pass `encoding="utf-8"` and run with `PYTHONIOENCODING=utf-8`, or Vietnamese crashes.
- **`multiprocessing` on Windows re-imports the main script**; keep argument parsing under `__main__` and pass settings through env, as `render.py` does.
- **Long shell heredocs for patches can fail with "unexpected EOF"**. Write a file, then run it.
- **Two-pass x264 fails with "can't open stats file" when `-passlogfile` comes after the output name.** Put it before the output, as `finish.py` does.
- **Foreground `sleep` may be blocked** by the environment; run long jobs in the background.
- **Memory at 4K decides the render speed.** On a 16 GB laptop with Chrome open, three 4K workers at 2.1 GB each pushed Windows to 57,000 page faults per second, and a 40 minute render was heading for 3 hours while the whole machine crawled. The fix cut each worker to about 1.2 GB: skia draws directly into numpy arrays, reused float buffers, one grain field read at shifting offsets, 2 decoder threads, 3 encoder threads and a shorter lookahead at 4K. If the first chunks are still slow (compare ms/f in the log with `--range` on one process), use `--parallel 2`.
- **Never trust a render's ETA from memory; check the first chunks.** A parallel render prints each finished chunk, and a rerun resumes from there.
- **Killing a parallel render on Windows leaves its workers and ffmpeg children running.** Check with `Get-CimInstance Win32_Process` and stop only the ones whose command line is yours.

## Rendering

- **Stale pixels and flicker on diacritics.** Stacked Vietnamese marks (Ấ, Ế, Ỗ) rise above the font ascent. A partial clear left old pixels behind in 20 frames of one delivered video. `Layer.begin()` now always clears everything and `draw_text` marks real glyph bounds.
- **Anything drawn without `L.mark()` never reaches the frame.**
- **Depth words collided** with the other person's head, the rail, and the top of frame until the placement logic got `HEADBOX`, `label_right` and `glyph_top`. Keep those fields of `project.json` accurate.
- **Chips anchored to screen coordinates** landed on a face after a cut. On 16:9 use scene-locked `anc()` offsets.
- **Ultra-short shot segments flicker**, so segments under 0.5 s merge into the previous one.
- **Zero-length round-cap lines draw a dot.** Check the progress is above 0 before drawing an animated underline.
- **A gap in the timeline used to fall back to the first clip.** The first trailer's black cards sat on silences between clips. There `clip_at()` returned clip 0, so the camera whipped to the other speaker in the middle of a card, and a render chunk or still that started in a gap showed the last clip's frame. Both now take the clip before the gap.
- **A white flash at partial opacity reads as grey.** 175/255 over the black bars looked like a muddy fade. A flash is one pure white frame and one fading frame.
- **Peak-normalised braams came out up to 6 dB apart.** With random phases, the peak of twenty detuned saws swings. `trailer_score.braam` sets the level from the RMS of the attack instead.
- **White text on a bright sky disappears** at the top of a 9:16 frame. Put it on `pill_text()`, a dark pill that fades with the text. The first trailer darkened the sky with `top_fade()` instead. On the next video the user called that "mờ và nhòe" next to the iPhone original, so the darkening is now opt-in.
- **A prefix match put an anchor on the wrong word.** "là" matched "làm", and a depth word landed half a second early. `story.word_in()` tries an exact match first.
- **A cut time rounded up gave the frame on the cut to the clip before.** timeline.json keeps cut times to the ms, so frame 320 at 30 fps is stored as 10.667, a hair after 320/30. Every `a <= t < b` test (`render.seg_at`, `clip_at`, the jump-cut punch-ins) then put frame 320 in the clip before it.
  - Most cuts hid it under a whip pan, or as a one-frame zoom step after a jump cut.
  - Next to a split screen there is no whip pan. One frame of the listener's crop showed after her question (tập 17 phần 5).
  - `story` now puts cut times, gaps and the duration back on exact frame times (`_on_frame`) when it loads the timeline.
  - In a design, take cut times from `beat_start()`/`beat_end()`/`gap()`, never from the rounded numbers in words.txt.
- **A late design fix used to mean a full re-render** (about 70 minutes for tập 17's 9-minute cut). `render.py --patch t0 t1 ... OUT.mp4` re-renders only the chunks that overlap the times you list and splices them into the finished render. Every chunk starts on a keyframe, so the pieces are copied, not re-encoded, and frames outside the listed times stay bit for bit the same. On tập 17, 13 of 53 chunks took 16 minutes. It refuses when the cut or the end hold changed. List every time the change touches, then run `audio_mix.py` again, since finish.py fails a mix older than the design.
- **A recut that starts a clip inside a pause the old cut had removed needs frames the master does not have.** The render warns "source frame N is not in master.mkv" and shows the nearest earlier frame. Start the clip on the first frame the master holds (`master_index.json` lists `[src_f0, n, pos]`), or run `build_master.py` again.
- **Be Vietnam Pro has no →, ⊂ or ≈, and no phonetic symbols**: they render as a gap. Draw arrows as shapes. For phonetics (tập 16: "play·wright /ˈpleɪ.raɪt/"), use Times New Roman through `engine.system_font`. Playfair lacks them too.
- **`skia.Image.fromarray` reads arrays as BGRA by default.** Pass `colorType=skia.kRGBA_8888_ColorType` for PIL RGBA arrays, or red and blue swap.
- **A plate of fixed width does not fit its words.** On tập 17's first full render, 11 `vlog.mini` titles ran past their plates ("chỉ đặt thứ cần cho buổi quay" needs 822 px in a 560 px plate), and the stills review missed them. `mini()` now fits its words. Any other fixed-width box needs `engine.text_width()` checked against its width.

## Colour

- **HLG/PQ needs the transfer decoded before the LUT.** A LUT on the wrong transfer looks plausible and then wrong on skin. `init_project.py` records the transfer; check it for files with missing metadata.
- **SDR needs its highlights expanded before the tone map.** The tone map expects scene light far above 1.0, so plain SDR white landed at 70% grey and every SDR clip looked murky. `film_look.decode` now restores that headroom. HLG was never affected, which is why the first real video hid the bug; it took a test on another source type to find it. Look at a graded frame on any new kind of source.
- **The first "iphone" look washed out sunlit HLG.** It put HDR reference white just under screen white and squeezed everything brighter into the last few percent. On a talk shot in direct sun, the face and a light shirt went flat and pale. The user called it "mờ và nhòe" and kept asking for the iPhone original. It looked like a sharpness problem, and the darkening overlays and the flash frames were suspected first. A controlled test settled it: a plain ffmpeg crop of the same frame, scaled to the render's view, kept the shirt's knit and the face's form. Our master lost them. The look now uses ffmpeg's Möbius tone map (`film_look.iphone_vf`). When footage looks soft next to the original, compare against a plain crop before tuning sharpness.
- **Log footage is not supported yet.** S-Log, D-Log and the like would be read as SDR and look flat. It needs a camera-specific decode added to `film_look.decode`. Say so rather than grading it blind.
- **JPEG stills show an 8 px lattice on blurred backdrops.** That is the JPEG, not the render. Confirm on PNG before chasing it.
- **Colour tags**: `finish.py` rewrites H.264 VUI to BT.709 so that players do not guess.

## Speech

- **Whisper mishears names and jargon.** Give a prompt, then correct by hand. Re-hear doubtful passages with `--range`, beam search is on there.
- **A re-listen can be wrong where its prompt is.** The prompt's own words leak into what it hears. The MCP part 2 re-listen wrote "liệt kê" where she said "listing", and slipped in a "một" between two words it timed 0.02 s apart. When a re-listen and the unprompted first pass disagree on a word that the prompt contains, keep the first pass. A re-listen can also hear more than the first pass did, or less: one returned 12 s of speech the first pass had skipped, another dropped its opening sentence and garbled "nôm na" into "NOMNAN".
- **Merge a re-listen only where it is better.** `transcribe.py --range a b --merge` swaps the first-pass words inside the stretch it covered for the new ones. `--span x y` narrows that to the part you checked, for example only the sentence the first pass skipped. Choose the span edges in pauses, or a word on the edge drops out. `transcript_firstpass.json` keeps the original. The merge drops runs of words that share one timestamp, which is how Whisper's hallucinated tails over silence come out ("Hãy subscribe cho kênh…").
- **A short word can sit half a second off the audio.** "Chưa hiểu." was placed 0.5 s after it was spoken, so its caption would have come late. Whisper also glues a short first word said before a pause ("Thì…", "Vậy thì…") to the next phrase, 0.5-0.9 s late (tập 17), and put "Tất" of "Tất nhiên" 0.3 s late (tập 16). A hard cut on such a time clips the word. Before any hard cut, `sound_runs.py PROJECT t0 t1` prints where the sound really starts and ends. Fix the two times in `transcript.json` by hand, and set `hard` edges in `select.json` inside the measured silence.
- **Whisper wrote a channel outro over real speech.** "Cảm ơn các bạn đã xem video" and "Hãy subscribe cho kênh Ghiền Mì Gõ" replaced real sentences after a long silent stretch (tập 13), and 0-13 s of tập 16 was hallucinated. `transcribe.py` now re-hears every segment with such a phrase without the prompt and replaces it when the phrase does not come back. Still read the first minute of the transcript against the picture.
- **Re-listens crawl when memory is short.** A full chunked re-listen ran at about 6x real time on tập 17 with under 1 GB free, and one range took 12 minutes on tập 16. Re-hear only the doubtful passages, all in one call (`--range a b c d ... --no-prompt`), and compare the passes. Where they disagree, leave the word out of the captions or cut the clip.
- **A wireless mic can drop packets.** Near-silent holes of 1-60 ms inside words (±3 LSB) grew worse over the tập 13 take, heard as crackle. `repair_dropouts.py --check` counts them per 10 s. The repair fills each hole from the pitch on both sides, and Whisper then heard the words cleanly. A stretch with 100 ms or more of holes per second is cut and told in text.
- **One talk can swing 15 dB** when a speaker turns away or trails off. audio_mix normalises the voice as a whole, so the soft passages stayed soft and tập 05 measured -15 LUFS. `level_voice.py` lifts the soft clips (survey first). Lifts over 10 dB on clips with under 22 dB of signal-to-noise come out noisy: the user's rule is to cut those and tell the point in text. `build_timeline.py` finds pauses on the untouched recording (`audio48k_orig.wav`), because a levelled take kept 5.6 s more pauses.
- **A keyword-list prompt can make Whisper drop nearly everything, with no error.** Given "Claude Cowork, ChatGPT Work, repo, GitHub, ..." on a 54 s clip, it returned one sentence shaped like the prompt and treated the rest as silence. Write the prompt as one natural sentence in the video's language. `transcribe.py` now compares the words with the audio's speech envelope and re-hears any skipped stretch without the prompt. Read what it prints, and read the transcript before trusting it.
- **Do not run Whisper while a 4K render is going.** A 2 minute job took 40 minutes.
- **"ai" is also a Vietnamese pronoun.** "Dạo này ai cũng khoe" ("everyone shows off") came out as "AI cũng khoe" while captions mapped every "ai" to "AI". Whisper already writes the technology in capitals, so the default no longer maps it; never add "ai" to `KEEP_CASE` or `KEYS`.
- **A source joined from several recordings can move the camera between them.** At the join the scene score is low (0.25), because the framing is almost the same. `find_faces.py` confirms candidate cuts by a moved background and stores positions per take; the engine switches take per frame. Check every panel of `faces_check.jpg`.
- **Whisper word times drift at pauses.** `build_timeline.py` refines cuts on the audio envelope. Use `hard` in `select.json` when it still clips a syllable.
- **Pitch-based speaker labels failed**: an excited male voice read as female. Raw mouth motion works: 55 of 55 clips checked by eye. Normalising it per person was far worse (22 of 38). Verify by eye anyway.

## Mattes

- Mattes are per source frame, named `{frame:06d}.png`; frame numbers assume `fps` from `project.json`. Changing `fps` invalidates them.
- RVM's recurrent state needs a few frames to settle; `matte.py` primes on the first frame.
- The matte is soft on thin hair and fingers, which suits text behind heads, but avoid a bright word directly behind fine hair.

## Machine

- **A 16 GB laptop usually has under 2 GB free** with a browser, Zalo and other sessions open. Run one heavy job at a time (Whisper, build_master, matte, a render, audio_mix). audio_mix ran out of memory next to matte.py. `render.py` lowers `--parallel` on its own when memory is short. `doctor.py` prints free memory and disk.
- **Whisper's paging fills the drive.** On tập 17 the page file grew to 30 GB and the drive dropped from 27 GB to 11.7 GB free. With D: nearly full the page file could not grow, Whisper failed to load and renders died with OpenCV "Insufficient memory" (tập 14). Check free disk before heavy steps. A 9-minute iPhone master is about 5.3 GB.
- **Moving a project to another drive without breaking a path**: move the folder, then leave a junction at the old place (`mklink /J <old> <new>`). Every script and note still finds it (tập 17, D: to C:). Hardlinks (`tests/regress.py clone`) only work on one drive, so clone such a project from its real folder to the same drive.
- **find_faces.py rewrites project.json.** Set `end_hold`, `episode` or `sfx_dir` after it finishes, not while it runs in the background.

## Environment limits

- The SendUserFile limit is 30 MiB: send previews, give paths for masters.
- You cannot hear audio. Check levels by numbers and say that taste is unverified.
- You see stills, not motion. Frame sequences show timing and direction, but not everything, so ask the user to watch it.
