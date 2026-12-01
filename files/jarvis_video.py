"""
Jarvis Video: AI video generation with reference pictures.

Providers (pick whichever account you have):
  - Kling 3.0 via fal.ai      (fal.ai API key)       - top-ranked quality, start/end frames, references
  - Google Gemini Omni Flash  (Google AI Studio key) - up to 15 s, native audio, edit videos by chat

Reference images can be used as:
  "reference"   - a character / object / style to keep in the video
  "start"       - the first frame
  "end"         - the last frame
"""

import base64
import datetime
import io
import json
import os
import re
import time
import urllib.error
import urllib.request

HOME = os.path.expanduser("~")


def videos_dir():
    for p in (os.path.join(HOME, "Videos"), os.path.join(HOME, "OneDrive", "Videos")):
        if os.path.isdir(p):
            return os.path.join(p, "Jarvis Videos")
    return os.path.join(HOME, "Jarvis Videos")


PROVIDERS = {
    "local": "FREE: On my PC (LTX-Video)",
    "web": "FREE: Kling website (daily free credits)",
    "kling": "Kling 3.0 (fal.ai, paid)",
    "omni": "Google Gemini Omni (paid)",
}
FREE = ("local", "web")
QUALITY = {
    "local": {"Fast (480p)": "fast", "Better (512p)": "better"},
    "web": {"Free credits": "web"},
    "kling": {"Standard (720p)": "standard", "Pro (1080p, best)": "pro"},
    "omni": {"Draft (360p, cheapest)": "360p", "HD (720p)": "720p", "Full HD (1080p)": "1080p", "4K": "4k"},
}
DEFAULT_QUALITY = {"local": "Fast (480p)", "web": "Free credits", "kling": "Standard (720p)", "omni": "HD (720p)"}
ASPECTS = {"local": ["16:9", "9:16", "1:1"], "web": ["16:9", "9:16", "1:1"],
           "kling": ["16:9", "9:16", "1:1"], "omni": ["16:9", "9:16"]}
MAX_REFS = {"local": 0, "web": 4, "kling": 4, "omni": 6}
KLING_FREE_SITE = "https://app.klingai.com/global/"

# Approximate list prices in US dollars per second of video (Nov 2026). Estimates only.
PRICE = {
    ("kling", "standard", False): 0.084, ("kling", "standard", True): 0.112,
    ("kling", "pro", False): 0.13, ("kling", "pro", True): 0.17,
    ("omni", "360p"): 0.02, ("omni", "720p"): 0.07, ("omni", "1080p"): 0.105, ("omni", "4k"): 0.21,
}

OMNI_MODELS = ["gemini-omni-1.2-flash", "gemini-omni-1.1-flash"]
KLING_T2V = "fal-ai/kling-video/v3/{tier}/text-to-video"
KLING_REF = "fal-ai/kling-video/o3/{tier}/reference-to-video"


class VideoError(Exception):
    pass


def estimate_cost(provider, quality, seconds, audio=True):
    if provider in FREE:
        return 0.0
    if provider == "kling":
        rate = PRICE.get(("kling", quality, bool(audio)), 0.112)
    else:
        rate = PRICE.get(("omni", quality), 0.07)
    return round(rate * seconds, 2)


def load_image_b64(path, max_side=1536):
    """Read an image, shrink it if huge, return (base64, mime)."""
    from PIL import Image
    img = Image.open(path)
    img = img.convert("RGB")
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode(), "image/jpeg"


def slug(text, n=40):
    s = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    s = re.sub(r"\s+", "_", s)[:n].strip("_")
    return s or "video"


def output_path(prompt):
    folder = videos_dir()
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    return os.path.join(folder, f"{slug(prompt)}_{stamp}.mp4")


def _download(url, path, headers=None, timeout=300):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(path, "wb") as f:
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
    if os.path.getsize(path) < 1000:
        raise VideoError("The downloaded video was empty.")
    return path


