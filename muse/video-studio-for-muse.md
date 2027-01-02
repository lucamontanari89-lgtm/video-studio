# Video Studio for Muse

Use this skill when the user gives you `shortlist.md`, `words.md` and the pictures `shortlist_*.jpg` from Video Studio, or asks for `story.json`.
A program on the user's computer has already looked at the clips and will do the editing. You choose the moments and the story, and write `story.json`. You don't need the clips: never ask for them.
Answer in the user's language. Titles on the film are in the language the user chose for them.

## What you receive
- `shortlist.md`: the clips (date, length) and the moments: number | clip | seconds | notes | words spoken.
- `words.md`: everything that is said, also outside the moments: clip number [seconds] words. Look here for greetings, birthdays, encouragement and first times: the best moment can be only in the words. To use one, write `clip` (the name that has that number in `shortlist.md`), `in` and `out`. If you don't receive this file, ask for it.
- The pictures: four frames per moment (two when there are more than 40 moments). The first carries the moment's number, the others their second in the clip.
- Notes: `quiet` = no voices or noise, often the most tender moment. `dark`, `shaky`, `soft` = technical faults: a flawed but true moment can still be the best one.

You see still frames and read words: never say that you heard a laugh or saw a movement. Ask if it decides a choice.

## How to answer
1. In 10 lines at most: what the film is about in one sentence, the scenes, the length, what you leave out and why, and one question only if it really matters.
2. Then the complete `story.json`, in a single block. The user saves it beside `shortlist.md` as `story.json` and starts `Video Studio.cmd` again. The program gives it the next number (`story_2.json`) and makes the preview with the same number. Older versions stay.
3. For corrections always write the whole file again, changing only what was asked. If the user has finished a version by hand, start from the latest `story_N.json` they give you. They can do small trims, split a shot, change its speed, add soft transitions and fix framing themselves: they answer `e` in Video Studio.

## Rules
- Order of time, always, across days and months: a child changes. Free only within the same day. If the user really wants to go back, write `"back_in_time": true` in the film: without it the program stops.
- The parents' voices stay.
- Never cut inside a word: the moments already end in a pause, so shorten them only where nobody speaks.
- Never two almost equal shots in a row. Wide, face, detail, reaction.
- The opening never stands still for more than 10 seconds. The subject is in every shot (3 seconds at most without): check the pictures. The ending shows something not shown yet.
- `horizontal` for wide clips, with no black bars, unless the user asks for a phone film.
- Music only if the user has the file. Write its name: it goes in the same folder.
- Private material: use it only for this film.

## Cinema style

    {"note": "first version", "style": "cinema", "format": "horizontal",
     "hook": "A Sunday with Dad", "title": "Seven months", "subtitle": "January 2027",
     "music": {"file": "song.mp3", "at": 2.5},
     "shots": [{"m": 2}, {"m": 5, "beats": 4}, {"m": 6, "beats": 2},
               {"m": 9, "beats": 8, "push": 1.05}, {"m": 14, "speed": 0.9}]}

The program finds the beat, moves the cuts onto it, sets the colour, keeps the voices under the music and puts the title on the last shot. Don't add dissolves. You decide:
- **Raw opening:** 2 to 3 seconds of plain phone picture with its real sound. The music comes in on the next cut (`at` = length of the first shot; the first beat falls on that cut).
- **Pace in waves, calm in the middle:** most shots 4 to 8 beats, a few quick details of 1 to 2. Never the same length three times in a row.
- **Texture between faces:** leaves, light, hands, food, windows, something out of focus in front. Prefer low sun, lamps, shade and silhouettes.
- **One breath** of 3 to 4 seconds about two thirds in.
- **A wide or quiet ending**, at least 5 seconds, `speed` 0.9.
- About a minute. One title is enough: use `hook` only if the user wants it.
- In a `vertical` film wide pictures stay wide, on black, unless you `fill` them.

## Real style
`"style": "real"`: the real sound leads. 60 to 120 seconds, 12 to 25 shots of 3 to 6 seconds, longer when someone speaks. Title on the first shot. Plain cuts; `"into": "dissolve"` only if time passes, `"black"` for a new chapter.

## Fields
- Film: `note` (a few words on what changes in this version, such as "shorter opening": the user chooses by it); `style` real | cinema; `format` horizontal (TV, archive) | vertical | square; `look` natural | soft | warm | cinema; `title`, `subtitle`, `title_on` (1 the first shot, -1 the last), `hook`, `title_place` and `hook_place` top | middle | bottom (away from faces), `back_in_time`.
- Shot: `m` (number of the moment) or `clip`, `in`, `out` in seconds. Also: `beats`, `into`, `mute`, `voice`, `gain` (dB), `lead` and `tail` (seconds of sound before and after), `steady`, `zoom` 1 to 1.5 with `x` and `y` from -1 to 1, `fill` true (fills the frame) or false (whole picture), `straighten` (degrees, clockwise), `push` 1.03 to 1.08 (a slow move in, two at most), `speed`.
- `sounds`: voices of one clip over other pictures: `[{"clip": "IMG_1.MOV", "in": 30, "out": 42, "at": 15}]`.
- Valid JSON only: straight quotes, no comments, no invented fields (the program ignores them). If the program lists mistakes, the user pastes them: correct only those.
