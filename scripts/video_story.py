#!/usr/bin/env python3
"""video_story.py - turn a folder of family clips into one short film.

  setup                              one-time: Python packages and the speech model (needs ffmpeg)
  scan   INBOX --work W [--lang it]  read every clip and shortlist its best moments, numbered
  look   STRETCH... --work W         closer look: moment numbers (12 15) or CLIP@START-END, one strip
  render STORY.json --work W --out F [--preview]
                                     build the film described by STORY.json and check it

Runs on Linux, macOS and Windows. The user's clips are only ever read: nothing here writes to,
moves or deletes a file in INBOX.
"""
import argparse, datetime as dt, json, math, os, re, shutil, subprocess, sys, tarfile, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOME = Path(os.environ.get("VIDEO_STORY_HOME", Path.home() / ".video-story"))
MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
FACES = "https://raw.githubusercontent.com/ShiqiYu/libfacedetection.train/master/onnx/yunet_n_640_640.onnx"
MODEL = "sherpa-onnx-whisper-turbo"
EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mts", ".mkv"}
RATE = 48000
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
            "date": date.isoformat(timespec="seconds"), "date_from": source, "mb": round(path.stat().st_size / 1e6)}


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


def audio(path, stream, start=0, seconds=None, rate=RATE, channels=2):
    import numpy as np
    if stream is None:
        return np.zeros((0, channels), np.float32)
    cut = ["-t", f"{seconds:.3f}"] if seconds else []
    r = ffmpeg("-v", "error", "-ss", f"{start:.3f}", *cut, "-i", path, "-map", f"0:{stream}",
               "-ac", channels, "-ar", rate, "-f", "f32le", "-")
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