def friendly_error(text):
    t = str(text).lower()
    if any(w in t for w in ("safety", "blocked", "policy", "violat", "prohibited", "content_filter", "nsfw")):
        return "The video service blocked that idea for safety reasons. Try describing it differently."
    if any(w in t for w in ("person", "people", "minor", "face")) and "not supported" in t:
        return "The video service won't use that picture because it shows a real person. Try a different picture."
    if any(w in t for w in ("401", "403", "api key", "unauthor", "permission", "invalid key")):
        return "The video key didn't work. Check it in Settings, Video AI."
    if any(w in t for w in ("billing", "credit", "balance", "quota", "payment", "insufficient")):
        return "The video account is out of credits or needs billing turned on."
    if "429" in t or "rate" in t:
        return "The video service is busy. Wait a minute and try again."
    return "The video didn't work: " + str(text)[:160]


# =====================================================================
class Job:
    def __init__(self, prompt, provider="kling", quality="standard", seconds=8, aspect="16:9",
                 audio=True, images=None, edit_of=None):
        self.prompt = prompt.strip()
        self.provider = provider
        self.quality = quality
        self.seconds = max(3, min(15, int(seconds)))
        self.aspect = aspect if aspect in ASPECTS[provider] else "16:9"
        self.audio = audio
        self.images = images or []          # list of (path, role)
        self.edit_of = edit_of              # Omni interaction id to edit
        self.final_prompt = self.prompt     # after AI enhancement

    def refs(self):
        return [p for p, r in self.images if r == "reference"][:MAX_REFS[self.provider]]

    def frame(self, role):
        hit = next((p for p, r in self.images if r == role), None)
        if self.provider == "local" and role == "start" and not hit:
            # the free engine can't copy characters, so a reference picture becomes the first frame
            hit = next((p for p, r in self.images if r == "reference"), None)
        return hit

    def cost(self):
        return estimate_cost(self.provider, self.quality, self.seconds, self.audio)


