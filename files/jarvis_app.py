"""
J.A.R.V.I.S. desktop app
Run:   python jarvis_app.py
Build: double-click "SETUP JARVIS.bat"  ->  Jarvis.exe on your Desktop
"""

import datetime
import glob
import math
import os
import platform
import queue
import random
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser

# apps Jarvis opens (including a new Jarvis after an update) must not inherit this exe's temp-folder settings
os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"


def _setup_https():
    """Trust both Windows' certificates AND a built-in up-to-date list (certifi).
    Windows only downloads some website certificates when Edge first visits a site, so without this
    some services (like Google Gemini) can fail with 'certificate verify failed' on some PCs."""
    try:
        import ssl
        import urllib.request
        ctx = ssl.create_default_context()
        try:
            import certifi
            ctx.load_verify_locations(certifi.where())
        except Exception:
            pass
        urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx)))
    except Exception:
        pass


_setup_https()


def _isolate_child_processes():
    """Jarvis.exe tells Windows to load its helper files from its temporary folder (_MEI...). Windows passes that
    on to every app Jarvis opens (Discord, Spotify, Ollama...), and those apps then hold Jarvis's files open,
    so when Jarvis closes Windows can't delete the folder: "Failed to remove temporary directory".
    Fix: switch that setting off just while starting another program, then switch it back on."""
    if not (getattr(sys, "frozen", False) and platform.system() == "Windows"):
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        mei = getattr(sys, "_MEIPASS", None)
        lock = threading.RLock()

        def run_clean(fn, *a, **kw):
            with lock:
                k32.SetDllDirectoryW(None)
                try:
                    return fn(*a, **kw)
                finally:
                    if mei:
                        k32.SetDllDirectoryW(mei)

        orig_exec = subprocess.Popen._execute_child

        def _execute_child(self, *a, **kw):
            return run_clean(orig_exec, self, *a, **kw)
        subprocess.Popen._execute_child = _execute_child
        orig_start = os.startfile

        def startfile(*a, **kw):
            return run_clean(orig_start, *a, **kw)
        os.startfile = startfile
    except Exception:
        pass


def _clean_old_temp_folders():
    """Each time Jarvis.exe runs it unpacks into a temp folder (~200 MB). Delete leftovers from older runs."""
    if not getattr(sys, "frozen", False):
        return
    import shutil
    import tempfile
    mine = os.path.normcase(os.path.abspath(getattr(sys, "_MEIPASS", "") or ""))
    for d in glob.glob(os.path.join(tempfile.gettempdir(), "_MEI*")):
        try:
            if os.path.normcase(os.path.abspath(d)) == mine or time.time() - os.path.getmtime(d) < 3600:
                continue
            if not os.path.exists(os.path.join(d, "jarvis.ico")):        # only Jarvis's own leftovers
                continue
            shutil.rmtree(d, ignore_errors=True)
        except Exception:
            pass


_isolate_child_processes()

# ---------- optional libraries (the app still opens without them) ----------
try:
    import pyttsx3
except Exception:
    pyttsx3 = None
try:
    import speech_recognition as sr
except Exception:
    sr = None
try:
    import pyautogui
except Exception:
    pyautogui = None
try:
    import anthropic
except Exception:
    anthropic = None
import json
from jarvis_apps import AppFinder, parse_open, parse_close
from jarvis_brain import Memory, AIBrain, MODELS, DEFAULT_MODEL
import jarvis_tools as jt
import jarvis_spotify as spot
import jarvis_dj
import jarvis_video as jv
import jarvis_extras as jx
try:
    import jarvis_free_ai as jf
except Exception:
    jf = None

VERSION = "1.5.4"                       # update checker compares this
DEFAULT_UPDATE_REPO = "DRIZCLIPZ/Jarvis"       # where updates come from (GitHub releases)
VERSION_SHORT = ".".join(VERSION.split(".")[:2])   # shown as "Version 1.0"
try:
    from jarvis_voice import VOICES, DEFAULT_VOICE, neural_wav, custom_wav, CUSTOM_VOICE, CUSTOM_PROVIDERS, parse_voice_id
except Exception:
    VOICES, DEFAULT_VOICE, neural_wav = {"Offline Windows voice": (None, False)}, "Offline Windows voice", None
    custom_wav = parse_voice_id = None
    CUSTOM_VOICE, CUSTOM_PROVIDERS = "Custom voice", {}

WAKE_WORD = "jarvis"
IS_WINDOWS = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"

try:
    from PIL import ImageTk, Image as PILImage
    from jarvis_orb import Orb, make_boot_sound, make_shutdown_sound, BOOT_SECONDS, BOOT_LINES
    from jarvis_galaxy import Galaxy, CLUSTERS, cluster_for
except Exception:
    Orb = None
    Galaxy = None
    BOOT_SECONDS, BOOT_LINES = 0.0, []
    try:
        from jarvis_galaxy import CLUSTERS
    except Exception:
        CLUSTERS = [(n, c, (), a) for n, c, a in (
            ("SHOE EMPIRE", (255, 196, 64), "galaxy"), ("CODING", (64, 220, 255), "code"),
            ("MUSIC", (255, 79, 216), "dj"), ("VIDEO", (255, 110, 64), "studio"),
            ("GAMES", (124, 255, 110), "galaxy"), ("PEOPLE", (170, 130, 255), "galaxy"),
            ("FAVOURITES", (255, 90, 110), "galaxy"), ("NOTES", (220, 230, 255), "notes"))]
    try:
        from jarvis_galaxy import cluster_for
    except Exception:
        def cluster_for(text):
            return len(CLUSTERS) - 1

# colours: "Jarvis Vault" galaxy theme (deep space + violet, with Jarvis's gold core)
BG = "#0a0912"          # space
PANEL = "#13121d"       # chat / inputs
SIDE = "#171625"        # sidebar + tab bar
RAIL = "#100f19"        # icon rail + right panel
TAB = "#22203a"         # active tab
CYAN = "#a78bfa"        # main accent (violet)
CYAN_DIM = "#2a2645"    # buttons
ORANGE = "#fbbf24"      # "YOU" in chat
GOLD = "#ffb43c"        # Jarvis gold
WHITE = "#ebe8fa"
GREY = "#7f7b9e"
DJ_ACCENT = "#ff4fd8"   # DJ mode neon pink
DJ_DIM = "#3b1050"
DJ_BLUE = "#3fd8ff"


# =============================== SETTINGS ===============================
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Jarvis")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")


def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"                         # write safely: a crash mid-save can't wipe your settings
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    os.replace(tmp, CONFIG_FILE)


def make_ai(key):
    if not (anthropic and key):
        return None
    try:
        return anthropic.Anthropic(api_key=key)
    except Exception:
        return None


# ---------- start with Windows ----------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command():
    if getattr(sys, "frozen", False):                    # running as Jarvis.exe
        return f'"{sys.executable}"'
    pyw = sys.executable.replace("python.exe", "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def startup_enabled():
    if not IS_WINDOWS:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "Jarvis")
            return True
    except Exception:
        return False


