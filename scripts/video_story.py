#!/usr/bin/env python3
"""video_story.py - turn a folder of family clips into one short film.

  setup                              one-time: Python packages and the speech model (needs ffmpeg)
  scan   INBOX --work W [--lang it]  read every clip and shortlist its best moments, numbered
  look   STRETCH... --work W         closer look: moment numbers (12 15) or CLIP@START-END, one strip
  render STORY.json --work W --out F [--preview]
                                     build the film described by STORY.json and check it
  sort   --work W [--move | --undo] [--backup B]
                                     list which clips to archive and which are clearly rubbish; --move puts them there,
                                     --undo brings them back, --backup checks the archive against its second copy
  group  STUDIO [--by event|day|month] [--move]
                                     put loose clips of "1 Inbox" in one folder per event; without --move it only proposes
  edit   STORY.json --work W         a page to trim, reorder and reframe by hand; saving makes the next story_N.json
  go     STUDIO                      the same steps with questions, for a double click

Runs on Linux, macOS and Windows. The user's clips are never changed or deleted. `group --move` puts them in
folders inside "1 Inbox", `sort --move` takes them to "7 Archive" or "8 To delete"; the user empties the last one.
"""
import argparse, contextlib, copy, datetime as dt, hashlib, http.server, io, json, math, os, re, secrets, shutil, subprocess, sys, tarfile, tempfile, threading, urllib.request, webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PureWindowsPath

HOME = Path(os.environ.get("VIDEO_STORY_HOME", Path.home() / ".video-story"))
MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
FACES = "https://raw.githubusercontent.com/ShiqiYu/libfacedetection.train/3e238d4f3653cfcc0e17ec8f744146a845967a00/onnx/yunet_n_640_640.onnx"
MODEL = "sherpa-onnx-whisper-turbo"
SHA256 = {                        # the exact files this version was tested with
    "silero_vad.onnx": "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
    "faces.onnx": "25a606a145a5b6d7271ae138fbd00eba91dad8b83222ae3f2c7ecd0f4a7b0e31",
    f"{MODEL}/turbo-encoder.int8.onnx": "b02dcdf54f348741e93fe732b67d933c8dcb6735655f710640143081db38878b",
    f"{MODEL}/turbo-decoder.int8.onnx": "20accd02388482eb3a46bd615631adfdc85e1eb2c7db9ea3f02a40ffe6b81547",
    f"{MODEL}/turbo-tokens.txt": "b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126"}
# tried together; change them together and run the tests again
PACKAGES = ["numpy==2.6.0", "opencv-python-headless==5.1.0.95", "pillow==13.0.0", "sherpa-onnx==2.0.4"]
EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mts", ".mkv"}
RATE = 48000
BEFORE, AFTER = .35, .2          # seconds of air kept around each sentence: the first word is easily lost
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")


# ---------------------------------------------------------------- helpers

def run(cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, **kw)
    if r.returncode:
        sys.exit(f"{cmd[0]} failed:\n{r.stderr.decode(errors='replace')[-1500:]}")
    return r


def ffmpeg(*args, **kw):
    return run(["ffmpeg", "-hide_banner", "-nostdin", "-y", *args], **kw)


def clock(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def when(path, tags):
    """Local time the clip was filmed. DJI writes it in the file name, iPhones in a tag with the zone."""
    m = re.search(r"DJI_(\d{14})", path.name)
    if m:
        return dt.datetime.strptime(m[1], "%Y%m%d%H%M%S"), "file name"
    s = tags.get("com.apple.quicktime.creationdate")
    if s:
        return dt.datetime.fromisoformat(s).replace(tzinfo=None), "phone clock"
    s = tags.get("creation_time")
    if s:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().replace(tzinfo=None), "UTC tag"
    return dt.datetime.fromtimestamp(path.stat().st_mtime), "file date (unreliable)"


def probe(path):
    j = json.loads(run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path]).stdout)
    vids = [s for s in j["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")]
    if not vids:
        raise ValueError("no picture")
    v = vids[0]
    # iPhones add a second, spatial track that ffmpeg may not decode: take the first one it knows
    aud = [s for s in j["streams"] if s["codec_type"] == "audio" and s.get("codec_name") not in (None, "unknown")]
    rot = next((abs(int(d["rotation"])) for d in v.get("side_data_list", []) if "rotation" in d), 0)
    w, h = v["width"], v["height"]
    if rot % 180 == 90:
        w, h = h, w
    n, d = map(int, v["avg_frame_rate"].split("/"))
    date, source = when(path, j["format"].get("tags", {}))
    return {"seconds": round(float(j["format"]["duration"]), 2), "w": w, "h": h, "fps": round(n / d, 2) if d else 25,
            "transfer": v.get("color_transfer", ""), "v": v["index"], "a": aud[0]["index"] if aud else None,
            "date": date.isoformat(timespec="seconds"), "date_from": source, "mb": round(path.stat().st_size / 1e6),
            "bytes": path.stat().st_size}


def to_sdr(info):
    """iPhone HDR (HLG or PQ) to ordinary colour. Untouched, HDR looks grey and washed out."""
    if info["transfer"] not in ("arib-std-b67", "smpte2084"):
        return []
    return ["zscale=t=linear:npl=203", "format=gbrpf32le", "zscale=p=bt709", "tonemap=mobius:desat=0",
            "zscale=t=bt709:m=bt709:r=tv", "format=yuv420p"]


def grab(path, info, t, width):
    """One frame as an RGB array."""
    import cv2, numpy as np
    vf = ",".join([f"scale={width}:-2", *to_sdr(info)])
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(path), "-map", f"0:{info['v']}",
                        "-frames:v", "1", "-vf", vf, "-f", "image2pipe", "-c:v", "bmp", "-"], capture_output=True)
    if not r.stdout:
        return None
    return cv2.cvtColor(cv2.imdecode(np.frombuffer(r.stdout, np.uint8), 1), cv2.COLOR_BGR2RGB)


def audio(path, stream, start=0, seconds=None, rate=RATE, channels=2, af=None):
    import numpy as np
    if stream is None:
        return np.zeros((0, channels), np.float32)
    cut = ["-t", f"{seconds:.3f}"] if seconds else []
    r = ffmpeg("-v", "error", "-ss", f"{start:.3f}", *cut, "-i", path, "-map", f"0:{stream}",
               *(["-af", af] if af else []), "-ac", channels, "-ar", rate, "-f", "f32le", "-")
    return np.frombuffer(r.stdout, np.float32).reshape(-1, channels)


def font(size, bold=False):
    from PIL import ImageFont
    for name in (["georgiab.ttf", "DejaVuSans-Bold.ttf"] if bold else
                 ["georgia.ttf", "Georgia.ttf", "LiberationSerif-Regular.ttf", "DejaVuSerif.ttf"]):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def tile(cells, cols, cw, path, gap=4):
    """Contact sheet. cells: (image or None, label); a None image starts a new row headed by its label."""
    from PIL import Image, ImageDraw
    rows, row = [], []
    for img, label in cells:
        if img is None:
            if row:
                rows.append(row)
            rows.append(label); row = []
        else:
            if len(row) == cols:
                rows.append(row); row = []
            row.append((img, label))
    if row:
        rows.append(row)
    hs = [26 if isinstance(r, str) else max(im.shape[0] for im, _ in r) + gap for r in rows]
    sheet = Image.new("RGB", (cols * (cw + gap), sum(hs)), (24, 24, 24))
    d, y = ImageDraw.Draw(sheet), 0
    for r, h in zip(rows, hs):
        if isinstance(r, str):
            d.text((6, y + 4), r, font=font(16, True), fill=(255, 255, 255))
        else:
            for i, (im, label) in enumerate(r):
                x = i * (cw + gap)
                sheet.paste(Image.fromarray(im), (x + (cw - im.shape[1]) // 2, y))
                w = d.textlength(label, font=font(15, True))
                d.rectangle((x, y, x + w + 10, y + 21), fill=(0, 0, 0))
                d.text((x + 5, y + 2), label, font=font(15, True), fill=(255, 255, 0))
        y += h
    sheet.save(path, quality=85)


# ---------------------------------------------------------------- setup

def fingerprint(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def genuine(path, name):
    return path.exists() and fingerprint(path) == SHA256[name]


def keep(path, name):
    """A download takes its place only when it is complete and exactly the file this version was tested with."""
    if not genuine(path, name):
        path.unlink(missing_ok=True)
        sys.exit(f"{name} is not the expected file: the download was cut short or the file has changed. Run setup again.")
    os.replace(path, HOME / name)


def fetch(name, url):
    if not genuine(HOME / name, name):
        part = HOME / (name + ".part")
        urllib.request.urlretrieve(url, part)
        keep(part, name)


def setup(_):
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            sys.exit(f"{tool} is missing. Windows: winget install Gyan.FFmpeg   macOS: brew install ffmpeg   Linux: apt-get install ffmpeg")
    have = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    for f in ("zscale", "tonemap", "vidstabdetect"):
        if f" {f} " not in have:
            print(f"warning: this ffmpeg has no {f} filter (needed for {'steady shots' if 'vid' in f else 'iPhone HDR clips'})")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *PACKAGES], check=True)
    HOME.mkdir(parents=True, exist_ok=True)
    fetch("silero_vad.onnx", MODEL_URL + "silero_vad.onnx")
    fetch("faces.onnx", FACES)
    speech_files = [n for n in SHA256 if n.startswith(MODEL)]
    if not all(genuine(HOME / n, n) for n in speech_files):
        print("downloading the speech model (560 MB, once)")
        with tempfile.TemporaryDirectory(dir=HOME) as tmp:
            arc = Path(tmp) / "model.tar.bz2"
            urllib.request.urlretrieve(f"{MODEL_URL}{MODEL}.tar.bz2", arc)
            with tarfile.open(arc) as t:
                t.extractall(tmp, members=[m for m in t.getmembers() if m.name in speech_files], filter="data")
            (HOME / MODEL).mkdir(exist_ok=True)
            for n in speech_files:
                keep(Path(tmp) / n, n)
    print("ready")


# ---------------------------------------------------------------- scan

def speech(path, stream, lang):
    """[(start, end, text)] - what is said, by voice activity then Whisper, all on this machine."""
    import numpy as np, sherpa_onnx
    pcm = audio(path, stream, rate=16000, channels=1)[:, 0]
    if len(pcm) < 8000:
        return []
    m = HOME / MODEL
    if not hasattr(speech, "rec"):
        speech.rec = sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=str(m / "turbo-encoder.int8.onnx"), decoder=str(m / "turbo-decoder.int8.onnx"),
            tokens=str(m / "turbo-tokens.txt"), language=lang, task="transcribe", num_threads=os.cpu_count() or 4)
    c = sherpa_onnx.VadModelConfig()
    c.silero_vad.model = str(HOME / "silero_vad.onnx")
    c.silero_vad.min_silence_duration = 0.4
    c.silero_vad.max_speech_duration = 20
    c.sample_rate = 16000
    vad = sherpa_onnx.VoiceActivityDetector(c, buffer_size_in_seconds=60)
    out = []

    def drain():
        while not vad.empty():
            seg = vad.front
            a0, b0 = max(0, seg.start - int(BEFORE * 16000)), seg.start + len(seg.samples) + int(AFTER * 16000)
            start, samples = a0 / 16000, pcm[a0:b0]
            vad.pop()
            s = speech.rec.create_stream()
            s.accept_waveform(16000, samples)
            speech.rec.decode_stream(s)
            if s.result.text.strip():
                out.append((round(start, 2), round(start + len(samples) / 16000, 2), s.result.text.strip()))
    for i in range(0, len(pcm) - 511, 512):
        vad.accept_waveform(pcm[i:i + 512])
        drain()
    vad.flush()
    drain()
    return out


