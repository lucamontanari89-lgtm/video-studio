---
name: "family-video-story"
description: "Turn a folder of family clips (iPhone, DJI Osmo) into one short, finished film with little Claude usage. Use when the user says new videos, video story, video studio, or asks to edit, cut or make a film from clips."
---

# Family video story

Clips in a folder → a script shortlists the best moments → Claude chooses the story → the user says yes or changes it → preview → finished film.
This is the trial version of a later product in the style of Photo Studio.

## Rules
- **Spend little.** This must not use up the user's Claude plan. Scripts do the work; Claude only chooses the story. Budget for one film: the shortlist sheets once, one `look`, one film check per render, two previews at most. Few, combined commands. No web research, no subagents, no re-reading files. One film per thread.
- **Never change or delete an original clip.** The film is always a new file. Clips move only with `sort --move`, after the user says yes (section 6). The user alone empties `8 To delete`.
- **Two moments for the user, no more:** the story in words, then the preview. Everything else is Claude's job.
- **Private.** These are real families, often with children. Never publish, host or upload the footage, stills or film to an outside service. Keep them out of project memory. Speech is transcribed locally. Claude itself sees the still frames and the transcript: say so plainly if they ask where the videos go.
- **Honest looking.** Claude sees stills and reads the words; it does not hear the sound or watch motion. Never describe a laugh, a tone or a movement as if it had been heard or seen. Ask the user when it decides a shot.
- **Two styles, both plain.** `real`: natural sound leads. `cinema`: a song leads (section 4). Neither uses effects, stickers, speed ramps or template transitions.
- Read `NOTES.md` in `9 Studio files` first, if it is there: the user's languages, folders, computer and backup.

## The tool
It runs on the user's Windows PC through a Remote Control session, because the clips are large and stay there. `<studio>` below is the Video Studio folder. Never suggest local vision models on a PC without a graphics card. Check the free space on the drive before a scan. Quote every path.

    "<studio>\9 Studio files\tools\video-story.cmd" followed by:
    scan "<inbox>" --work "<work>"                         best moments, numbered (Italian speech; add --lang en for English)
    look 12 15 "IMG_1.MOV@3-9" --work "<work>"             several stretches on one strip
    group "<studio>" --by event                            loose clips by date; add --move after a yes
    render "<work>\story_1.json" --work "<work>" --out "<work>\preview_1.mp4" --preview

Do not read the program's source to use it. A second scan reuses what it already measured. If the tools are missing, run `scripts/setup_windows.ps1 -Root "<studio>"` from this plugin, with `video_story.py` and `editor.html` beside it. Run the same command after a plugin update, or when the tool does not know an option named here: it replaces only the program.

    <studio>\
      1 Inbox/<event>/          the clips, straight from the phone and the camera (with the .LRF files: they make the scan faster)
      2 Films/                  finished films: the gold layer, what the family watches
      7 Archive/<event>/        every good original, used or not, copied to the backup
      8 To delete/<event>/      exact copies and clear failures: the user looks, then empties it
      9 Studio files/<event>/   work folder: shortlist, sheets, story.json, preview
      9 Studio files/taste.md   what the user likes, one line each

If this folder is in OneDrive or another synced folder: check the free space there, set it to "Always keep on this device", and remember that a deletion syncs too. The backup must then be on another disk: a copy in the same cloud folder is not a second copy.

## 1 Choose
0. Loose clips in `1 Inbox`: run `group`, show the user the events it proposes, and move them after a yes. `--by day` or `--by month` if they prefer. One event, one film: months of clips in one folder give a weak shortlist.
1. `scan`, then read `shortlist.md`, the `sheets/shortlist_*.jpg` and `taste.md`. Nothing else. On the sheets each moment has four frames, or two when there are more than 40 moments; the first carries its number, the others their second in the clip.
2. A moment keeps its number for good, also after new clips and a new scan. `quiet` marks a moment without voices or noise: often the tender one.
3. The shortlist judges sharpness, shake, light, faces, speech and loud moments. It does not know what matters: a flagged moment (dark, shaky, soft) can be the best one, and babies' faces may be missed.
4. Always search `words.md` for greetings, birthdays, encouragement and first times: the best moment can be in the words, and the score does not know it. `look` at one stretch only if the story has a hole. `scan --overview` makes sheets of everything: only when the user says something is missing.
5. Tell the user about any clip that could not be read, and any date marked unreliable.