def set_startup(on):
    if not IS_WINDOWS:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, "Jarvis", 0, winreg.REG_SZ, launch_command())
            else:
                try:
                    winreg.DeleteValue(k, "Jarvis")
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def resource(name):
    """Find bundled files both when running as .py and as .exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


# =============================== VOICE ===============================
def split_speech(text, first_max=90, max_len=220):
    """Splits a reply into short pieces so Jarvis can start talking after the FIRST sentence is ready
    (the rest are made while he speaks). The first piece is kept extra short so he starts sooner."""
    text = " ".join((text or "").split())
    if not text:
        return []
    parts = re.split(r"(?<=[.!?…])\s+(?=[A-Z0-9\"'(])", text)
    out = []
    for p in parts:
        while len(p) > max_len:                         # very long sentence: break at a comma or space
            cut = max(p.rfind(", ", 0, max_len), p.rfind("; ", 0, max_len))
            cut = cut + 1 if cut > 40 else p.rfind(" ", 0, max_len)
            if cut <= 0:
                cut = max_len
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            out.append(p)
    merged = []
    for p in out:                                       # glue tiny bits ("Yes, sir.") to the next sentence
        limit = first_max if not merged else max_len
        if merged and len(merged[-1]) < 25 and len(merged[-1]) + len(p) < limit:
            merged[-1] += " " + p
        else:
            merged.append(p)
    return merged


class Voice:
    """Text-to-speech pipeline, so the window never freezes and Jarvis starts talking fast:
    say() -> sentences -> [maker thread: turns each sentence into audio, running ahead]
                       -> [player thread: plays them in order with no gaps]."""

    def __init__(self, choice=DEFAULT_VOICE):
        self.q = queue.Queue()          # sentences waiting to be turned into audio
        self.audio_q = queue.Queue()    # ready audio waiting to be played
        self.pending = 0                # sentences said but not finished playing yet
        self._lock = threading.Lock()
        self.enabled = True
        self.choice = choice if choice in VOICES else DEFAULT_VOICE
        self.offline_until = 0          # skip the online voice for a bit if the internet is down
        self.custom = {}                # custom voice settings (Fish Audio / ElevenLabs)
        self.custom_fail_until = 0
        self.on_error = None            # tells the chat why the custom voice didn't work
        self._gen = 0                   # bumped by stop(): anything older is thrown away
        threading.Thread(target=self._maker, daemon=True).start()
        threading.Thread(target=self._player, daemon=True).start()

    def _play(self, path):
        import winsound
        winsound.PlaySound(path, winsound.SND_FILENAME)      # waits until finished
        try:
            os.remove(path)
        except Exception:
            pass

    def _custom(self, text):
        """Your custom voice -> wav path, or None (then says why once and falls back)."""
        if not (IS_WINDOWS and custom_wav) or time.time() < self.custom_fail_until:
            return None
        try:
            path = custom_wav(text, self.custom)
            self._last_err = None
            return path
        except Exception as e:
            msg = str(e) or "unknown problem"
            self.custom_fail_until = time.time() + (20 if "internet" in msg or "too many" in msg else 300)
            if self.on_error and msg != getattr(self, "_last_err", None):
                self.on_error(f"🎙 Custom voice didn't work: {msg}. Using the British voice for now.")
            self._last_err = msg
            return None

    def _make(self, text):
        """Custom voice, then the natural British voice. Returns a wav path, or None (= use the Windows voice)."""
        if VOICES.get(self.choice, (None,))[0] == "custom":
            path = self._custom(text)
            if path:
                return path
            choice = DEFAULT_VOICE
        else:
            choice = self.choice
        if not (IS_WINDOWS and neural_wav) or VOICES[choice][0] is None or time.time() < self.offline_until:
            return None
        try:
            return neural_wav(text, choice)
        except Exception:
            self.offline_until = time.time() + 60
            return None

    def _done(self):
        with self._lock:
            self.pending = max(0, self.pending - 1)

    @property
    def speaking(self):
        return self.pending > 0

    def _maker(self):
        while True:
            gen, text = self.q.get()
            if gen != self._gen or not self.enabled:
                self._done()
                continue
            try:
                path = self._make(text)
            except Exception:
                path = None
            if gen == self._gen:
                self.audio_q.put((gen, path, text))
            else:
                self._done()
                if path:
                    try:
                        os.remove(path)
                    except Exception:
                        pass

    def _player(self):
        engine = sapi = None
        if IS_WINDOWS:                      # Windows' own voice, most reliable fallback
            try:
                import pythoncom
                import win32com.client
                pythoncom.CoInitialize()
                sapi = win32com.client.Dispatch("SAPI.SpVoice")
                sapi.Rate = 1
            except Exception:
                sapi = None
        if not sapi and pyttsx3:
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", 175)
            except Exception:
                engine = None
        while True:
            gen, path, text = self.audio_q.get()
            if gen != self._gen or not self.enabled:
                self._done()
                if path:
                    try:
                        os.remove(path)
                    except Exception:
                        pass
                continue
            try:
                if path:
                    self._play(path)
                elif sapi:
                    sapi.Speak(text)
                elif engine:
                    engine.say(text)
                    engine.runAndWait()
            except Exception:
                pass
            self._done()

    def say(self, text):
        if not self.enabled:
            return
        parts = split_speech(text)
        with self._lock:
            self.pending += len(parts)  # busy straight away (orb + mic know he's about to talk)
        for part in parts:
            self.q.put((self._gen, part))

    def stop(self):
        """Stop talking (drops everything waiting)."""
        self._gen += 1
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass

    def busy(self):
        return self.pending > 0


# =============================== BRAIN ===============================
JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "I would tell you a UDP joke, but you might not get it.",
    "Why did the Roblox noob cross the road? To get to the other obby.",
    "Why was the computer cold? It left its Windows open.",
    "I'm reading a book on anti-gravity. It's impossible to put down.",
    "Why don't shoes ever win arguments? They always get de-feeted.",
]
WEBSITES = {
    "youtube": "https://youtube.com",
    "google": "https://google.com",
    "roblox": "https://www.roblox.com",
    "creator hub": "https://create.roblox.com",
    "devforum": "https://devforum.roblox.com",
    "discord": "https://discord.com/app",
    "spotify": "https://open.spotify.com",
    "gmail": "https://mail.google.com",
}
WEB_FIRST = ("youtube", "google", "gmail", "creator hub", "devforum")
APPS_WINDOWS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "file explorer": "explorer.exe",
    "files": "explorer.exe",
    "settings": "ms-settings:",
    "task manager": "taskmgr.exe",
}
APPS_MAC = {
    "notes": "/System/Applications/Notes.app",
    "calculator": "/System/Applications/Calculator.app",
    "finder": "/System/Library/CoreServices/Finder.app",
    "settings": "/System/Applications/System Settings.app",
}
NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
           "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15,
           "twenty": 20, "thirty": 30}


def open_thing(target):
    try:
        if IS_WINDOWS:
            os.startfile(target)
        elif IS_MAC:
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])
        return True
    except Exception:
        return False


def open_roblox_studio():
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA", "")
        hits = glob.glob(os.path.join(base, "Roblox", "Versions", "*", "RobloxStudioBeta.exe"))
        if hits:
            return open_thing(max(hits, key=os.path.getmtime))
    elif IS_MAC and os.path.exists("/Applications/RobloxStudio.app"):
        return open_thing("/Applications/RobloxStudio.app")
    return False


def jt_clipboard_image():
    """Saves a copied picture (or a copied image file) and returns its path."""
    try:
        from PIL import ImageGrab, Image
        data = ImageGrab.grabclipboard()
    except Exception:
        return None
    import tempfile
    if isinstance(data, list):               # copied files in File Explorer
        imgs = [p for p in data if str(p).lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp"))]
        return imgs[0] if imgs else None
    if data is None:
        return None
    path = os.path.join(tempfile.gettempdir(), f"jarvis_ref_{int(time.time() * 1000)}.png")
    data.save(path)
    return path


def jt_screen_image(brain=None):
    """Screenshot (with Jarvis's window hidden) saved as a reference picture."""
    import tempfile
    try:
        from PIL import ImageGrab
        if brain:
            brain.app.ui_q.put(("hide", ""))
            time.sleep(0.7)
        img = ImageGrab.grab()
        path = os.path.join(tempfile.gettempdir(), f"jarvis_screen_{int(time.time() * 1000)}.png")
        img.save(path)
        return path
    except Exception:
        return None
    finally:
        if brain:
            brain.app.ui_q.put(("show", ""))


def google(q):
    webbrowser.open("https://www.google.com/search?q=" + q.replace(" ", "+"))


FILLERS = r"^(?:(?:hey|hi|hello|ok|okay|yo|um|uh|please|so|and|can you|could you|would you|will you|i want you to|go ahead and)\s+)+"


def normalise(text):
    """'Hey Jarvis, can you open Discord?' -> 'open discord'"""
    t = text.lower().replace("’", "'")
    t = re.sub(r"\bjarvis\b", " ", t)
    t = re.sub(r"[^\w\s'+.-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" .")
    return re.sub(FILLERS, "", t).strip(" .")


def has(cmd, *patterns):
    """True if any whole-word pattern appears in cmd."""
    return any(re.search(r"\b" + p + r"\b", cmd) for p in patterns)


class Brain:
    def __init__(self, app):
        self.app = app
        self.ai_lock = threading.Lock()
        self.last_code = ""
        self.pending = None           # a yes/no question Jarvis is waiting on, e.g. ("dj", time)
        self.last_ideas = []
        self.finder = AppFinder()  # scans the Start menu in the background

    def say(self, text):
        if text:
            self.app.jarvis_says(text)

    def handle(self, cmd):
        """Do one command. Returns False when Jarvis should shut down."""
        original = re.sub(r"(?i)^\s*(?:hey |ok |okay )?jarvis[\s,.!]*", "", cmd).strip()
        raw = re.sub(r"[^\w\s']", " ", cmd.lower()).replace("jarvis", " ").strip()
        raw = re.sub(r"\s+", " ", raw)
        if self.pending and time.time() - self.pending[1] < 60:
            kind, payload, self.pending = self.pending[0], (self.pending[2] if len(self.pending) > 2 else None), None
            if re.match(r"(?:yes|yeah|yep|yup|sure|ok|okay|do it|go|let's go|lets go|absolutely|of course|"
                        r"please|y|bet|why not|heck yeah|hell yeah|definitely)\b", raw):
                if kind == "dj":
                    self.say(self.app.dj_enter())
                elif kind == "video":
                    self.say(self.app.start_video(payload))
                elif kind == "studio":
                    if self.app.ai:
                        self.ask_ai("Roblox Studio just showed this error: " + payload +
                                    "\nExplain the cause in one short sentence, then show the fixed code with show_code. "
                                    "If you need to see the script, use look_at_screen first.")
                    else:
                        self.say(jx.explain_error(payload))
                elif kind == "update":
                    self.say(self.app.install_update(payload))
                elif kind == "uninstall_video":
                    self.say(self.app.uninstall_free_engine(confirmed=True))
                return True
            if re.match(r"(?:no|nah|nope|not now|maybe later|no thanks|n|later|cancel|stop)\b", raw):
                self.say({"dj": "Very well, sir. Just say DJ mode whenever you're ready.",
                          "video": "No problem, sir. Video cancelled.",
                          "update": "Okay, sir. It's waiting under the version number in the corner whenever you want it.",
                          }.get(kind, "Okay, sir."))
                return True
        self.pending = None
        cmd = normalise(cmd)
        say = self.say
        if not cmd:
            say("Yes sir?")
            return True

        if (cmd in ("exit", "quit", "shut down", "close", "close yourself", "close jarvis", "bye")
                or any(w in cmd for w in ("goodbye", "go to sleep", "power down", "bye bye"))):
            say("Powering down. It was a pleasure, sir.")
            return False

        # ----- reminders & alarms -----
        rem = jx.parse_reminder(original)
        if rem:
            when, what, kind = rem
            self.app.reminders.add(when, what, kind)
            what = jx.you_form(what)                    # "publish my update" -> "publish your update"
            say(f"Alarm set {jx.say_time(when)}, sir." if kind == "alarm" else
                f"Okay, sir. I'll remind you to {what} {jx.say_time(when)}." if not re.match(r"(?:the|my|that)\b", what)
                else f"Okay, sir. I'll remind you about {what} {jx.say_time(when)}.")
            return True
        if re.search(r"\b(?:what|which|any|list|show)\b.*\b(?:reminders?|alarms?)\b", cmd):
            items = self.app.reminders.upcoming()
            if not items:
                say("You have no reminders, sir.")
            else:
                for when, what, kind in items:
                    self.app.ui_q.put(("system", f"⏰ {jx.say_time(when)}: {what}"))
                w, t, _ = items[0]
                say(f"You have {len(items)} reminder{'s' if len(items) != 1 else ''}, sir. Next: {t} {jx.say_time(w)}.")
            return True
        m = re.match(r"(?:cancel|delete|remove|clear|turn off)(?: my| the| all)?(?: my)? (?:reminders?|alarms?)(?: (?:about|for|to) (.+))?$", cmd)
        if m:
            n = self.app.reminders.cancel(m.group(1) or "all")
            say(f"Cancelled {n} reminder{'s' if n != 1 else ''}, sir." if n else "There was nothing to cancel, sir.")
            return True

        # ----- project board -----
        lists = {"to do": "todo", "todo": "todo", "to-do": "todo", "idea": "ideas", "ideas": "ideas",
                 "bug": "bugs", "bugs": "bugs", "board": "todo", "list": "todo", "task": "todo", "tasks": "todo"}
        m = re.match(r"(?:add|put|write down|note down|log) (.+?) (?:to|on|in|onto) (?:my |the )?"
                     r"(to ?do|to-do|todo|ideas?|bugs?|board|list|tasks?)(?: list| board)?$", cmd)
        if m:
            key = m.group(2).replace(" ", "") if m.group(2).replace(" ", "") in lists else m.group(2)
            lst = lists.get(key, "todo")
            k0 = original.lower().find(m.group(1))            # keep the user's capital letters
            item = original[k0:k0 + len(m.group(1))] if k0 >= 0 else m.group(1)
            item = re.sub(r"(?i)^(?:a |an |the )", "", item)
            ok = self.app.board.add(lst, item)
            self.app.ui_q.put(("board_refresh", None))
            say((f"Added to your {'to-do list' if lst == 'todo' else lst}, sir." if ok else "That's already on your board, sir."))
            return True
        m = re.match(r"(?:add|new|log|report|save)? ?(?:a |an |another )?(bug|idea|to ?do|to-do|task)[:,]? (?:that |about )?(.+)", cmd)
        if m and (":" in original or re.match(r"(?:add|new|log|report|save) ", cmd)) and \
                not re.fullmatch(r"(?:number |numbers )?[\d ,and]+", m.group(2)):     # "save idea 2" = the idea list
            lst = lists.get(m.group(1).replace(" ", "").replace("-", ""), lists.get(m.group(1), "todo"))
            k0 = original.lower().find(m.group(2)[:12])
            item = original[k0:] if k0 >= 0 else m.group(2)
            ok = self.app.board.add(lst, item.strip(" :"))
            self.app.ui_q.put(("board_refresh", None))
            say((f"Added to your {'to-do list' if lst == 'todo' else 'bug list' if lst == 'bugs' else 'ideas'}, sir."
                 if ok else "That's already on your board, sir."))
            return True
        m = re.match(r"what (to ?dos?|tasks|ideas|bugs) (?:do i have|are there|are on my (?:list|board)|have i got)", cmd)
        if m:
            cmd = "what's on my " + m.group(1)
        m = re.match(r"(?:what's|whats|what is|show|read|list|tell me)(?: me)?(?: on| in)? (?:my |the )?"
                     r"(to ?do|to-do|todo|ideas?|bugs?|board|tasks?)(?: list| board)?", cmd)
        if m:
            key = m.group(1).replace(" ", "")
            lst = lists.get(key, "todo")
            if key == "board":
                self.app.ui_q.put(("board", None))
            items = self.app.board.open_items(lst)
            name = {"todo": "to-do list", "ideas": "ideas list", "bugs": "bug list"}[lst]
            if not items:
                say(f"Your {name} is empty, sir.")
            else:
                say(f"You have {len(items)} thing{'s' if len(items) != 1 else ''} on your {name}, sir: " +
                    "; ".join(items[:5]) + ("; and more." if len(items) > 5 else "."))
            return True
        m = re.match(r"(?:mark|tick|check off|cross off) (.+?)(?: as)?(?: done| complete| finished)?$|"
                     r"(?:i )?(?:finished|completed|did|fixed)(?: the)? (.+)", cmd)
        target = re.sub(r"\b(?:bug|task|to ?do|item|thing|one)\b", "", (m.group(1) or m.group(2) or "") if m else "").strip()
        if m and target and self.app.board.find(target):
            lst, i = self.app.board.find(target)
            self.app.board.set_done(lst, i)
            self.app.ui_q.put(("board_refresh", None))
            say(random.choice(["Nice work, sir! Ticked off.", "Done and dusted, sir.", "Another one down, sir!"]))
            return True
        if re.fullmatch(r"(?:open|show)(?: me)? (?:my |the )?(?:project |shoe empire |game )?(?:dash ?board|board)(?: tab)?", cmd):
            self.app.ui_q.put(("board", None))
            say("Here's your project board, sir.")
            return True

        # ----- game idea generator -----
        m = re.match(r"(?:give me|generate|suggest|come up with|i need|got any|any)(?: me)? (?:some |a few |(\d+|three|five|ten) )?"
                     r"(?:new |more |cool |good )*(?:update |game |shoe empire )?ideas?(?: for (.+))?", cmd)
        if not m:
            m = re.fullmatch(r"()(?:new |more |cool |good |some )*(?:update|game|shoe empire) ideas?", cmd)
        if m and not self.app.ai:
            n = {"three": 3, "five": 5, "ten": 10}.get(m.group(1) or "", None) or (int(m.group(1)) if (m.group(1) or "").isdigit() else 5)
            self.last_ideas = random.sample(jx.IDEAS, min(max(1, n), len(jx.IDEAS)))
            for i, idea in enumerate(self.last_ideas, 1):
                self.app.ui_q.put(("system", f"💡 {i}. {idea}"))
            say(f"Here are {len(self.last_ideas)} ideas, sir. They're in the chat. Say save idea, and the number, to keep one.")
            return True
        m = re.match(r"(?:save|keep|add|i like) (?:idea|ideas|number|numbers) ([\d ,and]+)", cmd)
        if m and self.last_ideas:
            nums = [int(x) for x in re.findall(r"\d+", m.group(1))]
            saved = [self.last_ideas[k - 1] for k in nums if 1 <= k <= len(self.last_ideas)]
            for idea in saved:
                self.app.board.add("ideas", idea)
                self.app.memory.add("Game idea: " + idea)
            self.app.ui_q.put(("board_refresh", None))
            say(f"Saved {len(saved)} idea{'s' if len(saved) != 1 else ''} to your board and your galaxy, sir." if saved
                else "I couldn't find that number, sir.")
            return True

        # ----- AI game assets -----
        m = re.match(r"(?:make|create|generate|draw|design|paint)(?: me)?(?: an?| some| a few| \d)? (?:game |roblox |cool |new )*"
                     r"(icon|thumbnail|image|picture|logo|art|artwork|badge)s?(?: (?:of|for|showing|with|that shows))? (.+)", cmd)
        if m:
            kind = {"thumbnail": "thumbnail", "image": "image", "picture": "image", "art": "image",
                    "artwork": "image"}.get(m.group(1), "icon")
            say(self.app.make_asset(m.group(2), kind))
            return True

        # ----- daily briefing / weather / city -----
        if re.fullmatch(r"(?:good morning|daily briefing|morning briefing|brief me|what's my day|whats my day|"
                        r"what's (?:the )?plan(?: for today)?|catch me up)", cmd):
            self.app.briefing(force=True)
            return True
        m = re.match(r"(?:set|change) (?:my |the )?(?:city|location|town) to (.+)|i live in (.+)", cmd)
        if m:
            say(self.app.set_city(m.group(1) or m.group(2)))
            return True

        # ----- screen recorder -----
        if re.fullmatch(r"(?:start )?(?:recording|record)(?: my| the)? screen(?: recording)?|start recording|"
                        r"start (?:a )?screen recording|record (?:this|my gameplay|gameplay)", cmd):
            say(self.app.start_recording())
            return True
        if re.fullmatch(r"(?:stop|end|finish)(?: the)? (?:recording|screen recording)|stop record", cmd):
            say(self.app.stop_recording())
            return True
        if re.match(r"(?:trim|cut|edit)(?: my| the)?(?: last)? (?:recording|clip|video recording)", cmd):
            self.app.ui_q.put(("trimmer", None))
            say("Here's the trimmer, sir.")
            return True
        if re.match(r"(?:make|turn|convert)(?: my| the)?(?: last)? (?:recording|clip) (?:vertical|into a (?:tiktok|short))|"
                    r"(?:make|turn)(?: my| the)?(?: last)? (?:recording|clip) for (?:tiktok|shorts|reels)", cmd):
            say(self.app.vertical_recording())
            return True

        # ----- clipboard history -----
        m = re.match(r"what (?:did|was) i cop(?:y|ied)(?: about)? (\d+|a|an|one|two|three|five|ten|fifteen|twenty|thirty) "
                     r"(minutes?|mins?|hours?|seconds?) ago", cmd)
        if m:
            n = jx._num(m.group(1)) or 1
            mins = n * (60 if m.group(2).startswith("h") else 1 / 60 if m.group(2).startswith("s") else 1)
            hit = self.app.clips.ago(mins)
            if not hit:
                say("I don't have anything in your clipboard history yet, sir.")
            else:
                self.app.ui_q.put(("system", "📋 " + hit[1][:400]))
                say("You copied: " + (hit[1][:120] + ("..." if len(hit[1]) > 120 else "")) + ". It's in the chat, sir.")
            return True
        if re.fullmatch(r"(?:show|open)(?: me)?(?: my| the)? clipboard(?: history)?|clipboard history|"
                        r"what (?:did|have) i (?:copy|copied)(?: recently| before| earlier)?", cmd):
            self.app.ui_q.put(("clips", None))
            say("Here's what you've copied, sir.")
            return True
        m = re.match(r"copy (?:number |item |clip )?(\d+)(?: again)?$", cmd)
        if m:
            items = self.app.clips.recent(60)
            k = int(m.group(1))
            if 1 <= k <= len(items):
                jt.set_clipboard(items[k - 1][1])
                say(f"Copied number {k} again, sir.")
            else:
                say("I don't have that one, sir.")
            return True

        # ----- modes & switches -----
        m = re.fullmatch(r"(?:turn |switch )?(on |off )?homework mode(?: on| off)?|help me with (?:my )?homework|"
                         r"(?:stop|end|exit) homework mode", cmd)
        if m:
            off = bool(re.search(r"\boff\b|stop|end|exit", cmd))
            self.app.set_option("homework", not off)
            say("Homework mode off. Back to normal, sir." if off else
                "Homework mode on, sir. I'll guide you step by step instead of just giving answers. What are we working on?")
            return True
        m = re.fullmatch(r"(?:turn |switch )?(?:on |off )?always listen(?:ing)?(?: mode)?(?: on| off)?|"
                         r"(?:stop|don't|dont) always listen(?:ing)?|listen all the time", cmd)
        if m:
            off = bool(re.search(r"\boff\b|stop|don't|dont", cmd))
            self.app.set_option("always_listen", not off)
            self.app.ui_q.put(("mic", "off" if off else "on"))
            say("Okay, sir. I'll only listen when you press the mic." if off else
                "Always listening, sir. Just say Jarvis whenever you need me.")
            return True
        if re.fullmatch(r"(?:stop|turn off|disable|end|close|disconnect)(?: the| my)? (?:phone remote|phone link|phone)|"
                        r"disconnect my phone|phone (?:remote |link )?off", cmd):
            self.app.stop_phone_remote()
            say("Phone link off, sir.")
            return True
        m = re.fullmatch(r"(?:connect|link|pair) (?:my )?phone|(?:start|turn on|open|enable|show)?(?: the| my)? ?"
                         r"(?:phone remote|phone link)(?: on)?|(?:control|use) (?:jarvis|you|this) (?:from|on) my phone|"
                         r"(?:put |use |open )?(?:you |jarvis )?on my phone|(?:open |show )?(?:the )?phone(?: remote)?(?: window)?", cmd)
        if m:
            self.app.ui_q.put(("phone", None))
            say(self.app.start_phone_remote())
            return True
        if has(cmd, "co pilot", "copilot", "co-pilot", "watching studio", "watch studio", "watch roblox studio"):
            off = bool(re.search(r"\boff\b|stop|disable|don't|dont", cmd))
            self.app.set_option("studio_copilot", not off)
            self.app.studio.enabled = not off
            say("Studio co-pilot off, sir." if off else
                "Studio co-pilot on, sir. I'll speak up when your scripts throw errors.")
            return True
        if has(cmd, "mood colors", "mood colours", "mood themes", "mood theme", "time of day colors"):
            off = bool(re.search(r"\boff\b|stop|disable", cmd))
            self.app.set_option("mood_colors", not off)
            say("Mood colours " + ("off" if off else "on") + ", sir.")
            return True
        if re.fullmatch(r"(?:check for|look for|any|install)(?: new| an)? updates?|update (?:yourself|jarvis)|"
                        r"(?:are you|is jarvis) up to date", cmd):
            st = self.app._upd()
            if cmd.startswith("install") and st.get("found"):
                say(self.app.install_update(st["found"]))
                return True
            self.app.ui_q.put(("open_updates", None))

            def chk():
                self.say(self.app.check_updates(announce_none=True))
            threading.Thread(target=chk, daemon=True).start()
            return True
        if re.fullmatch(r"(?:open |show )?(?:the )?updates?(?: window| page| settings)?", cmd):
            self.app.ui_q.put(("open_updates", None))
            say(f"Here are your updates, sir. You're on {jx.ver_text(VERSION)}.")
            return True
        if re.fullmatch(r"(?:set up |change |give (?:yourself|you|jarvis) )?(?:a |my |your )?(?:custom|new|different) voice"
                        r"(?: settings)?|(?:set up )?fish (?:audio|ai)(?: voice)?|elevenlabs(?: voice)?", cmd):
            self.app.ui_q.put(("custom_voice", None))
            say("Opening the custom voice settings, sir. Paste a voice from Fish Audio or ElevenLabs.")
            return True
        if re.fullmatch(r"(?:use|switch to|go back to) (?:your |the |my )?(?:custom|fish audio|elevenlabs) voice", cmd):
            cv = self.app.config.get("voice_custom") or {}
            if not (cv.get("key") and cv.get("voice_id")):
                self.app.ui_q.put(("custom_voice", None))
                say("Let's set up the custom voice first, sir.")
                return True
            self.app.voice.choice = CUSTOM_VOICE
            self.app.voice.custom_fail_until = 0
            self.app.config["voice"] = CUSTOM_VOICE
            save_config(self.app.config)
            say("Custom voice on, sir.")
            return True
        if re.fullmatch(r"(?:use|switch to|go back to) (?:your |the )?(?:normal|usual|british|old|default|regular) voice", cmd):
            self.app.voice.choice = DEFAULT_VOICE
            self.app.config["voice"] = DEFAULT_VOICE
            save_config(self.app.config)
            say("Back to my usual voice, sir.")
            return True
        if re.fullmatch(r"(?:use|switch to|set up|turn on|give me) (?:the |a |my )?free (?:ai|brain|ai brain|mode)|"
                        r"(?:use|switch to) (?:ollama|gemini|claude)(?: brain)?", cmd):
            want = "claude" if "claude" in cmd else "gemini" if "gemini" in cmd else "ollama"
            cfg = self.app.config
            ready = {"claude": bool(cfg.get("api_key")), "gemini": bool(cfg.get("gemini_key")),
                     "ollama": bool(cfg.get("ollama_model"))}[want]
            if not ready or cmd.startswith("set up"):
                if want == "claude":
                    self.app.ui_q.put(("settings", None))
                    say("Claude needs a key first, sir. Paste it in Settings.")
                else:
                    self.app.ui_q.put(("free_ai", None))
                    say("Opening the free brain settings, sir. " + ("Paste your free Gemini key there." if want == "gemini"
                                                                     else "Press set up and I'll do the rest."))
                return True
            self.app._use_brain(want)
            say(f"Switched to {self.app.brain_label()}, sir.")
            return True
        if re.fullmatch(r"(?:which|what) (?:ai|brain|ai brain|model) (?:are you|is this|are you using|do you use)", cmd):
            say(f"I'm running on {self.app.brain_label()}, sir." if self.app.ai else
                "My AI brain is off right now, sir. Say use the free brain to turn on a free one.")
            return True
        if re.fullmatch(r"what version (?:are you|is this|of jarvis is this|do i have)|which version(?: are you)?", cmd):
            say(f"I'm {jx.ver_text(VERSION)}, sir.")
            return True
        m = re.match(r"(?:set|change|save) (?:the |my )?update (?:link|url|repo)(?: to| as)? (.+)", original, re.I)
        if m:
            say(self.app.set_update_link(m.group(1)))
            return True

        # ----- AI video -----
        if re.fullmatch(r"(?:install|set up|setup|download|get) (?:the )?(?:free )?(?:video engine|free video(?: engine| maker)?|"
                        r"free videos|ltx(?: video)?)", cmd):
            say(self.app.install_free_engine())
            return True
        if re.fullmatch(r"(?:uninstall|remove|delete|get rid of) (?:the )?(?:free )?(?:video engine|video maker|"
                        r"video generator|free video(?: engine| maker)?|ltx(?: video)?)(?: program| app)?", cmd):
            say(self.app.uninstall_free_engine())
            return True
        if re.fullmatch(r"(?:open |show |launch )?(?:the )?(?:video studio|video maker|jarvis video studio)", cmd):
            self.app.ui_q.put(("studio", None))
            say("Video studio open, sir. Describe your video and add any reference pictures.")
            return True
        m = re.match(r"(?:edit|change|update|fix) (?:the |my |that |this )?(?:last )?video(?: so| to| and)?[ :,]*(.+)", cmd)
        if m:
            say(self.edit_video(m.group(1)))
            return True
        m = re.match(r"(?:make|create|generate|render|film|do|produce|animate) (?:me |us )?(?:a |an |another )?"
                     r"(?P<pre>(?:[\w'-]+ ){0,5}?)(?:video|clip|animation|movie|cutscene|trailer)s?(?! ?game)"
                     r"(?: (?:of|about|where|showing|with|for|that shows))?\s*(?P<idea>.*)", cmd)
        if m and m.group("idea").strip():
            pre = m.group("pre")
            sec = re.search(r"(\d{1,2}|three|four|five|six|seven|eight|nine|ten|fifteen)[ -]?(?:second|sec)", pre)
            aspect = "9:16" if re.search(r"\b(?:vertical|portrait|tiktok|shorts|reel)\b", pre) else \
                     "1:1" if "square" in pre else None
            audio = False if re.search(r"\b(?:silent|muted)\b", pre) else None
            style = re.sub(r"\b(?:\d{1,2}|three|four|five|six|seven|eight|nine|ten|fifteen)[ -]?(?:second|sec)s?(?: long)?\b"
                           r"|\b(?:vertical|portrait|square|silent|muted|new|ai|me|us|quick|short)\b", "", pre).strip()
            noun = re.search(r"(video|clip|animation|movie|cutscene|trailer)", cmd[m.start("pre") + len(pre):]).group(1)
            idea = m.group("idea") if not style and noun in ("video", "clip") else f"{style} {noun} of {m.group('idea')}".strip()
            say(self.request_video(idea, seconds=sec.group(1) if sec else None, aspect=aspect, audio=audio))
            return True
        m = re.match(r"animate (?!the last|my last)(.{4,})", cmd)
        if m:
            say(self.request_video(m.group(1)))
            return True

        # ----- explicit songs on/off -----
        if has(cmd, "explicit"):
            if re.match(r"(?:are|is|do you|am i|can i|what|whats|what's)\b", cmd):
                say("Explicit songs are " + ("allowed" if self.app.spotify.allow_explicit else "blocked") +
                    ", sir. Say allow or block explicit songs to change it.")
                return True
            if re.search(r"\b(?:allow|turn on|enable|unblock|let me hear|on)\b", cmd) and \
                    not re.search(r"\b(?:don't|dont|no|off|block|disable|stop)\b", cmd):
                say(self.app.set_explicit(True))
                return True
            if re.search(r"\b(?:block|turn off|disable|no|stop|don't|dont|off|clean only|only clean)\b", cmd):
                say(self.app.set_explicit(False))
                return True
        if re.fullmatch(r"(?:clean (?:songs|music|versions) only|only clean (?:songs|music)|keep it clean)", cmd):
            say(self.app.set_explicit(False))
            return True

        # ----- DJ mode -----
        if re.fullmatch(r"(?:enter |start |turn on |activate |go into |switch to |engage )?(?:the )?dj mode(?: on)?|"
                        r"be (?:my|a) dj|dj time", cmd):
            say(self.app.dj_enter())
            return True
        if re.fullmatch(r"(?:exit|leave|stop|end|turn off|quit|disable) (?:the )?dj mode|dj mode off|stop being (?:a|my) dj", cmd):
            say(self.app.dj_exit())
            return True
        m = re.fullmatch(r"(?:make|create|build|give) (?:me )?(?:a |an |some )?(?:new )?(.*?)\s*(?:playlist|mix)"
                         r"(?: (?:for|of|with) (.+))?|mix it up|surprise me", cmd)
        if m and not (self.app.ai and has(cmd, "and", "then")):
            mood = " ".join(x for x in (m.groups() if m.lastindex else ()) if x).strip() if m.lastindex else ""
            say(self.do_playlist(mood))
            return True
        if self.app.dj.active and re.fullmatch(r"drop the beat|drop it|mix (?:it|this|the next song)|"
                                               r"mix into the next (?:one|song)|next track dj", cmd):
            say("Dropping it, sir!" if self.app.dj.drop() else "Connect Spotify and I'll mix for you, sir.")
            return True
        if self.app.dj.active and re.fullmatch(r"(?:stop talking|be quiet|no more announcements|stop announcing|quiet)", cmd):
            self.app.dj.talk = False
            say("Mic off, music on, sir.")
            return True
        if self.app.dj.active and re.fullmatch(r"(?:start talking|announce (?:the )?songs|hype it up|talk again)", cmd):
            self.app.dj.talk = True
            say("Your DJ is back on the mic, sir!")
            return True
        if self.app.dj.active and re.fullmatch(r"(?:turn )?(?:off|stop|no) (?:the )?(?:fades|fading|mixing|transitions)", cmd):
            self.app.dj.smooth = False
            say("No more fades, sir. Full songs from here.")
            return True
        if self.app.dj.active and re.fullmatch(r"(?:turn )?(?:on|start) (?:the )?(?:fades|fading|mixing|transitions)", cmd):
            self.app.dj.smooth = True
            say("Smooth transitions are back, sir.")
            return True

        # ----- control the PC -----
        if has(cmd, "refresh apps", "scan apps", "scan my apps", "rescan", "scan for apps"):
            say("Scanning your PC for apps, sir.")
            say(f"Done. I found {self.finder.refresh()} apps I can open.")
            return True
        if has(cmd, "what apps", "which apps"):
            self.finder.ready.wait(10)
            names = sorted(v[0] for v in self.finder.apps.values())
            if not names:
                say("I couldn't read your app list, sir. Try saying scan apps.")
                return True
            sample = ", ".join(random.sample(names, min(5, len(names))))
            say(f"I can open {len(names)} apps on this PC, sir. For example: {sample}.")
            return True
        target = parse_close(cmd)
        if target and target not in ("jarvis", "yourself") and not (self.app.ai and has(target, "and", "then")):
            say(self.do_close(target))
            return True

        # ----- music: Spotify / YouTube -----
        music = spot.parse_music(cmd)
        if music and not (self.app.ai and has(cmd, "and", "then")):
            reply = self.do_music(*music)
            if reply:
                say(reply)
            return True

        # ----- quick PC controls (work without the AI) -----
        value = jt.spoken_math(cmd)
        if value is not None:
            say(f"That's {value}, sir.")
            return True
        if re.match(r"(?:turn (?:the )?volume up|volume up|turn it up|louder)", cmd):
            jt.media_key("volume_up", 5); say("Volume up, sir."); return True
        if re.match(r"(?:turn (?:the )?volume down|volume down|turn it down|quieter)", cmd):
            jt.media_key("volume_down", 5); say("Volume down, sir."); return True
        if re.match(r"(?:mute|unmute)(?: the)?(?: volume| sound| pc| computer)?$", cmd):
            jt.media_key("mute"); return True
        if re.match(r"(?:pause|stop)(?: the)?(?: music| song| video)?$", cmd):
            r = self._media("pause"); r and say(r); return True
        if re.match(r"(?:resume|unpause|continue)(?: the)?(?: music| song| video)?$", cmd):
            r = self._media("resume"); r and say(r); return True
        if re.match(r"(?:next|skip)(?: the| this)?(?: song| track| video)?$", cmd):
            say(self._media("next")); return True
        if re.match(r"(?:previous|last|go back a|play the last)(?: song| track)$", cmd):
            say(self._media("previous")); return True
        if re.match(r"lock (?:my |the )?(?:pc|computer|screen|laptop)", cmd):
            say("Locking your PC, sir.")
            time.sleep(1.5)
            jt.lock_pc()
            return True
        if has(cmd, "system status", "pc status", "computer status", "battery", "how's my pc", "hows my pc",
               "how is my pc", "pc health", "how much storage", "disk space"):
            say(jt.system_status() + " All systems nominal, sir.")
            return True
        if has(cmd, "dev mode", "developer mode", "coding mode", "work mode"):
            say("Engaging dev mode, sir. Let's build that empire.")
            self.do_open("roblox studio")
            webbrowser.open(WEBSITES["creator hub"])
            self.do_youtube("lofi beats to code to")
            return True
        if has(cmd, "my projects", "projects folder"):
            os.makedirs(jt.PROJECTS_DIR, exist_ok=True)
            open_thing(jt.PROJECTS_DIR)
            say("Here are your Jarvis projects, sir.")
            return True
        if re.match(r"(?:copy|copy the|copy that) (?:code|script)", cmd) or cmd == "copy that":
            if self.last_code:
                say("Copied to your clipboard, sir." if jt.set_clipboard(self.last_code)
                    else "I couldn't reach the clipboard, sir.")
            else:
                say("I haven't written any code yet, sir.")
            return True

        if has(cmd, "start with windows", "startup", "start on boot", "launch with windows"):
            turn_off = has(cmd, "off", "stop", "don't", "dont", "disable", "remove", "no longer")
            if set_startup(not turn_off):
                say("Done. I'll " + ("no longer start" if turn_off else "start automatically") +
                    " when your PC turns on, sir.")
                self.app.ui_q.put(("refresh", ""))
            else:
                say("I couldn't change the startup setting, sir.")
            return True
        mem = self.app.memory
        if has(cmd, "forget") and has(cmd, "conversation", "chat"):
            mem.clear_chat()
            say("Conversation wiped, sir. I still remember the important facts.")
            return True
        if re.match(r"forget (?:everything|all)(?: you know| you remember| about me)?$", cmd):
            mem.clear()
            mem.clear_chat()
            say("All memories erased, sir. Fresh start.")
            return True
        m = re.match(r"forget (?:that |about |the fact that )?(.+)", cmd)
        if m and self.app.ai:
            self.ask_ai(cmd)                       # the AI picks exactly what to forget
            return True
        if m:
            say("Done, sir. " + mem.forget(m.group(1)).replace("Forgot", "I forgot"))
            return True
        m = re.match(r"(?:remember|don't forget|dont forget|make a note|note) (?:that |this |:)?(.+)", cmd)
        if m and self.app.ai:
            self.ask_ai(cmd)                       # the AI writes the memory neatly
            return True
        if m:
            say(mem.add(m.group(1)).replace("Saved to memory.", "Noted, sir. I'll remember that."))
            return True
        if has(cmd, "what do you remember", "what do you know about me", "what have you remembered",
               "show me your memory", "show your memory", "list your memories", "your memories"):
            facts = [f["fact"] for f in mem.facts]
            if not facts:
                say("I don't have anything saved yet, sir. Tell me things and I'll remember them.")
            else:
                for f in facts:
                    self.app.ui_q.put(("system", "🧠 " + f))
                say(f"I remember {len(facts)} thing{'s' if len(facts) != 1 else ''}, sir. They're listed in the chat. "
                    "The latest: " + facts[-1] + ".")
            return True

        if cmd in ("time", "the time") or has(cmd, "what time", "what's the time", "whats the time",
                                              "time is it", "tell me the time", "current time"):
            say("It's " + datetime.datetime.now().strftime("%I:%M %p").lstrip("0"))
        elif cmd in ("date", "the date") or has(cmd, "what day", "what's the date", "whats the date",
                                                 "today's date", "todays date", "what is the date"):
            say("Today is " + datetime.datetime.now().strftime("%A, %B %d"))


        elif cmd.startswith(("search for ", "search ", "google ")):
            q = cmd[11:] if cmd.startswith("search for ") else cmd.split(" ", 1)[1]
            q = re.sub(r"^(?:google|the web|the internet|online)\s+(?:for\s+)?|^for\s+", "", q).strip() or q
            say(f"Searching for {q}, sir.")
            google(q)

        elif cmd.startswith("play ") and not (self.app.ai and has(cmd, "and", "then")):
            say(self.do_youtube(cmd[5:]))

        elif parse_open(cmd) and not (self.app.ai and has(cmd, "and", "then")):
            say(self.do_open(parse_open(cmd), search_if_missing=True))

        elif has(cmd, "weather", "temperature outside", "is it cold", "is it hot", "is it raining"):
            say(self.app.weather_text())

        elif has(cmd, "timer"):
            words = cmd.split()
            n = next((int(w) for w in words if w.isdigit()), None) or \
                next((NUMBERS[w] for w in words if w in NUMBERS and w not in ("a", "an")), None) or \
                (1 if ("a minute" in cmd or "a second" in cmd) else None)
            if not n:
                say("How long, sir? Try: set a timer for 5 minutes.")
            else:
                unit = "second" if "second" in cmd else "minute"
                secs = n if unit == "second" else n * 60
                label = f"{n} {unit}{'s' if n != 1 else ''}"
                say(f"Timer set for {label}.")
                self._start_timer(secs, label)

        elif has(cmd, "screenshot", "screen shot"):
            if pyautogui:
                self.app.ui_q.put(("hide", ""))      # window changes must happen on the UI thread
                time.sleep(0.8)
                desk = os.path.join(os.path.expanduser("~"), "Desktop")
                if not os.path.isdir(desk):
                    desk = os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop")
                path = os.path.join(desk, f"jarvis_{datetime.datetime.now():%Y%m%d_%H%M%S}.png")
                try:
                    pyautogui.screenshot(path)
                    say("Screenshot saved to your desktop.")
                except Exception:
                    say("I couldn't take the screenshot, sir.")
                self.app.ui_q.put(("show", ""))
            else:
                say("I need the pyautogui library for screenshots.")

        elif has(cmd, "joke", "jokes"):
            say(random.choice(JOKES))
        elif has(cmd, "flip") and has(cmd, "coin"):
            say("It's " + random.choice(["heads", "tails"]) + "!")
        elif has(cmd, "roll") and has(cmd, "dice", "die"):
            say(f"You rolled a {random.randint(1, 6)}!")
        elif cmd in ("who are you", "what's your name", "whats your name", "what is your name"):
            say("I am JARVIS. Just A Rather Very Intelligent System. At your service.")
        elif cmd in ("how are you", "how are you doing", "how's it going", "hows it going"):
            say("All systems running at one hundred percent, sir. And you?")
        elif re.match(r"(thanks|thank you|thank u|thx)\b", cmd) and len(cmd.split()) <= 5:
            say("Always a pleasure, sir.")
        elif cmd in ("help", "what can you do", "commands"):
            say("I can open and close any app on your PC, open your folders and websites, tell the time, search Google, play music, "
                "make AI videos with reference pictures, play any song on Spotify or YouTube, be your DJ and make playlists, skip, pause, set timers, take screenshots, do maths, control volume, "
                "check your PC, lock it, tell jokes, "
                "set reminders and alarms, keep your project board, give game ideas, record your screen, remember what you copied, "
                "watch Roblox Studio for errors, work from your phone, and remember things you tell me. With my AI brain I can also write and fix code, look at your screen, "
                "read errors you copy and make notes. "
                + ("And you can ask me anything else." if self.app.ai else
                   "Add an AI key in settings and I can answer any question."))

        elif re.fullmatch(r"(?:can|do) you (?:hear|understand|read) me(?: now| ok| okay)?|are you (?:there|listening|awake|on)|"
                          r"(?:hello )?is this (?:thing )?on|mic check|testing(?: testing)?(?: 1 2 3| one two three)?", cmd):
            if getattr(self.app, "_heard_by_voice", False):
                say("Loud and clear, sir.")
            else:
                say("I can read you loud and clear, sir. To talk out loud, press the mic button and speak, "
                    "or say Jarvis first while the mic is on.")
        elif re.fullmatch(r"(?:hello|hi|hey|yo|sup|hiya|howdy|what'?s up|wassup|good (?:morning|afternoon|evening))(?: there)?", cmd):
            h = datetime.datetime.now().hour
            say(f"Good {'morning' if h < 12 else 'afternoon' if h < 18 else 'evening'}, sir. What can I do for you?")
        elif not self.app.ai and re.fullmatch(r"(?:yes|yeah|yep|yup|sure|ok|okay|no|nah|nope)", cmd):
            say("Very well, sir." if cmd.startswith("n") else "Yes to what, sir? I wasn't asking anything.")
        elif not self.app.ai and cmd in ("open", "close", "start", "launch"):
            say(f"{cmd.capitalize()} what, sir? Try: {cmd} Discord.")
        elif not self.app.ai and cmd in ("remind me", "set a reminder", "reminder", "set reminder"):
            say("What should I remind you about, and when? Try: remind me in 10 minutes to drink water.")
        elif not self.app.ai and cmd in ("play", "resume", "unpause"):
            r = self._media("resume")
            say(r or "Playing, sir.")
        elif self.app.ai:
            self.ask_ai(cmd)
        else:
            say("I'm not sure about that one, so I'll look it up. "
                "Add an AI key in settings and I can answer anything.")
            google(cmd)
        return True

    def ask_ai(self, question):
        self.app.ui_q.put(("thinking", "on"))
        spoke = []
        buf = [""]

        def flush(final=False):
            """Send every finished sentence to the voice right away."""
            text = buf[0]
            if final:
                cut = len(text)
            else:
                ends = [m.end() for m in re.finditer(r"[.!?…](?:[\"')\]]*)\s", text)]
                cut = ends[-1] if ends else 0
            if cut:
                chunk, buf[0] = text[:cut].strip(), text[cut:]
                if chunk:
                    spoke.append(chunk)
                    self.app.ui_q.put(("thinking", "off"))
                    self.app.voice.say(chunk)

        def on_text(piece):
            buf[0] += piece
            flush()

        try:
            with self.ai_lock:                     # one question at a time
                answer = self.app.ai_brain.ask(question, on_text=on_text)
                flush(final=True)
                if spoke:
                    self.app.jarvis_shows(answer)  # already spoken sentence by sentence: just show it
                else:
                    self.say(answer)
        except Exception as e:
            err = str(e).lower()
            if "auth" in err or "401" in err or "api key" in err:
                self.say("My AI key doesn't seem to work, sir. Check it in settings.")
            elif "credit" in err or "billing" in err:
                self.say("My AI account is out of credits, sir.")
            else:
                self.say("My AI core isn't responding right now, sir. Check the internet.")
        finally:
            self.app.ui_q.put(("thinking", "off"))

    # ---------- actions (used by commands AND by the AI brain) ----------
    def do_open(self, name, search_if_missing=False):
        name = name.lower().strip(" .")
        apps = APPS_WINDOWS if IS_WINDOWS else APPS_MAC
        if name in ("roblox studio", "studio"):
            if open_roblox_studio():
                return "Launching Roblox Studio. Time to build that empire, sir."
            found = self.finder.find("roblox studio")
            if found and self.finder.launch(found[1]):
                return "Launching Roblox Studio. Time to build that empire, sir."
            return "I couldn't find Roblox Studio on this PC, sir."
        if name in WEB_FIRST:
            webbrowser.open(WEBSITES[name])
            return f"Opening {name}, sir."
        if self.finder.open_folder(name):
            return f"Opening your {name.replace(' folder', '')} folder, sir."
        found = self.finder.find(name)
        if found and self.finder.launch(found[1]):
            return f"Opening {found[0]}, sir."
        if name in apps and open_thing(apps[name]):
            return f"Opening {name}, sir."
        if name in WEBSITES:
            webbrowser.open(WEBSITES[name])
            return f"{name.title()} isn't installed, so I opened the website, sir."
        if search_if_missing:
            google(name)
            return f"I couldn't find {name} on your PC, sir. I'll search the web for it."
        return f"{name} is not installed on this PC."

    def do_close(self, target):
        target = target.lower().strip(" .")
        if target in ("explorer", "file explorer", "windows", "system", "task manager", "taskbar"):
            return "I'd better not close that one, sir. Windows needs it to run."
        closed = self.finder.close(target)
        return f"Closing {closed}, sir." if closed else f"{target.title()} isn't running, sir."

    def do_website(self, url):
        url = url.strip()
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        webbrowser.open(url)
        return "Opened the website."

    def do_google(self, query):
        google(query)
        return f"Searching for {query}, sir."

    def do_youtube(self, query):
        webbrowser.open("https://www.youtube.com/results?search_query=" + query.replace(" ", "+"))
        return f"Playing {query} on YouTube, sir."

    def do_timer(self, minutes, label=""):
        secs = max(1, int(minutes * 60))
        name = label or (f"{minutes:g} minute" + ("s" if minutes != 1 else ""))
        self._start_timer(secs, name)
        return f"Timer set for {minutes:g} minutes."

    def do_show_code(self, title, language, code, where=""):
        self.last_code = code
        self.app.ui_q.put(("code", {"title": title, "language": language, "code": code, "where": where}))
        return "The code is on screen in the code window, with Copy and Save buttons."

    def do_save_file(self, filename, content):
        ext = os.path.splitext(filename)[1] or ".lua"
        path = jt.save_text(jt.PROJECTS_DIR, filename, content, ext)
        jt.open_in_editor(path, self.finder)
        return f"Saved as {os.path.basename(path)} in Documents, Jarvis Projects, and opened it."

    def do_read_clipboard(self):
        text = jt.get_clipboard()
        if not text.strip():
            return "The clipboard is empty or has no text. Ask the user to copy the text first."
        return "Clipboard contents:\n" + text[:12000]

    def do_copy(self, text):
        return "Copied to the clipboard." if jt.set_clipboard(text) else "Couldn't reach the clipboard."

    def do_look_at_screen(self):
        self.app.ui_q.put(("hide", ""))          # get Jarvis's window out of the way
        time.sleep(0.7)
        try:
            img = jt.screenshot_jpeg_b64()
        finally:
            self.app.ui_q.put(("show", ""))
        return {"image_b64": img}

    def do_calculate(self, expression):
        try:
            return str(jt.safe_eval(expression.replace("^", "**")))
        except Exception:
            return "That isn't a maths expression I can work out."

    def do_media(self, action, times=5):
        ok = jt.media_key(action, times if action.startswith("volume") else 1)
        return "Done." if ok else "Media controls only work on Windows."

    def do_system_status(self):
        return jt.system_status()

    def do_note(self, title, text):
        path = jt.save_text(jt.NOTES_DIR, title, text, ".txt")
        open_thing(path)
        return f"Saved the note as {os.path.basename(path)} in Documents, Jarvis Notes, and opened it."

    def do_lock(self):
        threading.Timer(2.0, jt.lock_pc).start()
        return "Locking the PC in 2 seconds."

    # ---------- extras used by the AI brain ----------
    def do_reminder(self, what, when, alarm=False):
        r = jx.parse_reminder(("set an alarm " if alarm else "remind me ") + when + " to " + what)
        if not r:
            return "I couldn't understand that time."
        self.app.reminders.add(*r)
        return f"Reminder set {jx.say_time(r[0])}."

    def do_board(self, action, lst, text=""):
        lst = lst if lst in jx.BOARD_LISTS else "todo"
        if action == "add":
            ok = self.app.board.add(lst, text)
            self.app.ui_q.put(("board_refresh", None))
            return "Added." if ok else "Already there."
        if action == "done":
            hit = self.app.board.find(text, lst)
            if not hit:
                return "Couldn't find that item."
            self.app.board.set_done(*hit)
            self.app.ui_q.put(("board_refresh", None))
            return "Marked done."
        items = self.app.board.open_items(lst)
        return ("Items: " + "; ".join(items)) if items else "That list is empty."

    def do_show_ideas(self, ideas):
        self.last_ideas = [str(i) for i in ideas][:15]
        for k, idea in enumerate(self.last_ideas, 1):
            self.app.ui_q.put(("system", f"💡 {k}. {idea}"))
        return f"Shown {len(self.last_ideas)} ideas in the chat. Tell the user to say 'save idea' plus a number to keep one."

    # ---------- music ----------
    def _media(self, action):
        """pause / resume / next / previous: Spotify API if connected, else the keyboard media keys."""
        sp = self.app.spotify
        if sp.connected:
            try:
                return {"pause": sp.pause, "resume": sp.resume, "next": sp.next,
                        "previous": sp.previous}[action]()
            except Exception:
                pass
        key = {"pause": "play_pause", "resume": "play_pause", "next": "next", "previous": "previous"}[action]
        jt.media_key(key)
        return {"pause": "", "resume": "", "next": "Skipping, sir.", "previous": "Going back, sir."}[action]

    def do_music(self, action, query="", kind="track", service=""):
        sp = self.app.spotify
        if action == "play" and kind == "track" and not service and \
                (query in self.finder.apps or query in ("roblox", "minecraft", "fortnite", "steam")):
            return self.do_open(query)                # "play minecraft" means the game
        if not service:
            service = "spotify" if (sp.connected or self.finder.find("spotify")) else "youtube"
        if service == "youtube":
            if action == "play":
                return self.do_youtube(query or "music")
            if action in ("pause", "resume", "next", "previous"):
                return self._media(action) or "Done, sir."
            if action == "volume":
                return self._system_volume(int(query or 50))
            return "That only works with Spotify, sir."

        if sp.connected:
            try:
                if action == "play":
                    return sp.play(query, kind or "track")
                if action in ("pause", "resume", "next", "previous"):
                    return getattr(sp, action)()
                if action == "now":
                    return sp.now_playing()
                if action == "like":
                    return sp.like()
                if action == "queue":
                    return sp.queue(query)
                if action in ("shuffle_on", "shuffle_off"):
                    return sp.shuffle(action == "shuffle_on")
                if action in ("repeat_track", "repeat_off"):
                    return sp.repeat("track" if action == "repeat_track" else "off")
                if action == "volume":
                    return sp.volume(int(query or 50))
            except spot.SpotifyError as e:
                if str(e) == "PREMIUM":
                    if action == "play" and kind == "liked":
                        open_thing("spotify:collection:tracks")
                        return "I've opened your liked songs, sir. Just hit play."
                    if action == "play" and query:
                        spot.open_search(query)
                        return ("Spotify only lets apps press play on Premium accounts, so I've pulled up "
                                f"{query} for you, sir. Just hit play.")
                    if action == "play":
                        jt.media_key("play_pause")
                        return "Playing, sir."
                    if action in ("pause", "resume", "next", "previous"):
                        return self._media(action) or "Done, sir."
                    if action == "volume":
                        return self._system_volume(int(query or 50))
                    return "Spotify only allows that with Premium, sir."
                if str(e) == "NO_DEVICE":
                    return "I couldn't wake up Spotify, sir. Open the Spotify app and try again."
            except Exception:
                pass                     # fall through to the no-setup version

        # ----- not connected: still do our best -----
        if action == "play":
            if kind == "liked":
                open_thing("spotify:collection:tracks")
                return "I've opened your liked songs, sir. Just hit play."
            if not query:
                jt.media_key("play_pause")
                return "Playing, sir."
            spot.open_search(query if kind in ("track", "", None) else f"{query} {kind}")
            return (f"I've pulled up {query} in Spotify, sir. Press play. "
                    "Connect Spotify in settings and I'll press play for you.")
        if action in ("pause", "resume", "next", "previous"):
            return self._media(action) or "Done, sir."
        if action == "now":
            song = spot.window_title_song()
            if song:
                artist, _, title = song.partition(" - ")
                return f"This is {title} by {artist}, sir."
            return \
                "I can't tell what's playing, sir. Connect Spotify in settings and I always will."
        if action == "volume":
            return self._system_volume(int(query or 50))
        return "Connect Spotify in settings and I can do that for you, sir."

    def ask_dj(self):
        self.pending = ("dj", time.time(), None)
        self.say("I see Spotify is open, sir. Shall I switch to DJ mode?")

    def do_playlist(self, mood=""):
        sp = self.app.spotify
        mood = re.sub(r"\b(?:me|a|an|some|new|songs?|music)\b", "", mood or "").strip()
        if not sp.connected:
            return "I need Spotify connected to make playlists from your music, sir. It's in settings."
        if sp.needs_reconnect:
            return "Please reconnect Spotify in settings once, sir, so I can see your top songs and make playlists."
        self.say(f"Give me a moment, sir. I'm cooking up a {mood + ' ' if mood else ''}mix from your music.")
        self.app.ui_q.put(("thinking", "on"))
        try:
            picker = None
            if self.app.ai:
                model = MODELS.get(self.app.config.get("model", DEFAULT_MODEL), "claude-sonnet-5-5")
                picker = jarvis_dj.ai_picker(self.app.ai, model, sp.allow_explicit)
            pl, tracks = jarvis_dj.build_mix(sp, picker, mood, allow_explicit=sp.allow_explicit)
        except spot.SpotifyError as e:
            if str(e) == "RECONNECT":
                return "Please reconnect Spotify in settings once, sir, so I can make playlists."
            if str(e) == "NO_HISTORY":
                return "I don't know your taste yet, sir. Listen to a few songs and like some, then ask again."
            if str(e) == "PREMIUM":
                return ("Spotify now only lets apps work for accounts with Spotify Premium, sir. The account you "
                        "made the Spotify app with needs Premium.")
            self.app.ui_q.put(("system", "🎵 Spotify said: " + str(e)[:200]))
            if str(e).startswith("403"):
                return ("Spotify refused, sir. Spotify limits new apps, so check that the Spotify account you connected "
                        "is the one you made the app with, and press Disconnect then Connect in Spotify settings.")
            return "Spotify wouldn't let me make the playlist just now, sir. The reason is in the chat."
        except Exception:
            return "Something went wrong making the playlist, sir."
        finally:
            self.app.ui_q.put(("thinking", "off"))
        for t in tracks:
            self.app.ui_q.put(("system", "🎶 " + jarvis_dj._label(t)))
        if not self.app.dj.active:
            self.app.ui_q.put(("dj", "on"))
        try:
            sp.play_context(pl["uri"])
            return f"Your playlist {pl['name']} is ready with {len(tracks)} songs, sir. Let's go!"
        except Exception:
            open_thing(pl["uri"])
            return f"Your playlist {pl['name']} is ready with {len(tracks)} songs. I've opened it, just hit play, sir."

    # ---------- AI video ----------
    WORD_NUM = {"three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                "ten": 10, "fifteen": 15}

    def request_video(self, idea, seconds=None, aspect=None, audio=None, use_copied=None, use_screen=None,
                      confirm=True):
        """Builds a video job from a sentence, then asks before spending money."""
        app = self.app
        provider = jv.pick_provider(app.config)
        if re.search(r"\b(?:for free|free version|free one|free mode|without paying|no cost)\b", idea.lower()):
            provider = "local" if jv.engine_installed() else "web"
            idea = re.sub(r"\b(?:for free|free version|free one|free mode|without paying|no cost)\b", "", idea, flags=re.I)
        if not provider:
            app.ui_q.put(("video_settings", None))
            return ("I need a video AI key first, sir. I've opened the video settings. "
                    "Ask a parent to add a fal dot A I key or a Google AI Studio key.")
        if app.rendering:
            return "I'm already rendering a video, sir. One at a time."
        text = idea.strip()
        low = text.lower()
        if use_copied is None:
            use_copied = bool(re.search(r"\b(?:image|picture|photo|pic|screenshot) (?:i|that i|i've|i just) (?:copied|copy)", low)
                              or "from my clipboard" in low or "copied picture" in low or "copied image" in low)
        if use_screen is None:
            use_screen = bool(re.search(r"\b(?:using|from|based on|like|of) (?:my|the) screen\b", low))
        if aspect is None:
            aspect = "9:16" if re.search(r"\b(?:vertical|portrait|tiktok|tik tok|shorts|reels?|phone)\b", low) else \
                     "1:1" if re.search(r"\bsquare\b", low) else app.config.get("video_aspect", "16:9")
        if audio is None:
            audio = not re.search(r"\b(?:no sound|silent|without sound|no audio|muted)\b", low)
        if seconds in (None, ""):
            m = re.search(r"\b(\d{1,2}) ?(?:second|sec)s?\b", low)
            seconds = int(m.group(1)) if m else app.config.get("video_seconds", 8)
        else:
            seconds = self.WORD_NUM.get(str(seconds), None) or int(seconds)
        # tidy the idea: drop the instructions we just understood
        text = re.sub(r"\b(?:using|with|from|based on) (?:the |my )?(?:image|picture|photo|pic|screenshot)s? (?:i|that i|i've|i just) copied\b", "", text, flags=re.I)
        text = re.sub(r"\b(?:using|from|based on) (?:my|the) screen\b", "", text, flags=re.I)
        text = re.sub(r"\b(?:in |as )?(?:vertical|portrait|square)(?: format| mode)?\b|\bfor (?:tiktok|tik tok|shorts|reels)\b"
                      r"|\b(?:with )?no sound\b|\bsilent\b|\b\d{1,2} ?(?:second|sec)s?(?: long)?\b", "", text, flags=re.I)
        text = re.sub(r"\s+", " ", text).strip(" ,.")
        if not text:
            return "What should the video show, sir?"

        images = []
        if use_copied:
            pth = jt_clipboard_image()
            if not pth:
                return "I couldn't find a picture on your clipboard, sir. Copy an image first."
            images.append((pth, "reference"))
        if use_screen:
            pth = jt_screen_image(self)
            if pth:
                images.append((pth, "reference"))

        quality = jv.QUALITY[provider].get(app.config.get(f"video_quality_{provider}", jv.DEFAULT_QUALITY[provider]))
        job = jv.Job(text, provider, quality or ("standard" if provider == "kling" else "720p"),
                     seconds, aspect, audio, images)
        cost = job.cost()
        limit = float(app.config.get("video_max_cost", 2.0) or 2.0)
        if cost > limit:
            return (f"That video would cost about {cost:.2f} dollars, which is over your limit of {limit:.2f}. "
                    "Make it shorter or lower quality, or raise the limit in video settings, sir.")
        if not confirm or provider in jv.FREE:
            return app.start_video(job)               # free: nothing to confirm
        self.pending = ("video", time.time(), job)
        refs = f" using {len(images)} reference picture{'s' if len(images) != 1 else ''}" if images else ""
        art = "An" if job.seconds in (8, 11) else "A"
        return (f"{art} {job.seconds} second {'vertical ' if job.aspect == '9:16' else ''}video of {text}{refs}, "
                f"with {jv.PROVIDERS[provider]}. That's about {self._money(cost)}. Shall I make it, sir?")

    @staticmethod
    def _money(cost):
        return f"{int(round(cost * 100))} cents" if cost < 1 else f"{cost:.2f} dollars"

    def edit_video(self, change):
        app = self.app
        last = app.last_video
        if not last:
            return "There's no video to edit yet, sir. Ask me to make one first."
        if app.rendering:
            return "Hold on, sir, I'm still rendering."
        old = last["job"]
        if old.provider == "omni" and last.get("interaction"):
            job = jv.Job(change, "omni", old.quality, old.seconds, old.aspect, old.audio, [], edit_of=last["interaction"])
            job.final_prompt = change
            job.no_enhance = True
        else:
            # Kling can't edit, so remake it with the change added
            job = jv.Job(old.prompt + ". Change: " + change, old.provider, old.quality, old.seconds,
                         old.aspect, old.audio, list(old.images))
        self.pending = ("video", time.time(), job)
        return (("I'll edit the last video" if job.edit_of else "Kling can't edit videos, so I'll remake it")
                + f" so {change}. That's about {self._money(job.cost())}. Shall I go ahead, sir?")

    def _system_volume(self, percent):
        percent = max(0, min(100, percent))
        jt.media_key("volume_down", 50)               # all the way down...
        jt.media_key("volume_up", round(percent / 2))  # ...then up (each step is 2%)
        return f"Volume set to {percent} percent, sir."

    def _start_timer(self, secs, label):
        threading.Thread(target=self._timer, args=(secs, label), daemon=True).start()

    def _timer(self, secs, label):
        time.sleep(secs)
        self.say(f"Sir, your {label} timer is done!")


# =============================== WINDOW ===============================
class JarvisApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("J.A.R.V.I.S.")
        self._fit(self.root, 1280, 800)
        try:
            self.root.minsize(min(1100, self.root.winfo_screenwidth() - 40), min(640, self.root.winfo_screenheight() - 90))
        except Exception:
            self.root.minsize(1000, 640)
        self.root.configure(bg=BG)
        try:
            self.root.iconbitmap(resource("jarvis.ico"))
        except Exception:
            pass

        self.config = load_config()
        self.memory = Memory(CONFIG_DIR)
        self.thinking = False
        self.voice = Voice(self.config.get("voice", DEFAULT_VOICE))
        self.voice.custom = dict(self.config.get("voice_custom") or {})
        self.voice.on_error = lambda m: self.ui_q.put(("system", m))
        self.brain = Brain(self)
        self.spotify = spot.Spotify(CONFIG_DIR, launch_app=self._launch_spotify)
        self.spotify.allow_explicit = self.config.get("allow_explicit", False)
        # background helpers
        self._capture = None
        self._capture_lock = threading.Lock()
        self.reminders = jx.Reminders(CONFIG_DIR, self._reminder_due)
        self.board = jx.Board(CONFIG_DIR)
        self.clips = jx.ClipboardHistory(jt.get_clipboard)
        self.studio = jx.StudioWatcher(self._studio_error)
        self.studio.enabled = self.config.get("studio_copilot", True)
        self._last_studio_alert = 0
        self.recorder = jx.Recorder()
        if not self.config.get("phone_pin"):
            self.config["phone_pin"] = f"{random.randint(0, 999999):06d}"
            try:
                save_config(self.config)
            except Exception:
                pass
        self.remote = jx.PhoneRemote(self._remote_command, self.config["phone_pin"])
        if self.config.get("phone_remote"):
            self.remote.start()
        self.dj = jarvis_dj.DJ(self)
        self.rendering = False
        self.last_video = None
        self._studio = None
        self._render_start = 0
        self.theme = "gold"
        self._buttons = []
        self._setup_ai(self.config.get("api_key") or os.environ.get("ANTHROPIC_API_KEY"))
        self.ui_q = queue.Queue()     # messages from background threads
        self.listening = False        # mic toggle
        self.hearing = False          # mic is actively recording right now
        self.angle = 0
        self.closing = False

        self._build()
        self.root.after(30, self._animate)
        self.root.after(50, self._pump)
        self.root.bind("<Return>", lambda e: self._send())
        self.root.protocol("WM_DELETE_WINDOW", self._shutdown)

        if startup_enabled():
            set_startup(True)          # update the path in case Jarvis.exe was moved
        if IS_WINDOWS:
            threading.Thread(target=self._watch_spotify, daemon=True).start()
        self._mic_thread = None

        # boot-up sequence: sound now, greeting when the orb is fully online
        self.boot_start = time.time()
        self._play_boot_sound()
        self.root.after(int(BOOT_SECONDS * 1000) + 1100, self._greet)   # after the chime

    def set_explicit(self, on):
        self.spotify.allow_explicit = on
        self.config["allow_explicit"] = on
        try:
            save_config(self.config)
        except Exception:
            pass
        self.ui_q.put(("system", "🎵 Explicit songs: " + ("ALLOWED" if on else "BLOCKED")))
        return ("Explicit songs are now allowed, sir." if on else
                "Explicit songs are now blocked, sir. I'll keep it clean.")

    # ---------- AI video ----------
    def start_video(self, job):
        if self.rendering:
            return "I'm already rendering a video, sir."
        try:
            if job.provider == "web":
                prov = jv.WebProvider(jt.set_clipboard, webbrowser.open)
            else:
                prov = jv.make_provider(job.provider, self.config)
        except jv.VideoError as e:
            return str(e)
        if job.provider == "local" and not jv.engine_installed():
            return ("The free video engine isn't installed yet, sir. Say install the free video engine, "
                    "or use the free Kling website option.")
        self.rendering = True
        self._render_start = time.time()

        def work():
            status = lambda t: self.ui_q.put(("vstatus", t))
            try:
                if self.ai and self.config.get("video_enhance", True) and not getattr(job, "no_enhance", False):
                    status("Jarvis is directing your scene...")
                    try:
                        model = MODELS.get(self.config.get("model", DEFAULT_MODEL), "claude-sonnet-5-5")
                        job.final_prompt = jv.enhance_prompt(self.ai, model, job)
                        self.ui_q.put(("system", "🎬 Director's prompt: " + job.final_prompt))
                    except Exception:
                        job.final_prompt = job.prompt
                path, interaction = prov.generate(job, status)
                if job.provider == "web":
                    self.ui_q.put(("video_done", "Prompt copied. Kling's website is open."))
                    self.jarvis_says("I've written a director-quality prompt and copied it, sir. Kling's free website "
                                     "is open: paste it with Control V and press Generate. "
                                     + ("I've also opened your picture so you can drag it in. " if job.images else "")
                                     + "You get free credits every day.")
                    return
                self.config["video_spend"] = round(float(self.config.get("video_spend", 0)) + job.cost(), 2)
                try:
                    save_config(self.config)
                except Exception:
                    pass
                self.last_video = {"path": path, "job": job, "interaction": interaction}
                self.ui_q.put(("video_done", path))
                mins = (time.time() - self._render_start) / 60
                self.jarvis_says("Your video is ready, sir. " + ("That was quick." if mins < 1.5 else
                                                                 "Worth the wait, I think."))
                open_thing(path)
            except jv.VideoError as e:
                self.ui_q.put(("video_fail", str(e)))
                self.jarvis_says(str(e) + " Sir.")
            except Exception as e:
                msg = jv.friendly_error(e)
                self.ui_q.put(("video_fail", msg))
                self.jarvis_says(msg)
            finally:
                self.rendering = False
        threading.Thread(target=work, daemon=True).start()
        if job.provider == "web":
            return ""                          # Jarvis speaks once the prompt is ready
        if job.provider == "local":
            return ("Rendering for free on your graphics card, sir. It usually takes 3 to 10 minutes, "
                    "and the free engine makes silent videos.")
        return "Lights, camera, action! Rendering now, sir. Videos usually take one to five minutes."

    def install_free_engine(self):
        if jv.engine_installed():
            return "The free video engine is already installed, sir. Just ask me for a video."
        ok, msg = jv.pc_check()
        if not ok:
            return msg + " Sir."
        try:
            bat = jv.write_installer(resource("jarvis_local_video.py"))
        except jv.VideoError as e:
            return str(e)
        except Exception as e:
            return f"I couldn't set up the installer, sir: {e}"
        open_thing(bat)

        def wait():
            end = time.time() + 4 * 3600
            while time.time() < end:
                time.sleep(10)
                if jv.engine_installed():
                    self.config["video_provider"] = "auto"
                    try:
                        save_config(self.config)
                    except Exception:
                        pass
                    self.ui_q.put(("system", "🎬 Free video engine installed!"))
                    self.jarvis_says("Good news, sir. The free video engine is installed. You can make videos "
                                     "for free now.")
                    return
        threading.Thread(target=wait, daemon=True).start()
        return (msg + " I've started the installer in a new window. It downloads about 23 gigabytes, "
                "so it can take a while. I'll tell you when it's done, sir.")

    def uninstall_free_engine(self, confirmed=False):
        if not jv.engine_present():
            return "The free video engine isn't installed, sir. Nothing to remove."
        if self.rendering:
            return "I'm rendering a video right now, sir. Try again when it's done."
        if not confirmed:
            gb = jv.engine_size_gb()
            self.brain.pending = ("uninstall_video", time.time(), None)
            return (f"The free video engine is using {gb:.1f} gigabytes, sir. Shall I uninstall it? "
                    "Your finished videos are kept.")

        def work():
            try:
                gb = jv.uninstall_engine(lambda t: self.ui_q.put(("system", "🗑 " + t)))
                if self.config.get("video_provider") == "local":
                    self.config["video_provider"] = "auto"
                    save_config(self.config)
                self.ui_q.put(("system", f"🗑 Free video engine removed. {gb:.1f} GB freed."))
                self.jarvis_says(f"Done, sir. The free video engine is gone and {gb:.0f} gigabytes are free again. "
                                 "You can reinstall it any time.")
            except Exception as e:
                self.jarvis_says(f"I couldn't remove all of it, sir. {e}")
        threading.Thread(target=work, daemon=True).start()
        return "Uninstalling the free video engine, sir. This takes a minute."

    # ---------- DJ mode ----------
    def dj_enter(self):
        if self.dj.active:
            return "Already on the decks, sir!"
        self.dj.start()
        self.ui_q.put(("dj", "on"))
        line = random.choice(jarvis_dj.INTROS)
        if not self.spotify.connected:
            return line + " Connect Spotify in settings and I can mix songs and make playlists for you."
        if self.spotify.needs_reconnect:
            return line + " Reconnect Spotify in settings once so I can make playlists from your music."
        return line + " Say make me a playlist, or tell me the vibe, like a hype mix."

    def dj_exit(self):
        if not self.dj.active:
            return "DJ mode isn't on, sir."
        self.dj.stop()
        self.ui_q.put(("dj", "off"))
        return "DJ mode off. Back to business, sir."

    def _set_theme(self, theme):
        self.theme = theme
        dj = theme == "dj"
        accent, dim = (DJ_ACCENT, DJ_DIM) if dj else (CYAN, CYAN_DIM)
        self.title_lbl.config(text="DJ JARVIS" if dj else "JARVIS VAULT", fg=accent if dj else WHITE)
        for b in self._buttons:
            try:
                if b is self.mic_btn and self.listening:
                    continue
                b.config(bg=dim, activebackground=accent)
            except Exception:
                pass
        self.entry.config(insertbackground=accent)
        try:
            self.cmdbar.config(highlightbackground=accent if dj else "#3a3560")
        except Exception:
            pass
        self.log.tag_config("jarvis_name", foreground=accent)

    def _watch_spotify(self):
        """Ask about DJ mode when Spotify starts."""
        try:
            import psutil
        except Exception:
            return
        def running():
            try:
                return any((p.info["name"] or "").lower() == "spotify.exe" for p in psutil.process_iter(["name"]))
            except Exception:
                return False
        was = running()                 # don't ask if it was already open when Jarvis started
        last_ask = 0
        while True:
            time.sleep(3)
            now = running()
            if now and not was and not self.dj.active and self.config.get("ask_dj", True) \
                    and time.time() - last_ask > 600 and time.time() - self.boot_start > BOOT_SECONDS + 2:
                last_ask = time.time()
                time.sleep(2)           # let Spotify open first
                self.brain.ask_dj()
            was = now

    def _launch_spotify(self):
        found = self.brain.finder.find("spotify")
        if found and self.brain.finder.launch(found[1]):
            return True
        return open_thing("spotify:")

    def _setup_ai(self, key=None):
        """Picks the brain: Claude (paid key), free on this PC (Ollama), or free Gemini."""
        prov = self.config.get("ai_provider", "claude")
        if key is None:
            key = self.config.get("api_key", "")
        if prov == "ollama" and jf:
            name = self.config.get("ollama_model")
            self.ai = jf.FreeAI("ollama", model=jf.model_for(name) if name else None)
            threading.Thread(target=jf.warm_up, args=(self.ai.model,), daemon=True).start()
        elif prov == "gemini" and jf and self.config.get("gemini_key"):
            self.ai = jf.FreeAI("gemini", key=self.config["gemini_key"], model=self.config.get("gemini_model"))
        else:
            self.ai = make_ai(key)
        self.ai_brain = AIBrain(self.ai, self.memory, self.brain,
                                self.config.get("model", DEFAULT_MODEL),
                                self.config.get("web_search", True)) if self.ai else None
        if self.ai_brain:
            self.ai_brain.homework = self.config.get("homework", False)

    def _play_boot_sound(self):
        if not (IS_WINDOWS and Orb):
            return
        def go():
            try:
                import tempfile
                import winsound
                path = os.path.join(tempfile.gettempdir(), "jarvis_boot_v1.wav")
                if not os.path.exists(path):
                    make_boot_sound(path)
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
            except Exception:
                pass
        go()

    def _greet(self):
        h = datetime.datetime.now().hour
        part = "morning" if h < 12 else "afternoon" if h < 18 else "evening"
        self.jarvis_says(f"Good {part}, sir. JARVIS is online and ready.")
        self._log("system", (f"AI brain: ONLINE ({self.brain_label()})  ·  {len(self.memory.facts)} memories loaded")
                  if self.ai else "AI brain: off. Click ⚙ SETTINGS to add a key, or pick the FREE AI brain.")
        self._log("system", "Type 'help' to see what I can do.")
        if self.config.get("always_listen", True) and not self.listening:
            if "always_listen" not in self.config:
                self._log("system", '🎤 Always listening for "Jarvis". Turn it off in Settings, Extras, or say '
                                    '"stop always listening". What you say after "Jarvis" is turned into text by '
                                    "Google's speech service.")
                self.set_option("always_listen", True)
            self._toggle_mic()
        if self.config.get("daily_briefing", True) and \
                self.config.get("last_briefing") != datetime.date.today().isoformat():
            self.root.after(3500, self.briefing)
        self._schedule_update_checks()
        if getattr(sys, "frozen", False):
            threading.Thread(target=lambda: (jx.tidy_updates(sys.executable), _clean_old_temp_folders()),
                             daemon=True).start()

    # ---------- extras: reminders, studio, phone, briefing, recorder, assets ----------
    def set_option(self, key, value):
        self.config[key] = value
        try:
            save_config(self.config)
        except Exception:
            pass
        if key == "homework" and self.ai_brain:
            self.ai_brain.homework = value

    def _reminder_due(self, text, kind):
        if kind in ("missed", "missed_alarm"):
            self.ui_q.put(("system", "⏰ Missed while Jarvis was closed: " + text))
            self.jarvis_says("While I was off, an alarm went by, sir." if kind == "missed_alarm"
                             else "While I was off, you had a reminder: " + jx.you_form(text) + ", sir.")
            return
        self.ui_q.put(("show", ""))
        if kind == "alarm":
            self.ui_q.put(("system", "⏰ ALARM: " + text))
            self._beep(alarm=True)
            self.jarvis_says("Wake up, sir! It's " + datetime.datetime.now().strftime("%I:%M").lstrip("0") +
                             ("." if text == "Alarm" else ". " + text))
        else:
            self.ui_q.put(("system", "⏰ Reminder: " + text))
            self._beep()
            spoken = jx.you_form(text)
            self.jarvis_says(("Sir, reminder: " if not spoken.lower().startswith(("to ", "the ")) else "Sir, a reminder ") + spoken)

    def _beep(self, alarm=False):
        def go():
            try:
                import winsound
                for f in ((880, 1175, 1568) * (3 if alarm else 1)):
                    winsound.Beep(f, 140)
            except Exception:
                pass
        threading.Thread(target=go, daemon=True).start()

    def _studio_error(self, msg):
        if not self.studio.enabled:
            return
        self.ui_q.put(("system", "🛠 Roblox Studio error: " + msg))
        if time.time() - self._last_studio_alert < 45:      # don't nag
            return
        self._last_studio_alert = time.time()
        tip = jx.explain_error(msg)
        if self.ai:
            self.brain.pending = ("studio", time.time(), msg)
            self.jarvis_says("I spotted an error in Roblox Studio, sir. " + tip + " Want me to fix it?")
        else:
            self.jarvis_says("I spotted an error in Roblox Studio, sir. " + tip)

    def _remote_command(self, text):
        """Runs a command sent from the phone and returns what Jarvis said."""
        self.ui_q.put(("you", "📱 " + text))
        with self._capture_lock:
            self._capture = []
            try:
                keep_going = self.brain.handle(text)
                replies = list(self._capture)
            finally:
                self._capture = None
        if keep_going is False:
            self.ui_q.put(("quit", ""))
        return replies

    def start_phone_remote(self):
        if not self.remote.start():
            return "I couldn't start the phone link, sir. Another app might be using it."
        self.set_option("phone_remote", True)
        return ("Phone link ready, sir. Scan the code with your phone's camera. Your phone needs to be on the "
                "same Wi-Fi. If Windows asks about the firewall, click Allow.")

    def stop_phone_remote(self):
        self.remote.stop()
        self.set_option("phone_remote", False)

    def weather_text(self):
        city = self.config.get("city")
        if not city:
            return "Tell me your city first, sir. Say: set my city to, and then your city."
        try:
            return jx.weather_report(city)
        except Exception:
            return "I couldn't reach the weather service, sir."

    def set_city(self, name):
        name = name.strip(" .")
        try:
            city = jx.find_city(name)
        except Exception:
            return "I couldn't reach the map service, sir. Check the internet."
        if not city:
            return f"I couldn't find {name}, sir."
        self.set_option("city", city)
        return f"Got it, sir. You're in {city['name']}" + (f", {city['region']}" if city.get("region") else "") + "."

    def briefing(self, force=False):
        def work():
            today = datetime.date.today()
            parts = []
            if self.config.get("city"):
                try:
                    parts.append(jx.weather_report(self.config["city"]))
                except Exception:
                    pass
            todays = [(w, t) for w, t, _ in self.reminders.upcoming() if w.date() == today]
            if todays:
                parts.append(f"You have {len(todays)} reminder{'s' if len(todays) != 1 else ''} today; "
                             f"the next is {todays[0][1]} {jx.say_time(todays[0][0])}.")
            todo, bugs = self.board.open_items("todo"), self.board.open_items("bugs")
            if todo:
                parts.append(f"On your to-do list: {len(todo)} thing{'s' if len(todo) != 1 else ''}, starting with {todo[0]}.")
            if bugs:
                parts.append(("And " if todo else "You have ") + f"{len(bugs)} bug{'s' if len(bugs) != 1 else ''} to squash.")
            last = next((m["content"] for m in reversed(self.memory.chat) if m.get("role") == "user"), None)
            if last and len(parts) < 4:
                parts.append("Last time, you asked me: " + (last[:70] + ("..." if len(last) > 70 else "")) + ".")
            if not parts:
                if force:
                    self.jarvis_says("All quiet today, sir. No reminders and nothing on your board. "
                                     "Tell me your city and I'll include the weather.")
                return
            self.set_option("last_briefing", today.isoformat())
            self.ui_q.put(("system", "☀ Daily briefing"))
            h = datetime.datetime.now().hour
            ending = (" Let's make it a productive day." if h < 17 else " Good luck with tonight's session, sir." if h < 22
                      else " Don't stay up too late, sir.")
            self.jarvis_says(("Here's your briefing, sir. " if force else "Quick briefing, sir. ") + " ".join(parts) + ending)
        threading.Thread(target=work, daemon=True).start()

    def start_recording(self):
        if self.recorder.recording:
            return "I'm already recording, sir."
        path = self.recorder.start()
        if path:
            time.sleep(0.8)                      # ffmpeg exits right away if it can't capture the screen
            if not self.recorder.recording:
                self.recorder.proc = None
                path = None
        if not path:
            return "I couldn't start the screen recorder, sir. Run SETUP JARVIS again to install it."
        self.ui_q.put(("system", "🔴 Recording your screen... say stop recording when you're done."))
        return "Recording your screen, sir. Say stop recording when you're done. This records video only, no sound."

    def stop_recording(self):
        path = self.recorder.stop()
        if not path:
            return "I wasn't recording, sir."
        secs = int(jx.clip_seconds(path))
        self.ui_q.put(("system", f"🎞 Saved: {path}"))
        self.ui_q.put(("trimmer", None))
        return f"Recording saved, {secs} seconds long, sir. I've opened the trimmer so you can cut it or make it vertical."

    def vertical_recording(self):
        src = self.recorder.last
        if not src or not os.path.exists(src):
            return "I don't have a recording yet, sir. Say record my screen first."

        def work():
            out = jx.Recorder.edit(src, vertical=True)
            if out:
                self.jarvis_says("Your vertical clip is ready for TikTok and Shorts, sir.")
                open_thing(out)
            else:
                self.jarvis_says("I couldn't convert the clip, sir.")
        threading.Thread(target=work, daemon=True).start()
        return "Making a vertical version for TikTok, sir."

    def make_asset(self, idea, kind="icon"):
        key = self.config.get("fal_key")
        if not key:
            return ("Making game art needs a fal dot A I key, sir. It's the same key as Kling videos, in Settings, "
                    "Video AI. Each picture costs about a third of a cent.")
        idea = idea.strip(" .")

        def work():
            self.ui_q.put(("thinking", "on"))
            try:
                paths = jx.make_asset(key, idea, kind, 2)
            except Exception as e:
                paths = []
                self.jarvis_says(jv.friendly_error(e))
            finally:
                self.ui_q.put(("thinking", "off"))
            if paths:
                self.ui_q.put(("assets", paths))
                self.jarvis_says(f"Here are two {kind} options, sir. They're saved in Pictures, Jarvis Assets.")
        threading.Thread(target=work, daemon=True).start()
        return f"Designing your {kind}, sir. One moment."

    # ---------- updates (from inside Jarvis, no more downloading by hand) ----------
    def _upd(self):
        if not hasattr(self, "_upd_state"):
            self._upd_state = {"phase": "idle", "msg": "", "found": None, "done": 0, "total": 0, "checked": 0}
        return self._upd_state

    def _find_any_update(self):
        """Online first (your GitHub update link), then a JarvisSetup zip in Downloads.
        Returns (found_or_None, problem_text)."""
        problem = ""
        repo = self.config.get("update_repo") or DEFAULT_UPDATE_REPO
        if repo:
            try:
                info = jx.check_online_update(repo, VERSION)
                if info:
                    info["source"] = "online"
                    return info, ""
            except Exception as e:
                problem = str(e)
        try:
            local = jx.find_update(VERSION)
        except Exception:
            local = None
        if local:
            return {"source": "downloads", "version": local[1], "zip_path": local[0],
                    "notes": "Found in your Downloads folder: " + os.path.basename(local[0])}, ""
        return None, problem

    def check_updates(self, announce_none=False):
        st = self._upd()
        if st["phase"] in ("downloading", "installing"):
            return "I'm already installing an update, sir."
        st.update(phase="checking", msg="Checking for updates…")
        found, problem = self._find_any_update()
        st["checked"] = time.time()
        st["found"] = found
        if found:
            if found["version"] == self.config.get("update_skipped") and not announce_none:
                st.update(phase="ready", msg=f"{jx.ver_text(found['version'])} is ready to install.")
                self.ui_q.put(("update_badge", found["version"]))
                return ""
            st.update(phase="ready", msg=f"{jx.ver_text(found['version'])} is ready to install!")
            self.ui_q.put(("update_badge", found["version"]))
            self.brain.pending = ("update", time.time(), found)
            return (f"{jx.ver_text(found['version'])} of me is available, sir. Shall I install it now? "
                    "It takes about a minute and I'll restart myself.")
        if problem and not self.config.get("update_repo_ok"):
            st.update(phase="idle", msg=f"Couldn't check: {problem}.")
            return f"I couldn't check for updates, sir: {problem}." if announce_none else ""
        st.update(phase="idle", msg=f"You're up to date ✓  ({jx.ver_text(VERSION)})" +
                  (f"   (couldn't reach GitHub: {problem})" if problem else ""))
        if not announce_none:
            return ""
        return f"You're on the newest version, sir: {jx.ver_text(VERSION)}."

    def _auto_update_check(self):
        if not self.config.get("auto_update_check", True):
            return
        msg = self.check_updates()
        if msg:
            self.jarvis_says(msg)

    def _schedule_update_checks(self):
        """Checks a little after startup, then every 4 hours while Jarvis is open."""
        def tick():
            threading.Thread(target=self._auto_update_check, daemon=True).start()
            self.root.after(4 * 3600 * 1000, tick)
        self.root.after(9000, tick)

    def set_update_link(self, text):
        repo = jx.parse_repo(text)
        if not repo:
            return "That doesn't look like a GitHub link, sir. It should look like github.com/name/jarvis."
        self.config["update_repo"] = repo
        self.config.pop("update_repo_ok", None)
        save_config(self.config)
        try:
            jx.check_online_update(repo, "0.0.0")
            self.config["update_repo_ok"] = True
            save_config(self.config)
            return f"Update link saved, sir: {repo}. I'll keep myself up to date from now on."
        except Exception as e:
            return f"I saved the link ({repo}), sir, but couldn't check it yet: {e}."

    def install_update(self, found=None):
        """Downloads and installs an update in the background, then restarts. found: dict or a zip path."""
        st = self._upd()
        if isinstance(found, str):
            found = {"source": "downloads", "zip_path": found, "version": "", "notes": ""}
        found = found or st.get("found")
        if not found:
            return "There's no update to install, sir. Say check for updates first."
        if st["phase"] in ("downloading", "installing"):
            return "Already on it, sir."
        frozen = getattr(sys, "frozen", False)

        def work():
            try:
                if found.get("source") == "online" and found.get("exe") and frozen and IS_WINDOWS:
                    url, size = found["exe"]
                    st.update(phase="downloading", msg="Downloading the new Jarvis…", done=0, total=size)
                    dest = os.path.join(jx.updates_dir(), f"Jarvis_{found['version']}.exe")
                    jx.download_file(url, dest, size, progress=lambda d, t: st.update(done=d, total=t),
                                     cancel=lambda: getattr(self, "_quit", False))
                    st.update(phase="installing", msg="Installing… Jarvis will be right back.")
                    jx.apply_exe_update(dest, sys.executable)
                    self.ui_q.put(("system", "⬆ Installing the update. I'll restart in a few seconds."))
                    self.root.after(1200, self._shutdown)
                    return
                zp = found.get("zip_path")
                if not zp and found.get("zip"):
                    url, size = found["zip"]
                    st.update(phase="downloading", msg="Downloading the update…", done=0, total=size)
                    zp = jx.download_file(url, os.path.join(jx.updates_dir(), f"JarvisSetup_{found['version']}.zip"),
                                          size, progress=lambda d, t: st.update(done=d, total=t))
                if not zp:
                    raise RuntimeError("that update has nothing I can install")
                st.update(phase="installing", msg="Rebuilding Jarvis (1-3 minutes). A setup window will show the progress.")
                jx.install_update(zp)
                self.ui_q.put(("system", "⬆ The setup window is rebuilding me. I'll open again by myself when it's done."))
                self.root.after(2500, self._shutdown)
            except Exception as e:
                st.update(phase="ready" if st.get("found") else "idle", msg=f"The update didn't work: {e}")
                self.jarvis_says(f"The update didn't work, sir: {e}. Nothing was changed.")

        threading.Thread(target=work, daemon=True).start()
        self.ui_q.put(("open_updates", None))
        return "Installing the update now, sir. See you on the other side."

    def _open_updates(self, *_):
        if getattr(self, "_upd_win", None):
            try:
                self._upd_win.lift()
                return
            except Exception:
                pass
        st = self._upd()
        win = tk.Toplevel(self.root)
        self._upd_win = win
        win.title("Jarvis Updates")
        win.configure(bg=BG)
        self._fit(win, 500, 560)
        win.transient(self.root)
        try:
            win.iconbitmap(resource("jarvis.ico"))
        except Exception:
            pass

        def closed(*_):
            self._upd_win = None
            win.destroy()
        win.protocol("WM_DELETE_WINDOW", closed)
        body = self._scroll_body(win)
        tk.Label(body, text="⬆  JARVIS UPDATES", fg=CYAN, bg=BG, font=("Segoe UI", 15, "bold")).pack(
            anchor="w", padx=18, pady=(14, 0))
        tk.Label(body, text=f"You have {jx.ver_text(VERSION)}", fg=GREY, bg=BG, font=("Segoe UI", 10)).pack(
            anchor="w", padx=18)
        status = tk.Label(body, text="", fg=WHITE, bg=BG, font=("Segoe UI", 12, "bold"), wraplength=440,
                          justify="left")
        status.pack(anchor="w", padx=18, pady=(12, 4))
        bar = tk.Canvas(body, height=10, bg=PANEL, highlightthickness=0)
        bar_fill = bar.create_rectangle(0, 0, 0, 10, fill=GOLD, width=0)
        bar_shown = [False]
        notes = tk.Text(body, height=7, bg=PANEL, fg=WHITE, bd=0, wrap="word", font=("Segoe UI", 10),
                        highlightthickness=1, highlightbackground=CYAN_DIM, padx=8, pady=6)
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", padx=18, pady=(8, 0))
        check_btn = self._button(row, "🔄  CHECK NOW", lambda: threading.Thread(
            target=lambda: self.check_updates(announce_none=False), daemon=True).start())
        check_btn.pack(side="left", fill="x", expand=True)
        inst_btn = self._button(row, "⬆  INSTALL & RESTART", lambda: self.jarvis_says(self.install_update()))
        notes_shown = [None]

        auto_var = tk.BooleanVar(value=self.config.get("auto_update_check", True))

        def save_auto():
            self.set_option("auto_update_check", auto_var.get())
        tk.Checkbutton(body, text="Check for updates by myself (when I start, then every few hours)",
                       variable=auto_var, command=save_auto, bg=BG, fg=WHITE, selectcolor=PANEL,
                       activebackground=BG, activeforeground=WHITE, font=("Segoe UI", 10)).pack(
            anchor="w", padx=14, pady=(10, 0))

        tk.Label(body, text="🔗  Update link", fg=WHITE, bg=BG, font=("Segoe UI", 11, "bold")).pack(
            anchor="w", padx=18, pady=(14, 0))
        tk.Label(body, text="Where new versions of Jarvis come from. It's already set to your GitHub, "
                            "so you don't need to change this.", fg=GREY, bg=BG, wraplength=440,
                 justify="left", font=("Segoe UI", 9)).pack(anchor="w", padx=18)
        link_row = tk.Frame(body, bg=BG)
        link_row.pack(fill="x", padx=18, pady=(6, 0))
        link_var = tk.StringVar(value="https://github.com/" + (self.config.get("update_repo") or DEFAULT_UPDATE_REPO))
        tk.Entry(link_row, textvariable=link_var, bg=PANEL, fg=WHITE, insertbackground=CYAN, bd=0,
                 font=("Consolas", 10), highlightthickness=1, highlightbackground=CYAN_DIM,
                 highlightcolor=CYAN).pack(side="left", fill="x", expand=True, ipady=5)

        def save_link():
            def w():
                msg = self.set_update_link(link_var.get())
                st["msg"] = msg
                if self.config.get("update_repo_ok"):
                    self.check_updates()
            st.update(phase="checking", msg="Checking that link…")
            threading.Thread(target=w, daemon=True).start()
        self._button(link_row, "SAVE", save_link).pack(side="left", padx=(8, 0))
        tk.Label(body, text="No link? You can still drop a JarvisSetup zip in Downloads and I'll offer to install it.",
                 fg=GREY, bg=BG, wraplength=440, justify="left", font=("Segoe UI", 9)).pack(anchor="w", padx=18,
                                                                                         pady=(6, 0))
        old = jx.previous_exe() if getattr(sys, "frozen", False) else None
        if old:
            def rollback():
                try:
                    jx.rollback_exe(sys.executable)
                    self.jarvis_says("Going back to the previous version, sir. One moment.")
                    self.root.after(1500, self._shutdown)
                except Exception as e:
                    st["msg"] = f"Couldn't go back: {e}"
            self._button(body, "↩  GO BACK TO THE PREVIOUS VERSION", rollback).pack(fill="x", padx=18, pady=(14, 0))
        self._button(body, "CLOSE", closed).pack(fill="x", padx=18, pady=(10, 14))

        def refresh():
            if not getattr(self, "_upd_win", None) or getattr(self, "_quit", False):
                return
            try:
                phase, found = st["phase"], st.get("found")
                status.config(text=st["msg"] or ("Press CHECK NOW to look for a new version." if phase == "idle" else ""),
                              fg=GOLD if phase in ("ready", "downloading", "installing") else WHITE)
                if phase == "downloading":
                    if not bar_shown[0]:
                        bar.pack(fill="x", padx=18, pady=(2, 6), after=status)
                        bar_shown[0] = True
                    w = max(1, bar.winfo_width())
                    frac = st["done"] / st["total"] if st["total"] else 0
                    bar.coords(bar_fill, 0, 0, int(w * frac), 10)
                    mb = st["done"] / 1e6
                    status.config(text=f"Downloading… {mb:.0f} of {st['total'] / 1e6:.0f} MB" if st["total"]
                                  else f"Downloading… {mb:.0f} MB")
                elif bar_shown[0] and phase != "installing":
                    bar.pack_forget()
                    bar_shown[0] = False
                want_notes = (found or {}).get("notes") if phase in ("ready", "downloading", "installing") else None
                if want_notes != notes_shown[0]:
                    notes.config(state="normal")
                    notes.delete("1.0", "end")
                    if want_notes:
                        notes.insert("end", "What's new:\n" + want_notes)
                        notes.pack(fill="x", padx=18, pady=(4, 4), before=row)
                    else:
                        notes.pack_forget()
                    notes.config(state="disabled")
                    notes_shown[0] = want_notes
                busy = phase in ("checking", "downloading", "installing")
                check_btn.config(state="disabled" if busy else "normal")
                if phase == "ready" and not inst_btn.winfo_ismapped():
                    inst_btn.pack(side="left", fill="x", expand=True, padx=(8, 0))
                elif phase != "ready" and inst_btn.winfo_ismapped():
                    inst_btn.pack_forget()
            except Exception:
                return
            win.after(150, refresh)
        refresh()
        if st["phase"] == "idle" and time.time() - st.get("checked", 0) > 60:
            threading.Thread(target=self.check_updates, daemon=True).start()

    # ---------- layout: Jarvis Vault ----------
    def _rrect(self, c, x0, y0, x1, y1, r=12, **kw):
        """Rounded rectangle on a canvas."""
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
               x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return c.create_polygon(pts, smooth=True, **kw)

    def _fit(self, win, w, h):
        """Size a window so it always fits the screen (small laptops are 768 pixels tall)."""
        try:
            sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
            w, h = min(w, sw - 40), min(h, sh - 90)
        except Exception:
            pass
        win.geometry(f"{int(w)}x{int(h)}")

    def _scroll_body(self, top):
        """Put a window's contents in a scrollable area, so nothing gets cut off on small screens."""
        canvas = tk.Canvas(top, bg=BG, highlightthickness=0)
        sb = tk.Scrollbar(top, orient="vertical", command=canvas.yview)
        body = tk.Frame(canvas, bg=BG)
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        wid = canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(wid, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        def wheel(e):
            try:
                canvas.yview_scroll(int(-e.delta / 120), "units")
            except Exception:
                pass
        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))
        return body

    def _rail_button(self, parent, icon, cmd, tip=""):
        b = tk.Button(parent, text=icon, command=cmd, bg=RAIL, fg=GREY, activebackground=TAB,
                      activeforeground=WHITE, bd=0, relief="flat", font=("Segoe UI Emoji", 15),
                      width=3, height=1, cursor="hand2")
        b.bind("<Enter>", lambda e: b.config(bg=TAB))
        b.bind("<Leave>", lambda e: b.config(bg=RAIL))
        return b

    def _build(self):
        self._building = True
        self.root.configure(bg=BG)
        self._galaxy = None
        self._gsize = (0, 0)
        self._hover = None
        self._focus = None
        self._pills = []
        self._mem_sig = None
        self._img_item = None
        self._rjob = None               # what the render thread should draw next
        self._rframe = None             # (number, picture) last finished frame
        self._rseq = 0
        self._shown_seq = -1
        self._hud_sig = None
        self._quality = 1.0             # star sharpness (lowers itself a little only on slow PCs)
        self._res = 1.0                 # galaxy size vs the window (only drops on very slow PCs)
        self._resize_seen, self._resize_time = None, 0.0
        self._gal_mem_sig = None
        threading.Thread(target=self._render_loop, daemon=True).start()

        # ---- left icon rail ----
        rail = tk.Frame(self.root, bg=RAIL, width=54)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        for icon, cmd in (("🌌", lambda: self._focus_cluster(0)), ("💬", lambda: self.entry.focus()),
                          ("🎬", lambda: self._open_video_studio()), ("🎧", self._toggle_dj),
                          ("💻", lambda: (os.makedirs(jt.PROJECTS_DIR, exist_ok=True), open_thing(jt.PROJECTS_DIR))),
                          ("📋", lambda: self._show_tab("board")),
                          ("🧠", lambda: self._open_memories(self.root))):
            self._rail_button(rail, icon, cmd).pack(pady=(10, 0))
        self._rail_button(rail, "⚙", self._open_settings).pack(side="bottom", pady=12)

        # ---- sidebar: areas ----
        side = tk.Frame(self.root, bg=SIDE, width=236)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        head = tk.Frame(side, bg=SIDE)
        head.pack(fill="x", padx=14, pady=(16, 4))
        try:
            ic = PILImage.open(resource("jarvis.ico")).convert("RGBA").resize((22, 22))
            self._side_icon = ImageTk.PhotoImage(ic)
            tk.Label(head, image=self._side_icon, bg=SIDE).pack(side="left")
        except Exception:
            pass
        self.title_lbl = tk.Label(head, text="JARVIS VAULT", fg=WHITE, bg=SIDE, font=("Segoe UI", 12, "bold"))
        self.title_lbl.pack(side="left", padx=8)
        tk.Label(side, text="AREAS", fg=GREY, bg=SIDE, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=16,
                                                                                         pady=(14, 4))
        self._area_counts = []
        names = ["Shoe Empire", "Coding & Scripts", "Music & DJ", "Video Studio", "Games", "People",
                 "Favourites", "Notes"]
        for idx, ((_, col, _, _), name) in enumerate(zip(CLUSTERS, names)):
            row = tk.Frame(side, bg=SIDE, cursor="hand2")
            row.pack(fill="x", padx=10)
            hexcol = "#%02x%02x%02x" % col
            dot = tk.Label(row, text="●", fg=hexcol, bg=SIDE, font=("Segoe UI", 9))
            lab = tk.Label(row, text=name, fg=hexcol, bg=SIDE, font=("Segoe UI", 10, "bold"), anchor="w")
            cnt = tk.Label(row, text="", fg=GREY, bg=SIDE, font=("Segoe UI", 9))
            dot.pack(side="left", padx=(4, 6), pady=3)
            lab.pack(side="left", fill="x", expand=True)
            cnt.pack(side="right", padx=4)
            self._area_counts.append(cnt)
            for wdg in (row, dot, lab, cnt):
                wdg.bind("<Button-1>", lambda e, k=idx: self._cluster_action(k))
                wdg.bind("<Enter>", lambda e, r=row, ws=(row, dot, lab, cnt): [w.config(bg=TAB) for w in ws])
                wdg.bind("<Leave>", lambda e, r=row, ws=(row, dot, lab, cnt): [w.config(bg=SIDE) for w in ws])

        tk.Label(side, text="QUICK ACTIONS", fg=GREY, bg=SIDE, font=("Segoe UI", 8, "bold")).pack(
            anchor="w", padx=16, pady=(18, 4))
        for txt, cmd in (("🎮  Dev mode", "dev mode"), ("🎶  Make me a playlist", "make me a playlist"),
                         ("🎬  Open video studio", "open video studio"), ("🖥  How's my PC?", "how's my pc"),
                         ("😂  Tell me a joke", "tell me a joke")):
            lb = tk.Label(side, text=txt, fg=WHITE, bg=SIDE, font=("Segoe UI", 10), anchor="w", cursor="hand2")
            lb.pack(fill="x", padx=16, pady=2)
            lb.bind("<Button-1>", lambda e, c=cmd: (self._log("you", c), self._run_command(c)))
            lb.bind("<Enter>", lambda e, w=lb: w.config(fg=CYAN))
            lb.bind("<Leave>", lambda e, w=lb: w.config(fg=WHITE))

        foot = tk.Frame(side, bg=SIDE)
        foot.pack(side="bottom", fill="x", padx=14, pady=12)
        tk.Label(foot, text="⇕  Jarvis Vault", fg=WHITE, bg=SIDE, font=("Segoe UI", 10, "bold")).pack(side="left")
        g = tk.Label(foot, text="⚙", fg=GREY, bg=SIDE, font=("Segoe UI", 12), cursor="hand2")
        g.pack(side="right")
        g.bind("<Button-1>", lambda e: self._open_settings())

        # ---- right panel: conversation ----
        right = tk.Frame(self.root, bg=RAIL, width=340)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)
        tk.Label(right, text="💬  CONVERSATION", fg=WHITE, bg=RAIL, font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=14, pady=(14, 6))
        frame = tk.Frame(right, bg=PANEL)
        frame.pack(fill="both", expand=True, padx=10)
        self.log = tk.Text(frame, bg=PANEL, fg=WHITE, wrap="word", bd=0, font=("Segoe UI", 10),
                           padx=10, pady=8, state="disabled", cursor="arrow", spacing1=2)
        scroll = tk.Scrollbar(frame, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        self.log.tag_config("jarvis_name", foreground=CYAN, font=("Segoe UI", 10, "bold"))
        self.log.tag_config("you_name", foreground=ORANGE, font=("Segoe UI", 10, "bold"))
        self.log.tag_config("system", foreground=GREY, font=("Segoe UI", 9, "italic"))
        bar = tk.Frame(right, bg=RAIL)
        bar.pack(fill="x", padx=10, pady=10)
        self.mute_btn = self._button(bar, "🔊  VOICE: ON", self._toggle_mute)
        self.mute_btn.pack(side="left", fill="x", expand=True)
        self._button(bar, "⚙  SETTINGS", self._open_settings).pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.version_lbl = tk.Label(right, text=f"Version {VERSION_SHORT}", fg=GREY, bg=RAIL, font=("Segoe UI", 9),
                                    cursor="hand2")
        self.version_lbl.pack(side="bottom", anchor="e", padx=14, pady=(0, 8))
        self.version_lbl.bind("<Button-1>", self._open_updates)

        # ---- centre: tabs + galaxy ----
        centre = tk.Frame(self.root, bg=BG)
        centre.pack(side="left", fill="both", expand=True)
        tabs = tk.Frame(centre, bg=SIDE, height=38)
        tabs.pack(fill="x")
        tabs.pack_propagate(False)
        self._tabs = {}
        for key, text in (("galaxy", "🌌  Galaxy view"), ("board", "📋  Shoe Empire board")):
            tab = tk.Frame(tabs, bg=TAB if key == "galaxy" else SIDE, cursor="hand2")
            tab.pack(side="left", padx=(8, 0), pady=(6, 0), fill="y")
            lab = tk.Label(tab, text=text, fg=WHITE if key == "galaxy" else GREY, bg=tab["bg"], font=("Segoe UI", 10))
            lab.pack(side="left", padx=14)
            for w in (tab, lab):
                w.bind("<Button-1>", lambda e, k=key: self._show_tab(k))
            self._tabs[key] = (tab, lab)
        self._tab = "galaxy"
        plus = tk.Label(tabs, text="＋", fg=GREY, bg=SIDE, font=("Segoe UI", 12), cursor="hand2")
        plus.pack(side="left", padx=10)
        plus.bind("<Button-1>", lambda e: self._open_video_studio())


        self.orb = None
        self._orb_img = None
        self._last = time.time()
        self.canvas = tk.Canvas(centre, bg=BG, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self._centre = centre
        self._build_board(centre)
        self._zoom = None
        self._closing = None
        self._back_btn = None
        self.root.bind("<Escape>", lambda e: self._zoom_out())
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Button-1>", self._on_click)

        # floating command bar
        self.cmdbar = tk.Frame(self.canvas, bg="#1c1a2e", highlightthickness=1, highlightbackground="#3a3560")
        self.mic_btn = self._button(self.cmdbar, "🎤", self._mic_button)
        self.mic_btn.pack(side="left", padx=(6, 0), pady=6)
        self.entry = tk.Entry(self.cmdbar, bg="#1c1a2e", fg=WHITE, insertbackground=CYAN, bd=0,
                              font=("Segoe UI", 12), highlightthickness=0)
        self.entry.pack(side="left", fill="both", expand=True, padx=10, pady=6)
        self.entry.insert(0, "")
        self.entry.focus()
        self._button(self.cmdbar, "➤  SEND", self._send).pack(side="left", padx=(0, 6), pady=6)
        self._cmd_item = self.canvas.create_window(0, 0, window=self.cmdbar, anchor="s")
        self._building = False

    # ---------- galaxy interaction ----------
    def _to_render(self, x, y):
        return x / (getattr(self, "_sx", 1.0) or 1.0), y / (getattr(self, "_sy", 1.0) or 1.0)

    def _on_motion(self, e):
        if not self._galaxy or not getattr(self, "_ui_ready", False) or self._zoom:
            self._hover = None
            return
        rx, ry = self._to_render(e.x, e.y)
        self._hover = self._galaxy.node_at(rx, ry, 10)

    def _on_click(self, e):
        if not getattr(self, "_ui_ready", False):
            return
        if self._zoom:
            a = getattr(self, "_action_btn", None)
            if a and a[0] <= e.x <= a[2] and a[1] <= e.y <= a[3]:
                self._run_cluster_action(self._zoom["k"])
                return
            if self._zoom["dir"] == 1:          # BACK, or anywhere else = fly back out
                self._zoom_out()
            return
        for x0, y0, x1, y1, k in self._pills:
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                self._cluster_action(k)
                return
        if self._galaxy:
            rx, ry = self._to_render(e.x, e.y)
            k = self._galaxy.cluster_at(rx, ry)
            if k is not None:
                self._cluster_action(k)

    def _focus_cluster(self, k):
        self._focus = (k, time.time())

    ZOOM_ACTIONS = {"dj": "🎧  START DJ MODE", "studio": "🎬  OPEN VIDEO STUDIO", "code": "💻  OPEN MY PROJECTS",
                    "notes": "📝  OPEN MY NOTES", "board": "🎮  OPEN DASHBOARD"}

    def _cluster_action(self, k):
        """Clicking a cluster flies into it. Its button (if it has one) does the action."""
        self._focus_cluster(k)
        name, _, _, action = CLUSTERS[k]
        if self._galaxy and self._tab == "galaxy":
            self._zoom = {"k": k, "t0": time.time(), "dir": 1}       # fly into the cluster
            return
        self._run_cluster_action(k)

    def _run_cluster_action(self, k):
        name, _, _, action = CLUSTERS[k]
        if k == 0:
            action = "board"                  # Shoe Empire cluster opens your game's dashboard
        if action == "board":
            self._zoom = None
            self._show_tab("board")
        elif action == "dj":
            self._toggle_dj()
        elif action == "studio":
            self._open_video_studio()
        elif action == "code":
            os.makedirs(jt.PROJECTS_DIR, exist_ok=True)
            open_thing(jt.PROJECTS_DIR)
        elif action == "notes":
            os.makedirs(jt.NOTES_DIR, exist_ok=True)
            open_thing(jt.NOTES_DIR)
        facts = [n[3] for n in (self._galaxy.nodes if self._galaxy else []) if n[4] == k]
        self._log("system", f"🌌 {name.title()}: " + ("; ".join(facts) if facts else "no memories here yet."))

    def _zoom_out(self):
        z = self._zoom
        if z and z["dir"] == 1:
            p = min(1.0, (time.time() - z["t0"]) / 0.7)
            self._zoom = {"k": z["k"], "t0": time.time() - (1 - p) * 0.7, "dir": -1}

    def _zoom_progress(self, now):
        z = self._zoom
        if not z:
            return 0.0
        q = min(1.0, (now - z["t0"]) / 0.7)
        e = 1 - (1 - q) ** 3                    # smooth ease
        if z["dir"] == -1:
            e = 1 - e
            if q >= 1:
                self._zoom = None
                return 0.0
        return e

    # ---------- tabs + project board ----------
    def _show_tab(self, key):
        if key == self._tab:
            return
        self._tab = key
        for k, (tab, lab) in self._tabs.items():
            on = k == key
            tab.config(bg=TAB if on else SIDE)
            lab.config(bg=TAB if on else SIDE, fg=WHITE if on else GREY)
        if key == "board":
            self.canvas.pack_forget()
            self.board_frame.pack(fill="both", expand=True)
            self._board_refresh()
        else:
            self.board_frame.pack_forget()
            self.canvas.pack(fill="both", expand=True)

    def _build_board(self, parent):
        f = tk.Frame(parent, bg=BG)
        self.board_frame = f
        tk.Label(f, text="📋  SHOE EMPIRE BOARD", fg=WHITE, bg=BG, font=("Segoe UI", 16, "bold")).pack(
            anchor="w", padx=22, pady=(18, 0))
        tk.Label(f, text="Your to-do list, game ideas and bugs. Jarvis can add to these too: "
                         "\"add pets to my ideas\", \"mark pets done\", \"what's on my to-do list\".",
                 fg=GREY, bg=BG, font=("Segoe UI", 9)).pack(anchor="w", padx=22, pady=(0, 12))
        cols = tk.Frame(f, bg=BG)
        cols.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self._board_boxes = {}
        for i, (key, title, col) in enumerate((("todo", "TO-DO", "#fbbf24"), ("ideas", "IDEAS", "#3fd8ff"),
                                                ("bugs", "BUGS", "#ff5a7a"))):
            cols.grid_columnconfigure(i, weight=1, uniform="c")
            cols.grid_rowconfigure(0, weight=1)
            card = tk.Frame(cols, bg=PANEL, highlightthickness=1, highlightbackground="#2e2a4f")
            card.grid(row=0, column=i, sticky="nsew", padx=6)
            head = tk.Label(card, text=f"●  {title}", fg=col, bg=PANEL, font=("Segoe UI", 11, "bold"), anchor="w")
            head.pack(fill="x", padx=12, pady=(10, 6))
            box = tk.Listbox(card, bg=PANEL, fg=WHITE, bd=0, highlightthickness=0, selectbackground=CYAN_DIM,
                             selectforeground=WHITE, font=("Segoe UI", 10), activestyle="none")
            box.pack(fill="both", expand=True, padx=8)
            row = tk.Frame(card, bg=PANEL)
            row.pack(fill="x", padx=8, pady=8)
            ent = tk.Entry(row, bg="#1c1a2e", fg=WHITE, insertbackground=CYAN, bd=0, font=("Segoe UI", 10))
            ent.pack(side="left", fill="x", expand=True, ipady=5)

            def add(e=None, k=key, en=ent):
                if en.get().strip():
                    self.board.add(k, en.get())
                    en.delete(0, "end")
                    self._board_refresh()
            ent.bind("<Return>", add)
            self._button(row, "＋", add).pack(side="left", padx=(6, 0))
            row2 = tk.Frame(card, bg=PANEL)
            row2.pack(fill="x", padx=8, pady=(0, 10))

            def done(k=key, b=box):
                sel = b.curselection()
                if sel:
                    item = self.board.data[k][sel[0]]
                    self.board.set_done(k, sel[0], not item["done"])
                    self._board_refresh()

            def delete(k=key, b=box):
                sel = b.curselection()
                if sel:
                    self.board.remove(k, sel[0])
                    self._board_refresh()
            self._button(row2, "✓  DONE", done).pack(side="left", fill="x", expand=True)
            self._button(row2, "✖  DELETE", delete).pack(side="left", fill="x", expand=True, padx=(6, 0))
            self._board_boxes[key] = (box, head, title)
        self._button(f, "🧹  CLEAR FINISHED ITEMS", lambda: (self.board.clear_done(), self._board_refresh())).pack(
            anchor="e", padx=22, pady=(0, 14))

    def _board_refresh(self):
        if not hasattr(self, "_board_boxes"):
            return
        for key, (box, head, title) in self._board_boxes.items():
            box.delete(0, "end")
            items = self.board.data[key]
            for i, it in enumerate(items):
                box.insert("end", ("  ✓  " if it["done"] else "  •  ") + it["text"])
                try:
                    box.itemconfig(i, fg=GREY if it["done"] else WHITE)
                except Exception:
                    pass
            open_n = sum(1 for it in items if not it["done"])
            head.config(text=f"●  {title}   {open_n}")

    def _toggle_dj(self):
        msg = self.dj_exit() if self.dj.active else self.dj_enter()
        self.jarvis_says(msg)

    # ---------- settings window ----------
    def _open_settings(self):
        win = tk.Toplevel(self.root)
        win.title("Jarvis Settings")
        win.configure(bg=BG)
        self._fit(win, 480, 850)
        win.transient(self.root)
        win.grab_set()
        try:
            win.iconbitmap(resource("jarvis.ico"))
        except Exception:
            pass
        top, win = win, self._scroll_body(win)

        def label(text, size=11, color=WHITE, bold=False, pady=(0, 0)):
            tk.Label(win, text=text, fg=color, bg=BG, justify="left", wraplength=400,
                     font=("Segoe UI", size, "bold" if bold else "normal")).pack(
                anchor="w", padx=20, pady=pady)

        label("SETTINGS", 16, CYAN, True, (16, 10))
        label("🧠  AI brain: " + (self.brain_label() if self.ai else "off"), bold=True)
        self._button(win, "🆓  FREE AI BRAIN (NO MONEY NEEDED)", lambda: self._open_free_ai(top)).pack(
            fill="x", padx=20, pady=(2, 10))
        label("Or the smartest brain: Claude (Anthropic API key)", bold=True)
        label("Get one at console.anthropic.com (ask a parent, it costs a little money). "
              "It's saved only on this PC.", 9, GREY, pady=(0, 6))

        key_var = tk.StringVar(value=self.config.get("api_key", ""))
        entry = tk.Entry(win, textvariable=key_var, show="•", bg=PANEL, fg=WHITE, bd=0,
                         insertbackground=CYAN, font=("Consolas", 11), highlightthickness=1,
                         highlightbackground=CYAN_DIM, highlightcolor=CYAN)
        entry.pack(fill="x", padx=20, ipady=6)
        show_var = tk.BooleanVar(value=False)
        tk.Checkbutton(win, text="Show key", variable=show_var, bg=BG, fg=GREY,
                       selectcolor=PANEL, activebackground=BG, activeforeground=WHITE,
                       command=lambda: entry.config(show="" if show_var.get() else "•")
                       ).pack(anchor="w", padx=16)

        label("Brain", 9, GREY, pady=(8, 0))
        model_var = tk.StringVar(value=self.config.get("model", DEFAULT_MODEL))
        self._dropdown(win, model_var, MODELS.keys())
        web_var = tk.BooleanVar(value=self.config.get("web_search", True))
        tk.Checkbutton(win, text="Let Jarvis search the internet for up-to-date answers",
                       variable=web_var, bg=BG, fg=WHITE, selectcolor=PANEL, activebackground=BG,
                       activeforeground=WHITE, font=("Segoe UI", 10)).pack(anchor="w", padx=16)

        label("🎵  Spotify", bold=True, pady=(12, 2))
        sp_row = tk.Frame(win, bg=BG)
        sp_row.pack(fill="x", padx=20)
        sp_text = ("SPOTIFY: CONNECTED" + (f" ({self.spotify.data.get('name')})" if self.spotify.data.get("name") else "")
                   if self.spotify.connected else "CONNECT SPOTIFY")
        self._button(sp_row, sp_text, lambda: self._open_spotify_setup(win)).pack(side="left", fill="x", expand=True)
        exp_var = tk.BooleanVar(value=self.spotify.allow_explicit)
        tk.Checkbutton(win, text="Allow explicit songs", variable=exp_var, bg=BG, fg=WHITE,
                       selectcolor=PANEL, activebackground=BG, activeforeground=WHITE,
                       font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(4, 0))

        label("🎬  Video AI", bold=True, pady=(12, 2))
        v_row = tk.Frame(win, bg=BG)
        v_row.pack(fill="x", padx=20)
        prov = jv.pick_provider(self.config)
        self._button(v_row, ("VIDEO AI: " + jv.PROVIDERS[prov].split(" (")[0].upper()) if prov else "SET UP VIDEO AI",
                     lambda: self._open_video_settings(win)).pack(side="left", fill="x", expand=True)
        self._button(v_row, "🎬 STUDIO", lambda: self._open_video_studio()).pack(side="left", padx=(8, 0))

        label("💾  Long-term memory", bold=True, pady=(12, 2))
        mem_row = tk.Frame(win, bg=BG)
        mem_row.pack(fill="x", padx=20)
        self._button(mem_row, f"VIEW MEMORIES ({len(self.memory.facts)})",
                     lambda: self._open_memories(win)).pack(side="left", fill="x", expand=True)

        label("🚀  Startup", bold=True, pady=(12, 0))
        start_var = tk.BooleanVar(value=startup_enabled())
        tk.Checkbutton(win, text="Start Jarvis when Windows turns on", variable=start_var,
                       bg=BG, fg=WHITE, selectcolor=PANEL, activebackground=BG,
                       activeforeground=WHITE, font=("Segoe UI", 11),
                       state="normal" if IS_WINDOWS else "disabled").pack(anchor="w", padx=16)

        label("🗣  Voice", bold=True, pady=(12, 2))
        voice_var = tk.StringVar(value=self.voice.choice)
        self._dropdown(win, voice_var, VOICES.keys())
        label("The British AI voices need internet. Offline, Jarvis uses the Windows voice.",
              9, GREY, pady=(2, 0))
        cv = self.config.get("voice_custom") or {}
        self._button(win, "🎙  CUSTOM VOICE: " + (cv.get("provider", "").upper() + " SET UP" if cv.get("key") and cv.get("voice_id")
                                                 else "SET UP (FISH AUDIO / ELEVENLABS)"),
                     lambda: self._open_custom_voice(win, voice_var)).pack(fill="x", padx=20, pady=(6, 0))

        dj_var = tk.BooleanVar(value=self.config.get("ask_dj", True))
        tk.Checkbutton(win, text="Ask about DJ mode when Spotify opens", variable=dj_var, bg=BG, fg=WHITE,
                       selectcolor=PANEL, activebackground=BG, activeforeground=WHITE,
                       font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(6, 0))

        label("✨  Extras", bold=True, pady=(14, 2))
        extra_opts = [
            ("always_listen", True, 'Always listen for "Jarvis" (no mic button needed)'),
            ("daily_briefing", True, "Morning briefing the first time I open each day"),
            ("studio_copilot", True, "Roblox Studio co-pilot (speak up when my scripts error)"),
            ("mood_colors", True, "Mood colours (galaxy changes with the time of day)"),
            ("homework", False, "Homework mode (guide me step by step, don't just give answers)"),
        ]
        extra_vars = {}
        for key, default, text in extra_opts:
            v = tk.BooleanVar(value=self.config.get(key, default))
            extra_vars[key] = v
            tk.Checkbutton(win, text=text, variable=v, bg=BG, fg=WHITE, selectcolor=PANEL, activebackground=BG,
                           activeforeground=WHITE, font=("Segoe UI", 10)).pack(anchor="w", padx=16)
        city_row = tk.Frame(win, bg=BG)
        city_row.pack(fill="x", padx=20, pady=(6, 0))
        tk.Label(city_row, text="My city (for weather):", fg=GREY, bg=BG, font=("Segoe UI", 9)).pack(side="left")
        city_var = tk.StringVar(value=(self.config.get("city") or {}).get("name", "") if isinstance(
            self.config.get("city"), dict) else str(self.config.get("city") or ""))
        tk.Entry(city_row, textvariable=city_var, bg=PANEL, fg=WHITE, insertbackground=CYAN, bd=0, width=22,
                 font=("Segoe UI", 10)).pack(side="left", padx=8, ipady=3)
        self._button(win, "📱  JARVIS ON MY PHONE", lambda: self._open_phone()).pack(fill="x", padx=20, pady=(8, 0))
        self._button(win, "📋  CLIPBOARD HISTORY", lambda: self._open_clips()).pack(fill="x", padx=20, pady=(6, 0))
        self._button(win, f"⬆  UPDATES  ({jx.ver_text(VERSION)})", lambda: self._open_updates()).pack(
            fill="x", padx=20, pady=(6, 0))

        def save():
            self.config["ask_dj"] = dj_var.get()
            for key, v in extra_vars.items():
                if self.config.get(key, None) != v.get():
                    self.set_option(key, v.get())
            if self.listening != extra_vars["always_listen"].get():
                self._toggle_mic()
            try:
                self.studio.enabled = extra_vars["studio_copilot"].get()
            except Exception:
                pass
            new_city = city_var.get().strip()
            old = self.config.get("city")
            old_name = old.get("name", "") if isinstance(old, dict) else str(old or "")
            if new_city and new_city.lower() != old_name.lower():
                threading.Thread(target=lambda: self.ui_q.put(("system", "🌤 " + self.set_city(new_city))), daemon=True).start()
            if exp_var.get() != self.spotify.allow_explicit:
                self._log("system", self.set_explicit(exp_var.get()))
            self.voice.choice = voice_var.get()
            self.config["voice"] = voice_var.get()
            self.voice.offline_until = 0
            key = key_var.get().strip()
            if key and key != self.config.get("api_key"):
                self.config["ai_provider"] = "claude"          # you just pasted a Claude key: use it
            self.config["api_key"] = key
            self.config["model"] = model_var.get()
            self.config["web_search"] = web_var.get()
            try:
                save_config(self.config)
            except Exception:
                self._log("system", "Couldn't save settings.")
            self._setup_ai(key)
            if IS_WINDOWS:
                set_startup(start_var.get())
            top.destroy()
            if key and not anthropic:
                self._log("system", "The AI library is missing. Run the setup again.")
            elif self.ai:
                self.jarvis_says("AI brain online. Ask me anything, sir.")
            else:
                self._log("system", "AI brain: off.")
            if IS_WINDOWS:
                self._log("system", "Start with Windows: " + ("ON" if start_var.get() else "OFF"))

        self._button(win, "SAVE", save).pack(fill="x", padx=20, pady=(18, 0))

    def brain_label(self):
        ai = self.ai
        if ai is None:
            return "off"
        if jf and isinstance(ai, jf.FreeAI):
            return ai.label
        return "Claude"

    def _use_brain(self, provider, **cfg):
        self.config["ai_provider"] = provider
        self.config.update(cfg)
        try:
            save_config(self.config)
        except Exception:
            pass
        self._setup_ai()

    def _open_free_ai(self, parent=None):
        """Free AI brain: runs on this PC (Ollama) or Google's free Gemini key."""
        if not jf:
            self._log("system", "The free AI part is missing. Update Jarvis.")
            return
        win = tk.Toplevel(parent or self.root)
        win.title("Free AI brain")
        win.configure(bg=BG)
        self._fit(win, 520, 720)
        win.transient(parent or self.root)
        try:
            win.iconbitmap(resource("jarvis.ico"))
        except Exception:
            pass
        body = self._scroll_body(win)
        st = {"msg": "", "done": 0, "total": 0, "busy": False, "color": GREY}

        def label(text, size=10, color=WHITE, bold=False, pady=(0, 0)):
            tk.Label(body, text=text, fg=color, bg=BG, justify="left", wraplength=460,
                     font=("Segoe UI", size, "bold" if bold else "normal")).pack(anchor="w", padx=18, pady=pady)

        label("🆓  FREE AI BRAIN", 15, CYAN, True, (14, 2))
        label("Now using: " + self.brain_label(), 9, GREY, pady=(0, 8))

        # ---- option 1: on this PC ----
        label("💻  Free on my PC  (recommended)", 12, GOLD, True, (6, 0))
        label("Runs a free AI model on your own computer with Ollama. No account, no key, no money, and it works "
              "offline. It's not as smart as Claude, and it's slower on PCs without a good graphics card. "
              "The first setup downloads the AI (a few GB).", 9, GREY, pady=(0, 6))
        mine = jf.my_ollama_models() if jf.ollama_running(timeout=0.7) else []     # models you already have
        choices = [jf.MY_MODEL + m for m in mine] + list(jf.OLLAMA_MODELS)
        saved = self.config.get("ollama_model")
        m_var = tk.StringVar(value=saved if saved in choices else (choices[0] if mine else jf.pick_ollama_model()))
        self._dropdown(body, m_var, choices).pack_configure(padx=18)
        if mine:
            label(f"✓ Found your Ollama with {len(mine)} model{'s' if len(mine) != 1 else ''} that can work as Jarvis. "
                  "Pick one to use it straight away (no download).", 9, GOLD, pady=(4, 0))
        bar = tk.Canvas(body, height=10, bg=PANEL, highlightthickness=0)
        fill = bar.create_rectangle(0, 0, 0, 10, fill=GOLD, width=0)
        status = tk.Label(body, text="", fg=GREY, bg=BG, font=("Segoe UI", 10, "bold"), wraplength=460, justify="left")

        def setup_local():
            if st["busy"]:
                return
            name = m_var.get()
            model = jf.model_for(name)
            st.update(busy=True, msg="Getting ready…", done=0, total=0, color=GREY)

            def work():
                try:
                    if not jf.ollama_running():
                        if not jf.ollama_installed():
                            if not IS_WINDOWS:
                                raise jf.FreeAIError("this only works on Windows")
                            st["msg"] = "Installing Ollama, the free AI engine (2-5 minutes)…"
                            jf.install_ollama()
                        st["msg"] = "Starting Ollama…"
                        if not jf.start_ollama(wait=40):
                            raise jf.FreeAIError("Ollama is installed but didn't start. Restart your PC, then press SET UP again")
                    if not jf.ollama_has(model):
                        def prog(d, t, s):
                            st.update(done=d, total=t,
                                      msg=f"Downloading the AI… {d / 2 ** 30:.1f} of {t / 2 ** 30:.1f} GB" if t
                                      else (s.capitalize() + "…" if s else "Downloading…"))
                        jf.pull_ollama(model, prog, cancel=lambda: getattr(self, "_quit", False))
                    st.update(msg="Testing the free brain…", total=0)
                    reply = jf.test_brain(jf.FreeAI("ollama", model=model))
                    self._use_brain("ollama", ollama_model=name)
                    st.update(msg=f"✓ Free brain online! It said: \"{reply[:80]}\"", color=GOLD)
                    self.jarvis_says("Free AI brain online, sir. Running right here on your PC.")
                except Exception as e:
                    st.update(msg="✗ " + str(e)[:1].upper() + str(e)[1:], color=ORANGE)
                finally:
                    st["busy"] = False
            threading.Thread(target=work, daemon=True).start()
        self._button(body, "⬇  SET UP & USE THE FREE PC BRAIN", setup_local).pack(fill="x", padx=18, pady=(8, 0))
        bar.pack(fill="x", padx=18, pady=(8, 0))
        status.pack(anchor="w", padx=18, pady=(6, 0))

        # ---- option 2: Gemini ----
        label("🌐  Free online (Google Gemini)", 12, GOLD, True, (18, 0))
        label("Smarter than the PC brain and fast on any computer, but needs internet and a free key from "
              "aistudio.google.com (Get API key). It needs a Google account, so ask a parent if you need to. "
              "The free plan has a daily limit.", 9, GREY, pady=(0, 6))
        g_var = tk.StringVar(value=self.config.get("gemini_key", ""))
        tk.Entry(body, textvariable=g_var, show="•", bg=PANEL, fg=WHITE, bd=0, insertbackground=CYAN,
                 font=("Consolas", 10), highlightthickness=1, highlightbackground=CYAN_DIM,
                 highlightcolor=CYAN).pack(fill="x", padx=18, ipady=6)

        def use_gemini():
            key = g_var.get().strip()
            if len(key) < 20:
                st.update(msg="Paste your Gemini key first (it starts with AIza…).", color=ORANGE)
                return
            st.update(busy=True, msg="Testing your Gemini key…", total=0, color=GREY)

            def work():
                try:
                    c = jf.FreeAI("gemini", key=key)
                    reply = jf.test_brain(c)
                    self._use_brain("gemini", gemini_key=key, gemini_model=c.model)
                    st.update(msg=f"✓ Gemini brain online! It said: \"{reply[:80]}\"", color=GOLD)
                    self.jarvis_says("Gemini brain online, sir.")
                except Exception as e:
                    st.update(msg="✗ " + str(e)[:1].upper() + str(e)[1:], color=ORANGE)
                finally:
                    st["busy"] = False
            threading.Thread(target=work, daemon=True).start()
        self._button(body, "✓  TEST & USE GEMINI", use_gemini).pack(fill="x", padx=18, pady=(8, 0))

        if self.config.get("api_key") and self.config.get("ai_provider", "claude") != "claude":
            def back():
                self._use_brain("claude")
                st.update(msg="✓ Back on Claude.", color=GOLD)
                self.jarvis_says("Claude brain back online, sir.")
            self._button(body, "↩  USE CLAUDE AGAIN (PAID KEY)", back).pack(fill="x", padx=18, pady=(16, 0))
        self._button(body, "CLOSE", win.destroy).pack(fill="x", padx=18, pady=(10, 14))

        def refresh():
            try:
                if not win.winfo_exists():
                    return
                status.config(text=st["msg"], fg=st["color"])
                w = max(1, bar.winfo_width())
                frac = st["done"] / st["total"] if st["total"] else 0
                bar.coords(fill, 0, 0, int(w * frac), 10)
            except Exception:
                return
            win.after(200, refresh)
        refresh()

    def _open_custom_voice(self, parent=None, voice_var=None):
        """Give Jarvis any voice from Fish Audio or ElevenLabs (your own key)."""
        win = tk.Toplevel(parent or self.root)
        win.title("Custom voice")
        win.configure(bg=BG)
        self._fit(win, 500, 640)
        win.transient(parent or self.root)
        try:
            win.iconbitmap(resource("jarvis.ico"))
        except Exception:
            pass
        body = self._scroll_body(win)
        cv = dict(self.config.get("voice_custom") or {})

        def label(text, size=10, color=WHITE, bold=False, pady=(0, 0)):
            tk.Label(body, text=text, fg=color, bg=BG, justify="left", wraplength=440,
                     font=("Segoe UI", size, "bold" if bold else "normal")).pack(anchor="w", padx=18, pady=pady)

        def entry(var, secret=False):
            e = tk.Entry(body, textvariable=var, show="•" if secret else "", bg=PANEL, fg=WHITE, bd=0,
                         insertbackground=CYAN, font=("Consolas", 10), highlightthickness=1,
                         highlightbackground=CYAN_DIM, highlightcolor=CYAN)
            e.pack(fill="x", padx=18, ipady=6)
            return e

        label("🎙  CUSTOM VOICE", 15, CYAN, True, (14, 2))
        label("Give Jarvis any voice from Fish Audio or ElevenLabs. You need your own account there; "
              "the key is saved only on this PC.", 9, GREY, pady=(0, 10))
        label("Service", bold=True)
        prov_var = tk.StringVar(value=cv.get("provider", "Fish Audio"))
        hint = tk.Label(body, text="", fg=GREY, bg=BG, font=("Segoe UI", 9), wraplength=440, justify="left")
        menu = tk.OptionMenu(body, prov_var, *CUSTOM_PROVIDERS.keys())
        menu.config(bg=PANEL, fg=WHITE, activebackground=CYAN_DIM, activeforeground=WHITE, bd=0,
                    highlightthickness=1, highlightbackground=CYAN_DIM, font=("Segoe UI", 10), anchor="w")
        menu["menu"].config(bg=PANEL, fg=WHITE, activebackground=CYAN, activeforeground=BG)
        menu.pack(fill="x", padx=18)

        label("API key", bold=True, pady=(12, 0))
        key_lbl = tk.Label(body, text="", fg=GREY, bg=BG, font=("Segoe UI", 9), wraplength=440, justify="left")
        key_lbl.pack(anchor="w", padx=18)
        key_var = tk.StringVar(value=cv.get("key", ""))
        key_entry = entry(key_var, secret=True)
        show_var = tk.BooleanVar(value=False)
        tk.Checkbutton(body, text="Show key", variable=show_var, bg=BG, fg=GREY, selectcolor=PANEL,
                       activebackground=BG, activeforeground=WHITE,
                       command=lambda: key_entry.config(show="" if show_var.get() else "•")).pack(anchor="w", padx=14)

        label("Voice (paste its link or ID)", bold=True, pady=(10, 0))
        hint.pack(anchor="w", padx=18)
        vid_var = tk.StringVar(value=cv.get("voice_id", ""))
        entry(vid_var)
        fx_var = tk.BooleanVar(value=cv.get("fx", False))
        tk.Checkbutton(body, text="Add Jarvis's holographic AI effect on top", variable=fx_var, bg=BG, fg=WHITE,
                       selectcolor=PANEL, activebackground=BG, activeforeground=WHITE,
                       font=("Segoe UI", 10)).pack(anchor="w", padx=14, pady=(8, 0))
        label("Only use voices you're allowed to: your own, or ones made to be shared. "
              "Don't copy a real person's voice without their permission.", 9, GREY, pady=(6, 0))
        status = tk.Label(body, text="", fg=GREY, bg=BG, font=("Segoe UI", 10, "bold"), wraplength=440, justify="left")

        def on_prov(*_):
            p = prov_var.get()
            hint.config(text=CUSTOM_PROVIDERS.get(p, ""))
            key_lbl.config(text="fish.audio: API (top menu), then create an API key. New accounts get free credit."
                           if p == "Fish Audio" else
                           "elevenlabs.io: your profile, API Keys, then create a key (the free plan works).")
        prov_var.trace_add("write", on_prov)
        on_prov()

        def gather():
            return {"provider": prov_var.get(), "key": key_var.get().strip(),
                    "voice_id": vid_var.get().strip(), "fx": fx_var.get()}

        def check(c):
            if not c["key"]:
                return "Paste your API key first."
            if not (parse_voice_id and parse_voice_id(c["provider"], c["voice_id"])):
                return ("That voice link doesn't look right. It should look like fish.audio/m/1a2b3c..."
                        if c["provider"] == "Fish Audio" else "That Voice ID doesn't look right (about 20 letters/numbers).")
            return ""

        def test():
            c = gather()
            bad = check(c)
            if bad:
                status.config(text=bad, fg=ORANGE)
                return
            status.config(text="Testing the voice…", fg=GREY)

            def w():
                try:
                    path = custom_wav("Good evening, sir. My new voice is online. How do I sound?", c)
                    self.ui_q.put(("voice_test", ("ok", path)))
                except Exception as e:
                    self.ui_q.put(("voice_test", ("bad", str(e))))
            threading.Thread(target=w, daemon=True).start()

        def on_test_result(res):
            kind, val = res
            if kind == "ok":
                status.config(text="✓ It works! Press SAVE to use this voice.", fg=GOLD)
                if IS_WINDOWS:
                    threading.Thread(target=lambda: self.voice._play(val), daemon=True).start()
            else:
                status.config(text="✗ " + val[:1].upper() + val[1:], fg=ORANGE)
        self._voice_test_cb = on_test_result

        def save():
            c = gather()
            bad = check(c)
            if bad:
                status.config(text=bad, fg=ORANGE)
                return
            self.config["voice_custom"] = c
            self.config["voice"] = CUSTOM_VOICE
            self.voice.custom = dict(c)
            self.voice.choice = CUSTOM_VOICE
            self.voice.custom_fail_until = 0
            self.voice._last_err = None
            if voice_var is not None:
                voice_var.set(CUSTOM_VOICE)
            try:
                save_config(self.config)
            except Exception:
                pass
            win.destroy()
            self.jarvis_says("Custom voice activated, sir. How do I sound?")

        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", padx=18, pady=(14, 0))
        self._button(row, "▶  TEST VOICE", test).pack(side="left", fill="x", expand=True)
        self._button(row, "💾  SAVE & USE", save).pack(side="left", fill="x", expand=True, padx=(8, 0))
        status.pack(anchor="w", padx=18, pady=(10, 0))
        if cv.get("key"):
            def back_to_british():
                self.config["voice"] = DEFAULT_VOICE
                self.voice.choice = DEFAULT_VOICE
                if voice_var is not None:
                    voice_var.set(DEFAULT_VOICE)
                save_config(self.config)
                win.destroy()
                self.jarvis_says("Back to my usual voice, sir.")
            self._button(body, "↩  BACK TO THE BRITISH VOICE", back_to_british).pack(fill="x", padx=18, pady=(12, 0))
        self._button(body, "CLOSE", win.destroy).pack(fill="x", padx=18, pady=(8, 14))

    def _dropdown(self, parent, var, options):
        menu = tk.OptionMenu(parent, var, *options)
        menu.config(bg=PANEL, fg=WHITE, activebackground=CYAN_DIM, activeforeground=WHITE,
                    bd=0, highlightthickness=1, highlightbackground=CYAN_DIM,
                    font=("Segoe UI", 10), anchor="w")
        menu["menu"].config(bg=PANEL, fg=WHITE, activebackground=CYAN, activeforeground=BG)
        menu.pack(fill="x", padx=20)
        return menu

    # ---------- code window ----------
    KEYWORDS = {"local", "function", "end", "if", "then", "else", "elseif", "for", "in", "do", "while",
                "repeat", "until", "return", "and", "or", "not", "nil", "true", "false", "break", "continue",
                "def", "class", "import", "from", "as", "elif", "try", "except", "finally", "with", "None",
                "True", "False", "lambda", "pass", "yield", "const", "let", "var", "new", "this", "export", "type"}

    def _show_code(self, info):
        win = tk.Toplevel(self.root)
        win.title("Jarvis Code - " + info["title"])
        win.configure(bg=BG)
        self._fit(win, 760, 620)
        try:
            win.iconbitmap(resource("jarvis.ico"))
        except Exception:
            pass
        tk.Label(win, text=info["title"].upper(), fg=CYAN, bg=BG,
                 font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=16, pady=(12, 0))
        sub = info["language"].upper() + (f"   ·   Put it in: {info['where']}" if info.get("where") else "")
        tk.Label(win, text=sub, fg=GREY, bg=BG, font=("Consolas", 10)).pack(anchor="w", padx=16, pady=(0, 8))

        frame = tk.Frame(win, bg=PANEL)
        frame.pack(fill="both", expand=True, padx=16)
        txt = tk.Text(frame, bg="#0c0b16", fg=WHITE, insertbackground=CYAN, bd=0, wrap="none",
                      font=("Consolas", 11), padx=10, pady=8, undo=True)
        ys = tk.Scrollbar(frame, command=txt.yview)
        xs = tk.Scrollbar(frame, orient="horizontal", command=txt.xview)
        txt.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        txt.pack(side="left", fill="both", expand=True)
        code = info["code"]
        txt.insert("1.0", code)

        # simple syntax colours
        txt.tag_config("kw", foreground="#ffb43c")
        txt.tag_config("str", foreground="#9be37a")
        txt.tag_config("num", foreground="#7ac8ff")
        txt.tag_config("com", foreground="#6b6890", font=("Consolas", 11, "italic"))
        for m in re.finditer(r"\b[A-Za-z_]+\b", code):
            if m.group() in self.KEYWORDS:
                txt.tag_add("kw", f"1.0+{m.start()}c", f"1.0+{m.end()}c")
        for m in re.finditer(r"\b\d+(\.\d+)?\b", code):
            txt.tag_add("num", f"1.0+{m.start()}c", f"1.0+{m.end()}c")
        for m in re.finditer(r"\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", code):
            txt.tag_add("str", f"1.0+{m.start()}c", f"1.0+{m.end()}c")
        for m in re.finditer(r"(--|#|//)[^\n]*", code):
            txt.tag_add("com", f"1.0+{m.start()}c", f"1.0+{m.end()}c")

        status = tk.Label(win, text="", fg=GREY, bg=BG, font=("Segoe UI", 9))

        def current():
            return txt.get("1.0", "end-1c")

        def copy():
            win.clipboard_clear()
            win.clipboard_append(current())
            status.config(text="Copied! Paste it into Roblox Studio with Ctrl+V.")

        def save():
            ext = jt.LANG_EXT.get(info["language"].lower(), ".txt")
            name = re.sub(r"[^\w\- ]", "", info["title"]).strip().replace(" ", "_") or "script"
            path = jt.save_text(jt.PROJECTS_DIR, name + ext, current(), ext)
            status.config(text="Saved to " + path)
            jt.reveal(path)

        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=16, pady=(10, 4))
        self._button(row, "📋  COPY", copy).pack(side="left", fill="x", expand=True)
        self._button(row, "💾  SAVE", save).pack(side="left", fill="x", expand=True, padx=8)
        self._button(row, "CLOSE", win.destroy).pack(side="left", fill="x", expand=True)
        status.pack(anchor="w", padx=16, pady=(0, 10))
        self._log("system", f"💻 Code window opened: {info['title']}")

    # ---------- spotify setup ----------
    def _open_spotify_setup(self, parent):
        win = tk.Toplevel(parent)
        win.title("Connect Spotify")
        win.configure(bg=BG)
        self._fit(win, 500, 560)
        win.transient(parent)
        win.grab_set()

        def label(text, size=10, color=WHITE, bold=False, pady=(0, 0)):
            tk.Label(win, text=text, fg=color, bg=BG, justify="left", wraplength=460,
                     font=("Segoe UI", size, "bold" if bold else "normal")).pack(anchor="w", padx=18, pady=pady)

        label("CONNECT SPOTIFY", 15, CYAN, True, (14, 4))
        label("One-time setup (ask a parent to help). Then Jarvis can play any song, artist or playlist, "
              "skip, shuffle, queue songs and tell you what's playing. Pressing play for you needs Spotify Premium.",
              9, GREY, pady=(0, 10))
        steps = [
            "1. Click OPEN SPOTIFY DEVELOPER below and log in with your Spotify account.",
            "2. Click 'Create app'. Name: Jarvis.  Description: My assistant.",
            "3. Redirect URI: click COPY, paste it in the box (Ctrl+V), and click Add.",
            "4. Tick 'Web API', agree to the terms, and click Save.",
            "5. Open the app's Settings, copy the Client ID, and paste it below.",
            "6. Click CONNECT and press 'Agree' in the browser.",
        ]
        for i, st in enumerate(steps):
            label(st, 10, WHITE, pady=(0, 4))
            if i == 2:                     # the Redirect URI, ready to copy (no typing it out)
                row = tk.Frame(win, bg=BG)
                row.pack(fill="x", padx=18, pady=(0, 8))
                uri_var = tk.StringVar(value=spot.REDIRECT_URI)
                tk.Entry(row, textvariable=uri_var, state="readonly", readonlybackground=PANEL, fg=GOLD, bd=0,
                         font=("Consolas", 11), highlightthickness=1, highlightbackground=CYAN_DIM,
                         justify="center").pack(side="left", fill="x", expand=True, ipady=6)

                def copy_uri(btn_holder=[]):
                    try:
                        jt.set_clipboard(spot.REDIRECT_URI)
                    except Exception:
                        win.clipboard_clear()
                        win.clipboard_append(spot.REDIRECT_URI)
                    b = btn_holder[0]
                    b.config(text="✓ COPIED")
                    win.after(1800, lambda: b.winfo_exists() and b.config(text="📋 COPY"))
                holder = []
                cb = self._button(row, "📋 COPY", lambda: copy_uri(holder))
                holder.append(cb)
                cb.pack(side="left", padx=(8, 0))
        self._button(win, "OPEN SPOTIFY DEVELOPER", lambda: webbrowser.open(spot.DEV_DASHBOARD)).pack(
            fill="x", padx=18, pady=(8, 10))

        label("Client ID", 10, GREY)
        cid = tk.StringVar(value=self.spotify.data.get("client_id", ""))
        tk.Entry(win, textvariable=cid, bg=PANEL, fg=WHITE, insertbackground=CYAN, bd=0,
                 font=("Consolas", 11), highlightthickness=1, highlightbackground=CYAN_DIM,
                 highlightcolor=CYAN).pack(fill="x", padx=18, ipady=6)
        status = tk.Label(win, text=("Connected" + (f" as {self.spotify.data.get('name')}" if self.spotify.data.get("name") else "")
                                     + (" · click CONNECT again to unlock DJ mode" if self.spotify.needs_reconnect else "")
                                     if self.spotify.connected else "Not connected"),
                          fg=CYAN if self.spotify.connected else GREY, bg=BG, font=("Segoe UI", 10, "bold"))
        status.pack(anchor="w", padx=18, pady=(8, 0))

        def connect():
            status.config(text="Waiting for you to press Agree in the browser...", fg=CYAN)

            def work():
                ok, msg = self.spotify.connect(cid.get())
                if ok and self.spotify.data.get("premium") is False:
                    msg += " This account isn't Premium, so I'll open songs for you to press play."
                self.ui_q.put(("system", "🎵 " + msg))
                self.jarvis_says(msg if not ok else "Spotify connected, sir. What shall we listen to?")
                try:
                    status.after(0, lambda: status.config(text=msg, fg=CYAN if ok else GREY))
                except Exception:
                    pass
            threading.Thread(target=work, daemon=True).start()

        def disconnect():
            self.spotify.disconnect()
            status.config(text="Disconnected", fg=GREY)

        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=18, pady=12)
        self._button(row, "CONNECT", connect).pack(side="left", fill="x", expand=True)
        self._button(row, "DISCONNECT", disconnect).pack(side="left", fill="x", expand=True, padx=(8, 0))

    # ---------- video settings ----------
    def _open_video_settings(self, parent):
        win = tk.Toplevel(parent)
        win.title("Video AI Settings")
        win.configure(bg=BG)
        self._fit(win, 560, 800)
        win.transient(parent)
        try:
            win.grab_set()
        except Exception:
            pass
        top, win = win, self._scroll_body(win)

        def label(text, size=10, color=WHITE, bold=False, pady=(0, 0)):
            tk.Label(win, text=text, fg=color, bg=BG, justify="left", wraplength=480,
                     font=("Segoe UI", size, "bold" if bold else "normal")).pack(anchor="w", padx=18, pady=pady)

        def key_entry(var):
            e = tk.Entry(win, textvariable=var, show="•", bg=PANEL, fg=WHITE, insertbackground=CYAN, bd=0,
                         font=("Consolas", 11), highlightthickness=1, highlightbackground=CYAN_DIM,
                         highlightcolor=CYAN)
            e.pack(fill="x", padx=18, ipady=5)
            return e

        label("VIDEO AI", 15, CYAN, True, (14, 2))
        label("Free options cost nothing. Paid options cost about 5 to 20 cents per second of video, "
              "so ask a parent to set those up and choose a spending limit.", 9, GREY, pady=(0, 10))

        label("🆓 FREE OPTIONS", 11, CYAN, True)
        ok, chk = jv.pc_check() if not jv.engine_installed() else (True, "Free video engine: INSTALLED ✅")
        label(("On your PC (LTX-Video): " if not jv.engine_installed() else "") + chk, 9, WHITE if ok else GREY)
        free_row = tk.Frame(win, bg=BG)
        free_row.pack(fill="x", padx=18, pady=(4, 2))
        if not jv.engine_installed():
            self._button(free_row, "⬇ INSTALL FREE VIDEO ENGINE",
                         lambda: self._log("system", "🎬 " + self.install_free_engine())).pack(side="left", fill="x",
                                                                                            expand=True)
        if jv.engine_present():
            def uninstall():
                from tkinter import messagebox
                gb = jv.engine_size_gb()
                if messagebox.askyesno("Uninstall free video engine",
                                       f"Remove the free video engine from this PC?\n\nThis frees about {gb:.1f} GB "
                                       "(the engine, PyTorch and the AI model). Your finished videos are kept, "
                                       "and you can reinstall it any time.", parent=win):
                    self._log("system", "🗑 " + self.uninstall_free_engine(confirmed=True))
                    win.destroy()
            self._button(free_row, "🗑 UNINSTALL" + ("" if jv.engine_installed() else " (UNFINISHED INSTALL)"),
                         uninstall).pack(side="left", fill="x", expand=True,
                                         padx=(8, 0) if not jv.engine_installed() else 0)
        label("No NVIDIA card? Pick 'FREE: Kling website' below. Jarvis writes the prompt, you paste it "
              "on Kling's site and use its free daily credits.", 9, GREY, pady=(2, 10))

        label("💳 PAID OPTIONS (best quality)", 11, CYAN, True)
        label("Kling 3.0 key (fal.ai), best quality and value", 10, WHITE, True)
        fal_var = tk.StringVar(value=self.config.get("fal_key", ""))
        key_entry(fal_var)
        self._button(win, "GET A FAL.AI KEY", lambda: webbrowser.open("https://fal.ai/dashboard/keys")).pack(
            anchor="w", padx=18, pady=(4, 10))

        label("Google AI Studio key, for Gemini Omni (can edit videos by chat)", 10, WHITE, True)
        g_var = tk.StringVar(value=self.config.get("google_key", ""))
        key_entry(g_var)
        self._button(win, "GET A GOOGLE KEY", lambda: webbrowser.open("https://aistudio.google.com/apikey")).pack(
            anchor="w", padx=18, pady=(4, 10))

        label("Which one should Jarvis use?", 10, GREY)
        names = {"auto": "Auto (free engine if installed, else your key, else free website)",
                 **{k: v for k, v in jv.PROVIDERS.items()}}
        prov_var = tk.StringVar(value=names.get(self.config.get("video_provider", "auto"), names["auto"]))
        self._dropdown(win, prov_var, names.values()).pack_configure(padx=18)

        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=18, pady=(10, 0))
        tk.Label(row, text="Max cost per video  $", fg=WHITE, bg=BG, font=("Segoe UI", 10)).pack(side="left")
        max_var = tk.StringVar(value=str(self.config.get("video_max_cost", 2.0)))
        tk.Entry(row, textvariable=max_var, width=6, bg=PANEL, fg=WHITE, bd=0, insertbackground=CYAN,
                 font=("Consolas", 11)).pack(side="left", ipady=3)
        enh_var = tk.BooleanVar(value=self.config.get("video_enhance", True))
        tk.Checkbutton(win, text="Let Jarvis's AI brain improve my video prompts (recommended)", variable=enh_var,
                       bg=BG, fg=WHITE, selectcolor=PANEL, activebackground=BG, activeforeground=WHITE,
                       font=("Segoe UI", 10)).pack(anchor="w", padx=14, pady=(8, 0))
        spend = float(self.config.get("video_spend", 0))
        spend_lbl = tk.Label(win, text=f"Spent on videos so far (estimate): ${spend:.2f}", fg=GREY, bg=BG,
                             font=("Segoe UI", 9))
        spend_lbl.pack(anchor="w", padx=18, pady=(8, 0))

        def reset():
            self.config["video_spend"] = 0
            spend_lbl.config(text="Spent on videos so far (estimate): $0.00")

        def save():
            self.config["fal_key"] = fal_var.get().strip()
            self.config["google_key"] = g_var.get().strip()
            inv = {v: k for k, v in names.items()}
            self.config["video_provider"] = inv.get(prov_var.get(), "auto")
            try:
                self.config["video_max_cost"] = max(0.1, float(max_var.get()))
            except ValueError:
                pass
            self.config["video_enhance"] = enh_var.get()
            try:
                save_config(self.config)
            except Exception:
                pass
            top.destroy()
            prov = jv.pick_provider(self.config)
            self._log("system", "🎬 Video AI: " + (jv.PROVIDERS[prov] if prov else "not set up"))

        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=18, pady=14)
        self._button(bar, "SAVE", save).pack(side="left", fill="x", expand=True)
        self._button(bar, "RESET SPENDING", reset).pack(side="left", padx=(8, 0))

    # ---------- video studio ----------
    ROLE_NAMES = {"reference": "★ Reference", "start": "▶ Start frame", "end": "■ End frame"}

    def _open_video_studio(self, prefill=None):
        if self._studio and self._studio.get("win"):
            try:
                self._studio["win"].lift()
                return
            except Exception:
                self._studio = None
        win = tk.Toplevel(self.root)
        win.title("Jarvis Video Studio")
        win.configure(bg=BG)
        self._fit(win, 680, 840)
        try:
            win.iconbitmap(resource("jarvis.ico"))
        except Exception:
            pass
        st = {"win": win, "images": [], "thumb": None}
        self._studio = st

        def close():
            self._studio = None
            top.destroy()
        win.protocol("WM_DELETE_WINDOW", close)
        top, win = win, self._scroll_body(win)

        def label(parent, text, size=10, color=WHITE, bold=False):
            return tk.Label(parent, text=text, fg=color, bg=BG, justify="left", wraplength=620,
                            font=("Segoe UI", size, "bold" if bold else "normal"))

        label(win, "🎬  JARVIS VIDEO STUDIO", 16, CYAN, True).pack(anchor="w", padx=16, pady=(12, 0))
        label(win, "Describe your video. Add pictures of characters, objects or a style to copy, "
                   "or set a picture as the first or last frame.", 9, GREY).pack(anchor="w", padx=16, pady=(0, 8))

        prompt = tk.Text(win, height=5, bg=PANEL, fg=WHITE, insertbackground=CYAN, bd=0, wrap="word",
                         font=("Segoe UI", 11), padx=8, pady=6, highlightthickness=1,
                         highlightbackground=CYAN_DIM, highlightcolor=CYAN)
        prompt.pack(fill="x", padx=16)
        if prefill:
            prompt.insert("1.0", prefill)
        st["prompt"] = prompt

        # ----- reference pictures -----
        label(win, "Reference pictures (optional)", 10, WHITE, True).pack(anchor="w", padx=16, pady=(10, 2))
        refrow = tk.Frame(win, bg=BG)
        refrow.pack(fill="x", padx=16)
        box = tk.Listbox(refrow, height=5, bg=PANEL, fg=WHITE, bd=0, highlightthickness=1,
                         highlightbackground=CYAN_DIM, selectbackground=CYAN, selectforeground=BG,
                         font=("Segoe UI", 10), activestyle="none")
        box.pack(side="left", fill="both", expand=True)
        preview = tk.Label(refrow, bg=PANEL, width=16, height=7, text="no picture", fg=GREY)
        preview.pack(side="left", padx=(8, 0))

        def refresh(select=None):
            box.delete(0, "end")
            for pth, role in st["images"]:
                box.insert("end", f"  {self.ROLE_NAMES[role]}   ·   {os.path.basename(pth)}")
            if select is not None and st["images"]:
                box.selection_set(min(select, len(st["images"]) - 1))
                show_preview()
            update_cost()

        def show_preview(*_):
            sel = box.curselection()
            if not sel:
                return
            try:
                from PIL import Image
                img = Image.open(st["images"][sel[0]][0])
                img.thumbnail((130, 130))
                st["thumb"] = ImageTk.PhotoImage(img)
                preview.config(image=st["thumb"], text="", width=130, height=130)
            except Exception:
                preview.config(text="can't preview")
        box.bind("<<ListboxSelect>>", show_preview)

        def add(path, role="reference"):
            if path:
                st["images"].append((path, role))
                refresh(len(st["images"]) - 1)

        def add_files():
            try:
                from tkinter import filedialog
                paths = filedialog.askopenfilenames(parent=win, title="Pick reference pictures",
                                                    filetypes=[("Pictures", "*.png *.jpg *.jpeg *.webp *.bmp")])
            except Exception:
                paths = []
            for pth in paths:
                add(pth)

        def paste():
            pth = jt_clipboard_image()
            if pth:
                add(pth)
            else:
                status.config(text="No picture on the clipboard. Copy an image first.", fg=GREY)

        def screen():
            top.withdraw()
            top.after(400, lambda: (add(jt_screen_image()), top.deiconify()))

        def set_role(role):
            sel = box.curselection()
            if not sel:
                return
            i = sel[0]
            if role in ("start", "end"):                 # only one start and one end frame
                st["images"] = [(p, "reference" if r == role else r) for p, r in st["images"]]
            st["images"][i] = (st["images"][i][0], role)
            refresh(i)

        def remove():
            sel = box.curselection()
            if sel:
                st["images"].pop(sel[0])
                preview.config(image="", text="no picture", width=16, height=7)
                refresh()

        b1 = tk.Frame(win, bg=BG)
        b1.pack(fill="x", padx=16, pady=(6, 0))
        for txt, fn in (("➕ ADD PICTURES", add_files), ("📋 PASTE COPIED", paste), ("🖥 USE MY SCREEN", screen),
                        ("✖ REMOVE", remove)):
            self._button(b1, txt, fn).pack(side="left", fill="x", expand=True, padx=(0, 6))
        b2 = tk.Frame(win, bg=BG)
        b2.pack(fill="x", padx=16, pady=(6, 0))
        for txt, role in (("SET AS REFERENCE", "reference"), ("SET AS START FRAME", "start"),
                          ("SET AS END FRAME", "end")):
            self._button(b2, txt, lambda r=role: set_role(r)).pack(side="left", fill="x", expand=True, padx=(0, 6))

        # ----- options -----
        opts = tk.Frame(win, bg=BG)
        opts.pack(fill="x", padx=16, pady=(12, 0))
        prov0 = jv.pick_provider(self.config) or "web"
        prov_var = tk.StringVar(value=jv.PROVIDERS[prov0])
        q_var = tk.StringVar(value=self.config.get(f"video_quality_{prov0}", jv.DEFAULT_QUALITY[prov0]))
        a_var = tk.StringVar(value=self.config.get("video_aspect", "16:9"))
        for col, (txt, var, choices) in enumerate((("Video AI", prov_var, jv.PROVIDERS.values()),
                                                   ("Quality", q_var, jv.QUALITY[prov0].keys()),
                                                   ("Shape", a_var, jv.ASPECTS[prov0]))):
            f = tk.Frame(opts, bg=BG)
            f.grid(row=0, column=col, sticky="we", padx=(0, 8))
            opts.grid_columnconfigure(col, weight=1)
            tk.Label(f, text=txt, fg=GREY, bg=BG, font=("Segoe UI", 9)).pack(anchor="w")
            m = tk.OptionMenu(f, var, *choices)
            m.config(bg=PANEL, fg=WHITE, activebackground=CYAN_DIM, activeforeground=WHITE, bd=0,
                     highlightthickness=1, highlightbackground=CYAN_DIM, font=("Segoe UI", 10), anchor="w")
            m["menu"].config(bg=PANEL, fg=WHITE, activebackground=CYAN, activeforeground=BG)
            m.pack(fill="x")
            st[f"menu_{col}"] = m

        row2 = tk.Frame(win, bg=BG)
        row2.pack(fill="x", padx=16, pady=(8, 0))
        tk.Label(row2, text="Length (seconds)", fg=GREY, bg=BG, font=("Segoe UI", 9)).pack(side="left")
        len_var = tk.IntVar(value=int(self.config.get("video_seconds", 8))) if hasattr(tk, "IntVar") else None
        scale = tk.Scale(row2, from_=3, to=15, orient="horizontal", variable=len_var, bg=BG, fg=WHITE,
                         troughcolor=PANEL, highlightthickness=0, length=200, activebackground=CYAN,
                         command=lambda *_: update_cost())
        scale.pack(side="left", padx=8)
        snd_var = tk.BooleanVar(value=True)
        enh_var = tk.BooleanVar(value=self.config.get("video_enhance", True) and bool(self.ai))
        for txt, var in (("🔊 Sound", snd_var), ("✨ Jarvis improves my prompt", enh_var)):
            tk.Checkbutton(row2, text=txt, variable=var, bg=BG, fg=WHITE, selectcolor=PANEL,
                           activebackground=BG, activeforeground=WHITE, font=("Segoe UI", 10),
                           command=lambda: update_cost()).pack(side="left", padx=(6, 0))

        cost_lbl = label(win, "", 11, CYAN, True)
        cost_lbl.pack(anchor="w", padx=16, pady=(10, 0))
        label(win, "Only use pictures of real people if they said it's OK. Videos get a hidden AI watermark.",
              8, GREY).pack(anchor="w", padx=16)

        def current_provider():
            inv = {v: k for k, v in jv.PROVIDERS.items()}
            return inv.get(prov_var.get(), "web")

        def rebuild_menus(*_):
            pv = current_provider()
            for col, var, choices, default in ((1, q_var, list(jv.QUALITY[pv].keys()), jv.DEFAULT_QUALITY[pv]),
                                               (2, a_var, jv.ASPECTS[pv], "16:9")):
                menu = st[f"menu_{col}"]["menu"]
                menu.delete(0, "end")
                for ch in choices:
                    menu.add_command(label=ch, command=tk._setit(var, ch, lambda *_: update_cost()))
                if var.get() not in choices:
                    var.set(self.config.get(f"video_quality_{pv}", default) if col == 1 else default)
            update_cost()

        def make_job():
            pv = current_provider()
            secs = int(scale.get()) if hasattr(scale, "get") else 8
            quality = jv.QUALITY[pv].get(q_var.get(), list(jv.QUALITY[pv].values())[0])
            job = jv.Job(prompt.get("1.0", "end").strip(), pv, quality, secs, a_var.get(), snd_var.get(),
                         list(st["images"]))
            job.no_enhance = not enh_var.get()
            return job

        def update_cost(*_):
            try:
                job = make_job()
                txt = "Cost: FREE 🎉" if job.provider in jv.FREE else f"Estimated cost: ${job.cost():.2f}"
                if job.provider == "local":
                    txt += "  (silent video, start/end frames only, up to 5-10 s depending on your card)"
                elif job.provider == "web":
                    txt += "  (Jarvis copies the prompt and opens Kling's site)"
                if len(job.refs()) < len([1 for _, r in st["images"] if r == "reference"]):
                    txt += f"   (max {jv.MAX_REFS[job.provider]} reference pictures, extras ignored)"
                cost_lbl.config(text=txt + f"     ·     spent so far ${float(self.config.get('video_spend', 0)):.2f}")
            except Exception:
                pass
        prov_var.trace_add("write", rebuild_menus) if hasattr(prov_var, "trace_add") else None
        q_var.trace_add("write", update_cost) if hasattr(q_var, "trace_add") else None

        def generate():
            job = make_job()
            if not job.prompt:
                status.config(text="Describe your video first.", fg=GREY)
                return
            if job.provider == "local" and not jv.engine_installed():
                status.config(text="Install the free engine first (Settings, Video AI).", fg=GREY)
                return
            limit = float(self.config.get("video_max_cost", 2.0) or 2.0)
            if job.cost() > limit:
                status.config(text=f"That's about ${job.cost():.2f}, over your ${limit:.2f} limit. "
                                   "Make it shorter or lower quality.", fg=GREY)
                return
            self.config[f"video_quality_{job.provider}"] = q_var.get()
            self.config["video_aspect"] = job.aspect
            self.config["video_seconds"] = job.seconds
            msg = self.start_video(job)
            status.config(text=msg, fg=CYAN)
            self._log("system", "🎬 " + msg)

        self._button(win, "🎬  GENERATE VIDEO", generate).pack(fill="x", padx=16, pady=(12, 0), ipady=4)
        status = label(win, "", 10, GREY)
        status.pack(anchor="w", padx=16, pady=(6, 0))
        st["status"] = status

        # ----- result -----
        res = tk.Frame(win, bg=BG)
        res.pack(fill="x", padx=16, pady=(8, 0))
        self._button(res, "▶ PLAY LAST VIDEO", lambda: self.last_video and open_thing(self.last_video["path"])).pack(
            side="left", fill="x", expand=True)
        self._button(res, "📁 VIDEOS FOLDER",
                     lambda: (os.makedirs(jv.videos_dir(), exist_ok=True), open_thing(jv.videos_dir()))).pack(
            side="left", fill="x", expand=True, padx=(8, 0))
        er = tk.Frame(win, bg=BG)
        er.pack(fill="x", padx=16, pady=(8, 14))
        edit_var = tk.StringVar()
        tk.Entry(er, textvariable=edit_var, bg=PANEL, fg=WHITE, insertbackground=CYAN, bd=0,
                 font=("Segoe UI", 10), highlightthickness=1, highlightbackground=CYAN_DIM).pack(
            side="left", fill="x", expand=True, ipady=5)

        def edit():
            if edit_var.get().strip():
                msg = self.brain.edit_video(edit_var.get().strip())
                job = self.brain.pending[2] if self.brain.pending and self.brain.pending[0] == "video" else None
                self.brain.pending = None
                status.config(text=self.start_video(job) if job else msg, fg=CYAN)
        self._button(er, "✏ EDIT LAST VIDEO", edit).pack(side="left", padx=(8, 0))
        update_cost()

    def _studio_update(self, kind, text):
        st = self._studio
        if kind == "video_done":
            msg = "✅ Done! Saved to " + str(text)
            self._log("system", "🎬 Video saved: " + str(text))
        elif kind == "video_fail":
            msg = "❌ " + str(text)
            self._log("system", msg)
        else:
            msg = "⏳ " + str(text) + f"   ({int(time.time() - self._render_start)}s)"
        if st:
            try:
                st["status"].config(text=msg, fg=CYAN if kind != "video_fail" else GREY)
            except Exception:
                self._studio = None

    # ---------- clipboard history ----------
    def _open_clips(self):
        win = tk.Toplevel(self.root)
        win.title("Clipboard History")
        win.configure(bg=BG)
        self._fit(win, 520, 480)
        win.transient(self.root)
        tk.Label(win, text="📋  CLIPBOARD HISTORY", fg=CYAN, bg=BG, font=("Segoe UI", 14, "bold")).pack(
            anchor="w", padx=16, pady=(14, 2))
        tk.Label(win, text="The last things you copied (kept only while Jarvis is open, never saved).",
                 fg=GREY, bg=BG, font=("Segoe UI", 9)).pack(anchor="w", padx=16, pady=(0, 8))
        box = tk.Listbox(win, bg=PANEL, fg=WHITE, bd=0, highlightthickness=1, highlightbackground=CYAN_DIM,
                         selectbackground=CYAN, selectforeground=BG, font=("Segoe UI", 10), activestyle="none")
        box.pack(fill="both", expand=True, padx=16)
        items = self.clips.recent(40)
        for t, txt in items:
            ago = int((time.time() - t) / 60)
            when = "just now" if ago < 1 else f"{ago} min ago" if ago < 60 else f"{ago // 60} h ago"
            one = " ".join(txt.split())
            box.insert("end", f"  {when:>10}   {one[:70]}{'…' if len(one) > 70 else ''}")
        if not items:
            box.insert("end", "  Nothing copied yet.")
        status = tk.Label(win, text="", fg=GREY, bg=BG, font=("Segoe UI", 9))

        def copy_back():
            sel = box.curselection()
            if sel and items:
                jt.set_clipboard(items[sel[0]][1])
                status.config(text="Copied again! Paste it with Ctrl+V.")
        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=16, pady=10)
        self._button(row, "📋  COPY AGAIN", copy_back).pack(side="left", fill="x", expand=True)
        self._button(row, "CLOSE", win.destroy).pack(side="left", padx=(8, 0))
        status.pack(anchor="w", padx=16, pady=(0, 10))
        box.bind("<Double-Button-1>", lambda e: copy_back())

    # ---------- phone remote (QR code) ----------
    def _open_phone(self):
        win = tk.Toplevel(self.root)
        win.title("Jarvis on your phone")
        win.configure(bg=BG)
        self._fit(win, 420, 600)
        win.transient(self.root)
        tk.Label(win, text="📱  JARVIS ON YOUR PHONE", fg=CYAN, bg=BG, font=("Segoe UI", 14, "bold")).pack(
            pady=(14, 4))
        running = bool(self.remote.server)
        tk.Label(win, text=("Scan this with your phone's camera. Your phone must be on the same Wi-Fi as this PC."
                            if running else "The phone link is off."), fg=WHITE, bg=BG, wraplength=380,
                 font=("Segoe UI", 10), justify="center").pack(padx=16)
        if running:
            try:
                self._qr_img = ImageTk.PhotoImage(jx.qr_image(self.remote.url, 240))
                tk.Label(win, image=self._qr_img, bg=BG).pack(pady=12)
            except Exception:
                tk.Label(win, text="(QR code needs the qrcode library. Run SETUP JARVIS again.)", fg=GREY, bg=BG,
                         font=("Segoe UI", 9)).pack(pady=12)
            tk.Label(win, text="Or type this into your phone's browser:", fg=GREY, bg=BG, font=("Segoe UI", 9)).pack()
            tk.Label(win, text=self.remote.url.split("#")[0], fg=CYAN, bg=BG, font=("Consolas", 12, "bold")).pack()
            tk.Label(win, text=f"PIN:  {self.remote.pin}", fg=ORANGE, bg=BG, font=("Consolas", 16, "bold")).pack(pady=8)
            tk.Label(win, text="Only devices on your home Wi-Fi can connect, and they need this PIN.",
                     fg=GREY, bg=BG, wraplength=380, font=("Segoe UI", 8)).pack(padx=16)

        def toggle():
            if self.remote.server:
                self.stop_phone_remote()
                self._log("system", "📱 Phone link off.")
            else:
                self._log("system", "📱 " + self.start_phone_remote())
            win.destroy()
            self._open_phone()
        self._button(win, "TURN PHONE LINK OFF" if running else "TURN PHONE LINK ON", toggle).pack(
            fill="x", padx=16, pady=(14, 4))
        self._button(win, "CLOSE", win.destroy).pack(fill="x", padx=16, pady=(4, 14))

    # ---------- recording trimmer ----------
    def _open_trimmer(self):
        src = self.recorder.last
        if not src or not os.path.exists(src):
            self._log("system", "🎞 No recording to trim yet.")
            return
        total = max(1.0, float(jx.clip_seconds(src) or 1))
        win = tk.Toplevel(self.root)
        win.title("Trim Recording")
        win.configure(bg=BG)
        self._fit(win, 480, 360)
        win.transient(self.root)
        tk.Label(win, text="🎞  TRIM YOUR RECORDING", fg=CYAN, bg=BG, font=("Segoe UI", 14, "bold")).pack(
            anchor="w", padx=16, pady=(14, 2))
        tk.Label(win, text=f"{os.path.basename(src)}   ·   {total:.0f} seconds", fg=GREY, bg=BG,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=16, pady=(0, 10))
        start = tk.Scale(win, from_=0, to=total, resolution=0.5, orient="horizontal", label="Start (seconds)",
                         bg=BG, fg=WHITE, troughcolor=PANEL, highlightthickness=0, length=420)
        end = tk.Scale(win, from_=0, to=total, resolution=0.5, orient="horizontal", label="End (seconds)",
                       bg=BG, fg=WHITE, troughcolor=PANEL, highlightthickness=0, length=420)
        start.pack(padx=16)
        end.pack(padx=16)
        try:
            end.set(total)
        except Exception:
            pass
        vert = tk.BooleanVar(value=False)
        tk.Checkbutton(win, text="Make it vertical for TikTok / YouTube Shorts (1080x1920)", variable=vert, bg=BG,
                       fg=WHITE, selectcolor=PANEL, activebackground=BG, activeforeground=WHITE,
                       font=("Segoe UI", 10)).pack(anchor="w", padx=12, pady=6)
        status = tk.Label(win, text="", fg=GREY, bg=BG, font=("Segoe UI", 9))

        def export():
            a, b = float(start.get() or 0), float(end.get() or total)
            if b - a < 0.5:
                status.config(text="The end must be after the start.")
                return
            status.config(text="Saving your clip...", fg=CYAN)

            def work():
                out = jx.Recorder.edit(src, a if a > 0 else None, b if b < total else None, vert.get())
                if out:
                    self.ui_q.put(("system", "🎞 Clip saved: " + out))
                    self.jarvis_says("Your clip is ready, sir.")
                    open_thing(out)
                else:
                    self.jarvis_says("I couldn't save the clip, sir.")
            threading.Thread(target=work, daemon=True).start()
        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=16, pady=8)
        self._button(row, "💾  SAVE CLIP", export).pack(side="left", fill="x", expand=True)
        self._button(row, "▶ PLAY ORIGINAL", lambda: open_thing(src)).pack(side="left", padx=(8, 0))
        status.pack(anchor="w", padx=16)

    # ---------- asset preview ----------
    def _show_assets(self, paths):
        paths = [p for p in (paths or []) if os.path.exists(p)]
        if not paths:
            return
        win = tk.Toplevel(self.root)
        win.title("Jarvis Assets")
        win.configure(bg=BG)
        self._fit(win, 300 * len(paths) + 40, 420)
        win.transient(self.root)
        tk.Label(win, text="🎨  YOUR NEW GAME ART", fg=CYAN, bg=BG, font=("Segoe UI", 14, "bold")).pack(
            anchor="w", padx=16, pady=(14, 8))
        row = tk.Frame(win, bg=BG)
        row.pack(padx=16)
        self._asset_imgs = []
        for pth in paths:
            col = tk.Frame(row, bg=BG)
            col.pack(side="left", padx=6)
            try:
                im = PILImage.open(pth)
                im.thumbnail((280, 280))
                ph = ImageTk.PhotoImage(im)
                self._asset_imgs.append(ph)
                tk.Label(col, image=ph, bg=PANEL).pack()
            except Exception:
                tk.Label(col, text=os.path.basename(pth), fg=WHITE, bg=PANEL, width=30, height=12).pack()
            self._button(col, "📁 SHOW FILE", lambda q=pth: jt.reveal(q)).pack(fill="x", pady=(6, 0))
        tk.Label(win, text="Upload them in Roblox: Creator Hub, your game, Places, then Icon or Thumbnails.",
                 fg=GREY, bg=BG, font=("Segoe UI", 9)).pack(anchor="w", padx=16, pady=10)

    # ---------- memory viewer ----------
    def _open_memories(self, parent):
        win = tk.Toplevel(parent)
        win.title("Jarvis Memory")
        win.configure(bg=BG)
        self._fit(win, 480, 420)
        win.transient(parent)
        win.grab_set()
        tk.Label(win, text="WHAT JARVIS REMEMBERS", fg=CYAN, bg=BG,
                 font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
        box = tk.Listbox(win, bg=PANEL, fg=WHITE, bd=0, highlightthickness=1,
                         highlightbackground=CYAN_DIM, selectbackground=CYAN, selectforeground=BG,
                         font=("Segoe UI", 10), activestyle="none")
        box.pack(fill="both", expand=True, padx=16)

        def fill():
            box.delete(0, "end")
            for f in self.memory.facts:
                box.insert("end", f"  {f['fact']}   ({f['date']})")
            if not self.memory.facts:
                box.insert("end", "  Nothing yet. Tell Jarvis things and he'll remember them.")

        def delete():
            sel = box.curselection()
            if sel and self.memory.facts:
                self.memory.forget_index(sel[0])
                fill()

        def clear():
            self.memory.clear()
            self.memory.clear_chat()
            fill()

        fill()
        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=16, pady=12)
        self._button(row, "DELETE SELECTED", delete).pack(side="left", fill="x", expand=True)
        self._button(row, "ERASE EVERYTHING", clear).pack(side="left", fill="x", expand=True, padx=(8, 0))

    def _button(self, parent, text, cmd):
        dj = getattr(self, "theme", "gold") == "dj"
        b = tk.Button(parent, text=text, command=cmd, bg=DJ_DIM if dj else CYAN_DIM, fg=WHITE,
                      activebackground=DJ_ACCENT if dj else CYAN, activeforeground=BG, bd=0, relief="flat",
                      font=("Segoe UI", 10, "bold"), padx=14, pady=8,
                      cursor="hand2")
        if getattr(self, "_building", False):        # main-window buttons change colour in DJ mode
            self._buttons.append(b)
        return b

    # ---------- the living galaxy ----------
    def _render_loop(self):
        """Background thread: draws the galaxy + Jarvis's core, so the window always stays responsive.
        Adjusts its own quality to hold a smooth 30 frames per second on any PC."""
        last = time.time()
        times = []
        while not getattr(self, "_quit", False):
            job = self._rjob
            t0 = time.time()
            if job is None or not (Orb and Galaxy):
                time.sleep(0.05)
                continue
            if job.get("paused"):
                time.sleep(0.15)
                last = time.time()
                continue
            try:
                cw, ch = job["size"]
                # the galaxy is drawn at the window's real size (sharp); only giant screens get scaled
                big = max(1.0, cw / 1920, ch / 1200) / self._res
                rw, rh = max(160, int(cw / big)), max(160, int(ch / big))
                g = self._galaxy
                if g is None or abs(g.w - rw) > max(2, rw // 40) or abs(g.h - rh) > max(2, rh // 40):
                    # wait until the window stops resizing, so dragging the edge doesn't stutter
                    if g is None or (self._resize_seen == (rw, rh) and t0 - self._resize_time > 0.35):
                        g = Galaxy(rw, rh)
                        self.orb = Orb(int(min(rw, rh) * 0.40))
                        g.set_memories(job["facts"])
                        self._gal_mem_sig = job["facts_sig"]
                        self._galaxy = g
                    elif self._resize_seen != (rw, rh):
                        self._resize_seen, self._resize_time = (rw, rh), t0
                if job["facts_sig"] != self._gal_mem_sig:
                    self._gal_mem_sig = job["facts_sig"]
                    g.set_memories(job["facts"])
                dt = min(0.1, t0 - last)
                last = t0
                orb = self.orb.frame(dt, job["mood"], job["boot"], "dj" if job["dj"] else "gold", job["bpm"])
                view = None
                zp = job["zp"]
                if zp > 0 and job["zoom_k"] is not None:
                    # fly-in camera: zoom up to 2.6x towards the chosen cluster. The stars are re-drawn
                    # at the zoomed size (not stretched), so they stay sharp all the way in
                    gx, gy = g.centres[job["zoom_k"]]
                    fw, fh = g.w, g.h
                    Z = 1 + 1.6 * zp
                    cxz = fw / 2 + (gx - fw / 2) * zp
                    cyz = fh / 2 + (gy - fh / 2) * zp
                    bw, bh = fw / Z, fh / Z
                    x0 = min(max(0, cxz - bw / 2), fw - bw)
                    y0 = min(max(0, cyz - bh / 2), fh - bh)
                    view = (x0, y0, bw, bh)
                frame = g.frame(dt, 1.0, orb, job["hover"], job["dj"], job["bang"], job["tint"],
                                view=view, detail=self._quality)
                if frame.size != (cw, ch):
                    frame = frame.resize((cw, ch), PILImage.BILINEAR)
                self._rseq += 1
                self._rframe = (self._rseq, frame)
            except Exception:
                time.sleep(0.2)
                continue
            # automatic quality: keep frames under ~26 ms, raise detail when there's room
            took = time.time() - t0
            times.append(took)
            if len(times) >= 30:
                avg = sum(times) / len(times)
                times.clear()
                # slow PC: first soften the stars a little, then draw the whole galaxy a bit smaller
                if avg > 0.028:
                    if self._quality > 0.7:
                        self._quality = round(self._quality - 0.1, 2)
                    elif self._res > 0.55:
                        self._res = round(self._res - 0.15, 2)
                elif avg < 0.017:
                    if self._res < 1.0:
                        self._res = round(min(1.0, self._res + 0.15), 2)
                    elif self._quality < 1.0:
                        self._quality = round(min(1.0, self._quality + 0.05), 2)
            target = 1.0 / job.get("fps", 30)
            time.sleep(max(0.002, target - (time.time() - t0)))

    def _animate(self):
        """Runs ~60x a second but only does light work; the heavy drawing is on the render thread."""
        delay = 45
        try:
            delay = self._animate_frame()
        except Exception:
            delay = 200
        try:
            self.root.after(delay, self._animate)
        except Exception:
            pass

    def _animate_frame(self):
        now = time.time()
        self._last = now
        c = self.canvas
        # save power while minimised or in the background (e.g. while you play or use Roblox Studio)
        try:
            if self.root.state() == "iconic":
                if self._rjob:
                    self._rjob = dict(self._rjob, paused=True)
                return 400
            background = self.root.focus_displayof() is None
        except Exception:
            background = False
        try:
            cw, ch = max(200, c.winfo_width()), max(200, c.winfo_height())
        except Exception:
            cw, ch = 650, 760
        # the galaxy is drawn by a background thread (see _render_loop); here we only use its size
        gal = self._galaxy
        if gal is not None:
            self._sx, self._sy = cw / gal.w, ch / gal.h
        else:
            self._sx = self._sy = 1 / 0.75
        self._scale = self._sx
        # memories -> stars (copy the list: background threads may be adding to it)
        facts = [f["fact"] for f in list(self.memory.facts)]
        sig = hash(tuple(facts))
        if sig != self._mem_sig:
            self._mem_sig = sig
            counts = [0] * len(CLUSTERS)
            for f in facts:
                counts[cluster_for(f)] += 1
            for lab, n in zip(self._area_counts, counts):
                lab.config(text=str(n) if n else "")

        boot = min(1.0, (now - self.boot_start) / BOOT_SECONDS) if BOOT_SECONDS else 1.0
        # Big Bang: the galaxy's flash lands exactly on the boot sound's boom (43% into the boot)
        BANG_LEN = 4.0
        boom_at = BOOT_SECONDS * 0.43
        bang = 1.0 if not BOOT_SECONDS else max(0.0, min(1.0, (now - self.boot_start - (boom_at - 0.09 * BANG_LEN)) / BANG_LEN))
        closing = self._closing is not None
        if closing:                                   # the galaxy collapses back into a point
            bang = max(0.0, 1.0 - (now - self._closing) / 1.5)
        if self._tab == "board" and not closing:
            if self._rjob:
                self._rjob = dict(self._rjob, paused=True)   # galaxy hidden: don't spend power drawing it
            return 150
        zp = self._zoom_progress(now)
        dj = self.theme == "dj"
        if closing:
            mood, label = "thinking", "SHUTTING DOWN"
        elif boot < 1:
            mood, label = "idle", "BOOTING  " + str(int(boot * 100)) + "%"
        elif bang < 1:
            mood, label = "idle", "GALAXY FORMING  " + str(int(bang * 100)) + "%"
        elif dj and not (self.thinking or self.voice.busy() or self.hearing):
            now_song = self.dj.now
            mood, label = "dj", ("♪  DJ MODE  ·  " + ("PLAYING" if now_song and now_song.get("playing") else "READY") + "  ♪")
        elif self.thinking:
            mood, label = "thinking", "PROCESSING..."
        elif self.rendering and not self.voice.busy():
            mood, label = "thinking", f"🎬 RENDERING VIDEO  {int(now - self._render_start)}s"
        elif self.voice.busy():
            mood, label = "speaking", "SPEAKING"
        elif self.hearing:
            mood, label = "listening", "LISTENING"
        elif self.listening:
            mood, label = "idle", 'SAY "JARVIS"'
        else:
            mood, label = "idle", "ONLINE"
        accent = DJ_ACCENT if dj else CYAN

        # tell the render thread what to draw next
        playing = bool(self.dj.now and self.dj.now.get("playing"))
        self._rjob = {
            "size": (cw, ch), "mood": mood, "boot": boot, "bang": bang, "dj": dj, "zp": zp,
            "zoom_k": self._zoom["k"] if self._zoom else None, "facts": facts, "facts_sig": sig,
            "bpm": 120 if (dj and (playing or not self.spotify.connected)) else 0,
            "hover": self._hover if (bang >= 1 and not zp) else None,
            "tint": jx.time_tint()[0] if (self.config.get("mood_colors", True) and not dj) else None,
            "fps": 12 if (background and bang >= 1 and not dj and not zp and not closing) else 30,
        }
        # show the newest finished frame (the window never waits for drawing)
        ready = self._rframe
        if ready is not None and ready[0] != self._shown_seq:
            self._shown_seq, frame = ready[0], ready[1]
            if frame.size != (cw, ch):
                frame = frame.resize((cw, ch), PILImage.BILINEAR)
            # reuse the same picture object (faster than making a new one every frame)
            if self._orb_img is not None and getattr(self, "_photo_size", None) == frame.size:
                self._orb_img.paste(frame)
            else:
                self._orb_img = ImageTk.PhotoImage(frame)
                self._photo_size = frame.size
            if self._img_item is None:
                self._img_item = c.create_image(0, 0, image=self._orb_img, anchor="nw")
                c.tag_lower(self._img_item)
            else:
                c.itemconfig(self._img_item, image=self._orb_img)
        sx, sy = self._sx, self._sy
        self._ui_ready = bang >= 1

        ui_in = bang >= 0.85 and not closing and zp == 0     # labels appear once the galaxy has formed
        if closing and now - self._closing > 1.75:
            self._quit = True
            self.root.destroy()
            return 1000
        song = self.dj.now if dj else None
        boot_txt = (int(boot * 60), int(now * 6) % 2) if (boot < 1 or now - self.boot_start < BOOT_SECONDS + 1.5) else None
        hud_sig = (cw, ch, label, ui_in, dj, id(self._galaxy), self._mem_sig, boot_txt, round(zp, 2),
                   self._zoom["k"] if self._zoom else None, self._hover[3] if self._hover else None,
                   (self._focus[0], now - self._focus[1] < 2.5) if self._focus else None,
                   (song["title"], int(song.get("progress", 0) / 1000 + (now - song.get("at", now) if song.get("playing") else 0)))
                   if song else None, self._tab)
        if hud_sig == self._hud_sig:
            return 50 if background else 16       # nothing changed: skip redrawing the labels
        self._hud_sig = hud_sig
        c.delete("hud")
        # title + status pill
        if ui_in:
            c.create_text(cw / 2, 30, text="D J   J A R V I S" if dj else "J  A  R  V  I  S", fill=accent if dj else WHITE,
                      font=("Segoe UI Light", 20), tags="hud")
        tw = max(120, len(label) * 8 + 30)
        self._rrect(c, cw / 2 - tw / 2, 50, cw / 2 + tw / 2, 74, 12, fill="#1a1830", outline=accent, tags="hud")
        c.create_text(cw / 2, 62, text=label, fill=accent if label != "ONLINE" else GREY,
                      font=("Consolas", 9, "bold"), tags="hud")

        # warp streaks while flying in/out, then the cluster's memory cards
        self._back_btn = None
        self._action_btn = None
        if zp > 0 and self._zoom and self._galaxy:
            k = self._zoom["k"]
            name, col, _, _ = CLUSTERS[k]
            hexcol = "#%02x%02x%02x" % col
            speed = math.sin(math.pi * zp)
            if speed > 0.05:
                rnd = random.Random(int(now * 20))
                for _ in range(46):
                    a = rnd.uniform(0, 2 * math.pi)
                    r0 = rnd.uniform(40, max(cw, ch) * 0.55)
                    ln = 30 + 120 * speed * rnd.random()
                    c.create_line(cw / 2 + math.cos(a) * r0, ch / 2 + math.sin(a) * r0,
                                  cw / 2 + math.cos(a) * (r0 + ln), ch / 2 + math.sin(a) * (r0 + ln),
                                  fill=rnd.choice((hexcol, WHITE, "#8f86ff")), width=1, tags="hud")
            if zp > 0.97 and self._zoom["dir"] == 1:
                facts = [n[3] for n in self._galaxy.nodes if n[4] == k]
                self._rrect(c, 18, 90, 150, 118, 12, fill="#1b1933", outline=hexcol, tags="hud")
                c.create_text(84, 104, text="←  BACK TO GALAXY", fill=WHITE, font=("Segoe UI", 8, "bold"), tags="hud")
                self._back_btn = (18, 90, 150, 118)
                self._action_btn = None
                act = "board" if k == 0 else CLUSTERS[k][3]
                if act in self.ZOOM_ACTIONS:
                    self._rrect(c, 160, 90, 340, 118, 12, fill=hexcol, outline=hexcol, tags="hud")
                    c.create_text(250, 104, text=self.ZOOM_ACTIONS[act], fill="#0a0912",
                                  font=("Segoe UI", 8, "bold"), tags="hud")
                    self._action_btn = (160, 90, 340, 118)
                c.create_text(18, 140, text=f"●  {name}", anchor="w", fill=hexcol, font=("Segoe UI", 15, "bold"), tags="hud")
                c.create_text(18, 162, text=f"{len(facts)} memor{'y' if len(facts) == 1 else 'ies'} in this cluster",
                              anchor="w", fill=GREY, font=("Segoe UI", 9), tags="hud")
                y = 182
                for fact in (facts or ["Nothing here yet. Tell Jarvis something about this and it'll appear as a star."])[:9]:
                    lines = [fact[i:i + 44] for i in range(0, min(len(fact), 132), 44)]
                    h = 18 + 16 * len(lines)
                    self._rrect(c, 18, y, 330, y + h, 10, fill="#15132b", outline="#3b3660", tags="hud")
                    c.create_oval(30, y + 12, 38, y + 20, fill=hexcol, outline="", tags="hud")
                    for j, ln in enumerate(lines):
                        c.create_text(46, y + 16 + j * 16, text=ln, anchor="w", fill=WHITE, font=("Segoe UI", 9), tags="hud")
                    y += h + 8
                    if y > ch - 120:
                        break

        # cluster label pills (click them!)
        self._pills = []
        if self._galaxy and ui_in and not self._zoom:
            for k, ((gx, gy), (name, col, _, _)) in enumerate(zip(self._galaxy.centres, CLUSTERS)):
                x, y = gx * sx, (gy - 52) * sy
                w2 = len(name) * 4 + 16
                hexcol = "#%02x%02x%02x" % col
                focused = self._focus and self._focus[0] == k and now - self._focus[1] < 2.5
                self._rrect(c, x - w2, y - 10, x + w2, y + 10, 10, fill="#14122a", tags="hud",
                            outline=hexcol if focused else "#3b3660", width=2 if focused else 1)
                c.create_text(x, y, text=name, fill=hexcol, font=("Segoe UI", 8, "bold"), tags="hud")
                self._pills.append((x - w2, y - 10, x + w2, y + 10, k))
                if focused:
                    r = 70 * sy
                    c.create_oval(gx * sx - r * 1.3, gy * sy - r, gx * sx + r * 1.3, gy * sy + r,
                                  outline=hexcol, width=1, dash=(3, 4), tags="hud")

        # stats card (bottom left)
        if ui_in:
            n_mem, n_cl = self._galaxy.counts() if (self._galaxy and ui_in) else (0, 0)
            sx0, sy1 = 16, ch - 76
            self._rrect(c, sx0, sy1 - 58, sx0 + 250, sy1, 14, fill="#141227", outline="#2e2a4f", tags="hud")
            c.create_text(sx0 + 18, sy1 - 29, text=f"{n_mem:,}", anchor="w", fill=CYAN, font=("Segoe UI", 20, "bold"), tags="hud")
            c.create_text(sx0 + 18 + len(f"{n_mem:,}") * 15 + 14, sy1 - 27, text="MEMORIES", anchor="w", fill=WHITE,
                          font=("Segoe UI", 9, "bold"), tags="hud")
            c.create_text(sx0 + 150, sy1 - 29, text=str(n_cl), anchor="w", fill="#3fd8ff", font=("Segoe UI", 20, "bold"),
                          tags="hud")
            c.create_text(sx0 + 150 + len(str(n_cl)) * 15 + 12, sy1 - 27, text="CLUSTERS", anchor="w", fill=WHITE,
                          font=("Segoe UI", 9, "bold"), tags="hud")

        # hover tooltip for a memory star
        if self._hover:
            hx, hy, col, text, k = self._hover
            hx, hy = hx * sx, hy * sy
            short = text if len(text) < 46 else text[:44] + "…"
            tw = max(len(short), len(CLUSTERS[k][0]) + 4) * 6.6 + 24
            bx = min(hx + 14, cw - tw - 8)
            self._rrect(c, bx, hy - 44, bx + tw, hy - 6, 10, fill="#1b1933", outline="#4a4480", tags="hud")
            c.create_text(bx + 12, hy - 33, text=short, anchor="w", fill=WHITE, font=("Segoe UI", 9, "bold"), tags="hud")
            c.create_text(bx + 12, hy - 17, text="● " + CLUSTERS[k][0], anchor="w",
                          fill="#%02x%02x%02x" % col, font=("Segoe UI", 8, "bold"), tags="hud")

        # DJ: now-playing card
        if dj:
            song = self.dj.now
            if song:
                self._rrect(c, 16, 16, 206, 60, 14, fill="#1d0f2e", outline=DJ_ACCENT, tags="hud")
                c.create_text(111, 30, text="♪ " + song["title"][:24], fill=WHITE, font=("Segoe UI", 10, "bold"), tags="hud")
                c.create_text(111, 46, text=song["artist"][:28], fill=DJ_BLUE, font=("Segoe UI", 9), tags="hud")
                if song.get("duration"):
                    prog = song["progress"] + ((now - song.get("at", now)) * 1000 if song.get("playing") else 0)
                    frac = max(0.0, min(1.0, prog / max(1, song["duration"])))
                    c.create_rectangle(31, 55, 191, 57, fill=DJ_DIM, outline="", tags="hud")
                    c.create_rectangle(31, 55, 31 + 160 * frac, 57, fill=DJ_ACCENT, outline="", tags="hud")

        # boot text, typed out line by line (top left)
        if boot < 1 or now - self.boot_start < BOOT_SECONDS + 1.5:
            lines = [txt for start, txt in BOOT_LINES if boot >= start]
            for k, txt in enumerate(lines[-4:]):
                last = k == len(lines[-4:]) - 1
                if last and boot < 1:
                    start = [st for st, tx in BOOT_LINES if tx == txt][0]
                    shown = int(len(txt) * min(1, (boot - start) / 0.1))
                    txt = txt[:shown] + ("_" if int(now * 6) % 2 else "")
                c.create_text(18, 22 + k * 14, text="> " + txt, anchor="w",
                              fill=accent if last else GREY, font=("Consolas", 9), tags="hud")

        # keep the command bar floating at the bottom
        c.coords(self._cmd_item, cw / 2, ch - 18)
        c.itemconfig(self._cmd_item, width=max(300, cw - 32), height=50)
        c.tag_raise("hud")
        return 50 if background else 16

    # ---------- chat ----------
    def _log(self, who, text):
        self.log.configure(state="normal")
        if who == "system":
            self.log.insert("end", text + "\n\n", "system")
        else:
            tag = "jarvis_name" if who == "jarvis" else "you_name"
            self.log.insert("end", ("JARVIS  " if who == "jarvis" else "YOU  "), tag)
            self.log.insert("end", text + "\n\n")
        self.log.configure(state="disabled")
        self.log.see("end")

    def jarvis_shows(self, text):
        """Put Jarvis's words in the chat (and phone) WITHOUT speaking them (they were already spoken)."""
        if not text:
            return
        cap = self._capture
        if cap is not None:
            cap.append(text)
        self.ui_q.put(("jarvis", text))

    def jarvis_says(self, text):
        """Safe to call from any thread."""
        if not text:
            return
        cap = self._capture
        if cap is not None:
            cap.append(text)
        self.ui_q.put(("jarvis", text))
        self.voice.say(text)

    def _pump(self):
        while not self.ui_q.empty():
            kind, text = self.ui_q.get()
            if kind == "quit":
                self._shutdown()
            elif kind == "thinking":
                self.thinking = text == "on"
            elif kind == "studio":
                self._open_video_studio(text)
            elif kind == "board":
                self._show_tab("board")
            elif kind == "board_refresh":
                self._board_refresh()
            elif kind == "trimmer":
                self._open_trimmer()
            elif kind == "clips":
                self._open_clips()
            elif kind == "phone":
                self._open_phone()
            elif kind == "open_updates":
                self._open_updates()
            elif kind == "voice_test":
                cb = getattr(self, "_voice_test_cb", None)
                if cb:
                    try:
                        cb(text)
                    except Exception:
                        pass
            elif kind == "custom_voice":
                self._open_custom_voice()
            elif kind == "free_ai":
                self._open_free_ai()
            elif kind == "settings":
                self._open_settings()
            elif kind == "update_badge":
                try:
                    self.version_lbl.config(text=f"⬆ {jx.ver_text(text)} ready  ·  Version {VERSION_SHORT}", fg=GOLD)
                except Exception:
                    pass
            elif kind == "assets":
                self._show_assets(text)
            elif kind == "mic":
                if (text == "on") != bool(self.listening):
                    self._toggle_mic()
            elif kind == "video_settings":
                self._open_video_settings(self.root)
            elif kind in ("vstatus", "video_done", "video_fail"):
                self._studio_update(kind, text)
            elif kind == "dj":
                if text == "on" and not self.dj.active:
                    self.dj.start()
                self._set_theme("dj" if text == "on" else "gold")
            elif kind == "code":
                self._show_code(text)
            elif kind == "hide":
                self.root.iconify()
            elif kind == "show":
                self.root.deiconify()
            elif kind == "micoff":
                self.listening = False
                self.mic_btn.config(text="🎤", bg=CYAN_DIM, fg=WHITE)
                self._log("system", text)
            elif kind == "refresh":
                pass
            else:
                self._log(kind, text)
        self.root.after(50, self._pump)

    def _send(self):
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._log("you", text)
        self._run_command(text)

    def _run_command(self, text):
        def work():
            if not self.brain.handle(text):
                self.ui_q.put(("quit", ""))
        threading.Thread(target=work, daemon=True).start()

    def _shutdown(self):
        if self._closing is not None:
            return
        if self.voice.busy() and time.time() < getattr(self, "_talk_deadline", float("inf")):
            if not hasattr(self, "_talk_deadline"):
                self._talk_deadline = time.time() + 8          # let him finish talking (up to 8 seconds)
            self.root.after(250, self._shutdown)
            return
        if self._tab != "galaxy":
            self._show_tab("galaxy")
        self._zoom = None
        self._closing = time.time()                 # starts the reverse Big Bang
        try:
            if self.recorder.recording:
                self.recorder.stop()
            self.remote.stop()
        except Exception:
            pass
        if IS_WINDOWS and Orb:
            try:
                import tempfile
                import winsound
                pth = os.path.join(tempfile.gettempdir(), "jarvis_shutdown_v1.wav")
                if not os.path.exists(pth):
                    make_shutdown_sound(pth)
                winsound.PlaySound(pth, winsound.SND_FILENAME | winsound.SND_ASYNC)
            except Exception:
                pass
        if not (Orb and Galaxy):
            self.root.after(300, self.root.destroy)

    # ---------- buttons ----------
    def _toggle_mute(self):
        self.voice.enabled = not self.voice.enabled
        if not self.voice.enabled:
            self.voice.stop()
        self.mute_btn.config(text="🔊  VOICE: ON" if self.voice.enabled else "🔇  VOICE: OFF")

    def _mic_button(self):
        """Press = talk now (no "Jarvis" needed). Press again while it's waiting = mic off."""
        if not self.listening:
            self._toggle_mic(now=True)
        elif time.time() < getattr(self, "_listen_now_until", 0):
            self._listen_now_until = 0
            self._toggle_mic()
        else:
            self._listen_now_until = time.time() + 10
            self._log("system", "🎤 Listening, talk now. (Press the mic again to turn it off.)")

    def _toggle_mic(self, now=False):
        if not self.listening:
            if not sr:
                self._log("system", "Voice needs SpeechRecognition + pyaudio. Run SETUP JARVIS again.")
                return
            if self._mic_thread and self._mic_thread.is_alive():
                self._log("system", "Mic is still turning off, try again in a second.")
                return
            try:
                with sr.Microphone():
                    pass
            except Exception:
                self._log("system", "I can't find a working microphone.")
                return
            self.listening = True
            self._listen_now_until = time.time() + 10 if now else 0   # pressed the mic: no need to say "Jarvis"
            self.mic_btn.config(text="🎤  LISTENING", bg=ORANGE, fg=BG)
            self._log("system", 'Mic on. Talk now, or any time say "Jarvis" and then your command.' if now else
                      'Mic on. Say "Jarvis" and then your command, or press 🎤 and just talk.')
            self._mic_thread = threading.Thread(target=self._listen_loop, daemon=True)
            self._mic_thread.start()
        else:
            self.listening = False
            self.mic_btn.config(text="🎤", bg=CYAN_DIM, fg=WHITE)
            self._log("system", "Mic off.")

    def _listen_loop(self):
        try:
            self._listen()
        except Exception:
            self.hearing = False
            self.ui_q.put(("micoff", "The microphone stopped working, so I turned it off."))

    # Google often writes "Jarvis" as one of these, so they all count as the wake word
    WAKE = r"\b(?:jarvis|jarvas|jarves|jervis|jarviss|jarviz|jarvish|javis|charvis|garvis|travis|jar vis|jarvis's)\b"

    def _listen(self):
        rec = sr.Recognizer()
        rec.pause_threshold = 0.9
        misses, net_fail, hinted = 0, 0, False
        with sr.Microphone() as source:
            rec.adjust_for_ambient_noise(source, duration=0.7)
            while self.listening:
                if self.voice.busy():           # don't hear himself talking
                    time.sleep(0.2)
                    continue
                try:
                    self.hearing = True
                    audio = rec.listen(source, timeout=4, phrase_time_limit=8)
                except sr.WaitTimeoutError:
                    continue
                finally:
                    self.hearing = False
                try:
                    heard = rec.recognize_google(audio).lower()
                    net_fail = 0
                except sr.UnknownValueError:
                    continue                                  # just noise
                except sr.RequestError as e:
                    net_fail += 1
                    if net_fail == 2:
                        self.ui_q.put(("system", "🎤 I can hear sound, but Google's speech service isn't answering "
                                                 f"({str(e)[:80]}). Check the internet; typing still works."))
                    time.sleep(1)
                    continue
                except Exception:
                    continue
                heard = re.sub(self.WAKE, "jarvis", heard)
                waiting = self.brain.pending and time.time() - self.brain.pending[1] < 40
                now_mode = time.time() < getattr(self, "_listen_now_until", 0)
                if (re.search(r"\bjarvis\b", heard) or waiting or now_mode) and self.listening:
                    self._listen_now_until = 0
                    misses = 0
                    self._heard_by_voice = True
                    self.ui_q.put(("you", heard))
                    try:
                        if not self.brain.handle(heard):
                            self.ui_q.put(("quit", ""))
                            return
                    finally:
                        self._heard_by_voice = False
                elif self.listening:
                    misses += 1
                    if misses >= 2 and not hinted:            # it hears you, you just didn't say the wake word
                        hinted = True
                        self.ui_q.put(("system", f'🎤 I heard "{heard[:60]}", but I only answer when you start with '
                                                 '"Jarvis". Or press the mic button and talk right away.'))

    def run(self):
        self.root.mainloop()


def _selftest_reach():
    import urllib.error
    import urllib.request
    try:
        urllib.request.urlopen("https://generativelanguage.googleapis.com/v1beta/openai/models", timeout=20)
    except urllib.error.HTTPError:
        return True          # Google answered (it says 'no key'), so the secure connection works
    return True


def selftest(out_path):
    """Run by the GitHub build robot on the finished Jarvis.exe: checks every part loads inside the exe."""
    report, ok = {}, True
    checks = {
        "mp3 decoder (miniaudio)": lambda: __import__("miniaudio").decode(
            open(resource("selftest.mp3"), "rb").read(), nchannels=1, sample_rate=24000).samples[:1],
        "neural voice (edge_tts)": lambda: __import__("edge_tts").Communicate,
        "custom voices": lambda: __import__("jarvis_voice").decode_audio(("pcm", b"\0\0" * 10)),
        "free AI brain": lambda: __import__("jarvis_free_ai").FreeAI("ollama", model="qwen3:4b").label,
        "web certificates (certifi)": lambda: open(__import__("certifi").where()).read(100),
        "reach Google Gemini over HTTPS": _selftest_reach,
        "start other programs": lambda: subprocess.run(["cmd", "/c", "exit 0"], timeout=30,
                                                       creationflags=0x08000000).returncode == 0 or 1 / 0,
        "AI brain (anthropic)": lambda: __import__("anthropic").Anthropic,
        "galaxy (numpy + Pillow)": lambda: __import__("jarvis_galaxy").Galaxy(320, 240).frame(0.03),
        "core (orb)": lambda: __import__("jarvis_orb").Orb(120).frame(0.03),
        "window pictures (PIL.ImageTk)": lambda: __import__("PIL.ImageTk"),
        "phone QR code (qrcode)": lambda: __import__("qrcode").make("x"),
        "PC stats (psutil)": lambda: __import__("psutil").cpu_percent(),
        "voice input (speech_recognition + pyaudio)": lambda: (__import__("speech_recognition"), __import__("pyaudio")),
        "Windows voice (win32com)": lambda: __import__("win32com.client"),
        "video maker (fal_client)": lambda: __import__("fal_client"),
        "screen recorder (imageio_ffmpeg)": lambda: __import__("imageio_ffmpeg").get_ffmpeg_exe(),
    }
    for name, fn in checks.items():
        try:
            fn()
            report[name] = "ok"
        except Exception as e:
            report[name] = f"FAILED: {type(e).__name__}: {e}"
            ok = False
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"version": VERSION, "ok": ok, "checks": report}, f, indent=2)
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    JarvisApp().run()
