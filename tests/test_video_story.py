"""python -m unittest discover tests     (needs ffmpeg and the packages in video_story.PACKAGES; about a minute)"""
import contextlib, io, json, shutil, subprocess, sys, tempfile, threading, types, unittest, unittest.mock
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import video_story as v


def clip(name="a", seconds=60, speech=(), loud=(), w=1920, h=1080, fps=25, date="2026-06-01T10:00:00", at=None, **kw):
    rows = [{"sharp": 100, "light": 100, "faces": 1 if at else 0, "face": .3 if at else 0, "at": at, "shake": .1, "print": i * 7919}
            for i in range(int(seconds * 2))]
    return {"clip": name, "seconds": seconds, "track": rows, "speech": list(speech), "loud": list(loud), "date": date,
            "date_from": "file name", "w": w, "h": h, "fps": fps, "a": 1, **kw}


def said(f, *a):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        r = f(*a)
    return r, out.getvalue()


class Dates(unittest.TestCase):
    def test_osmo_and_iphone(self):
        self.assertEqual(v.when(Path("DJI_20260601101112_0001_D.MP4"), {}), (datetime(2026, 6, 1, 10, 11, 12), "file name"))
        tags = {"com.apple.quicktime.creationdate": "2026-06-01T10:11:12+02:00"}
        self.assertEqual(v.when(Path("IMG_1.MOV"), tags), (datetime(2026, 6, 1, 10, 11, 12), "phone clock"))


class Shortlist(unittest.TestCase):
    def test_talk_without_pauses_does_not_swallow_the_clip(self):
        talk = [(max(0, t - .35), t + 3.2, "x") for t in np.arange(0, 118, 3.45)]
        moments = v.shortlist([clip(seconds=120, speech=talk)], 40)[0]
        self.assertGreater(len(moments), 1)
        for m in moments:
            self.assertLess(m["out"] - m["in"], 12)
        for a, b in zip(moments, moments[1:]):
            self.assertLessEqual(a["out"], b["in"])

    def test_sentence_at_the_edge_is_kept_whole(self):
        c = clip(seconds=6, speech=[(0, 5.5, "hello")])
        m = v.shortlist([c], 40)[0][0]
        self.assertEqual((m["in"], m["out"]), (0, 5.5))

    def test_long_noisy_clip_keeps_a_quiet_moment(self):
        talk = [(t, t + 4, "x") for t in range(0, 40, 5)]
        moments = v.shortlist([clip(seconds=60, speech=talk, loud=[5, 20, 35])], 40)[0]
        self.assertTrue(any(m["quiet"] for m in moments))

    def test_limit_keeps_one_moment_of_every_clip_in_date_order(self):
        cs = [clip(f"c{i}", 120, date=f"2026-06-{i + 1:02d}T10:00:00") for i in range(5)]
        m = v.shortlist(cs, 6)[0]
        self.assertEqual(len(m), 6)
        self.assertEqual({x["clip"] for x in m}, {c["clip"] for c in cs})
        self.assertEqual([x["date"] for x in m], sorted(x["date"] for x in m))

    def test_numbers_survive_a_new_scan(self):
        a, b, c = ({"clip": x, "in": 0, "out": 4} for x in "abc")
        v.number([a, b], [])
        again = [dict(c), {"clip": "b", "in": 0, "out": 4}]
        retired = v.number(again, [a, b])
        self.assertEqual([m["n"] for m in again], [3, 2])
        self.assertEqual([m["n"] for m in retired], [1])


    def test_a_long_clip_keeps_its_moments_among_many(self):
        cs = [clip(f"s{i}", 20, date=f"2026-10-{1 + i % 28:02d}T10:00:00") for i in range(91)] + [clip("long", 600, date="2026-10-15T12:00:00")]
        rng = np.random.default_rng(1)
        for c in cs:
            for x in c["track"]:
                x["print"] = int(rng.integers(2 ** 62))
        m = v.shortlist(cs, max(40, round(1.5 * len(cs))))[0]
        self.assertEqual(sum(x["clip"] == "long" for x in m), 6)