## 2 Propose the story
Find the one thing the day was about, in one sentence. A film about "grandma meets the baby" beats "Boxing Day, all of it". Then shape it:
- **Open** on a place or an arrival, with real sound. **Middle:** two to four small scenes. **End** on a quiet or tender picture, not on the last clip by the clock.
- Keep the order of the day unless the story clearly gains. Across days or months keep it always: children change, and going back breaks the story. The render stops on a step back of a day or more: change the order, or write `"back_in_time": true` if the user wants it. Within one day it only mentions it.
- Limits: the opening never stands still for more than 10 seconds; the subject is in every shot (3 seconds at most without), checked on the sheets; the ending shows something the film has not shown yet.
- In each scene go from the wide view to a face to a detail (hands, food, a toy), then a reaction.

Our starting points: 60 to 120 seconds from a normal family day, 12 to 25 shots, 3 to 6 seconds each, longer when someone is speaking or a moment is unfolding. Use less than a tenth of a long recording. If the material is thin, make a shorter film.

Send the user at most 10 lines: the sentence, the scenes, the length, what you left out and why, and one question if one really matters (a person, a voice, music). Render the preview in the same turn and send both together. Wait for the answer before the final render.

## 3 Cut
Write `story_1.json` in the work folder. Every correction is a new file with the next number, never a change to the old one: its preview is `preview_2.mp4`, its check `film_2.jpg`. Going back means using an older number. Give each one a `note`, a few plain words on what changed, such as `"note": "shorter opening"`: the user chooses between versions by it.

    {"note": "first version", "title": "Boxing Day", "subtitle": "26 December 2026", "style": "real", "format": "horizontal",
     "shots": [{"m": 4}, {"m": 9, "out": 14.5, "into": "dissolve"}, {"clip": "IMG_0101.MOV", "in": 2.0, "out": 6.5}],
     "sounds": [{"clip": "DJI_x.MP4", "in": 30, "out": 42, "at": 15}]}

- `m` is a shortlisted moment: it brings its clip, times, steadying and voice setting. Anything written beside it wins. Trim long ones with `in` / `out` (seconds in the clip).
- `format`: `horizontal` for the TV and the archive, `vertical` for phones, `square`. When film and clip have different shapes, the picture is cut around the faces if they all fit, otherwise shown whole over a soft copy of itself. `"fill": true` or `false` decides it yourself, `x`, `y` from -1 to 1 choose the part to keep.
- Shot options: `into` cut | dissolve | black; `voice` true lowers the music; `mute`; `gain` in dB; `lead` / `tail` seconds of sound before or after the picture; `steady` true for shaky stretches; `zoom` 1 to 1.5 with `x`, `y` to fix framing; `straighten` in degrees, clockwise, for a crooked horizon; `push` 1.03 to 1.08 for a slow move in; `speed` 0.9 keeps its sound, below 0.8 it is silent, and 0.5 only on 50 or 60 fps clips.
- `sounds` lays voices from one clip over other pictures: the table talk under the hands and the food.
- `hook`: one line of text on the first shot. `title_on`: the shot that carries the title, -1 for the last. `title_place`, `hook_place`: top, middle or bottom, away from faces.
- `look`: `natural`, `soft` (gentle contrast, paler), `warm` (barely there) or `cinema` (deep shadows, golden light). iPhone HDR is converted automatically.
- `music` only if the user gives a file: `{"file": "song.mp3"}`. Natural sound is the default. Never pick or download a commercial song.