# =====================================================================
def enhance_prompt(client, model, job):
    """Claude looks at the idea (and the reference pictures) and writes a pro video prompt."""
    refs, start, end = job.refs(), job.frame("start"), job.frame("end")
    if job.provider == "kling":
        tags = [f"@Image{i + 1}" for i in range(len(refs))]
        frame_note = ("The first frame is given as a start image." if start else "") + \
                     (" The last frame is given as an end image." if end else "")
    else:
        offset = (1 if start else 0) + (1 if end else 0)
        tags = [f"<IMAGE_REF_{i + offset}>" for i in range(len(refs))]
        frame_note = ("Use <FIRST_FRAME> for the opening frame. " if start else "") + \
                     ("Use <LAST_FRAME> for the final frame." if end else "")
    content = []
    for i, p in enumerate(refs):
        b64, mime = load_image_b64(p, 1024)
        content.append({"type": "text", "text": f"Reference picture {tags[i]}:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
    for role, p in (("START frame", start), ("END frame", end)):
        if p:
            b64, mime = load_image_b64(p, 1024)
            content.append({"type": "text", "text": f"{role} picture:"})
            content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
    content.append({"type": "text", "text": (
        f"The user's video idea: \"{job.prompt}\"\n\n"
        f"Write the prompt for a {job.seconds}-second {job.aspect} AI video"
        f"{' with sound' if job.audio else ' (no sound)'}.\n"
        + (f"Refer to the reference pictures with these exact tags: {', '.join(tags)}. " if tags else "")
        + frame_note + "\n"
        "Make it look GOOD: describe the subject clearly, the action beat by beat, camera movement "
        "(e.g. slow dolly-in, orbit, tracking shot), lens and lighting, style, mood, and "
        + ("sound effects / music / short dialogue in quotes. " if job.audio else "visual detail. ")
        + "Keep what the user asked for; don't add unrelated things. Under 130 words. "
        "Kid-friendly. Never name or imitate real people. Reply with ONLY the prompt.")})
    resp = client.messages.create(
        model=model, max_tokens=600,
        system="You are an expert AI-video director and prompt writer (Kling, Veo, Gemini Omni).",
        messages=[{"role": "user", "content": content}])
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip().strip('"')
    return text or job.prompt


# =====================================================================
class KlingProvider:
    """Kling 3.0 through fal.ai (uses the official fal-client library)."""

    def __init__(self, key):
        self.key = key.strip()

    def generate(self, job, progress=lambda s: None):
        try:
            import fal_client
        except Exception:
            raise VideoError("The fal-client library is missing. Run SETUP JARVIS again.")
        client = fal_client.SyncClient(key=self.key)
        refs, start, end = job.refs(), job.frame("start"), job.frame("end")
        args = {"prompt": job.final_prompt, "duration": str(job.seconds),
                "aspect_ratio": job.aspect, "generate_audio": bool(job.audio)}
        if refs or start or end:
            progress("Uploading your reference pictures...")
            up = lambda p: client.upload_file(p)
            if refs:
                args["image_urls"] = [up(p) for p in refs]
            if start:
                args["start_image_url"] = up(start)
            if end:
                args["end_image_url"] = up(end)
            model = KLING_REF.format(tier=job.quality)
        else:
            model = KLING_T2V.format(tier=job.quality)

        def on_update(u):
            name = type(u).__name__
            if name == "Queued":
                pos = getattr(u, "position", None)
                progress(f"Waiting in line{f' (position {pos})' if pos is not None else ''}...")
            elif name == "InProgress":
                progress("Rendering your video...")

        progress("Sending to Kling 3.0...")
        try:
            result = client.subscribe(model, arguments=args, with_logs=False, on_queue_update=on_update,
                                      interval=2.0)
        except Exception as e:
            raise VideoError(friendly_error(e))
        url = ((result or {}).get("video") or {}).get("url")
        if not url:
            raise VideoError("Kling didn't send a video back.")
        progress("Downloading your video...")
        path = _download(url, output_path(job.prompt))
        return path, None


class OmniProvider:
    """Google Gemini Omni Flash through the Gemini API (Interactions)."""
    BASE = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, key):
        self.key = key.strip()

    def _post(self, body, timeout=900):
        req = urllib.request.Request(self.BASE + "/interactions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": self.key},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise VideoError(f"{e.code}: {e.read().decode(errors='replace')[:400]}")

    def _get(self, url, timeout=60):
        req = urllib.request.Request(url, headers={"x-goog-api-key": self.key})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    @staticmethod
    def _find_video(obj):
        """Find {"type": "video", "data"/"uri": ...} anywhere in the response."""
        if isinstance(obj, dict):
            if obj.get("type") == "video" and (obj.get("data") or obj.get("uri")):
                return obj
            for v in obj.values():
                hit = OmniProvider._find_video(v)
                if hit:
                    return hit
        elif isinstance(obj, list):
            for v in obj:
                hit = OmniProvider._find_video(v)
                if hit:
                    return hit
        return None

    def generate(self, job, progress=lambda s: None):
        refs, start, end = job.refs(), job.frame("start"), job.frame("end")
        parts = []
        for p in [x for x in (start, end) if x] + refs:
            b64, mime = load_image_b64(p)
            parts.append({"type": "image", "data": b64, "mime_type": mime})
        prompt = job.final_prompt
        if f"{job.seconds}" not in prompt:
            prompt += f" ({job.seconds}-second video{'' if job.audio else ', no sound'})"
        if start and "<FIRST_FRAME>" not in prompt:
            prompt = "<FIRST_FRAME> is the opening frame. " + prompt
        if end and "<LAST_FRAME>" not in prompt:
            prompt += " End on <LAST_FRAME>."
        fmt = {"type": "video", "aspect_ratio": job.aspect, "resolution": job.quality,
               "delivery": "uri", "duration": job.seconds}
        if job.edit_of:
            body_input = prompt
        else:
            body_input = parts + [{"type": "text", "text": prompt}] if parts else prompt

        progress("Rendering your video with Gemini Omni (this can take a few minutes)...")
        resp, last_err = None, None
        for model in OMNI_MODELS:
            body = {"model": model, "input": body_input, "response_format": dict(fmt)}
            if job.edit_of:
                body["previous_interaction_id"] = job.edit_of
            for attempt in range(2):
                try:
                    resp = self._post(body)
                    break
                except VideoError as e:
                    last_err = e
                    msg = str(e).lower()
                    if attempt == 0 and "duration" in msg and msg.startswith("400"):
                        body["response_format"].pop("duration", None)     # older model: no duration field
                        continue
                    break
            if resp:
                break
            if not (last_err and str(last_err).startswith("404")):
                break                                                    # only try the next model on "not found"
        if not resp:
            raise VideoError(friendly_error(last_err))

        vid = self._find_video(resp)
        if not vid:
            raise VideoError(friendly_error(json.dumps(resp)[:300]))
        path = output_path(job.prompt)
        if vid.get("data"):
            with open(path, "wb") as f:
                f.write(base64.b64decode(vid["data"]))
        else:
            uri = vid["uri"]
            m = re.search(r"(files/[\w-]+)", uri)
            if m:
                progress("Finishing up...")
                for _ in range(120):                                     # wait until the file is ready
                    try:
                        state = self._get(f"{self.BASE}/{m.group(1)}").get("state", "ACTIVE")
                    except Exception:
                        state = "ACTIVE"
                    if state == "ACTIVE":
                        break
                    if state == "FAILED":
                        raise VideoError("Google couldn't finish the video file.")
                    time.sleep(3)
                url = f"{self.BASE}/{m.group(1)}:download?alt=media"
            else:
                url = uri
            progress("Downloading your video...")
            _download(url, path, headers={"x-goog-api-key": self.key})
        return path, resp.get("id")


# =====================================================================
# FREE option 1: run LTX-Video on this PC's NVIDIA graphics card
# =====================================================================
def engine_dir():
    base = os.environ.get("APPDATA", HOME)
    return os.path.join(base, "Jarvis", "video_engine")


def engine_python():
    return os.path.join(engine_dir(), "venv", "Scripts", "python.exe")


def engine_installed():
    return os.path.exists(os.path.join(engine_dir(), "installed.ok")) and os.path.exists(engine_python())


def base_python():
    """The Python that SETUP JARVIS installed (used to build the free engine)."""
    p = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Python", "Python312", "python.exe")
    if os.path.exists(p):
        return p
    try:
        import subprocess
        out = subprocess.run(["py", "-3.12", "-c", "import sys;print(sys.executable)"], capture_output=True,
                             text=True, timeout=15, creationflags=0x08000000).stdout.strip()
        return out if out and os.path.exists(out) else None
    except Exception:
        return None


def gpu_info():
    """Returns (name, vram_gb) of the NVIDIA card, or (None, 0)."""
    import subprocess
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=15, creationflags=0x08000000).stdout
        line = out.strip().splitlines()[0]
        name, mem = [x.strip() for x in line.split(",")[:2]]
        return name, round(float(mem) / 1024, 1)
    except Exception:
        return None, 0