class Events(unittest.TestCase):
    def test_loose_clips_become_events(self):
        with tempfile.TemporaryDirectory() as d:
            box = Path(d) / "1 Inbox"
            box.mkdir()
            for n in ("DJI_20261224200000_A.MP4", "DJI_20261224200000_A.LRF", "DJI_20261225003000_B.MP4", "DJI_20261225120000_C.MP4",
                      "DJI_20261228120000_D.MP4", "DJI_20270101120000_E.MP4", "bad.mp4"):
                (box / n).write_bytes(b"x")

            def fake(p):
                if p.name == "bad.mp4":
                    raise ValueError("no picture")
                return {"date": v.when(p, {})[0].isoformat(), "date_from": "file name", "seconds": 10}
            run = lambda **k: said(v.group, types.SimpleNamespace(studio=d, **k))[1]
            with unittest.mock.patch.object(v, "probe", fake):
                self.assertIn("2026-12-24 to 2026-12-25: 3 clips", run(by="event", move=False))
                self.assertIn("2026-12-24: 2 clips", run(by="day", move=False))             # half past midnight is still the 24th
                self.assertIn("2026-12: 4 clips", run(by="month", move=False))
                self.assertEqual(len(v.loose(d)), 6)
                self.assertIn("left where it is: bad.mp4", run(by="event", move=True))
            self.assertEqual({p.name for p in (box / "2026-12-24 to 2026-12-25").iterdir()},
                             {"DJI_20261224200000_A.MP4", "DJI_20261224200000_A.LRF", "DJI_20261225003000_B.MP4", "DJI_20261225120000_C.MP4"})
            self.assertEqual([p.name for p in v.loose(d)], ["bad.mp4"])


class Cutting(unittest.TestCase):
    grid = [i * 60 / 108 for i in range(200)]

    def starts(self, shots, clips, fps=25):
        v.on_beat(shots, clips, self.grid, fps, 20)
        t, out = 0, []
        for s in shots:
            t += round((s["out"] - s["in"]) / s.get("speed", 1) * fps) / fps
            out.append(t)
        return out

    def test_cuts_fall_on_the_beat_and_do_not_drift(self):
        clips = {"a": clip()}
        shots = [{"clip": "a", "in": 1, "out": 5} for _ in range(12)] + [{"clip": "a", "in": 10, "out": 14, "speed": .9}]
        for t in self.starts(shots, clips)[:-1]:
            self.assertLess(min(abs(t - g) for g in self.grid), .021)

    def test_beats_are_counted(self):
        shots = [{"clip": "a", "in": 1, "out": 3, "beats": 8}, {"clip": "a", "in": 1, "out": 5}]
        self.assertAlmostEqual(self.starts(shots, {"a": clip()})[0], self.grid[8], delta=.021)

    def test_a_sentence_is_never_cut(self):
        clips = {"a": clip(speech=[(.65, 9.2, "a long sentence")])}             # spoken from 1 to 9
        shots = [{"clip": "a", "in": 1, "out": 9.2}, {"clip": "a", "in": 20, "out": 24}]
        said(self.starts, shots, clips)
        self.assertGreaterEqual(shots[0]["out"], 9)
        shots = [{"clip": "a", "in": 1, "out": 5, "beats": 7}, {"clip": "a", "in": 20, "out": 24}]
        _, out = said(self.starts, shots, clips)
        self.assertEqual(shots[0]["out"], 5)
        self.assertIn("shot 1", out)

    def test_going_back_in_time_is_reported(self):
        clips = {"a": clip("a"), "b": clip("b", date="2026-05-20T10:00:00")}
        _, out = said(v.warnings, [{"clip": "a", "in": 0, "out": 3}, {"clip": "b", "in": 0, "out": 3}], clips, 25, 1920, 1080)
        self.assertIn("shot 2: goes back in time", out)
        st = {"shots": [{"clip": "a", "in": 0, "out": 3}, {"clip": "b", "in": 0, "out": 3}]}
        with self.assertRaises(SystemExit) as e:
            v.check_story(st, clips)
        self.assertIn("shot 2: goes back 12 days", str(e.exception))
        v.check_story({**st, "back_in_time": True}, clips)
        clips["b"]["date"] = "2026-06-01T09:00:00"                              # the same day is only mentioned
        v.check_story(st, clips)
        _, out = said(v.warnings, st["shots"], clips, 25, 1920, 1080)
        self.assertIn("same day: shot 2", out)
        clips["a"]["date"], clips["b"]["date"] = "2027-01-01T00:20:00", "2026-12-31T23:50:00"
        v.check_story(st, clips)                                                # a party after midnight

    def test_vertical_film_follows_faces(self):
        s = {"clip": "a", "in": 0, "out": 4}
        v.frame_faces(s, clip(at=[.6, .8]), 1080, 1920)
        self.assertTrue(s["fill"])
        share = 1080 * 1080 / 1920 / 1920
        left = (s["x"] + 1) / 2 * (1 - share)
        self.assertLessEqual(left, .6)
        self.assertGreaterEqual(left + share, .8)
        s = {"clip": "a", "in": 0, "out": 4}
        v.frame_faces(s, clip(at=[.1, .9]), 1080, 1920)                         # too far apart: show everything
        self.assertNotIn("fill", s)

    def test_cinema_keeps_wide_pictures_wide(self):
        s = {"clip": "a", "in": 0, "out": 4}
        v.frame_faces(s, clip(at=[.7, .95]), 1080, 1920, True)
        self.assertEqual(s["picture"], 1.5)
        self.assertFalse(s["fill"])
        self.assertEqual(s["x"], 1)                                             # trimmed on the side without faces

    def test_mistakes_are_named(self):
        st = {"style": "cinema", "hook": "a", "title": "b", "shots": [{"clip": "a", "in": 0, "out": 99}]}
        with self.assertRaises(SystemExit) as e:
            v.check_story(st, {"a": clip()})
        for word in ("outside", "needs a song", "both on shot 1"):
            self.assertIn(word, str(e.exception))