How to choose a cut:
- Emotion first, then story, then rhythm. Keep a wobbly shot with a real smile over a perfect empty one. Fix technique last ([Murch's Rule of Six](https://cloud.wikis.utexas.edu/wiki/spaces/rtf318/pages/80022510/Murch+s+Rule+of+Six)).
- Plain cuts almost always. A dissolve says time has passed, black says a new chapter. Let sound start before or run past its picture ([Poynter](https://www.poynter.org/news/8-simple-steps-edit-better-video)).
- When two shots show the same action, cut at its peak, such as the clink of a toast ([Videomaker](https://www.videomaker.com/article/f5/1691-the-art-of-the-edit/)).
- Never cut inside a word. Cut in a pause, leave a little air, and stay past the punchline for the reaction ([video-use](https://github.com/browser-use/video-use)).

## 4 The cinema style
For "cinematic", or when the user gives a song and wants it to lead. It needs `music.file`; if there is none, ask for one.

    {"style": "cinema", "format": "horizontal", "hook": "A Sunday with Dad", "title": "Seven months", "subtitle": "January 2027",
     "music": {"file": "song.mp3", "at": 2.5},
     "shots": [{"m": 2}, {"m": 5, "beats": 4}, {"m": 6, "beats": 2}, {"m": 9, "beats": 8, "push": 1.05}, {"m": 14, "speed": 0.9}]}

The program finds the beat and moves each cut onto it, never inside a sentence. It also sets the look, keeps voices under the song and puts the title on the last shot. Your part is the directing:
- **Open raw, then turn to cinema.** First shot: 2 to 3 seconds of plain phone picture with its real sound, with the parent or the camera in it. The song comes in on the next shot (`at`: the length of the first one; its first beat falls on that cut).
- **Horizontal, no black bars,** unless the user asks for a phone film. In a `vertical` film wide pictures stay wide, on black: that contrast with the opening is the effect, so do not `fill` them.
- **Pace in waves, calm in the middle.** Most shots get 4 to 8 beats; a few quick details (1 to 2 beats) lead to a face or a hug. Never the same length three times in a row. At 108 beats a minute, 2 beats are 1.1 seconds and 8 are 4.4.
- **Texture between faces:** leaves, light, hands, food, a window, something out of focus in front. Choose low sun, lamps, shade and silhouettes over flat daylight.
- **One breath** of 3 to 4 seconds about two thirds in.
- **End** on a wide or quiet picture: someone walking away, a silhouette, a look into the camera. At least 5 seconds, `speed` 0.9, so the title has room.
- `push` on two shots at most, on a still face.
- About a minute, 15 to 25 shots. One title is enough: `hook` only if the user wants it. Shorter and faster only if asked.

On the first cinema film send the preview in `cinema` and offer `warm` as the alternative; write the answer in `taste.md`.

## 5 Preview, then film
1. Render with `--preview` (720p). Read what it prints: planned length, loudness near -16 LUFS, any black, frozen or silent stretch. Open `film_1.jpg` (start and end of every shot): no cut-off heads, no blur, no two near-identical shots in a row, title readable and off the faces. Read its notes on stutter, enlarged pictures, cuts off the beat, a long opening, shots with no face and a repeated ending. Fix only real faults, and render again at most once.
2. Send the preview with one line on the story, and say what you could not judge: music, laughter, timing of a joke.
3. Apply the user's changes by shot number in the next story. For small trims, splitting a shot, speed, soft transitions and framing they can do it themselves: double-click `Video Studio.cmd`, choose the event and answer `e`. The page saves the next story. Then render without `--preview` (1080p) into `2 Films/<date> <title>.mp4`. It never replaces a film: a corrected one needs a new name. Finished films carry the title and the filming date, never the place.
4. If the user corrects the same thing twice, propose one line for `taste.md`.
5. At the end run the user's backup, if `NOTES.md` names one.

## 6 Put the clips away
After the finished film, not before:
1. `sort --work "<work>"` only lists: what is clearly rubbish, with the reason, and how much goes to the archive. It is strict: an exact copy, or black, blurred or too shaky from start to end, and never a clip with a face, a word or a place in a story. Show the user the list.
2. A bad clip can be the only record of something. Ask about any the user may want, and have them drag those to `7 Archive`.
3. After a yes: `sort --work "<work>" --move`. `--undo` brings everything back. Old films can still be rendered again: the program looks in every layer.
4. Run the backup, then `sort --work "<work>" --backup "<backup folder>"`. It says which archived files have no equal copy there, and when `8 To delete` may be emptied: 30 days after the move, and only with a complete second copy. Never suggest clearing anything, on the PC or on the phone, before both. The user also checks that the cloud has finished uploading. Changing the title or the song of an old film needs its clips: say so before anyone deletes archived originals.

## Reporting
Short: "31 clips, 14 minutes → 1:35". What the film is about, what to check, next step.