def pc_check():
    """Can this PC run the free engine? Returns (ok, message)."""
    name, vram = gpu_info()
    if not name:
        return False, ("No NVIDIA graphics card found. The free on-PC engine needs one. "
                       "You can still use the free Kling website option.")
    if vram < 7.5:
        return False, (f"Your {name} has {vram:g} GB of video memory, but the free engine needs at least 8 GB. "
                       "Use the free Kling website option instead.")
    free_gb = 0
    try:
        import shutil
        free_gb = shutil.disk_usage(os.environ.get("APPDATA", HOME)).free / 1e9
    except Exception:
        pass
    if free_gb and free_gb < 30:
        return False, f"You need about 30 GB of free disk space for the free engine, and you have {free_gb:.0f} GB."
    ram_note = ""
    try:
        import psutil
        ram = psutil.virtual_memory().total / 1e9
        if ram < 15:
            ram_note = f" Heads up: your PC has {ram:.0f} GB of RAM; 16 GB or more works best."
    except Exception:
        pass
    return True, f"Your {name} ({vram:g} GB) can run free videos.{ram_note}"


def engine_present():
    """True if anything of the free engine is on the PC (also a half-finished install)."""
    return os.path.isdir(engine_dir())


def engine_size_gb():
    total = 0
    for root, _, files in os.walk(engine_dir()):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total / 1e9