def loud_moments(path, stream):
    """Times where the sound jumps well above the clip's usual level: laughs, toasts, squeals - or a bump."""
    import numpy as np
    pcm = audio(path, stream, rate=8000, channels=1)[:, 0]
    n = len(pcm) // 4000
    if n < 4:
        return []
    db = 20 * np.log10(np.sqrt((pcm[:n * 4000].reshape(n, 4000) ** 2).mean(1)) + 1e-6)
    hot = [i for i in range(n) if db[i] > np.median(db) + 10 and db[i] > -40]
    return [round(i / 2, 1) for k, i in enumerate(hot) if k == 0 or i - hot[k - 1] > 2][:12]


def measure(path, info):
    """Per half second: shake, sharpness, light, faces, and a tiny fingerprint of the picture. No AI but a small face finder."""
    import cv2, numpy as np
    k = 640 / max(info["w"], info["h"])
    w, h = round(info["w"] * k / 2) * 2, round(info["h"] * k / 2) * 2
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-hwaccel", "auto", "-i", str(path), "-map", f"0:{info['v']}", "-vf",
           f"fps=12,scale={w}:{h}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    finder = None
    if (HOME / "faces.onnx").exists():
        finder = cv2.FaceDetectorYN.create(str(HOME / "faces.onnx"), "", (w, h), .7)
    sw, sh = w // 2, h // 2
    win = cv2.createHanningWindow((sw, sh), cv2.CV_32F)
    steps, rows, last, n = [], [], None, 0
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as pr:
        while len(buf := pr.stdout.read(w * h * 3)) == w * h * 3:
            f = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(g, (sw, sh), interpolation=cv2.INTER_AREA).astype(np.float32)
            steps.append((0, 0) if last is None else cv2.phaseCorrelate(last, small, win)[0])
            last = small
            if n % 6 == 3:
                faces = finder.detect(f)[1] if finder and n % 12 == 3 else None
                size = max((b[3] / h for b in faces), default=0) if faces is not None else 0
                main = [b for b in faces if b[3] / h >= size / 2] if faces is not None else []      # not the people far behind
                t = cv2.resize(g, (9, 8), interpolation=cv2.INTER_AREA)
                rows.append({"sharp": float(cv2.Laplacian(g, cv2.CV_32F).var()), "light": float(g.mean()),
                             "faces": 0 if faces is None else len(faces), "face": round(float(size), 2),
                             "at": [round(float(min(b[0] for b in main)) / w, 3), round(float(max(b[0] + b[2] for b in main)) / w, 3)] if main else None,
                             "print": int("".join("1" if b else "0" for b in (t[:, 1:] > t[:, :-1]).ravel()), 2)})
            n += 1
    if not rows:
        return []
    pos = np.cumsum(np.array(steps, float), 0) * 100 / sw
    k5 = np.ones(5) / 5
    off = np.stack([pos[:, i] - np.convolve(np.pad(pos[:, i], 2, "edge"), k5, "valid") for i in (0, 1)], 1)
    off = np.sqrt((off ** 2).sum(1))
    for i, x in enumerate(rows):
        x["shake"] = round(float(np.sqrt((off[i * 6:i * 6 + 6] ** 2).mean())), 2)
        x["sharp"], x["light"] = round(x["sharp"], 1), round(x["light"], 1)
    return rows


