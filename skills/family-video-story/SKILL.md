---
name: "family-video-story"
description: "Turn a folder of family clips (iPhone, DJI Osmo) into one short, finished film with little Claude usage. Use when the user says new videos, video story, video studio, or asks to edit, cut or make a film from clips."
---

# Family video story

Clips in a folder → a script shortlists the best moments → Claude chooses the story → the user says yes or changes it → preview → finished film.
This is the trial version of a later product in the style of Photo Studio.

## Rules
- **Spend little.** This must not use up the user's Claude plan. Scripts do the work; Claude only chooses the story. Budget for one film: the shortlist sheets once, one `look`, one film check per render, two previews at most. Few, combined commands. No web research, no subagents, no re-reading files. One film per thread.
- **Never change, move or delete an original clip.** The film is always a new file.
- **Two moments for the user, no more:** the story in words, then the preview. Everything else is Claude's job.
- **Private.** These are real families, often with children. Never publish, host or upload the footage, stills or film to an outside service. Keep them out of project memory. Speech is transcribed locally. Claude itself sees the still frames and the transcript: say so plainly if they ask where the videos go.
- **Honest looking.** Claude sees stills and reads the words; it does not hear the sound or watch motion. Never describe a laugh, a tone or a movement as if it had been heard or seen. Ask the user when it decides a shot.
- **A plain film.** No effects, stickers, speed ramps or template transitions.
- Read `NOTES.md` in `9 Studio files` first, if it is there: the user's languages, folders, computer and backup.

## The tool
It runs on the user's Windows PC through a Remote Control session, because the clips are large and stay there. `<studio>` below is the Video Studio folder. Never suggest local vision models on a PC without a graphics card. Check the free space on the drive before a scan. Quote every path.

    "<studio>\9 Studio files\tools\video-story.cmd" followed by:
    scan "<inbox>" --work "<work>"                         best moments, numbered (Italian speech by default)
    look 12 15 "IMG_1.MOV@3-9" --work "<work>"             several stretches on one strip
    render "<story.json>" --work "<work>" --out "<film>.mp4" --preview

Do not read the program's source to use it. A second scan reuses what it already measured. If the tools are missing, run `scripts/setup_windows.ps1 -Root "<studio>"` from this repository, with `video_story.py` beside it.

    <studio>\
      1 Inbox/<event>/          the clips, straight from the phone and the camera (with the .LRF files: they make the scan faster)
      2 Films/                  finished films
      9 Studio files/<event>/   work folder: shortlist, sheets, story.json, preview
      9 Studio files/taste.md   what the user likes, one line each

Keep this folder out of OneDrive or any synced folder: 4K clips would fill it.

## 1 Choose
1. `scan`, then read `shortlist.md`, the `sheets/shortlist_*.jpg` and `taste.md`. Nothing else. On the sheets each moment has two frames; the first carries its number.
2. The shortlist judges sharpness, shake, light, faces, speech and loud moments. It does not know what matters: a flagged moment (dark, shaky, soft) can be the best one, and babies' faces may be missed.
3. Only if the story has a hole: search `words.md` for something said, or `look` at one stretch. `scan --overview` makes sheets of everything: only when the user says something is missing.
4. Tell the user about any clip that could not be read, and any date marked unreliable.

## 2 Propose the story
Find the one thing the day was about, in one sentence. A film about "grandma meets the baby" beats "Santo Stefano, all of it". Then shape it:
- **Open** on a place or an arrival, with real sound. **Middle:** two to four small scenes. **End** on a quiet or tender picture, not on the last clip by the clock.
- Keep the order of the day unless the story clearly gains.
- In each scene go from the wide view to a face to a detail (hands, food, a toy), then a reaction.

Our starting points: 60 to 120 seconds from a normal family day, 12 to 25 shots, 3 to 6 seconds each, longer when someone is speaking or a moment is unfolding. Use less than a tenth of a long recording. If the material is thin, make a shorter film.

Send the user at most 10 lines: the sentence, the scenes, the length, what you left out and why, and one question if one really matters (a person, a voice, music). Render the preview in the same turn and send both together. Wait for the answer before the final render.

## 3 Cut
Write `story.json`:

    {"title": "Santo Stefano", "subtitle": "26 dicembre 2026", "title_on": 1, "look": "soft",
     "music": {"file": "song.mp3", "level": -26},
     "shots": [{"m": 4}, {"m": 9, "out": 14.5, "into": "dissolve"}, {"clip": "IMG_0101.MOV", "in": 2.0, "out": 6.5}],
     "sounds": [{"clip": "DJI_x.MP4", "in": 30, "out": 42, "at": 15}]}

- `m` is a shortlisted moment: it brings its clip, times, steadying and voice setting. Anything written beside it wins. Trim long ones with `in` / `out` (seconds in the clip).
- Shot options: `into` cut | dissolve | black; `voice` true lowers the music; `mute`; `gain` in dB; `lead` / `tail` seconds of sound before or after the picture; `steady` true for shaky stretches; `zoom` 1 to 1.5 with `x`, `y` from -1 to 1 to fix framing; `speed` 0.5 only on 50 or 60 fps clips (it is silent).
- `sounds` lays voices from one clip over other pictures: the table talk under the hands and the food.
- `look`: `soft` (gentle contrast, a little warmth) or `natural`. iPhone HDR is converted automatically. Vertical clips are shown whole over a soft copy of themselves.
- `music` only if the user gives a file. Natural sound is the default. Never pick or download a commercial song.

How to choose a cut:
- Emotion first, then story, then rhythm. Keep a wobbly shot with a real smile over a perfect empty one. Fix technique last ([Murch's Rule of Six](https://cloud.wikis.utexas.edu/wiki/spaces/rtf318/pages/80022510/Murch+s+Rule+of+Six)).
- Plain cuts almost always. A dissolve says time has passed, black says a new chapter. Let sound start before or run past its picture ([Poynter](https://www.poynter.org/news/8-simple-steps-edit-better-video)).
- When two shots show the same action, cut at its peak, such as the clink of a toast ([Videomaker](https://www.videomaker.com/article/f5/1691-the-art-of-the-edit/)).
- Never cut inside a word. Cut in a pause, leave a little air, and stay past the punchline for the reaction ([video-use](https://github.com/browser-use/video-use)).

## 4 Preview, then film
1. Render with `--preview` (720p). Read what it prints: planned length, loudness near -16 LUFS, any black, frozen or silent stretch. Open `film.jpg` (start and end of every shot): no cut-off heads, no blur, no two near-identical shots in a row, title readable. Fix only real faults, and render again at most once.
2. Send the preview with one line on the story, and say what you could not judge: music, laughter, timing of a joke.
3. Apply the user's changes by shot number, then render without `--preview` (1080p) into `2 Films/<date> <title>.mp4`.
4. If the user corrects the same thing twice, propose one line for `taste.md`.
5. At the end run the user's backup, if `NOTES.md` names one.

## Reporting
Short: "31 clips, 14 minutes → 1:35". What the film is about, what to check, next step.