class Limits(unittest.TestCase):
    def test_long_opening_empty_shot_and_repeated_ending_are_named(self):
        clips = {"a": clip("a", at=[.4, .6]), "b": clip("b")}
        shots = [{"clip": "a", "in": 0, "out": 12}, {"clip": "b", "in": 0, "out": 4}, {"clip": "a", "in": 2, "out": 6}]
        out = said(v.warnings, shots, clips, 25, 1920, 1080)[1]
        self.assertIn("opening lasts 12 s", out)
        self.assertIn("shot 2: no face for 4 s", out)
        self.assertIn("shot 3: the ending repeats shot 1", out)

    def test_short_shots_and_a_film_without_faces_are_left_alone(self):
        clips = {"a": clip("a", at=[.4, .6]), "b": clip("b")}
        out = said(v.warnings, [{"clip": "a", "in": 0, "out": 5}, {"clip": "b", "in": 0, "out": 3}], clips, 25, 1920, 1080)[1]
        self.assertNotIn("face", out)
        self.assertNotIn("face", said(v.warnings, [{"clip": "b", "in": 0, "out": 8}], clips, 25, 1920, 1080)[1])

    def test_a_split_shot(self):
        st = {"shots": [{"clip": "a", "in": 0, "out": 10, "into": "black"}], "title_on": 1, "music": {"file": "s", "at": 10}}
        new = v.revise(st, st["shots"], {"shots": [{"i": 0, "out": 3}, {"i": 0, "in": 5}]})
        self.assertEqual([(s["in"], s["out"], s.get("into")) for s in new["shots"]], [(0, 3, "black"), (5, 10, None)])
        self.assertEqual((new["title_on"], new["music"]["at"]), (1, 8))

    def test_two_pieces_of_one_clip_at_two_speeds_with_a_soft_transition(self):
        st = {"shots": [{"clip": "a", "in": 0, "out": 10, "beats": 8}]}
        new = v.revise(st, st["shots"], {"shots": [{"i": 0, "out": 4, "speed": 2}, {"i": 0, "in": 4, "speed": .5, "into": "dissolve"}]})
        self.assertEqual([(s["speed"], s.get("into"), s.get("beats")) for s in new["shots"]], [(2, None, None), (.5, "dissolve", None)])

    def test_a_soft_transition_needs_room(self):
        st = {"style": "cinema", "shots": [{"clip": "a", "in": 0, "out": 1.5, "speed": 2}, {"clip": "a", "in": 5, "out": 9, "into": "dissolve"}]}
        with self.assertRaisesRegex(SystemExit, "soft transition needs 1 second"):
            v.check_story(st, {"a": clip("a")})

    def test_a_cut_on_the_beat_never_repeats_the_next_piece(self):
        shots = [{"clip": "a", "in": 0, "out": 3.4}, {"clip": "a", "in": 3.4, "out": 8}]
        said(v.on_beat, shots, {"a": clip("a")}, [float(i) for i in range(30)], 25, 20)
        self.assertLessEqual(shots[0]["out"], 3.4)