def uninstall_engine(progress=lambda s: None):
    """Removes the free video engine completely: its private Python, PyTorch, the ~20 GB AI model, and the
    download cache it filled. Your finished videos (in Videos/Jarvis Videos) are NOT touched.
    Returns the number of GB freed."""
    import shutil
    import subprocess
    d = engine_dir()
    if not os.path.isdir(d):
        return 0.0
    gb = engine_size_gb()
    # 1. stop anything still running from the engine (an unfinished video or the installer)
    try:
        import psutil
        low = os.path.normcase(os.path.abspath(d))
        for p in psutil.process_iter(["exe", "cmdline"]):
            try:
                exe = os.path.normcase(p.info.get("exe") or "")
                cmd = os.path.normcase(" ".join(p.info.get("cmdline") or []))
                if exe.startswith(low) or low in cmd:
                    p.kill()
            except Exception:
                pass
        time.sleep(1)
    except Exception:
        pass
    # 2. mark it as not installed first, so Jarvis stops offering it even if a file is stuck
    try:
        os.remove(os.path.join(d, "installed.ok"))
    except OSError:
        pass
    # 3. empty pip's download cache (PyTorch alone leaves ~3 GB there)
    py = engine_python()
    if os.path.exists(py):
        progress("Clearing the download cache...")
        try:
            subprocess.run([py, "-m", "pip", "cache", "purge"], capture_output=True, timeout=300,
                           creationflags=0x08000000)
        except Exception:
            pass
    # 4. delete the engine folder (models included)
    progress("Deleting the engine and its AI model...")

    def force(func, path, _exc):                     # read-only files: make writable, try again
        try:
            os.chmod(path, 0o666)
            func(path)
        except Exception:
            pass
    for _ in range(3):
        shutil.rmtree(d, onerror=force)
        if not os.path.exists(d):
            break
        time.sleep(1.5)
    if os.path.exists(d):
        left = engine_size_gb()
        raise VideoError(f"Most of it is gone, but {left:.1f} GB is still in use. Restart your PC and say "
                         "uninstall the free video engine again to finish.")
    return gb


def write_installer(worker_src):
    """Creates the one-click installer .bat for the free engine and returns its path."""
    d = engine_dir()
    os.makedirs(d, exist_ok=True)
    import shutil
    worker = os.path.join(d, "jarvis_local_video.py")
    shutil.copyfile(worker_src, worker)
    py = base_python()
    if not py:
        raise VideoError("I couldn't find Python 3.12. Run SETUP JARVIS again first.")
    hf = os.path.join(d, "models")
    vpy = engine_python()
    bat = os.path.join(d, "install_free_video_engine.bat")
    lines = [
        "@echo off", "title Jarvis FREE Video Engine Setup", "color 0E",
        "echo.", "echo   Installing Jarvis's FREE video engine (LTX-Video).",
        "echo   This downloads about 3 GB of tools, then about 20 GB of AI model.",
        "echo   It can take 20-60 minutes. Keep this window open.", "echo.",
        f'if exist "{os.path.join(d, "installed.ok")}" del "{os.path.join(d, "installed.ok")}"',
        "echo [1/4] Making a private Python for the engine...",
        f'"{py}" -m venv "{os.path.join(d, "venv")}"',
        "if errorlevel 1 goto fail",
        f'"{vpy}" -m pip install --quiet --disable-pip-version-check --upgrade pip',
        "echo [2/4] Installing PyTorch for NVIDIA graphics cards (big download)...",
        f'"{vpy}" -m pip install --disable-pip-version-check torch --index-url https://download.pytorch.org/whl/cu128',
        "if errorlevel 1 goto fail",
        "echo [3/4] Installing the video tools...",
        f'"{vpy}" -m pip install --disable-pip-version-check "diffusers>=0.33" transformers accelerate '
        "sentencepiece protobuf imageio imageio-ffmpeg pillow huggingface_hub",
        "if errorlevel 1 goto fail",
        "echo [4/4] Downloading the LTX-Video model (about 20 GB, first time only)...",
        f'"{vpy}" "{worker}" --download "{hf}"',
        "if errorlevel 1 goto fail",
        f'echo ok> "{os.path.join(d, "installed.ok")}"',
        "echo.", "echo   DONE! Jarvis can now make FREE videos. You can close this window.",
        "pause", "exit /b 0",
        ":fail", "echo.", "echo   Something went wrong. Take a screenshot of this window and send it to Claude.",
        "pause", "exit /b 1",
    ]
    with open(bat, "w", encoding="utf-8", newline="") as f:       # newline="" so Windows doesn't double the line breaks
        f.write("\r\n".join(lines) + "\r\n")
    return bat