def setup(_):
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            sys.exit(f"{tool} is missing. Windows: winget install Gyan.FFmpeg   macOS: brew install ffmpeg   Linux: apt-get install ffmpeg")
    have = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    for f in ("zscale", "tonemap", "vidstabdetect"):
        if f" {f} " not in have:
            print(f"warning: this ffmpeg has no {f} filter (needed for {'steady shots' if 'vid' in f else 'iPhone HDR clips'})")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "numpy", "opencv-python-headless", "pillow", "sherpa-onnx"], check=True)
    HOME.mkdir(parents=True, exist_ok=True)
    if not (HOME / "silero_vad.onnx").exists():
        urllib.request.urlretrieve(MODEL_URL + "silero_vad.onnx", HOME / "silero_vad.onnx")
    if not (HOME / "faces.onnx").exists():
        urllib.request.urlretrieve(FACES, HOME / "faces.onnx")
    if not (HOME / MODEL / "turbo-tokens.txt").exists():
        print("downloading the speech model (560 MB, once)")
        arc = HOME / "model.tar.bz2"
        urllib.request.urlretrieve(f"{MODEL_URL}{MODEL}.tar.bz2", arc)
        with tarfile.open(arc) as t:
            keep = [m for m in t.getmembers() if "int8" in m.name or m.name.endswith("tokens.txt")]
            t.extractall(HOME, members=keep, filter="data")
        arc.unlink()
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
            a0, b0 = max(0, seg.start - 5600), seg.start + len(seg.samples) + 3200  # a little air: the first word is easily lost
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
                t = cv2.resize(g, (9, 8), interpolation=cv2.INTER_AREA)
                rows.append({"sharp": float(cv2.Laplacian(g, cv2.CV_32F).var()), "light": float(g.mean()),
                             "faces": 0 if faces is None else len(faces), "face": round(float(size), 2),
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
            options.append({"clip": c["clip"], "in": t0, "out": t1, "score": round(score, 2), "faces": faces, "flags": flags,
                            "steady": .25 < shake, "voice": said > 1, "print": w[size // 2]["print"], "date": c["date"]})
        keep = []
        for o in sorted(options, key=lambda o: -o["score"]):
            if len(keep) == min(6, 1 + int(end // 25)):
                break
            if all(o["out"] + 3 <= k["in"] or k["out"] + 3 <= o["in"] for k in keep) and not (keep and o["flags"]):
                keep.append(o)
        for o in keep:                                                  # do not cut a sentence that starts or ends nearby
            for b, e, _ in c["speech"]:
                if e > o["in"] and b < o["out"] and e - b < 12:
                    o["in"], o["out"] = max(0, min(o["in"], b)), min(end, max(o["out"], e))
            o["in"], o["out"] = round(o["in"], 2), round(o["out"], 2)
            o["said"] = " ".join(t for b, e, t in c["speech"] if e > o["in"] and b < o["out"])
        found += keep
    found.sort(key=lambda o: -o["score"])
    chosen, twins, seen = [], [], set()
    for o in found:
        twin = next((k for k in chosen if not o["said"] and k["clip"] != o["clip"] and (k["print"] ^ o["print"]).bit_count() <= 5
                     and abs((dt.datetime.fromisoformat(k["date"]) - dt.datetime.fromisoformat(o["date"])).total_seconds()) < 600), None)
        if twin:
            twins.append((o["clip"], twin["clip"]))
        elif o["clip"] not in seen or len(chosen) < limit:
            chosen.append(o)
            seen.add(o["clip"])
    chosen.sort(key=lambda o: (o["date"], o["in"]))
    return chosen, twins


def scan(a):
    inbox, work = Path(a.inbox), Path(a.work)
    (work / "sheets").mkdir(parents=True, exist_ok=True)
    cat = work / "catalog.json"
    old = {c["clip"]: c for c in json.loads(cat.read_text("utf-8"))["clips"]} if cat.exists() else {}
    files = sorted(p for p in inbox.rglob("*") if p.suffix.lower() in EXTS and not p.name.startswith("."))
    clips, bad = [], []
    for p in files:
        rel = p.relative_to(inbox).as_posix()
        try:
            info = {"clip": rel, **probe(p)}
        except (SystemExit, ValueError, KeyError) as e:
            bad.append(f"{rel}: {str(e).splitlines()[-1]}")
            continue
        # DJI writes a small .LRF copy beside each clip: same film, far quicker to read
        light = next((q for q in (p.with_suffix(".LRF"), p.with_suffix(".lrf")) if q.exists()), None)
        prev = old.get(rel)
        if prev and (prev["seconds"], prev["mb"], prev["lang"], "track" in prev) == (info["seconds"], info["mb"], a.lang, True):
            info = {**prev, **info}
        else:
            info["lang"] = a.lang
            info["speech"] = [] if a.no_speech else speech(p, info["a"], a.lang)
            info["loud"] = loud_moments(p, info["a"])
            info["track"] = measure(light or p, probe(light) if light else info)
        info["_src"], info["_light"] = p, light
        clips.append(info)
        print(f"  {rel}  {clock(info['seconds'])}", flush=True)
    clips.sort(key=lambda c: c["date"])

    moments, twins = shortlist(clips, a.limit)
    src = {c["clip"]: (c["_light"] or c["_src"], probe(c["_light"]) if c["_light"] else c) for c in clips}
    for f in (work / "sheets").glob("*.jpg"):
        f.unlink()
    shots = []
    for i, m in enumerate(moments, 1):
        d = m["out"] - m["in"]
        shots += [(*src[m["clip"]], m["in"] + d * .2, f"{i}"), (*src[m["clip"]], m["in"] + d * .75, clock(d))]
    sheets(shots, work / "sheets" / "shortlist", 40)
    if a.overview:
        shots = []
        for i, c in enumerate(clips, 1):
            n = max(3, min(48, math.ceil(c["seconds"] / 4)))
            shots += [(*src[c["clip"]], (k + .5) * c["seconds"] / n, f"c{i} {clock((k + .5) * c['seconds'] / n)}") for k in range(n)]
        sheets(shots, work / "sheets" / "overview", 64)

    public = [{k: v for k, v in c.items() if k[0] != "_"} for c in clips]
    cat.write_text(json.dumps({"inbox": str(inbox.resolve()), "clips": public, "moments": moments}, ensure_ascii=False), "utf-8")
    number = {c["clip"]: i for i, c in enumerate(clips, 1)}
    md = ["CLIPS"]
    for i, c in enumerate(clips, 1):
        notes = ["vertical"] if c["h"] > c["w"] else []
        notes += ["no sound"] if c["a"] is None else []
        notes += ["date unreliable"] if "unreliable" in c["date_from"] else []
        md.append(" | ".join([f"{i} {c['clip']}", c["date"][5:16].replace("T", " "), f"{c['seconds']:.0f}s", *notes]))
    md += ["", "MOMENTS (number | clip | seconds | notes | what is said)"]
    for i, m in enumerate(moments, 1):
        notes = [f"{m['faces']} face{'s' * (m['faces'] > 1)}"] if m["faces"] else []
        md.append(" | ".join([str(i), str(number[m["clip"]]), f"{m['in']:g}-{m['out']:g}", ", ".join(notes + m["flags"]) or "-", m["said"]]).rstrip(" |"))
    md += [f"left out: {x} is nearly the same as {y}" for x, y in twins]
    (work / "shortlist.md").write_text("\n".join(md), "utf-8")
    (work / "words.md").write_text("\n".join(f"{number[c['clip']]} [{b:.1f}-{e:.1f}] {t}" for c in clips for b, e, t in c["speech"]), "utf-8")
    print(f"{len(clips)} clips, {clock(sum(c['seconds'] for c in clips))} in all -> {len(moments)} moments in {work / 'shortlist.md'}")
    for b in bad:
        print("could not read:", b)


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
    return Path(c["inbox"]), {x["clip"]: x for x in c["clips"]}, c["moments"]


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
        if x.isdigit() and 0 < int(x) <= len(moments):
            m = moments[int(x) - 1]
            name, start, end = m["clip"], m["in"], m["out"]
        else:
            m = re.fullmatch(r"(.+)@([\d.]+)-([\d.]+)", x)
            if not m or m[1] not in clips:
                sys.exit(f"{x}: give a moment number or CLIP@START-END")
            name, start, end = m[1], float(m[2]), float(m[3])
        c = clips[name]
        end = min(end, c["seconds"] - .05)
        shots += [(inbox / name, c, start + (end - start) * i / 7, clock(start + (end - start) * i / 7)) for i in range(8)]
        s = shake(inbox / name, c, start, end - start)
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
}


def check_story(st, clips):
    errs = []
    if not st.get("shots"):
        errs.append("the story has no shots")
    for i, s in enumerate(st.get("shots", []), 1):
        c = clips.get(s.get("clip"))
        if not c:
            errs.append(f"shot {i}: no clip called {s.get('clip')}")
        elif not 0 <= s["in"] < s["out"] <= c["seconds"] + .05:
            errs.append(f"shot {i}: {s['in']}-{s['out']} is outside {s['clip']} ({c['seconds']} s)")
        elif (s["out"] - s["in"]) / s.get("speed", 1) < 1:
            errs.append(f"shot {i}: shorter than a second")
        if s.get("into", "cut") not in ("cut", "dissolve", "black"):
            errs.append(f"shot {i}: into must be cut, dissolve or black")
    for i, s in enumerate(st.get("sounds", []), 1):
        c = clips.get(s.get("clip"))
        if not c or c["a"] is None or not 0 <= s["in"] < s["out"] <= c["seconds"] + .05:
            errs.append(f"sound {i}: check the clip and its times")
    if st.get("look", "soft") not in LOOKS:
        errs.append(f"look must be one of {', '.join(LOOKS)}")
    if st.get("music") and not Path(st["music"]["file"]).exists():
        errs.append("the music file is missing")
    if errs:
        sys.exit("story.json needs fixing:\n  " + "\n  ".join(errs))


def title_card(st, W, H, path):
    from PIL import Image, ImageDraw, ImageFilter
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    big, small = font(round(H * .085)), font(round(H * .036))
    for blur, colour in ((H / 90, (0, 0, 0, 170)), (0, (255, 255, 255, 255))):
        d = ImageDraw.Draw(im)
        d.text((W / 2, H * .47), st["title"], font=big, fill=colour, anchor="mm")
        d.text((W / 2, H * .56), st.get("subtitle", ""), font=small, fill=colour, anchor="mm")
        if blur:
            im = im.filter(ImageFilter.GaussianBlur(blur))
    im.save(path)


def shot_video(job):
    """One shot, cut from the original, in the film's size, rate and colour."""
    i, s, c, src, nf, W, H, fps, look_, tmp, fin, fout, title = job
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
    z = s.get("zoom", 1)
    if z > 1:  # x, y: -1 left/top .. 1 right/bottom
        pre.append(f"crop=iw/{z}:ih/{z}:(iw-ow)*{(s.get('x', 0) + 1) / 2}:(ih-oh)*{(s.get('y', 0) + 1) / 2}")
    fit = f"scale={W}:{H}:force_original_aspect_ratio="
    ratio = (c["w"] / c["h"]) / (W / H)
    if .7 < ratio < 1.35:      # close to the film's shape: fill it
        g = ",".join([*pre, f"{fit}increase:flags=lanczos", f"crop={W}:{H}", *to_sdr(c)])
    else:                      # vertical clip: whole picture over a soft, dark copy of itself
        g = (",".join([*pre, f"{fit}decrease:flags=lanczos", *to_sdr(c)]) + ",split[f][b];"
             f"[b]scale={W // 8 * 2}:{H // 8 * 2}:force_original_aspect_ratio=increase,crop={W // 8 * 2}:{H // 8 * 2},gblur=12,"
             f"eq=brightness=-0.12,scale={W}:{H}[bb];[bb][f]overlay=(W-w)/2:(H-h)/2")
    tail = [f"fps={fps}", *LOOKS[look_], "tpad=stop_mode=clone:stop_duration=1", "setsar=1", "format=yuv420p"]
    inputs = []
    if title:
        inputs = ["-loop", "1", "-framerate", str(fps), "-t", "4.6", "-i", title]
        g += "," + ",".join(tail) + "[m];[1:v]format=rgba,fade=in:st=0.6:d=0.8:alpha=1,fade=out:st=3.6:d=0.9:alpha=1[t];[m][t]overlay=eof_action=pass"
        tail = []
    if fin:
        tail.append(f"fade=in:d={fin}")
    if fout:
        tail.append(f"fade=out:st={sec - fout}:d={fout}")
    g += ("," + ",".join(tail) if tail else "") + "[v]"
    ffmpeg("-v", "error", *cut, *inputs, "-filter_complex", f"[0:{c['v']}]" + g, "-map", "[v]", "-frames:v", nf, "-an",
           "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-video_track_timescale", 90000,
           "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", out, cwd=tmp)
    return out


def shot_sound(mix, src, c, start, end, at, gain, lead, tail, level=True):
    """Lay a stretch of a clip's sound on the film. lead/tail let it start before or outlast its picture."""
    import numpy as np
    if c["a"] is None:
        return
    lead, tail = min(lead, start, at), min(tail, max(0, c["seconds"] - end))
    x = audio(src, c["a"], start - lead, end - start + lead + tail).copy()
    if not len(x):
        return
    if level:  # halfway towards a common level, so quiet clips are not lost and loud ones do not jump out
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


def render(a):
    import numpy as np
    inbox, clips, moments = load_catalog(a.work)
    st = json.loads(Path(a.story).read_text("utf-8"))
    for i, s in enumerate(st.get("shots", [])):           # {"m": 12} is shortlisted moment 12; anything written beside it wins
        if "m" in s:
            if not 0 < s["m"] <= len(moments):
                sys.exit(f"shot {i + 1}: there is no moment {s['m']}")
            m = moments[s["m"] - 1]
            st["shots"][i] = {**{k: m[k] for k in ("clip", "in", "out", "steady", "voice")}, **s}
    check_story(st, clips)
    shots = st["shots"]
    W, H = (1280, 720) if a.preview else (1920, 1080)
    fps = st.get("fps")
    if not fps:  # the rate most of the chosen footage was filmed at, so the least is converted
        votes = {}
        for s in shots:
            f = clips[s["clip"]]["fps"]
            r = 25 if abs(f / 25 - round(f / 25)) < .02 else 24 if abs(f - 24) < .1 else 30
            votes[r] = votes.get(r, 0) + s["out"] - s["in"]
        fps = max(votes, key=votes.get)
    tmp = Path(a.work).resolve() / ("preview" if a.preview else "final")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    D = round(.8 * fps)                                   # dissolve, in frames
    end_fade = st.get("end_fade", 1.5)
    title = None
    if st.get("title"):
        title = tmp / "title.png"
        title_card(st, W, H, title)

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
        jobs.append((i, s, c, inbox / s["clip"], nf, W, H, fps, st.get("look", "soft"), tmp,
                     .6 if i == 0 or into == "black" else 0,
                     end_fade if nxt is None else .6 if nxt == "black" else 0,
                     title if i == st.get("title_on", 1) - 1 else None))
    total = pos / fps
    with ThreadPoolExecutor(2) as ex:
        parts = list(ex.map(shot_video, jobs))

    mix = np.zeros((round(total * RATE), 2), np.float32)
    voice = np.zeros(len(mix), np.float32)
    for (i, s, c, src, nf, *_), p in zip(jobs, at):
        if s.get("speed", 1) == 1 and not s.get("mute"):
            half = .4 if s.get("into") == "dissolve" else .12
            shot_sound(mix, src, c, s["in"], s["in"] + nf / fps, p / fps, s.get("gain", 0), s.get("lead", half), s.get("tail", .12))
            if s.get("voice"):
                voice[int(p / fps * RATE):int((p + nf) / fps * RATE)] = 1
    for s in st.get("sounds", []):
        shot_sound(mix, inbox / s["clip"], clips[s["clip"]], s["in"], s["out"], s["at"], s.get("gain", 0), .4, .4)
        voice[int(s["at"] * RATE):int((s["at"] + s["out"] - s["in"]) * RATE)] = 1
    m = st.get("music")
    if m:
        x = audio(m["file"], 0, m.get("from", 0), total)[:len(mix)].copy()
        rms = 20 * math.log10(float(np.sqrt((x ** 2).mean())) + 1e-6)
        # lower the music 12 dB under voices, easing over about a second
        env = np.interp(np.arange(len(x)), np.arange(0, len(mix), RATE // 100),
                        np.convolve(np.pad(voice[::RATE // 100], 50, "edge"), np.ones(101) / 101, "valid"))
        db = m.get("level", -26) - rms - 12 * env
        fade = np.minimum(1, np.minimum(np.arange(len(x)) / RATE / 1.0, (len(x) - np.arange(len(x))) / RATE / 3.0))
        mix[:len(x)] += x * (10 ** (db / 20) * fade)[:, None].astype(np.float32)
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
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg("-v", "error", *inputs, *raw, "-filter_complex", ";".join(g), "-map", "[v]", "-map", f"{len(parts)}:a",
           "-af", af, "-ar", RATE, "-c:v", "libx264", "-preset", "veryfast" if a.preview else "medium", "-crf", 25 if a.preview else 19,
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-colorspace", "bt709", "-color_primaries", "bt709",
           "-color_trc", "bt709", "-metadata", f"title={st.get('title', '')}",
           "-metadata", f"creation_time={min(clips[s['clip']]['date'] for s in shots)}", out)
    review(out, total, [p / fps for p in at], shots, Path(a.work))
    shutil.rmtree(tmp, ignore_errors=True)


def review(out, total, starts, shots, work):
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
    tile([(im, l) for im, (_, l) in zip(ims, ts) if im is not None], 8, 240, work / "film.jpg")
    print("start and end of every shot ->", work / "film.jpg")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(required=True)
    q = s.add_parser("setup"); q.set_defaults(f=setup)
    q = s.add_parser("scan"); q.add_argument("inbox"); q.add_argument("--work", required=True)
    q.add_argument("--lang", default="it"); q.add_argument("--no-speech", action="store_true")
    q.add_argument("--limit", type=int, default=40, help="moments to keep")
    q.add_argument("--overview", action="store_true", help="also make sheets of every clip, start to end"); q.set_defaults(f=scan)
    q = s.add_parser("look"); q.add_argument("stretch", nargs="+"); q.add_argument("--work", required=True); q.set_defaults(f=look)
    q = s.add_parser("render"); q.add_argument("story"); q.add_argument("--work", required=True)
    q.add_argument("--out", required=True); q.add_argument("--preview", action="store_true"); q.set_defaults(f=render)
    a = p.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