class Layers(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.inbox, self.work = self.root / "1 Inbox" / "party", self.root / "9 Studio files" / "party"
        self.inbox.mkdir(parents=True), self.work.mkdir(parents=True)
        good, clips = b"good" * 9, []
        for name, data, change in (("a.mp4", good, {}), ("copy.mp4", good, {}), ("black.mp4", b"1", {"light": 3}), ("blur.mp4", b"22", {"sharp": 1}),
                                   ("shaky.mp4", b"333", {"shake": 5}), ("darkface.mp4", b"4444", {"light": 3, "faces": 1}), ("used.mp4", b"55555", {"light": 3}),
                                   ("half.mp4", b"666666", {})):
            (self.inbox / name).write_bytes(data)
            c = clip(name, heard=True, bytes=len(data))
            for x in c["track"][:60] if name == "half.mp4" else c["track"]:
                x.update(change or ({"light": 3} if name == "half.mp4" else {}))
            clips.append(c)
        clips.append({**clip("talk.mp4", heard=True, bytes=7, speech=[(1, 2, "hello")])})
        for x in clips[-1]["track"]:
            x["light"] = 3
        (self.inbox / "talk.mp4").write_bytes(b"7777777")
        (self.inbox / "a.LRF").write_bytes(b"small")
        (self.inbox / "new.mp4").write_bytes(b"not scanned")
        (self.work / "catalog.json").write_text(json.dumps({"inbox": str(self.inbox), "clips": clips, "moments": []}))
        (self.work / "story.json").write_text('{"shots": [{"clip": "used.mp4", "in": 0, "out": 2}]}')

    def sort(self, move=False, undo=False, backup=None):
        return said(v.sort, types.SimpleNamespace(work=str(self.work), move=move, undo=undo, backup=backup))[1]

    def files(self, name):
        d = self.root / name / "party"
        return {p.name for p in d.iterdir()} if d.exists() else set()

    def test_a_moved_studio_still_finds_its_clips(self):
        new = self.root / "moved"
        new.mkdir()
        for d in ("1 Inbox", "9 Studio files"):
            (self.root / d).rename(new / d)
        inbox = v.load_catalog(new / "9 Studio files" / "party")[0]
        self.assertEqual(inbox, (new / "1 Inbox" / "party").resolve())
        self.assertTrue(v.find(inbox, "a.mp4").exists())

    def test_a_backup_in_the_same_synced_folder_does_not_count(self):
        inbox = self.root / "OneDrive - Home" / "Studio" / "1 Inbox" / "party"
        with self.assertRaisesRegex(SystemExit, "another disk"):
            v.second_copy(inbox, self.root / "OneDrive - Home" / "Backup")
        self.assertEqual(v.second_copy(inbox, self.root / "disk"), ([], 0))

    def test_listing_moves_nothing(self):
        before = self.files("1 Inbox")
        text = self.sort(False)
        self.assertEqual(self.files("1 Inbox"), before)
        self.assertIn("copy.mp4: exact copy of a.mp4", text)

    def test_only_clear_rubbish_is_set_aside_and_nothing_is_lost(self):
        total = len(self.files("1 Inbox"))
        self.sort(True)
        self.assertEqual(self.files("8 To delete"), {"copy.mp4", "black.mp4", "blur.mp4", "shaky.mp4"})
        self.assertEqual(self.files("7 Archive"), {"a.mp4", "a.LRF", "darkface.mp4", "used.mp4", "half.mp4", "talk.mp4"})
        self.assertEqual(self.files("1 Inbox"), {"new.mp4"})
        self.assertEqual(sum(len(self.files(d)) for d in ("1 Inbox", "7 Archive", "8 To delete")), total)
        self.assertEqual(v.find(self.inbox, "used.mp4").parent.parent.name, "7 Archive")

    def test_a_file_already_there_is_never_replaced(self):
        d = self.root / "7 Archive" / "party"
        d.mkdir(parents=True)
        (d / "a.mp4").write_bytes(b"older")
        self.assertIn("not moved", self.sort(True))
        self.assertEqual((d / "a.mp4").read_bytes(), b"older")
        self.assertTrue((self.inbox / "a.mp4").exists() and (self.inbox / "a.LRF").exists())


    def test_undo_brings_everything_back(self):
        before = self.files("1 Inbox")
        self.sort(True)
        (self.root / "8 To delete" / "party" / "black.mp4").unlink()                # emptied by the user
        text = self.sort(undo=True)
        self.assertIn("left alone: black.mp4", text)
        self.assertEqual(self.files("1 Inbox"), before - {"black.mp4"})
        self.sort(True)                                                             # and it can start again
        self.assertEqual(self.files("1 Inbox"), {"new.mp4"})

    def test_a_clip_and_its_small_files_move_together_or_not_at_all(self):
        real = v.os.rename

        def locked(s, t):
            if Path(s).name == "a.LRF":
                raise PermissionError(13, "in use")
            real(s, t)
        with unittest.mock.patch.object(v.os, "rename", locked):
            self.assertIn("not moved, in use: a.mp4", self.sort(True))
        self.assertTrue({"a.mp4", "a.LRF"} <= self.files("1 Inbox"))
        self.assertNotIn("a.mp4", [x[0] for x in v.moves(self.work)])

    def test_emptying_waits_for_30_days_and_a_second_copy(self):
        self.sort(True)
        copy = self.root / "backup"
        self.assertIn("backup: not there yet, or not the same: a.mp4", self.sort(backup=copy))
        shutil.copytree(self.root / "7 Archive", copy / "7 Archive")
        text = self.sort(backup=copy)
        self.assertIn("all 6 archived files are there", text)
        self.assertIn("wait until", text)
        log = self.work / "moves.json"
        log.write_text(json.dumps([[n, w, "2026-01-01"] for n, w, _ in json.loads(log.read_text())]))
        self.assertIn("empty it yourself", self.sort(backup=copy))
        self.assertIn("first check the backup", self.sort())
        (copy / "7 Archive" / "party" / "a.mp4").write_bytes(b"cut")
        self.assertIn("first check the backup", self.sort(backup=copy))

    def test_a_name_that_leads_outside_is_refused(self):
        for bad in ("../../x.mp4", "/x.mp4", "C:\\x.mp4", "a\\..\\..\\x.mp4"):
            (self.work / "catalog.json").write_text(json.dumps({"inbox": str(self.inbox), "clips": [clip(bad)], "moments": []}))
            with self.assertRaises(SystemExit):
                self.sort(True)


class Downloads(unittest.TestCase):
    def test_only_the_exact_file_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "src"
            src.write_bytes(b"right")
            with unittest.mock.patch.object(v, "HOME", Path(d)), unittest.mock.patch.dict(v.SHA256, {"f": v.fingerprint(src)}):
                v.fetch("f", src.as_uri())
                self.assertEqual((Path(d) / "f").read_bytes(), b"right")
                (Path(d) / "f").write_bytes(b"ri")                                  # damaged: fetched again
                src.write_bytes(b"wrong")
                with self.assertRaises(SystemExit):
                    v.fetch("f", src.as_uri())
                self.assertFalse((Path(d) / "f.part").exists())


class Story(unittest.TestCase):
    def story(self, text):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "story.json").write_text(text if isinstance(text, str) else json.dumps(text), "utf-8")
            return v.load_story(Path(d) / "story.json")

    def test_every_story_gets_its_own_number(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "story.json").write_text("first")
            self.assertEqual(list(v.stories(d)), [1])
            (Path(d) / "story.json").write_text("second")                           # saved again under the usual name
            self.assertEqual([f.read_text() for f in v.stories(d).values()], ["first", "second"])
            self.assertEqual(v.version(Path(d) / "story_2.json"), "_2")

    def test_changes_by_hand(self):
        st = {"title": "A", "title_on": 2, "music": {"file": "s", "at": 2.5}, "shots": [{"m": 1}, {"m": 2, "beats": 4}, {"m": 3, "beats": 2}]}
        shown = [{"clip": "a", "in": 0, "out": 2.5}, {"clip": "a", "in": 5, "out": 7}, {"clip": "a", "in": 9, "out": 10}]
        new = v.revise(st, shown, {"title": "B", "hook": "", "shots": [{"i": 0, "out": 3}, {"i": 2}, {"i": 1, "in": 5.5, "zoom": 1.2, "clip": "../x"}]})
        self.assertEqual(new["shots"], [{"m": 1, "in": 0, "out": 3}, {"m": 3, "beats": 2}, {"m": 2, "in": 5.5, "out": 7, "zoom": 1.2}])
        self.assertEqual((new["title"], new["title_on"], new["music"]["at"]), ("B", 3, 3))      # the title follows its shot, the song the opening
        self.assertEqual(st["shots"][1], {"m": 2, "beats": 4})

    def test_every_wrong_field_is_named(self):
        ok = {"clip": "a", "in": 0, "out": 3}
        for st, word in (({"shots": [{**ok, "speed": 0}]}, "shot 1: speed"), ({"shots": [{**ok, "zoom": "1.2"}]}, "zoom must be a number"),
                         ({"shots": [ok], "music": "song.mp3"}, "music must be"), ({"shots": [ok], "style": "film", "title": "x"}, "style must be one of"),
                         ({"shots": ["a"]}, "shot 1"), ({"shots": []}, "no shots"), ({"shots": {}}, "shots must be a list"),
                         ('{"shots": [{"m": 1, "gain": NaN}]}', "gain"), ({"shots": [ok], "sounds": [{**ok, "at": -1}]}, "sound 1: at")):
            with self.subTest(word), self.assertRaises(SystemExit) as e:
                self.story(st)
            self.assertIn(word, str(e.exception))
        for st, word in (({"shots": [{"clip": "a", "in": 0}]}, "out missing"), ({"shots": [ok], "title": "x", "title_on": 9}, "title_on"),
                         ({"shots": [ok], "sounds": [{**ok, "at": 5}]}, "after the end"), ({"shots": [ok], "music": {}}, "music file is missing")):
            with self.subTest(word), self.assertRaises(SystemExit) as e:
                v.check_story(self.story(st), {"a": clip()})
            self.assertIn(word, str(e.exception))

    def test_unknown_fields_are_dropped_and_named(self):
        st, out = said(self.story, {"fps": 1, "shots": [{"m": 1, "picture": 9}]})
        self.assertEqual(st, {"shots": [{"m": 1}]})
        self.assertIn("no field called picture", out)

    def test_story_written_by_any_ai(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "song.mp3").write_bytes(b"x")
            f = Path(d) / "story.json"
            f.write_text('\ufeffHere is the story:\n```json\n{"music": {"file": "song.mp3"}, "shots": [{"m": 1}]}\n```\n', "utf-8")
            st = v.load_story(f)
            self.assertEqual(st["shots"], [{"m": 1}])
            self.assertEqual(st["music"]["file"], str(Path(d) / "song.mp3"))
            f.write_text('{"shots": [', "utf-8")
            with self.assertRaises(SystemExit):
                v.load_story(f)