class LocalProvider:
    """FREE: LTX-Video on this PC."""

    def generate(self, job, progress=lambda s: None):
        if not engine_installed():
            raise VideoError("The free video engine isn't installed yet. Open Settings, Video AI, and click "
                             "Install free video engine.")
        import subprocess
        d = engine_dir()
        out = output_path(job.prompt)
        images = [[p, r] for p, r in job.images if r in ("start", "end")]
        start = job.frame("start")
        if start and not any(r == "start" for _, r in images):
            images.append([start, "start"])
        job_file = os.path.join(d, "job.json")
        with open(job_file, "w", encoding="utf-8") as f:
            json.dump({"prompt": job.final_prompt, "seconds": job.seconds, "aspect": job.aspect,
                       "quality": job.quality, "images": images, "out": out,
                       "hf_home": os.path.join(d, "models")}, f)
        proc = subprocess.Popen([engine_python(), os.path.join(d, "jarvis_local_video.py"), job_file],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", creationflags=0x08000000)
        result, error = None, None
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("PROGRESS"):
                parts = line.split(" ", 2)
                progress(parts[2] if len(parts) > 2 else "Working...")
            elif line.startswith("DONE"):
                result = line[5:].strip()
            elif line.startswith("ERROR"):
                error = line[6:].strip()
        proc.wait()
        if error or not result or not os.path.exists(result):
            raise VideoError(error or "The free engine stopped without making a video.")
        return result, None


# =====================================================================
# FREE option 2: Jarvis writes the prompt, you use Kling's free daily credits on their website
# =====================================================================
class WebProvider:
    def __init__(self, copy_fn=None, open_fn=None):
        self.copy_fn = copy_fn
        self.open_fn = open_fn

    def generate(self, job, progress=lambda s: None):
        import webbrowser
        text = job.final_prompt
        if self.copy_fn:
            self.copy_fn(text)
        (self.open_fn or webbrowser.open)(KLING_FREE_SITE)
        pics = [p for p, _ in job.images]
        if pics:
            try:
                import subprocess
                subprocess.Popen(["explorer", "/select,", pics[0]])     # so you can drag the picture in
            except Exception:
                pass
        return None, None


def make_provider(provider, keys):
    if provider == "local":
        return LocalProvider()
    if provider == "web":
        return WebProvider()
    if provider == "kling":
        if not keys.get("fal_key"):
            raise VideoError("Add a fal.ai key in Settings, Video AI, to use Kling.")
        return KlingProvider(keys["fal_key"])
    if not keys.get("google_key"):
        raise VideoError("Add a Google AI Studio key in Settings, Video AI, to use Gemini Omni.")
    return OmniProvider(keys["google_key"])


def pick_provider(config):
    choice = config.get("video_provider", "auto")
    if choice == "local" and engine_installed():
        return "local"
    if choice == "web":
        return "web"
    if choice in ("kling", "omni") and config.get("fal_key" if choice == "kling" else "google_key"):
        return choice
    # auto: free on-PC engine first if installed, then paid keys, then the free website
    if engine_installed():
        return "local"
    if config.get("fal_key"):
        return "kling"
    if config.get("google_key"):
        return "omni"
    return "web"