def shortlist(clips, limit):
    """The best few seconds of every clip. Every clip keeps at least one, flagged if weak: nothing vanishes silently."""
    import numpy as np
    typical = float(np.median([x["sharp"] for c in clips for x in c["track"]] or [1])) or 1
    found = []
    for c in clips:
        tr, end = c["track"], c["seconds"]
        if not tr:
            continue
        size = min(8, len(tr))                                          # 4 seconds, in half-second steps
        options = []
        for i in range(len(tr) - size + 1):
            w = tr[i:i + size]
            t0, t1 = i / 2, min(end, (i + size) / 2)
            shake, light = float(np.mean([x["shake"] for x in w])), float(np.mean([x["light"] for x in w]))
            sharp = float(np.median([x["sharp"] for x in w])) / typical
            faces, face = max(x["faces"] for x in w), max(x["face"] for x in w)
            said = sum(max(0, min(t1, e) - max(t0, b)) for b, e, _ in c["speech"])
            score = (min(1.5, sharp) - 1.5 * min(1.5, shake) - (1.5 if light < 25 else .5 if light < 45 else 0)
                     + (.8 + min(.6, 2 * face) if faces else 0) + min(1, said / 3) + (.5 if any(t0 <= x < t1 for x in c["loud"]) else 0)
                     - (.4 if end > 6 and (t0 < .5 or t1 > end - .5) else 0))   # the wobble of pressing the button
            flags = [f for f, on in (("dark", light < 30), ("shaky", shake > .7), ("soft", sharp < .3)) if on]
            quiet = not said and not any(t0 - 1 <= x < t1 for x in c["loud"])
            options.append({"clip": c["clip"], "quiet": quiet, "in": t0, "out": t1, "score": round(score, 2), "faces": faces, "flags": flags,
                            "steady": .25 < shake, "voice": said > 1, "print": w[size // 2]["print"], "date": c["date"]})
        keep = []
        options.sort(key=lambda o: -o["score"])
        apart = lambda o, others: all(o["out"] + 3 <= k["in"] or k["out"] + 3 <= o["in"] for k in others)
        for o in options:
            if len(keep) == min(6, 1 + int(end // 25)):
                break
            if apart(o, keep) and not (keep and o["flags"]):
                keep.append(o)
        if len(keep) > 1 and not any(o["quiet"] for o in keep):         # voices and noise score high: save a place for a silent look
            calm = next((o for o in options if o["quiet"] and not o["flags"] and apart(o, keep[:-1])), None)
            if calm:
                keep[-1] = calm
        keep.sort(key=lambda o: o["in"])
        for k, o in enumerate(keep):                                    # do not cut a sentence that starts or ends nearby
            t0, t1 = o["in"], o["out"]                                  # only sentences that touch the moment itself, or talk would chain on and on
            lo, hi = keep[k - 1]["out"] if k else 0, keep[k + 1]["in"] if k + 1 < len(keep) else end
            for b, e, _ in c["speech"]:
                if e - AFTER > t0 and b + BEFORE < t1 and e - b < 12:
                    o["in"] = min(o["in"], max(b, lo))
                    o["out"] = max(o["out"], min(e, hi))
            o["in"], o["out"] = round(o["in"], 2), round(o["out"], 2)
            o["said"] = " ".join(t for b, e, t in c["speech"] if e > o["in"] and b < o["out"])
        found += keep
    found.sort(key=lambda o: (not o["quiet"], -o["score"]))
    chosen, twins = [], []
    for o in found:
        twin = next((k for k in chosen if not o["said"] and k["clip"] != o["clip"] and (k["print"] ^ o["print"]).bit_count() <= 5
                     and abs((dt.datetime.fromisoformat(k["date"]) - dt.datetime.fromisoformat(o["date"])).total_seconds()) < 600), None)
        if twin:
            twins.append((o["clip"], twin["clip"]))
        else:
            chosen.append(o)
    best = {}
    for o in chosen:
        if o["clip"] not in best or o["score"] > best[o["clip"]]["score"]:
            best[o["clip"]] = o
    rest = [o for o in chosen if o is not best[o["clip"]]]              # quiet ones first, then by score
    chosen = [*best.values(), *rest[:max(0, limit - len(best))]]
    chosen.sort(key=lambda o: (o["date"], o["in"]))
    return chosen, twins


def number(moments, before):
    """A moment keeps its number for good, so an old story.json still means the same pictures after a new scan."""
    for i, m in enumerate(before, 1):
        m.setdefault("n", i)
    known = {(m["clip"], m["in"], m["out"]): m["n"] for m in before}
    last = max(known.values(), default=0)
    for m in moments:
        m["n"] = known.get((m["clip"], m["in"], m["out"]))
        if not m["n"]:
            last += 1
            m["n"] = last
    now = {m["n"] for m in moments}
    return [m for m in before if m["n"] not in now]


def scan(a):
    inbox, work = Path(a.inbox), Path(a.work)
    (work / "sheets").mkdir(parents=True, exist_ok=True)
    cat = work / "catalog.json"
    before = json.loads(cat.read_text("utf-8")) if cat.exists() else {"clips": [], "moments": []}
    old = {c["clip"]: c for c in before["clips"]}
    files = {}                                              # clips already archived still belong to the event
    for base in places(inbox.resolve())[:2]:
        for p in sorted(base.rglob("*")) if base.exists() else []:
            if p.suffix.lower() in EXTS and not p.name.startswith("."):
                files.setdefault(p.relative_to(base).as_posix(), p)
    clips, bad = [], []
    for rel, p in sorted(files.items()):
        try:
            info = {"clip": rel, **probe(p)}
        except (SystemExit, ValueError, KeyError) as e:
            bad.append(f"{rel}: {str(e).splitlines()[-1]}")
            continue
        # DJI writes a small .LRF copy beside each clip: same film, far quicker to read
        light = next((q for q in (p.with_suffix(".LRF"), p.with_suffix(".lrf")) if q.exists()), None)
        prev = old.get(rel)
        if prev and (prev["seconds"], prev.get("bytes", info["bytes"])) != (info["seconds"], info["bytes"]):
            prev = None
        info = {**(prev or {}), **info}
        if "loud" not in info:
            info["loud"] = loud_moments(p, info["a"])
        if "track" not in info or any(x["faces"] and "at" not in x for x in info["track"]):
            info["track"] = measure(light or p, probe(light) if light else info)
        heard = info.get("heard", bool(info.get("speech"))) and info.get("lang") == a.lang
        if not heard and not a.no_speech:
            info["speech"], info["lang"], info["heard"] = speech(p, info["a"], a.lang), a.lang, True
        info.setdefault("speech", [])
        info["_src"], info["_light"] = p, light
        clips.append(info)
        print(f"  {rel}  {clock(info['seconds'])}", flush=True)
    clips.sort(key=lambda c: c["date"])

    moments, twins = shortlist(clips, a.limit or max(40, round(1.5 * len(clips))))   # room for second moments however many clips there are
    retired = number(moments, before["moments"])
    src = {c["clip"]: (c["_light"] or c["_src"], probe(c["_light"]) if c["_light"] else c) for c in clips}
    for f in (work / "sheets").glob("*.jpg"):
        f.unlink()
    shots = []
    for m in moments:
        d = m["out"] - m["in"]
        spots = (.1, .37, .63, .9) if len(moments) <= 40 else (.2, .75)      # four frames show who leaves the picture; a big event stays readable
        shots += [(*src[m["clip"]], m["in"] + d * k, str(m["n"]) if k == spots[0] else clock(m["in"] + d * k)) for k in spots]
    sheets(shots, work / "sheets" / "shortlist", 40)
    if a.overview:
        shots = []
        for i, c in enumerate(clips, 1):
            n = max(3, min(48, math.ceil(c["seconds"] / 4)))
            shots += [(*src[c["clip"]], (k + .5) * c["seconds"] / n, f"c{i} {clock((k + .5) * c['seconds'] / n)}") for k in range(n)]
        sheets(shots, work / "sheets" / "overview", 64)

    public = [{k: v for k, v in c.items() if k[0] != "_"} for c in clips]
    cat.write_text(json.dumps({"inbox": str(inbox.resolve()), "clips": public, "moments": moments + retired}, ensure_ascii=False), "utf-8")
    place = {c["clip"]: i for i, c in enumerate(clips, 1)}
    md = ["CLIPS"]
    for i, c in enumerate(clips, 1):
        notes = ["vertical"] if c["h"] > c["w"] else []
        notes += ["no sound"] if c["a"] is None else []
        notes += ["date unreliable"] if "unreliable" in c["date_from"] else []
        md.append(" | ".join([f"{i} {c['clip']}", c["date"][5:16].replace("T", " "), f"{c['seconds']:.0f}s", *notes]))
    md += ["", "MOMENTS (number | clip | seconds | notes | what is said)"]
    for m in moments:
        notes = [f"{m['faces']} face{'s' * (m['faces'] > 1)}"] if m["faces"] else []
        notes += ["quiet"] if m["quiet"] else []
        md.append(" | ".join([str(m["n"]), str(place[m["clip"]]), f"{m['in']:g}-{m['out']:g}", ", ".join(notes + m["flags"]) or "-", m["said"]]).rstrip(" |"))
    md += [f"left out: {x} is nearly the same as {y}" for x, y in twins]
    (work / "shortlist.md").write_text("\n".join(md), "utf-8")
    (work / "words.md").write_text("\n".join(f"{place[c['clip']]} [{b:.1f}-{e:.1f}] {t}" for c in clips for b, e, t in c["speech"]), "utf-8")
    print(f"{len(clips)} clips, {clock(sum(c['seconds'] for c in clips))} in all -> {len(moments)} moments in {work / 'shortlist.md'}")
    for b in bad:
        print("could not read:", b)


# ---------------------------------------------------------------- layers: 1 Inbox -> 7 Archive, 8 To delete

def loose(studio):
    return sorted(p for p in (Path(studio) / "1 Inbox").iterdir() if p.is_file() and p.suffix.lower() in EXTS and not p.name.startswith("."))


def group(a):
    """Loose clips by date: days in a row are one event, a day without clips starts the next. A party after midnight is the same day."""
    def read(p):
        try:
            i = probe(p)
            return p, (dt.datetime.fromisoformat(i["date"]) - dt.timedelta(hours=5)).date(), i
        except (SystemExit, ValueError, KeyError):
            return p, None, None
    with ThreadPoolExecutor(4) as ex:
        found = list(ex.map(read, loose(a.studio)))
    groups, last = [], None
    for p, day, info in sorted((f for f in found if f[1]), key=lambda f: f[2]["date"]):
        new = last is None or (day.strftime("%Y-%m") != last.strftime("%Y-%m") if a.by == "month" else (day - last).days > (a.by == "event"))
        if new:
            groups.append([])
        groups[-1].append((p, day, info))
        last = day
    for g in groups:
        first, end = g[0][1], g[-1][1]
        name = first.strftime("%Y-%m") if a.by == "month" else str(first) + (f" to {end}" if end != first else "")
        odd = sum("unreliable" in i["date_from"] for _, _, i in g)
        print(f"  {name}: {len(g)} clips, {clock(sum(i['seconds'] for _, _, i in g))}" + (f", {odd} with an unreliable date" if odd else ""))
        for p, _, _ in g if a.move else []:
            why = move([(q, p.parent / name / q.name) for q in companions(p)])
            if why:
                print(f"    not moved, {why}: {p.name}")
    for p, day, _ in found:
        if not day:
            print(f"  could not read, left where it is: {p.name}")
    print("Each group is now a folder in '1 Inbox'. You can rename it." if a.move else "nothing moved yet")


ARCHIVE, RUBBISH = "7 Archive", "8 To delete"
GRACE = 30                        # days a clip waits in "8 To delete" before the user may empty it


def layer(inbox, name):
    """The event's folder in another layer, or None when the clips are not in a Video Studio folder."""
    return inbox.parents[1] / name / inbox.name if inbox.parent.name == "1 Inbox" else None


def places(inbox):
    return [p for p in (inbox, layer(inbox, ARCHIVE), layer(inbox, RUBBISH)) if p]


def inside(name):
    """Clip names come from files an AI or a person may have edited: one that leads out of the event's folder is refused."""
    p = PureWindowsPath(name)
    if p.drive or p.root or ".." in p.parts:
        sys.exit(f"{name} is outside the event's folder")
    return name


def find(inbox, clip):
    """A clip keeps its name when it changes layer, so an old story can always be rendered again."""
    for p in places(inbox):
        if (p / clip).exists():
            return p / clip
    sys.exit(f"{clip} is not on this computer. If it is only in the backup, copy it back to {layer(inbox, ARCHIVE) or inbox}")


def rubbish(clips, paths, used):
    """{clip: reason} for what is clearly worthless from start to end. A face, a word or a place in a story always saves a clip."""
    import numpy as np
    out, seen = {}, {}
    sizes = [c["bytes"] for c in clips]
    for c in sorted(clips, key=lambda c: c["clip"] not in used):            # of two copies, keep the one in the film
        if sizes.count(c["bytes"]) > 1:
            same = fingerprint(paths[c["clip"]])
            if same in seen and c["clip"] not in used:
                out[c["clip"]] = f"exact copy of {seen[same]}"
                continue
            seen.setdefault(same, c["clip"])
    typical = float(np.median([x["sharp"] for c in clips for x in c["track"]] or [1])) or 1
    for c in clips:
        tr = c["track"]
        if c["clip"] in out or c["clip"] in used or not c.get("heard") or c["speech"] or not tr or any(x["faces"] for x in tr):
            continue
        why = ("black from start to end" if max(x["light"] for x in tr) < 10 else
               "blurred from start to end" if max(x["sharp"] for x in tr) < .1 * typical else
               "too shaky to watch from start to end" if min(x["shake"] for x in tr) > 2 else
               "less than a second long" if c["seconds"] < 1 else None)
        if why:
            out[c["clip"]] = why
    return out


def moves(work):
    """What `sort` has moved: [clip's file, layer, day]. It is how --undo finds the way back and how the 30 days are counted."""
    f = Path(work) / "moves.json"
    return [[inside(n), layer_, day] for n, layer_, day in json.loads(f.read_text("utf-8"))] if f.exists() else []


def companions(src):
    """A clip and the small files a camera or phone leaves beside it: they move together."""
    return [src, *(q for q in src.parent.iterdir() if q.stem == src.stem and q.suffix.lower() in (".lrf", ".srt", ".aae"))]


def move(steps, work=None, log=None):
    """Rename files on the same disk, all or none: [(from, to)]. `log` is what to remember in `work` if it works."""
    done = []
    try:
        for s, t in steps:
            if t.exists():                                  # on some systems a rename would replace it
                raise FileExistsError("a file with this name is already there")
            t.parent.mkdir(parents=True, exist_ok=True)
            os.rename(s, t)
            done.append((s, t))
        if work:
            part = Path(work) / "moves.part"
            part.write_text(json.dumps(log, ensure_ascii=False), "utf-8")
            os.replace(part, Path(work) / "moves.json")
    except OSError as e:
        for s, t in reversed(done):
            os.rename(t, s)
        return e.strerror or str(e)


def undo(inbox, work):
    log, back = moves(work), 0
    for step in log[::-1]:
        name, where, _ = step
        src, to = layer(inbox, where) / name, inbox / name
        if not src.exists():
            print(f"no longer in '{where}', left alone: {name}")
            continue
        log = [x for x in log if x is not step]
        why = move([(src, to)], work, log)
        if why:
            log.append(step)
            print(f"not moved back, {why}: {name}")
        else:
            back += 1
    print(f"{back} files are back in 1 Inbox")


SYNCED = ("onedrive", "google drive", "dropbox", "iclouddrive", "icloud drive")


def second_copy(inbox, backup):
    """Archived files without an equal copy in the backup. Size and date only: reading them would download them again."""
    here, there = layer(inbox, ARCHIVE), Path(backup) / ARCHIVE / inbox.name
    if here.resolve() == there.resolve():
        sys.exit("--backup must be the backup folder, not the studio itself")
    for p, q in zip(here.resolve().parts, there.resolve().parts):
        if p.lower() != q.lower():
            break
        if p.lower().startswith(SYNCED):
            sys.exit(f"this backup is in the same {p} as the studio: a file lost in one place is lost in both. Use another disk")
    files = [p for p in here.rglob("*") if p.is_file()] if here.exists() else []

    def equal(p):
        q = there / p.relative_to(here)
        return q.exists() and q.stat().st_size == p.stat().st_size and abs(q.stat().st_mtime - p.stat().st_mtime) <= 2
    return [p.relative_to(here).as_posix() for p in files if not equal(p)], len(files)


def may_empty(inbox, work, backup):
    """When the user may empty '8 To delete': 30 days after the move, and once the archive has a second copy."""
    lines, ready = [], False
    if backup:
        missing, n = second_copy(inbox, backup)
        ready = bool(n) and not missing
        lines = ([f"backup: all {n} archived files are there. Check that OneDrive, or the disk, has finished copying"] if ready else
                 [f"backup: not there yet, or not the same: {x}" for x in missing] or ["backup: nothing is archived yet"])
    bin_ = layer(inbox, RUBBISH)
    left = [p.relative_to(bin_).as_posix() for p in bin_.rglob("*") if p.is_file()] if bin_.exists() else []
    if left:
        days = {n: day for n, where, day in moves(work) if where == RUBBISH}
        last = max((dt.date.fromisoformat(days[x]) for x in left if x in days), default=dt.date.min)
        free = last + dt.timedelta(GRACE)
        wait = ([f"wait until {free:%d/%m/%Y}"] if free > dt.date.today() else []) + ([] if ready else ["first check the backup"])
        lines.append(f"{RUBBISH} holds {len(left)} files: " + (", ".join(wait) if wait else "you can look through it and empty it yourself"))
    return lines


def sort(a):
    inbox, clips, moments = load_catalog(a.work)
    if not layer(inbox, ARCHIVE):
        sys.exit("sort works on an event inside '1 Inbox' of the Video Studio folder")
    if a.undo:
        return undo(inbox, a.work)
    here = [c for c in clips.values() if (inbox / c["clip"]).exists() and (inbox / c["clip"]).stat().st_size == c.get("bytes")]
    used = set()
    for f in Path(a.work).glob("story*.json*"):
        st = load_story(f)
        for s in [*st["shots"], *st.get("sounds", [])]:
            used.add(moments[s["m"]]["clip"] if s.get("m") in moments else s.get("clip"))
    bad = rubbish(here, {c["clip"]: inbox / c["clip"] for c in here}, used)
    lines = [f"{RUBBISH}: {len(bad)} of {len(here)} clips", *(f"  {k}: {v}" for k, v in sorted(bad.items())),
             f"{ARCHIVE}: the other {len(here) - len(bad)}"]
    known = {c["clip"] for c in here}
    left = [p.relative_to(inbox).as_posix() for p in inbox.rglob("*") if p.suffix.lower() in EXTS and p.relative_to(inbox).as_posix() not in known]
    lines += [f"stays in 1 Inbox, not scanned or not readable: {x}" for x in sorted(left)]
    lines += may_empty(inbox, a.work, a.backup)
    (Path(a.work) / "layers.md").write_text("\n".join(lines), "utf-8")
    print("\n".join(lines))
    if not a.move:
        return print("nothing moved yet")
    moved, log, today = 0, moves(a.work), str(dt.date.today())
    for c in here:
        src, where = inbox / c["clip"], RUBBISH if c["clip"] in bad else ARCHIVE
        names = [q.relative_to(inbox).as_posix() for q in companions(src)]
        new = log + [[n, where, today] for n in names]
        why = move([(inbox / n, layer(inbox, where) / n) for n in names], a.work, new)
        if why:
            print(f"not moved, {why}: {c['clip']}")
            continue
        log, moved = new, moved + 1
    print(f"{moved} clips moved, nothing was deleted. --undo puts them back.", *may_empty(inbox, a.work, a.backup), sep="\n")


# ---------------------------------------------------------------- look

def shake(path, info, start, seconds):
    """Unwanted camera movement, in % of the picture width per frame, after removing slow, intended moves."""
    import cv2, numpy as np
    h = round(320 * info["h"] / info["w"] / 2) * 2
    r = ffmpeg("-v", "error", "-ss", start, "-t", seconds, "-i", path, "-map", f"0:{info['v']}", "-vf",
               f"fps=25,scale=320:{h},format=gray", "-f", "rawvideo", "-")
    f = np.frombuffer(r.stdout, np.uint8).reshape(-1, h, 320).astype(np.float32)
    if len(f) < 10:
        return 0.0
    win = cv2.createHanningWindow((320, h), cv2.CV_32F)
    step = np.array([cv2.phaseCorrelate(p, q, win)[0] for p, q in zip(f, f[1:])])
    path_ = np.cumsum(step, 0)
    k = np.ones(9) / 9
    smooth = np.stack([np.convolve(np.pad(path_[:, i], 4, "edge"), k, "valid") for i in (0, 1)], 1)
    return round(float(np.sqrt(((path_ - smooth) ** 2).sum(1).mean())) / 3.2, 2)


def load_catalog(work):
    c = json.loads((Path(work) / "catalog.json").read_text("utf-8"))
    inbox, here = Path(c["inbox"]), Path(work).resolve()
    if not inbox.parent.exists() and here.parent.name == "9 Studio files":      # the studio was moved, or copied back after formatting
        inbox = here.parent.parent / "1 Inbox" / here.name
    return inbox, {inside(x["clip"]): x for x in c["clips"]}, {m.get("n", i): m for i, m in enumerate(c["moments"], 1)}


def sheets(shots, name, per):
    """Frames on numbered sheets, eight small pictures a row: every sheet costs Claude the same few tokens."""
    with ThreadPoolExecutor(4) as ex:
        ims = list(ex.map(lambda x: grab(x[0], x[1], x[2], 240 if x[1]["w"] >= x[1]["h"] else 76), shots))
    cells = [(im, x[3]) for im, x in zip(ims, shots) if im is not None]
    for k in range(0, len(cells), per):
        tile(cells[k:k + per], 8, 240, f"{name}_{k // per + 1}.jpg")


def look(a):
    inbox, clips, moments = load_catalog(a.work)
    shots = []
    for x in a.stretch:
        if x.isdigit() and int(x) in moments:
            m = moments[int(x)]
            name, start, end = m["clip"], m["in"], m["out"]
        else:
            m = re.fullmatch(r"(.+)@([\d.]+)-([\d.]+)", x)
            if not m or m[1] not in clips:
                sys.exit(f"{x}: give a moment number or CLIP@START-END")
            name, start, end = m[1], float(m[2]), float(m[3])
        c = clips[name]
        end = min(end, c["seconds"] - .05)
        shots += [(find(inbox, name), c, start + (end - start) * i / 7, clock(start + (end - start) * i / 7)) for i in range(8)]
        s = shake(find(inbox, name), c, start, end - start)
        print(x, "steady" if s < .25 else "a little shaky" if s < .7 else "shaky", *(f"[{b:.1f}-{e:.1f}] {t}" for b, e, t in c["speech"] if e > start and b < end))
    for f in Path(a.work).glob("look_*.jpg"):
        f.unlink()
    sheets(shots, Path(a.work) / "look", 64)


# ---------------------------------------------------------------- render

LOOKS = {
    "natural": [],
    # softer contrast, lifted shadows, rolled-off highlights, a touch of warmth
    "soft": ["curves=all='0/0.025 0.25/0.25 0.5/0.51 0.75/0.755 1/0.965'",
             "colorbalance=rm=0.02:bm=-0.02:rh=0.015:bh=-0.02", "eq=saturation=0.93"],
    # deep shadows, golden light, slightly darker corners; no grain, no smoothing
    "cinema": ["curves=all='0/0 0.25/0.2 0.5/0.47 0.75/0.755 1/0.98'",
               "colorbalance=rs=0.02:bs=-0.02:rm=0.04:gm=0.01:bm=-0.04:rh=0.02:bh=-0.03", "eq=saturation=1.06", "vignette=PI/6"],
    # the same idea, barely there
    "warm": ["eq=saturation=1.04:contrast=1.02:brightness=0.01",
               "colorbalance=rs=0.04:gs=0.01:bs=-0.04:rm=0.03:gm=0.01:bm=-0.03", "vignette=PI/6"],
}
SIZES = {"horizontal": (1920, 1080), "vertical": (1080, 1920), "square": (1080, 1080)}
# what each style means unless story.json says otherwise. "cinema": the song leads, cuts fall on its beat, voices stay
# underneath, and the sound of a shot runs a little past its picture
STYLES = {"real": {"look": "soft", "title_on": 1, "level": -26, "duck": 12, "gain": 0, "tail": .12,
                   "title_size": .085, "title_place": "middle", "shortest": 1},
          "cinema": {"look": "cinema", "title_on": -1, "level": -18, "duck": 4, "gain": -6, "tail": .5,
                     "title_size": .064, "title_place": "bottom", "shortest": .4}}
PICTURE = 1.5                     # cinema style on a vertical film: wide clips become a 3:2 picture on black
SLOWEST_SOUND = .8                # below this, slowed voices sound wrong: the shot is silent


def beats(path, start, seconds, bpm=None):
    """Times of the beats in a song, from `start`. Onsets, then the likeliest tempo, then the best even path through them."""
    import numpy as np
    rate, hop, size = 22050, 256, 1024
    x = audio(path, 0, start, seconds, rate, 1)[:, 0]
    if len(x) < rate * 4:
        return []
    f = np.lib.stride_tricks.sliding_window_view(x, size)[::hop] * np.hanning(size).astype(np.float32)
    mag = np.log1p(100 * np.abs(np.fft.rfft(f, axis=1)))
    e = np.concatenate([[0], np.maximum(0, np.diff(mag, axis=0)).sum(1)])
    e = np.convolve(e, np.hanning(7) / np.hanning(7).sum(), "same")
    e = (e - e.mean()) / (e.std() + 1e-9)
    per = 60 * rate / hop                                               # frames in a beat = per / bpm
    if not bpm:
        ac = np.correlate(e, e, "full")[len(e) - 1:]
        lags = np.arange(int(per / 200), min(int(per / 55), len(ac) - 1))
        likely = ac[lags] * np.exp(-.5 * (np.log2(per / lags / 110) / .7) ** 2)
        k = int(lags[likely.argmax()])
        a, b, c = ac[k - 1], ac[k], ac[k + 1]
        bpm = per / (k + (.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c else 0))
    P = per / bpm
    gaps = np.arange(round(P / 2), round(P * 2) + 1)
    cost = 100 * np.log(gaps / P) ** 2
    best, back = e.copy(), np.full(len(e), -1)
    for i in range(gaps[0], len(e)):
        g = gaps[gaps <= i]
        v = best[i - g] - cost[:len(g)]
        j = int(v.argmax())
        if v[j] > 0:
            best[i] += v[j]
            back[i] = i - g[j]
    i = len(e) - int(P) + int(best[-int(P):].argmax())
    out = []
    while i >= 0:
        out.append((i * hop + size / 2) / rate)
        i = back[i]
    return [round(float(t), 3) for t in out[::-1]]


def on_beat(shots, clips, grid, fps, D):
    """Move the end of each shot so the next one starts on a beat. Never inside a sentence: then the cut stays where it was."""
    pos = 0
    for i, s in enumerate(shots):
        nxt = shots[i + 1].get("into", "cut") if i + 1 < len(shots) else None
        if i and s.get("into") == "dissolve":
            pos -= D
        speed, c = s.get("speed", 1), clips[s["clip"]]
        goal = end = pos + round((s["out"] - s["in"]) / speed * fps)
        talk = [] if s.get("mute") or speed < SLOWEST_SOUND else [(b + BEFORE, e - AFTER) for b, e, _ in c["speech"]]
        spoken = any(b < s["out"] and e > s["in"] for b, e in talk)
        after = shots[i + 1] if nxt is not None else {}
        limit = after["in"] if after.get("clip") == s["clip"] and after["in"] >= s["out"] - .01 else c["seconds"]   # never show a moment twice
        half = D / 2 if nxt == "dissolve" else 0                        # the middle of a dissolve falls on the beat
        marks = [round(t * fps + half) for t in grid]
        if s.get("beats"):
            first = min(range(len(grid)), key=lambda k: abs(grid[k] * fps - pos))
            goal = marks[min(first + s["beats"], len(marks) - 1)]
        if nxt is not None or s.get("beats"):
            good = []
            for f in marks:
                out = s["in"] + (f - pos) / fps * speed
                if (f - pos >= .4 * fps and out <= limit + .001 and not any(b < out < e for b, e in talk)
                        and (s.get("beats") or not spoken or out >= s["out"] - .05)):
                    good.append(f)
            f = min(good, key=lambda f: abs(f - goal), default=None)
            if f is not None and abs(f - goal) <= 1.5 * fps:
                end = f
                s["out"] = round(s["in"] + (f - pos) / fps * speed, 4)
            if f is None or abs(f - goal) > 1.5 * fps or (s.get("beats") and f != goal):
                print(f"shot {i + 1}: " + ("not the beats you asked for" if end == f else "its cut is not on a beat") + " (speech or the end of the clip)")
        pos = end


def frame_faces(s, c, W, H, cinema=False):
    """Film and clip have different shapes: fill the film around the faces if they all fit, otherwise show the whole picture.
    In the cinema style the wide picture stays wide, on black, trimmed around the faces."""
    if "fill" in s or .7 < (c["w"] / c["h"]) / (W / H) < 1.35 or c["w"] / c["h"] < W / H:
        return
    at = [x["at"] for x in c["track"][int(s["in"] * 2):math.ceil(s["out"] * 2)] if x.get("at")]
    if cinema:
        s["picture"] = min(PICTURE, c["w"] / c["h"])
    share = c["h"] * (s.get("picture") or W / H) / c["w"] / s.get("zoom", 1)                  # how much of the clip's width the film can show
    if at:
        a, b = min(x[0] for x in at), max(x[1] for x in at)
        if b - a <= share * .95 and share < 1:
            s["fill"] = not cinema
            s.setdefault("x", round(max(-1, min(1, 2 * ((a + b) / 2 - share / 2) / (1 - share) - 1)), 3))


def steps_back(before, s, clips):
    """(days, any time at all, can the dates be trusted): how shot `s` goes back in time. A party after midnight is still the same day."""
    a, b = (dt.datetime.fromisoformat(clips[x["clip"]]["date"]) + dt.timedelta(seconds=x["in"], hours=-5) for x in (before, s))
    return max(0, (a.date() - b.date()).days), a > b, "unreliable" not in clips[before["clip"]]["date_from"] + clips[s["clip"]]["date_from"]


OPENING, NOBODY = 10, 3          # seconds: a longer opening, or a shot without a face for longer, is worth a look


def warnings(shots, clips, fps, W, H):
    """Things that are allowed but worth a second look."""
    same_day = []
    people = any(x["faces"] for s in shots for x in clips[s["clip"]]["track"])       # no face anywhere: nothing to judge by
    opening = (shots[0]["out"] - shots[0]["in"]) / shots[0].get("speed", 1)
    if opening > OPENING:
        print(f"shot 1: the opening lasts {opening:.0f} s, check it doesn't stand still")
    for i, s in enumerate(shots):
        c, n, speed = clips[s["clip"]], i + 1, s.get("speed", 1)
        if i:
            days, back, sure = steps_back(shots[i - 1], s, clips)
            if days or (back and not sure):
                print(f"shot {n}: goes back in time" + ("" if sure else ", but a date is unreliable"))
            elif back:
                same_day.append(str(n))
        if speed < 1 and c["fps"] * speed < fps - .5:
            print(f"shot {n}: {c['fps']:g} fps slowed to {speed} may stutter")
        seen = c["track"][int(s["in"] * 2):math.ceil(s["out"] * 2)]
        alone = run_ = 0
        for k, x in enumerate(seen, int(s["in"] * 2)):       # faces are looked for on every second row, once a second
            if not k % 2:
                run_ = 0 if x["faces"] else run_ + 1
                alone = max(alone, run_)
        if people and alone / speed > NOBODY:
            print(f"shot {n}: no face for {alone / speed:.0f} s, check the subject is in it")
        big = (max if s.get("fill") else min)(W / c["w"], H / c["h"]) * s.get("zoom", 1)
        if big > 1.4:
            print(f"shot {n}: enlarged {big:.1f} times, may look soft")
    last = shots[-1]
    look_ = lambda s: clips[s["clip"]]["track"][int((s["in"] + s["out"]))]["print"]     # the picture half way through
    for i, s in enumerate(shots[:-1], 1):
        if (min(s["out"], last["out"]) - max(s["in"], last["in"]) > .5 if s["clip"] == last["clip"] else (look_(s) ^ look_(last)).bit_count() <= 5):
            print(f"shot {len(shots)}: the ending repeats shot {i}")
            break
    if same_day:
        print(f"goes back within the same day: shot {', '.join(same_day)}")


def tidy(part, allowed, name, errs):
    """One group of story.json: fields nobody knows are dropped and named, values of the wrong kind or size are mistakes."""
    if not isinstance(part, dict):
        errs.append(f"{name}: must be a group of fields in curly brackets")
        return {}
    good = {}
    for k, v in part.items():
        rule = allowed.get(k)
        if rule is None:
            print(f"{name}: there is no field called {k}, ignored")
            continue
        if v is None:
            continue
        if isinstance(rule, tuple):
            ok, want = isinstance(v, (int, float)) and not isinstance(v, bool) and rule[0] <= v <= rule[1], f"a number from {rule[0]} to {rule[1]}"
        elif isinstance(rule, type):
            ok = isinstance(v, rule) and not (rule is int and isinstance(v, bool))
            want = {str: "a text in quotes", bool: "true or false", int: "a whole number", list: "a list", dict: "a group of fields in curly brackets"}[rule]
        else:
            ok, want = isinstance(v, str) and v in rule, "one of " + ", ".join(rule)
        if ok:
            good[k] = v
        else:
            errs.append(f"{name}: {k} must be {want}")
    return good


def mistakes(errs):
    if errs:
        sys.exit("story.json needs fixing:\n  " + "\n  ".join(errs))


def check_story(st, clips):
    """What only the clips can tell, once the fields are right and every moment is filled in."""
    errs, shortest = [], STYLES[st.get("style", "real")]["shortest"]
    for kind, parts in (("shot", st["shots"]), ("sound", st.get("sounds", []))):
        for i, s in enumerate(parts, 1):
            c = clips.get(s.get("clip"))
            missing = [k for k in ("clip", "in", "out", *(["at"] if kind == "sound" else [])) if k not in s]
            if missing:
                errs.append(f"{kind} {i}: {', '.join(missing)} missing" + (", or give m, the number of a moment" if kind == "shot" else ""))
            elif not c:
                errs.append(f"{kind} {i}: no clip called {s['clip']}")
            elif kind == "sound" and c["a"] is None:
                errs.append(f"{kind} {i}: {s['clip']} has no sound")
            elif not s["in"] < s["out"] <= c["seconds"] + .05:
                errs.append(f"{kind} {i}: {s['in']}-{s['out']} is outside {s['clip']} ({c['seconds']} s)")
            elif kind == "shot" and (s["out"] - s["in"]) / s.get("speed", 1) < shortest:
                errs.append(f"shot {i}: shorter than {shortest} seconds")
    if st.get("style") == "cinema" and not st.get("music"):
        errs.append("the cinema style needs a song: music.file")
    if "music" in st and not Path(st["music"].get("file", "")).is_file():
        errs.append("the music file is missing")
    if st["shots"] and st.get("title"):
        if not 0 <= text_shot(st) < len(st["shots"]):
            errs.append(f"title_on must be a shot from 1 to {len(st['shots'])}, or -1 for the last")
        elif st.get("hook") and text_shot(st) == 0:
            errs.append("the hook and the title are both on shot 1")
    for i, s in enumerate(st["shots"][1:], 2):
        if s.get("into") == "dissolve" and all("in" in x and "out" in x for x in st["shots"][i - 2:i]) and min((x["out"] - x["in"]) / x.get("speed", 1) for x in st["shots"][i - 2:i]) < 1:
            errs.append(f"shot {i}: a soft transition needs 1 second on both shots")
    mistakes(errs)
    length = sum((s["out"] - s["in"]) / s.get("speed", 1) for s in st["shots"])
    for what, at in (("the music", st.get("music", {}).get("at", 0)), *((f"sound {i}", s["at"]) for i, s in enumerate(st.get("sounds", []), 1))):
        if at >= length:
            errs.append(f"{what} starts after the end of the film")
    for i in range(1, len(st["shots"])):
        days, _, sure = steps_back(st["shots"][i - 1], st["shots"][i], clips)
        if days and sure and not st.get("back_in_time"):
            errs.append(f"shot {i + 1}: goes back {days} day{'s' * (days > 1)} in time. Change the order, or write \"back_in_time\": true if it is meant")
    mistakes(errs)


PLACES = {"top": .12, "middle": .5, "bottom": .86}
# every field a story may use: a range, a kind, or a list of words. Nothing else reaches the program
LONG = (0, 86400)
FILM = {"note": str, "title": str, "subtitle": str, "title_on": int, "title_place": PLACES, "hook": str, "hook_place": PLACES, "style": STYLES,
        "format": SIZES, "look": LOOKS, "music": dict, "shots": list, "sounds": list, "back_in_time": bool}
MUSIC = {"file": str, "at": LONG, "from": LONG, "level": (-40, -6), "duck": (0, 30), "bpm": (40, 220)}
SOUND = {"clip": str, "in": LONG, "out": LONG, "at": LONG, "gain": (-30, 20)}
SHOT = {"m": int, "clip": str, "in": LONG, "out": LONG, "into": ["cut", "dissolve", "black"], "beats": (1, 64), "voice": bool, "mute": bool,
        "gain": (-30, 20), "lead": (0, 5), "tail": (0, 5), "steady": bool, "zoom": (1, 1.5), "x": (-1, 1), "y": (-1, 1), "fill": bool,
        "straighten": (-10, 10), "push": (1, 1.2), "speed": (.25, 2)}


def text_shot(st):
    """Which shot carries the title, from 0. In the story 1 is the first shot and -1 the last."""
    n = st.get("title_on", STYLES[st.get("style", "real")]["title_on"])
    return n - 1 if n > 0 else len(st["shots"]) + n


def title_card(W, H, path, text, under="", place="middle", size=.085):
    """White letters with a soft shadow. Long lines are split in two, then made smaller, so nothing leaves the frame."""
    from PIL import Image, ImageDraw, ImageFilter
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    short, d = min(W, H), ImageDraw.Draw(im)
    lines = []
    for t, k in ((text, size), (under, .036)):
        px, words = round(short * k), t.split()
        rows = [t] if t else []
        if t and d.textlength(t, font=font(px)) > W * .86 and len(words) > 1:
            cut = min(range(1, len(words)), key=lambda c: abs(len(" ".join(words[:c])) - len(t) / 2))
            rows = [" ".join(words[:cut]), " ".join(words[cut:])]
        while rows and max(d.textlength(x, font=font(px)) for x in rows) > W * .86:
            px = int(px * .95)
        lines += [(x, px) for x in rows]
    for blur, colour in ((short / 90, (0, 0, 0, 170)), (0, (255, 255, 255, 255))):
        d = ImageDraw.Draw(im)
        y = H * PLACES[place] - sum(px * 1.35 for _, px in lines) / 2
        for x, px in lines:
            d.text((W / 2, y + px * .675), x, font=font(px), fill=colour, anchor="mm")
            y += px * 1.35
        if blur:
            im = im.filter(ImageFilter.GaussianBlur(blur))
    im.save(path)


def shot_video(job):
    """One shot, cut from the original, in the film's size, rate and colour."""
    i, s, c, src, nf, W, H, fps, look_, tmp, fin, fout, title, last = job
    out = tmp / f"shot_{i:03d}.mp4"
    sec, speed = nf / fps, s.get("speed", 1)
    take = min(sec * speed + .2, c["seconds"] - s["in"])
    cut = ["-ss", f"{s['in']:.3f}", "-t", f"{take:.3f}", "-i", src]
    pre = []
    if s.get("steady"):
        ffmpeg(*cut, "-map", f"0:{c['v']}", "-vf", f"vidstabdetect=shakiness=6:accuracy=12:result=s{i}.trf", "-f", "null", "-", cwd=tmp)
        pre = [f"vidstabtransform=input=s{i}.trf:smoothing=15:optzoom=1", "unsharp=5:5:0.3"]
    if speed != 1:
        pre.append(f"setpts=PTS/{speed}")
    w, h, ratio, turn = c["w"], c["h"], c["w"] / c["h"] / (W / H), s.get("straighten", 0)
    if turn:                                                # turned, then enlarged just enough to lose the empty corners
        k = 1 / (math.cos(math.radians(abs(turn))) + max(w / h, h / w) * math.sin(math.radians(abs(turn))))
        pre.append(f"rotate={math.radians(turn):.6f},crop={int(w * k / 2) * 2}:{int(h * k / 2) * 2},scale={w}:{h}:flags=lanczos")
    fill = s.get("fill", .7 < ratio < 1.35)                 # close to the film's shape: fill it
    # cut to the film's shape, or the picture's; x, y: -1 left/top .. 1 right/bottom
    shape, z = W / H if fill else s.get("picture", w / h), s.get("zoom", 1)
    if z > 1 or abs(shape / (w / h) - 1) > .002:
        cw, ch = (int(min(a, b) / z / 2) * 2 for a, b in ((w, h * shape), (h, w / shape)))
        pre.append(f"crop={cw}:{ch}:(iw-ow)*{(s.get('x', 0) + 1) / 2}:(ih-oh)*{(s.get('y', 0) + 1) / 2}")
    fit = f"scale={W}:{H}:force_original_aspect_ratio="
    if fill:
        g = ",".join([*pre, f"{fit}increase:flags=lanczos", f"crop={W}:{H}", *to_sdr(c)])
    elif s.get("picture"):
        g = ",".join([*pre, f"{fit}decrease:flags=lanczos", *to_sdr(c), f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2"])
    else:                      # vertical clip: whole picture over a soft, dark copy of itself
        g = (",".join([*pre, f"{fit}decrease:flags=lanczos", *to_sdr(c)]) + ",split[f][b];"
             f"[b]scale={W // 8 * 2}:{H // 8 * 2}:force_original_aspect_ratio=increase,crop={W // 8 * 2}:{H // 8 * 2},gblur=12,"
             f"eq=brightness=-0.12,scale={W}:{H}[bb];[bb][f]overlay=(W-w)/2:(H-h)/2")
    move = []
    if s.get("push", 1) > 1:                                # a slow move towards x, y; perspective keeps it free of pixel steps
        k = f"(1-1/(1+{s['push'] - 1:.4f}*min(on/{nf},1)))"
        l, t = (f"*{(s.get(a, 0) + 1) / 2}" for a in "xy")
        r_, b = (f"*{1 - (s.get(a, 0) + 1) / 2}" for a in "xy")
        move = [f"perspective=x0='W*{k}{l}':y0='H*{k}{t}':x1='W-W*{k}{r_}':y1='H*{k}{t}':x2='W*{k}{l}':y2='H-H*{k}{b}'"
                f":x3='W-W*{k}{r_}':y3='H-H*{k}{b}':eval=frame:interpolation=cubic"]
    tail = [f"fps={fps}", *move, *LOOKS[look_], "tpad=stop_mode=clone:stop_duration=1", "setsar=1", "format=yuv420p"]
    inputs = []
    if title:
        if last:                                            # let the last picture breathe, then the title stays until it fades
            wait, ease, leave, show = max(.15, sec - 3.4), .6, "", sec
        else:                                               # a short shot gets a shorter title, never one cut off
            show = min(4.6, sec - fout)
            wait, ease = (.6, .8) if show > 4 else (.15, .4)
            leave = f",fade=out:st={show - ease - .15:.3f}:d={ease}:alpha=1"
        inputs = ["-loop", "1", "-framerate", str(fps), "-t", f"{show:.3f}", "-i", title]
        g += "," + ",".join(tail) + f"[m];[1:v]format=rgba,fade=in:st={wait}:d={ease}:alpha=1{leave}[t];[m][t]overlay=eof_action=pass"
        tail = []
    if fin:
        tail.append(f"fade=in:d={fin}")
    if fout:
        tail.append(f"fade=out:st={sec - fout}:d={fout}")
    g += ("," + ",".join(tail) if tail else "") + "[v]"
    ffmpeg("-v", "error", *cut, *inputs, "-filter_complex", f"[0:{c['v']}]" + g, "-map", "[v]", "-frames:v", nf, "-an", "-map_metadata", -1,
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-video_track_timescale", 90000,
           "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", out, cwd=tmp)
    return out


def shot_sound(mix, src, c, start, end, at, gain, lead, tail, speed=1, clean=False):
    """Lay a stretch of a clip's sound on the film. lead/tail let it start before or outlast its picture."""
    import numpy as np
    if c["a"] is None:
        return
    lead, tail = min(lead, start / speed, at), min(tail, max(0, c["seconds"] - end) / speed)
    x = audio(src, c["a"], start - lead * speed, end - start + (lead + tail) * speed,
              af=",".join((["highpass=f=80"] if clean else []) + ([f"atempo={speed}"] if speed != 1 else []))).copy()
    if not len(x):
        return
    # halfway towards a common level, so quiet clips are not lost and loud ones do not jump out
    rms = 20 * math.log10(float(np.sqrt((x ** 2).mean())) + 1e-6)
    if rms > -60:
        gain += max(-6, min(6, (-24 - rms) / 2))
    x *= 10 ** (gain / 20)
    for n, side in ((int(max(.03, lead * 2) * RATE), 0), (int(max(.03, tail * 2) * RATE), 1)):
        n = min(n, len(x) // 2)
        ramp = np.sin(np.linspace(0, math.pi / 2, n))[:, None]
        if side:
            x[-n:] *= ramp[::-1]
        else:
            x[:n] *= ramp
    p = int((at - lead) * RATE)
    x = x[:max(0, len(mix) - p)]
    mix[p:p + len(x)] += x


def load_story(path):
    """story.json as Claude, Muse or a person wrote it: code fences and Notepad's hidden first character don't matter."""
    text = Path(path).read_text("utf-8-sig")
    try:
        st = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError as e:
        sys.exit(f"{Path(path).name} is not a complete story: {e}")
    errs = []
    st = tidy(st, FILM, "film", errs)
    st["shots"] = [tidy(s, SHOT, f"shot {i}", errs) for i, s in enumerate(st.get("shots", []), 1)]
    if "sounds" in st:
        st["sounds"] = [tidy(s, SOUND, f"sound {i}", errs) for i, s in enumerate(st["sounds"], 1)]
    if "music" in st:
        st["music"] = m = tidy(st["music"], MUSIC, "music", errs)
        if (Path(path).parent / m.get("file", "?")).is_file():
            m["file"] = str(Path(path).parent / m["file"])
    if not st["shots"]:
        errs.append("the story has no shots")
    mistakes(errs)
    return st


def save_story(st, path):
    """Written whole or not at all. A song beside the story is named without its folder, so the event can be copied elsewhere."""
    st = copy.deepcopy(st)
    if "file" in st.get("music", {}) and Path(st["music"]["file"]).parent.resolve() == Path(path).parent.resolve():
        st["music"]["file"] = Path(st["music"]["file"]).name
    part = Path(path).with_suffix(".part")
    part.write_text(json.dumps(st, ensure_ascii=False, indent=1), "utf-8")
    os.replace(part, path)


def version(story):
    """"_2" for story_2.json: the story, its preview_2.mp4 and its film_2.jpg share the number."""
    m = re.fullmatch(r"story(_\d+)\.json", Path(story).name)
    return m[1] if m else ""


def stories(work):
    """{number: story}. A story saved by hand or by an AI, whatever its name, gets the next number: none is ever replaced."""
    files = list(Path(work).glob("story*.json*"))
    have = {int(version(f)[1:]): f for f in files if version(f)}
    for f in sorted((f for f in files if not version(f)), key=lambda f: f.stat().st_mtime):
        n = max(have, default=0) + 1
        have[n] = f.rename(f.with_name(f"story_{n}.json"))
    return dict(sorted(have.items()))


def safe_out(out, inbox, work, st):
    """Where the film goes: never over a clip, a song or an earlier film. Only a preview in the work folder is made again and again."""
    out = Path(out).resolve()
    if out.suffix.lower() != ".mp4":
        sys.exit("the film's name must end in .mp4")
    if any(out.is_relative_to(p.resolve()) for p in places(inbox)):
        sys.exit("the film can't go among the original clips: choose '2 Films'")
    if out.exists() and (not out.is_relative_to(Path(work).resolve()) or str(out) == str(Path(st.get("music", {}).get("file", "")).resolve())):
        sys.exit(f"{out.name} is already there: choose another name")
    return out


def render(a):
    inbox, clips, moments = load_catalog(a.work)
    st = load_story(a.story)
    out = safe_out(a.out, inbox, a.work, st)
    with tempfile.TemporaryDirectory(dir=a.work, prefix="making_", ignore_cleanup_errors=True) as tmp:
        make(a, st, inbox, clips, moments, out, Path(tmp).resolve())


def with_moments(st, moments):
    """{"m": 12} is shortlisted moment 12; anything written beside it wins."""
    for i, s in enumerate(st["shots"]):
        if "m" in s:
            if s["m"] not in moments:
                sys.exit(f"shot {i + 1}: there is no moment {s['m']}")
            m = moments[s["m"]]
            st["shots"][i] = {**{k: m[k] for k in ("clip", "in", "out", "steady", "voice")}, **s}
            del st["shots"][i]["m"]
    return st


def plan(st, clips):
    """Everything the program decides itself: framing around faces, the film's rate, and cuts on the beat."""
    check_story(st, clips)
    shots = st["shots"]
    W, H = SIZES[st.get("format", "horizontal")]
    for s in shots:
        frame_faces(s, clips[s["clip"]], W, H, st.get("style") == "cinema")
    votes = {}                                            # the rate most of the chosen footage was filmed at, so the least is converted
    for s in shots:
        f = clips[s["clip"]]["fps"]
        r = 25 if abs(f / 25 - round(f / 25)) < .02 else 24 if abs(f - 24) < .1 else 30
        votes[r] = votes.get(r, 0) + s["out"] - s["in"]
    fps = max(votes, key=votes.get)
    warnings(shots, clips, fps, W, H)
    D = round(.8 * fps)                                   # dissolve, in frames
    m = st.get("music")
    if m and st.get("style") == "cinema":
        grid = beats(m["file"], m.get("from", 0), sum(s["out"] - s["in"] for s in shots) * 1.3 + 20, m.get("bpm"))
        if len(grid) > 8:
            if m.get("at"):                               # the opening keeps its length: the song's first beat falls on the cut after it
                cut = (shots[0]["out"] - shots[0]["in"]) / shots[0].get("speed", 1)
                cut -= D / fps / 2 if len(shots) > 1 and shots[1].get("into") == "dissolve" else 0
                start = (cut if len(shots) > 1 and abs(cut - m["at"]) < 1.5 else m["at"]) - grid[0]
                m["at"], m["from"] = max(0, start), m.get("from", 0) + max(0, -start)
                grid = [t + start for t in grid]
            print(f"music: {60 * (len(grid) - 1) / (grid[-1] - grid[0]):.0f} beats a minute")
            on_beat(shots, clips, grid, fps, D)
        else:
            print("music: no beat found, cuts stay where they were")
    return W, H, fps, D


def make(a, st, inbox, clips, moments, out, tmp):
    import numpy as np
    whole = copy.deepcopy(with_moments(st, moments))      # what the finished film keeps: it no longer needs the shortlist
    W, H, fps, D = plan(st, clips)
    shots, m, end_fade = st["shots"], st.get("music"), 1.5
    style = {**STYLES[st.get("style", "real")], **st}
    if a.preview:
        W, H = W * 2 // 3, H * 2 // 3
    texts = {}
    if st.get("hook"):
        texts[0] = tmp / "hook.png"
        title_card(W, H, texts[0], st["hook"], place=st.get("hook_place", "top"), size=.058)
    if st.get("title"):
        texts[text_shot(st)] = tmp / "title.png"
        title_card(W, H, tmp / "title.png", st["title"], st.get("subtitle", ""), style["title_place"], style["title_size"])

    jobs, at, pos = [], [], 0
    for i, s in enumerate(shots):
        into = s.get("into", "cut") if i else "cut"
        nxt = shots[i + 1].get("into", "cut") if i + 1 < len(shots) else None
        nf = round((s["out"] - s["in"]) / s.get("speed", 1) * fps)
        if into == "dissolve":
            pos -= D
        at.append(pos)
        pos += nf
        c = clips[s["clip"]]
        jobs.append((i, s, c, find(inbox, s["clip"]), nf, W, H, fps, style["look"], tmp,
                     .6 if i == 0 or into == "black" else 0,
                     end_fade if nxt is None else .6 if nxt == "black" else 0,
                     texts.get(i), nxt is None))
    total = pos / fps
    with ThreadPoolExecutor(2) as ex:
        parts = []
        for p in ex.map(shot_video, jobs):
            parts.append(p)
            if sys.stdout.isatty():
                print(f"\rshot {len(parts)} of {len(jobs)}", end="" if len(parts) < len(jobs) else "\n", flush=True)

    mix = np.zeros((round(total * RATE), 2), np.float32)
    voice = np.zeros(len(mix), np.float32)
    for (i, s, c, src, nf, *_), p in zip(jobs, at):
        speed = s.get("speed", 1)
        if speed >= SLOWEST_SOUND and not s.get("mute"):
            half = .4 if s.get("into") == "dissolve" else .12
            shot_sound(mix, src, c, s["in"], s["in"] + nf / fps * speed, p / fps,
                       s.get("gain", 0 if s.get("voice") else style["gain"]), s.get("lead", half), s.get("tail", .12 if s.get("voice") else style["tail"]), speed, bool(m))
            if s.get("voice"):
                voice[int(p / fps * RATE):int((p + nf) / fps * RATE)] = 1
    for s in st.get("sounds", []):
        shot_sound(mix, find(inbox, s["clip"]), clips[s["clip"]], s["in"], s["out"], s["at"], s.get("gain", 0), .4, .4)
        voice[int(s["at"] * RATE):int((s["at"] + s["out"] - s["in"]) * RATE)] = 1
    if m:
        p0 = int(m.get("at", 0) * RATE)                   # the song may come in after a few seconds of real sound
        x = audio(m["file"], 0, m.get("from", 0), total)[:max(0, len(mix) - p0)].copy()
        if not len(x):
            sys.exit("the music starts after the end of the film")
        rms = 20 * math.log10(float(np.sqrt((x ** 2).mean())) + 1e-6)
        if len(x) < len(mix) - p0 - RATE:
            print(f"the song ends at {clock((p0 + len(x)) / RATE)}, before the film")
        # lower the music under voices, easing over about a second
        env = np.interp(np.arange(p0, p0 + len(x)), np.arange(0, len(mix), RATE // 100),
                        np.convolve(np.pad(voice[::RATE // 100], 50, "edge"), np.ones(101) / 101, "valid"))
        db = m.get("level", style["level"]) - rms - m.get("duck", style["duck"]) * env
        fade = np.minimum(1, np.minimum(np.arange(len(x)) / RATE / (.3 if p0 else 1.0), (len(x) - np.arange(len(x))) / RATE / 3.0))
        mix[p0:p0 + len(x)] += x * (10 ** (db / 20) * fade)[:, None].astype(np.float32)
    n = min(len(mix), int(max(.1, end_fade) * RATE))
    mix[-n:] *= np.linspace(1, 0, n)[:, None]
    (tmp / "mix.f32").write_bytes(mix.tobytes())

    raw = ["-f", "f32le", "-ar", RATE, "-ac", 2, "-i", tmp / "mix.f32"]
    af = "loudnorm=I=-16:TP=-1.5:LRA=11"
    if np.abs(mix).max() > 1e-4:                          # two passes: measure, then set
        r = ffmpeg(*raw, "-af", af + ":print_format=json", "-f", "null", "-").stderr.decode()
        q = json.loads(r[r.rindex("{"):r.rindex("}") + 1])
        af += (f":measured_I={q['input_i']}:measured_TP={q['input_tp']}:measured_LRA={q['input_lra']}"
               f":measured_thresh={q['input_thresh']}:offset={q['target_offset']}:linear=true")
    else:
        af = "anull"

    inputs, g, cur, length = [], [], "p0", jobs[0][4]
    for i, p in enumerate(parts):
        inputs += ["-i", p]
        g.append(f"[{i}:v]settb=1/90000,setpts=PTS-STARTPTS[p{i}]")
    for i in range(1, len(parts)):
        if shots[i].get("into") == "dissolve":
            g.append(f"[{cur}][p{i}]xfade=duration={D / fps}:offset={(length - D) / fps}[x{i}]")
            length += jobs[i][4] - D
        else:
            g.append(f"[{cur}][p{i}]concat=n=2:v=1:a=0,fps={fps},settb=1/90000[x{i}]")
            length += jobs[i][4]
        cur = f"x{i}"
    g.append(f"[{cur}]format=yuv420p[v]")
    film = tmp / "film.mp4"                               # nothing of the clips' own notes goes along: a phone writes the place in them
    ffmpeg("-v", "error", *inputs, *raw, "-filter_complex", ";".join(g), "-map", "[v]", "-map", f"{len(parts)}:a",
           "-af", af, "-ar", RATE, "-c:v", "libx264", "-preset", "veryfast" if a.preview else "medium", "-crf", 25 if a.preview else 19,
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-colorspace", "bt709", "-color_primaries", "bt709",
           "-color_trc", "bt709", "-map_metadata", -1, "-map_chapters", -1, "-metadata", f"title={st.get('title', '')}",
           "-metadata", f"creation_time={min(clips[s['clip']]['date'] for s in shots)}", film)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(film, out)
    except PermissionError:
        sys.exit(f"{out.name} is open in another program: close it and try again")
    except OSError:                                       # the film goes to another disk
        shutil.copyfile(film, out)
    if not a.preview:
        save_story(whole, Path(a.work) / f"film {out.stem}.json")
    review(out, total, [p / fps for p in at], shots, Path(a.work) / f"film{version(a.story)}.jpg")


def review(out, total, starts, shots, sheet):
    """Look at the film that was made, not at the plan."""
    info = probe(out)
    ok = abs(info["seconds"] - total) < .15
    print(f"{out}  {clock(info['seconds'])}  {info['mb']} MB  {'length as planned' if ok else f'WRONG LENGTH, planned {clock(total)}'}")
    r = ffmpeg("-i", out, "-vf", "scale=320:-2,blackdetect=d=1.5:pix_th=0.05,freezedetect=n=-60dB:d=2", "-af",
               "ebur128=peak=true,silencedetect=n=-55dB:d=1.5", "-f", "null", "-").stderr.decode(errors="replace")
    tail = r[r.rindex("Summary:"):]
    print("loudness", re.search(r"I:\s+(\S+ LUFS)", tail)[1], "| peak", re.search(r"Peak:\s+(\S+ dBFS)", tail)[1])
    for word, pat in (("black", r"black_start:(\S+) black_end:(\S+)"), ("frozen", r"freeze_start: (\S+)()"),
                      ("silent", r"silence_start: (\S+)()")):
        for m in re.finditer(pat, r):
            print(f"look at {clock(float(m[1]))}: {word}")
    ts = []
    for i, (t, s) in enumerate(zip(starts, shots)):
        e = starts[i + 1] if i + 1 < len(starts) else total
        ts += [(t + min(1, (e - t) / 4), f"{i + 1}  {clock(t)}"), (e - min(1, (e - t) / 4), clock(e))]
    with ThreadPoolExecutor(4) as ex:
        ims = list(ex.map(lambda x: grab(out, info, x[0], 240), ts))
    tile([(im, l) for im, (_, l) in zip(ims, ts) if im is not None], 8, 240, sheet)
    print("start and end of every shot ->", sheet)


# ---------------------------------------------------------------- edit: a page on this computer to finish by hand

CHANGES = ("in", "out", "zoom", "x", "y", "straighten", "fill", "mute", "speed", "into")


def small_copy(job):
    """A light copy of one stretch, with some film before and after it, that any browser can play."""
    src, info, start, end, out = job
    if not out.exists():
        part = out.with_suffix(".part.mp4")
        fit = "scale='if(gte(iw,ih),960,-2)':'if(gte(iw,ih),-2,960)'"
        sound = ["-map", f"0:{info['a']}", "-c:a", "aac", "-ac", 2] if info["a"] is not None else []
        ffmpeg("-v", "error", "-ss", start, "-t", end - start, "-i", src, "-map", f"0:{info['v']}", *sound, "-vf",
               ",".join([fit, *to_sdr(info), "fps=25", "format=yuv420p"]), "-c:v", "libx264", "-preset", "veryfast", "-crf", 27, "-g", 12,
               "-map_metadata", -1, "-movflags", "+faststart", part)
        os.replace(part, out)


def revise(st, shown, edits):
    """The next version of a story from what the page sends: [{"i": shot of the old story, changed fields}] and the film's texts."""
    new = {k: v for k, v in st.items() if k != "shots"}
    for k in ("note", "title", "subtitle", "hook", "look", "back_in_time"):
        if k in edits:
            new[k] = edits[k]
            if edits[k] in ("", False, None):
                del new[k]
    new["shots"] = []
    for e in edits["shots"]:
        s = {**st["shots"][e["i"]], **{k: e[k] for k in CHANGES if k in e}}
        if "speed" in e:
            s.pop("beats", None)                            # the same footage, faster or slower
        if "in" in e or "out" in e:
            s.update({k: e.get(k, shown[e["i"]][k]) for k in ("in", "out")})
            s.pop("beats", None)                            # a length chosen by hand wins; the cut still falls on the nearest beat
        if any(x["i"] == e["i"] for x in edits["shots"][:len(new["shots"])]):
            if "into" not in e:
                s.pop("into", None)                         # the second piece of a split shot follows with a plain cut
        new["shots"].append(s)
    order = [e["i"] for e in edits["shots"]]
    if st.get("title_on", 0) > 0:                           # the title stays with its shot
        new.pop("title_on")
        if st["title_on"] - 1 in order:
            new["title_on"] = order.index(st["title_on"] - 1) + 1
    if order and st.get("music", {}).get("at"):             # the song still starts where the opening ends
        length = lambda s: (s["out"] - s["in"]) / s.get("speed", 1)
        opening = 0
        for e in edits["shots"]:                            # a split opening is still one opening
            if e["i"] != order[0]:
                break
            opening += length({**shown[e["i"]], **{k: v for k, v in e.items() if k in CHANGES}})
        new["music"] = {**st["music"], "at": round(max(.1, st["music"]["at"] + opening - length(shown[0])), 3)}
    return new


def edit(a):
    """Serve the page to this computer only, until the user saves or closes it. Returns the new story, or None."""
    work = Path(a.work).resolve()
    inbox, clips, moments = load_catalog(work)
    st = load_story(a.story)
    full = with_moments(copy.deepcopy(st), moments)
    with contextlib.redirect_stdout(io.StringIO()):         # the preview has already said all this
        W, H, fps, _ = plan(full, clips)
    (work / "edit").mkdir(exist_ok=True)
    jobs, shots = [], []
    for i, s in enumerate(full["shots"]):
        c, src = clips[s["clip"]], find(inbox, s["clip"])
        light = next((q for q in (src.with_suffix(".LRF"), src.with_suffix(".lrf")) if q.exists()), None)
        # whole steps of four seconds, so the next version finds most copies already made
        start, end = max(0, math.floor((s["in"] - 3) / 4) * 4), min(c["seconds"], math.ceil((s["out"] + 3) / 4) * 4)
        name = hashlib.sha256(f"{s['clip']} {c.get('bytes')} {start} {end}".encode()).hexdigest()[:20]
        jobs.append((light or src, probe(light) if light else c, start, end, work / "edit" / f"{name}.mp4"))
        ratio = c["w"] / c["h"] / (W / H)
        shots.append({"i": i, "name": Path(s["clip"]).name, "from": start, "to": round(end, 2), "w": c["w"], "h": c["h"], "in": s["in"], "out": s["out"],
                      "zoom": s.get("zoom", 1), "x": s.get("x", 0), "y": s.get("y", 0), "straighten": s.get("straighten", 0), "mute": s.get("mute", False),
                      "fill": s.get("fill", .7 < ratio < 1.35), "picture": s.get("picture"), "speed": s.get("speed", 1), "into": s.get("into", "cut")})
    unique = list({j[4]: j for j in jobs}.values())
    with ThreadPoolExecutor(2) as ex:
        for n, _ in enumerate(ex.map(small_copy, unique), 1):
            print(f"\rpreparing clip {n} of {len(unique)}", end="", flush=True)
    print()
    data = {"W": W, "H": H, "fps": fps, "shots": shots, "story": Path(a.story).stem.replace("_", " "), "looks": list(LOOKS),
            "look": st.get("look", ""), "usual": STYLES[st.get("style", "real")]["look"], "cinema": st.get("style") == "cinema",
            "shortest": STYLES[st.get("style", "real")]["shortest"], "sounds": len(st.get("sounds", [])), "back_in_time": st.get("back_in_time", False),
            **{k: st.get(k, "") for k in ("title", "subtitle", "hook")}}
    page = (Path(__file__).with_name("editor.html").read_text("utf-8")
            .replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("<", "\\u003c"))).encode()
    key, lock, result = secrets.token_urlsafe(16), threading.Lock(), []

    def save(edits):
        draft = work / "draft.json"
        try:
            save_story(revise(st, full["shots"], edits), draft)
            check_story(with_moments(load_story(draft), moments), clips)
            n = max(stories(work), default=0) + 1
            os.rename(draft, work / f"story_{n}.json")
            return work / f"story_{n}.json"
        finally:
            draft.unlink(missing_ok=True)

    class Page(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def answer(self, code, kind, body):
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                         ("Content-Security-Policy", "default-src 'self' 'unsafe-inline' blob: data:; frame-ancestors 'none'")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            m = re.fullmatch(rf"/{re.escape(key)}/(\d*)", self.path)     # without the key, other pages and programs get nothing
            if not m or (m[1] and int(m[1]) >= len(jobs)):
                return self.answer(404, "text/plain", b"")
            self.answer(200, *(("video/mp4", jobs[int(m[1])][4].read_bytes()) if m[1] else ("text/html; charset=utf-8", page)))

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            if self.path not in (f"/{key}/save", f"/{key}/stop") or size > 1_000_000:
                return self.answer(404, "text/plain", b"")
            body = self.rfile.read(size)
            with lock:
                if self.path.endswith("save") and not result:
                    try:
                        result.append(save(json.loads(body)))
                    except SystemExit as e:
                        return self.answer(422, "text/plain; charset=utf-8", str(e).encode())
                    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                        return self.answer(400, "text/plain", b"The page sent something the program does not understand.")
            self.answer(200, "text/plain", result[0].stem.replace("_", " ").encode() if result else b"")
            threading.Thread(target=server.shutdown).start()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    url = f"http://127.0.0.1:{server.server_port}/{key}/"
    print(f"The page is open in your browser. If not, open {url}\nSave there, or press Ctrl+C here to leave without saving.")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("left without saving")
    finally:
        server.server_close()
    if result:
        print(f"saved as {result[0].name}")
    return result[0] if result else None


# ---------------------------------------------------------------- go: the same steps by double click, with any AI as director

def ask(question, allowed, usual):
    while (x := input(f"{question} [{usual}] ").strip().lower() or usual) not in allowed:
        print("Please answer with one of: " + ", ".join(allowed))
    return x


def go(a):
    root = Path(a.studio)
    print("1 Inbox      new clips, not looked at yet\n2 Films      finished, for the family\n"
          f"7 Archive    good originals, kept and backed up\n8 To delete  copies and failed clips: you empty it after {GRACE} days\n")
    if loose(root):
        print("There are loose clips in '1 Inbox'. By date, these are the events:")
        group(argparse.Namespace(studio=root, by="event", move=False))
        by = {"1": "event", "2": "day", "3": "month"}.get(ask("1 = one folder each, 2 = one per day, 3 = one per month, n = leave them", "123n", "1"))
        if by:
            group(argparse.Namespace(studio=root, by=by, move=True))
    events = sorted((d for d in (root / "1 Inbox").iterdir() if d.is_dir()), key=lambda d: -d.stat().st_mtime)
    if not events:
        sys.exit("Put your clips in '1 Inbox', then start again.")
    for i, d in enumerate(events, 1):
        print(f"  {i}  {d.name}")
    inbox = events[int(ask("Which event?", [str(i) for i in range(1, len(events) + 1)], "1")) - 1]
    work = root / "9 Studio files" / inbox.name
    show = getattr(os, "startfile", lambda x: print("open", x))
    if not (work / "shortlist.md").exists() or ask("New clips since last time? y/n", "yn", "n") == "y":
        scan(argparse.Namespace(inbox=inbox, work=work, lang="it", no_speech=False, limit=0, overview=False))
    have = stories(work)
    if not have:
        print("\nNow the story. Choose your director:\n"
              "  Claude: write 'new videos' in a chat. It does the rest.\n"
              "  Muse:   give it shortlist.md, words.md and the pictures in 'sheets'. Save its answer in this folder as story.json,\n"
              "          then start this again.")
        return show(str(work))
    n = max(have)
    if len(have) > 1:
        for k, f in have.items():
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    st = load_story(f)
                what = f"{len(st['shots'])} shots  {st.get('note', '')}"
            except SystemExit:
                what = "has mistakes"
            print(f"  {k}  {dt.datetime.fromtimestamp(f.stat().st_mtime):%d/%m %H:%M}  {what}")
        n = int(ask("Which version of the story?", [str(x) for x in have], str(n)))
    while True:
        story, preview = have[n], work / f"preview_{n}.mp4"
        st = load_story(story)
        song = Path(st.get("music", {}).get("file", ""))
        newest = max(f.stat().st_mtime for f in (story, Path(__file__), song) if f.is_file())
        if not preview.exists() or preview.stat().st_mtime < newest:
            print(f"\nStory {n}, {len(st['shots'])} shots: making the preview")
            render(argparse.Namespace(story=story, work=work, out=preview, preview=True))
        show(str(preview))
        answer = ask("f = make the finished film, e = edit by hand, n = stop here", "fen", "n")
        if answer == "n":
            return
        if answer == "f":
            break
        new = edit(argparse.Namespace(story=story, work=work))
        have = stories(work)
        n = int(version(new)[1:]) if new else n
    name = re.sub(r'[<>:"/\\|?*]', "", st.get("title") or inbox.name).strip()
    out, k = root / "2 Films" / f"{dt.date.today()} {name}.mp4", 2
    while out.exists():                                     # never over an earlier film
        out, k = out.with_name(f"{dt.date.today()} {name} {k}.mp4"), k + 1
    render(argparse.Namespace(story=story, work=work, out=out, preview=False))
    show(str(out.parent))
    plan_ = argparse.Namespace(work=work, move=False, undo=False, backup=None)
    sort(plan_)
    if ask("Move the clips there now? Nothing is deleted. y/n", "yn", "n") == "y":
        plan_.move = True
        sort(plan_)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(required=True)
    q = s.add_parser("setup"); q.set_defaults(f=setup)
    q = s.add_parser("scan"); q.add_argument("inbox"); q.add_argument("--work", required=True)
    q.add_argument("--lang", default="it"); q.add_argument("--no-speech", action="store_true")
    q.add_argument("--limit", type=int, default=0, help="moments to keep; by itself 40, or more with many clips")
    q.add_argument("--overview", action="store_true", help="also make sheets of every clip, start to end"); q.set_defaults(f=scan)
    q = s.add_parser("look"); q.add_argument("stretch", nargs="+"); q.add_argument("--work", required=True); q.set_defaults(f=look)
    q = s.add_parser("render"); q.add_argument("story"); q.add_argument("--work", required=True)
    q.add_argument("--out", required=True); q.add_argument("--preview", action="store_true"); q.set_defaults(f=render)
    q = s.add_parser("sort"); q.add_argument("--work", required=True)
    x = q.add_mutually_exclusive_group(); x.add_argument("--move", action="store_true"); x.add_argument("--undo", action="store_true")
    q.add_argument("--backup", help="the backup folder that holds its own '7 Archive'"); q.set_defaults(f=sort)
    q = s.add_parser("group"); q.add_argument("studio"); q.add_argument("--by", choices=["event", "day", "month"], default="event")
    q.add_argument("--move", action="store_true"); q.set_defaults(f=group)
    q = s.add_parser("edit"); q.add_argument("story"); q.add_argument("--work", required=True); q.set_defaults(f=edit)
    q = s.add_parser("go"); q.add_argument("studio"); q.set_defaults(f=go)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