class Film(unittest.TestCase):
    """The real thing, on made-up clips."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = d = Path(cls.tmp.name)
        (d / "in").mkdir()
        for name, size, hz in (("DJI_20260601100000_A.MP4", "1280x720", 300), ("DJI_20260602100000_B.MP4", "1280x720", 400),
                               ("DJI_20260603100000_C.MP4", "720x1280", 500)):
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=25:d=12", "-f", "lavfi", "-i", f"sine={hz}:d=12",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                            "-metadata", "location=+45.0000+009.0000/", "-metadata", "make=Phone", "-movflags", "use_metadata_tags", str(d / "in" / name)], check=True)
        cls.true = np.arange(.3, 60, 60 / 108)                                 # a song at 108 beats a minute: thumps over a chord
        rate, rng = 44100, np.random.default_rng(1)
        t = np.arange(60 * rate) / rate
        x = .05 * sum(np.sin(2 * np.pi * f * t) for f in (220, 277, 330)) + .01 * rng.standard_normal(len(t))
        for k, b in enumerate(cls.true):
            i, n = int(b * rate), rate // 8
            x[i:i + n] += (.6 if k % 2 == 0 else .35) * (np.sin(2 * np.pi * 70 * t[:n]) * np.exp(-t[:n] * 30))[:len(x) - i]
        subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "-", str(d / "song.wav")],
                       input=x.astype(np.float32).tobytes(), check=True)
        cls.heard = []
        cls.real = v.speech
        v.speech = lambda p, s, l: (cls.heard.append(p.name), [(1, 3, "hello")])[1]
        scan = dict(inbox=str(d / "in"), work=str(d / "w"), lang="it", limit=40, overview=False)
        said(v.scan, types.SimpleNamespace(no_speech=True, **scan))
        said(v.scan, types.SimpleNamespace(no_speech=False, **scan))
        cls.first = len(cls.heard)

    @classmethod
    def tearDownClass(cls):
        v.speech = cls.real
        cls.tmp.cleanup()

    def film(self, out="w/f.mp4", **st):
        (self.dir / "s.json").write_text(json.dumps(st))
        out = self.dir / out
        _, text = said(v.render, types.SimpleNamespace(work=str(self.dir / "w"), story=str(self.dir / "s.json"), out=str(out), preview=True))
        return out, v.probe(out), text

    def test_speech_is_heard_after_a_scan_without_it(self):
        self.assertEqual(self.first, 3)

    def test_beats_are_found(self):
        got = np.array(v.beats(self.dir / "song.wav", 0, 50))
        self.assertAlmostEqual(60 * (len(got) - 1) / (got[-1] - got[0]), 108, delta=1)
        off = [min(abs(self.true - g)) for g in got]
        self.assertLess(np.median(off), .03)

    def test_plain_film_fades_its_title_on_a_short_shot(self):
        out, info, text = self.film(title="Autumn", shots=[{"clip": "DJI_20260601100000_A.MP4", "in": 4, "out": 7},
                                                         {"clip": "DJI_20260602100000_B.MP4", "in": 4, "out": 7, "into": "dissolve"}])
        self.assertIn("length as planned", text)
        self.assertEqual((info["w"], info["h"]), (1280, 720))
        tags = lambda p: subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", p], capture_output=True, text=True).stdout
        self.assertIn("+45.0000", tags(self.dir / "in" / "DJI_20260601100000_A.MP4"))
        self.assertNotIn("+45.0000", tags(out))                                 # a shared film never says where it was filmed
        self.assertNotIn("Phone", tags(out))
        self.assertIn("2026-06-01", tags(out))
        self.assertEqual(list((self.dir / "w").glob("making_*")), [])
        white = [(v.grab(out, info, t, 1280)[300:420, 480:800].min(2) > 245).sum() for t in (1.4, 2.96)]
        self.assertGreater(white[0], white[1] + 300)

    def test_the_page_saves_a_new_version_and_names_mistakes(self):
        import urllib.error, urllib.request
        work, answers, page_user = self.dir / "w", [], []
        (work / "story_1.json").write_text(json.dumps({"shots": [{"clip": "DJI_20260601100000_A.MP4", "in": 4, "out": 7},
                                                                  {"clip": "DJI_20260602100000_B.MP4", "in": 4, "out": 7}]}))

        def user(url):
            def post(what, edits):
                try:
                    with urllib.request.urlopen(url + what, json.dumps(edits).encode(), timeout=20) as r:
                        return r.status, r.read().decode()
                except urllib.error.HTTPError as e:
                    return e.code, e.read().decode()

            def visit():
                answers.append(urllib.request.urlopen(url).read().decode())
                answers.append(urllib.request.urlopen(url + "1").read())
                try:
                    urllib.request.urlopen(url.rsplit("/", 2)[0] + "/")             # without the key
                except urllib.error.HTTPError as e:
                    answers.append(e.code)
                answers.append(post("save", {"shots": [{"i": 9}]}))
                answers.append(post("save", {"shots": [{"i": 1}, {"i": 0}]}))
                answers.append(post("save", {"shots": [{"i": 0, "straighten": 2.5}, {"i": 1, "out": 6}]}))
            page_user.append(threading.Thread(target=visit))
            page_user[0].start()
        with unittest.mock.patch.object(v.webbrowser, "open", user):
            new, _ = said(v.edit, types.SimpleNamespace(story=work / "story_1.json", work=work))
        page_user[0].join(20)
        page, video, closed, odd, back, good = answers
        self.assertIn("DJI_20260602100000_B.MP4", page)
        self.assertNotIn("__DATA__", page)
        self.assertEqual(video[4:8], b"ftyp")
        self.assertEqual((closed, odd[0], back[0], good), (404, 400, 422, (200, "story 2")))
        self.assertIn("goes back 1 day", back[1])
        self.assertEqual(new.name, "story_2.json")
        self.assertEqual(json.loads(new.read_text())["shots"][1]["out"], 6)
        self.assertFalse((work / "draft.json").exists())

    def test_a_straightened_shot_has_no_empty_corners(self):
        out, info, _ = self.film(shots=[{"clip": "DJI_20260601100000_A.MP4", "in": 4, "out": 6, "straighten": 8},
                                        {"clip": "DJI_20260603100000_C.MP4", "in": 4, "out": 6, "straighten": -8, "fill": True}])
        for t in (1, 3):
            im = v.grab(out, info, t, 1280)
            for corner in (im[:12, :12], im[:12, -12:], im[-12:, :12], im[-12:, -12:]):
                self.assertGreater(corner.max(), 60)

    def test_a_film_never_replaces_a_clip_or_a_film(self):
        shots = [{"clip": "DJI_20260601100000_A.MP4", "in": 4, "out": 7}]
        (self.dir / "old.mp4").write_bytes(b"film")
        before = (self.dir / "in" / "DJI_20260602100000_B.MP4").read_bytes()
        for out in ("in/DJI_20260602100000_B.MP4", "in/new.mp4", "old.mp4", "w/shortlist.md"):
            with self.subTest(out), self.assertRaises(SystemExit):
                self.film(out, shots=shots)
        self.assertEqual((self.dir / "in" / "DJI_20260602100000_B.MP4").read_bytes(), before)
        self.assertEqual((self.dir / "old.mp4").read_bytes(), b"film")

    def test_double_click_from_scan_to_film(self):
        d = self.dir / "studio"
        (d / "1 Inbox" / "party").mkdir(parents=True)
        (d / "1 Inbox" / "party" / "DJI_20260601100000_A.MP4").write_bytes((self.dir / "in" / "DJI_20260601100000_A.MP4").read_bytes())
        with unittest.mock.patch("builtins.input", side_effect=["1"]):
            _, text = said(v.go, types.SimpleNamespace(studio=str(d)))
        self.assertIn("Muse", text)
        (d / "9 Studio files" / "party" / "story.json").write_text('{"title": "Party: 1", "shots": [{"m": 1}]}')
        with unittest.mock.patch("builtins.input", side_effect=["", "", "f", "n", "1", "n", "2", "f", "n"]):
            said(v.go, types.SimpleNamespace(studio=str(d)))
            (d / "9 Studio files" / "party" / "story.json").write_text('{"note": "same again", "title": "Party: 1", "shots": [{"m": 1}]}')
            _, text = said(v.go, types.SimpleNamespace(studio=str(d)))
        self.assertIn("1 shots  same again", text)                                  # versions are chosen by their note
        self.assertEqual(len(list((d / "2 Films").glob("*Party 1*.mp4"))), 2)       # the second never replaces the first
        kept = json.loads(next((d / "9 Studio files" / "party").glob("film *.json")).read_text("utf-8"))
        self.assertEqual(kept["shots"][0]["clip"], "DJI_20260601100000_A.MP4")      # the film can be made again without the shortlist
        self.assertNotIn("m", kept["shots"][0])
        work = str(d / "9 Studio files" / "party")
        said(v.sort, types.SimpleNamespace(work=work, move=True, undo=False, backup=None))                   # clips put away: the film can still be made, and scanned
        said(v.scan, types.SimpleNamespace(inbox=str(d / "1 Inbox" / "party"), work=work, lang="it", no_speech=False, limit=40, overview=False))
        _, text = said(v.render, types.SimpleNamespace(work=work, story=work + "/story_1.json", out=str(d / "again.mp4"), preview=True))
        self.assertIn("length as planned", text)

    def test_cinema_film(self):
        out, info, text = self.film(style="cinema", format="vertical", hook="An ordinary day", title="Test",
                                    music={"file": str(self.dir / "song.wav"), "at": 4},
                                    shots=[{"clip": "DJI_20260601100000_A.MP4", "in": 4, "out": 8, "push": 1.06, "fill": True, "x": .4},
                                           {"clip": "DJI_20260602100000_B.MP4", "in": 4, "out": 8, "beats": 6},
                                           {"clip": "DJI_20260603100000_C.MP4", "in": 4, "out": 9, "speed": .9}])
        self.assertIn("length as planned", text)
        self.assertIn("108 beats", text)
        opening = v.audio(out, info["a"], 3, 2, af="lowpass=f=90")[:, 0]        # the thump of the first beat falls on the first cut
        level = [np.abs(opening[int(t * v.RATE):int((t + .1) * v.RATE)]).max() for t in (.8, 1, 1.25)]
        self.assertGreater(level[1], 3 * max(level[0], level[2]))
        self.assertEqual((info["w"], info["h"]), (720, 1280))
        tail = v.audio(out, info["a"], info["seconds"] - 4, 2)
        spectrum = np.abs(np.fft.rfft(tail[:, 0]))
        hz = np.fft.rfftfreq(len(tail), 1 / v.RATE)
        near = lambda f: spectrum[abs(hz - f) < 4].max()
        self.assertGreater(near(500), 5 * near(450))                           # the slowed shot has its sound, at its own pitch


if __name__ == "__main__":
    unittest.main()
