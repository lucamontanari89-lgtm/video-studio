# Video Studio

Turns a folder of family clips into one short, finished film with Claude. A script on your PC shortlists the
best moments, Claude proposes the story, you say yes or change it. Original clips are never changed or deleted.

- `skills/family-video-story/SKILL.md`: how Claude works, step by step
- `scripts/video_story.py`: the program that scans the clips and renders the film
- `scripts/setup_windows.ps1`: setup, and update after a new version: `setup_windows.ps1 -Root "<your Video Studio folder>"`
- `muse/video-studio-for-muse.md`: Video Studio for Muse, the same skill written for Muse, in Italian
- `docs/filming-tips.md`: how to film clips that cut together well
- `tests/`: `python -m unittest discover tests`

## Choose the director

The program is the same; the AI only writes `story.json`.

- **Claude:** put the clips in `1 Inbox/<event>` and write "new videos".
- **Muse, or any other AI:** double-click `Video Studio.cmd` in the studio folder. It finds the best moments and opens a folder:
  give the AI `shortlist.md` and the pictures in `sheets`, save its answer there as `story.json`, and double-click again.
  The AI gets still pictures and the words spoken, never the clips.

## Where the clips go

| Folder | What it holds |
|---|---|
| `1 Inbox` | raw clips, as they came (bronze) |
| `7 Archive` | every good original, with a second copy in your backup (silver) |
| `2 Films` | finished films (gold) |
| `8 To delete` | exact copies, and clips black, blurred or shaky from start to end. You look and empty it after 30 days; the program never deletes |

After a film, the program lists what goes where and moves it only if you say yes. `sort --undo` brings everything back, and
`sort --backup "<folder>"` checks that every archived clip has a second copy before you empty anything.

A film never replaces a clip or an earlier film, and never says where it was filmed.

## Two styles

- `real`: natural sound leads.
- `cinema`: your song leads and cuts fall on its beat, with a hook line, golden light, wide pictures on black in vertical films
  and a slow ending. Inspired by Tom Baker's family films; it contains none of his material.

Personal settings and notes don't belong here.
