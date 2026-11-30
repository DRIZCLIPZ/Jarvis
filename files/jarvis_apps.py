"""
Lets Jarvis find, open and close the apps installed on your PC.
Uses the same list as the Windows Start menu, so anything you can find
there (Discord, Steam, Spotify, Chrome, Minecraft...) Jarvis can open.
"""

import difflib
import json
import os
import platform
import re
import subprocess
import threading

IS_WINDOWS = platform.system() == "Windows"
NO_WINDOW = 0x08000000 if IS_WINDOWS else 0          # don't flash black console windows

SKIP_WORDS = ("uninstall", "readme", "read me", "help", "documentation", "website",
              "release notes", "license", "manual", "support", "repair")

# what people say -> what the app is really called
NICKNAMES = {
    "chrome": "google chrome", "edge": "microsoft edge", "word": "word",
    "vs code": "visual studio code", "vscode": "visual studio code",
    "file explorer": "file explorer", "explorer": "file explorer",
    "store": "microsoft store", "xbox": "xbox", "obs": "obs studio",
    "roblox": "roblox player",
}

# never close these: they keep Windows (and Jarvis) running
PROTECTED = {"explorer.exe", "svchost.exe", "csrss.exe", "winlogon.exe", "system", "dwm.exe",
             "lsass.exe", "services.exe", "smss.exe", "wininit.exe", "jarvis.exe",
             "python.exe", "pythonw.exe", "taskmgr.exe", "sihost.exe", "fontdrvhost.exe",
             "runtimebroker.exe", "searchhost.exe", "startmenuexperiencehost.exe"}

FOLDERS = {
    "downloads": "Downloads", "download": "Downloads", "documents": "Documents",
    "desktop": "Desktop", "pictures": "Pictures", "photos": "Pictures",
    "music": "Music", "videos": "Videos",
}


class AppFinder:
    def __init__(self):
        self.apps = {}               # lowercase name -> (display name, AppID)
        self.ready = threading.Event()
        threading.Thread(target=self.refresh, daemon=True).start()

    # ---------- build the list ----------
    def refresh(self):
        self.ready.clear()
        apps = {}
        if IS_WINDOWS:
            try:
                out = subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                     "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=25, creationflags=NO_WINDOW).stdout
                data = json.loads(out or "[]")
                if isinstance(data, dict):
                    data = [data]
                for item in data:
                    name = (item.get("Name") or "").strip()
                    if name and not any(w in name.lower() for w in SKIP_WORDS):
                        apps[name.lower()] = (name, item.get("AppID"))
            except Exception:
                pass
        self.apps = apps
        self.ready.set()
        return len(apps)

    # ---------- find the best match ----------
    def find(self, spoken):
        self.ready.wait(timeout=10)
        want = spoken.lower().strip()
        want = NICKNAMES.get(want, want)
        names = list(self.apps)
        if not names:
            return None
        if want in self.apps:
            return self.apps[want]
        starts = [n for n in names if n.startswith(want)]
        if starts:
            return self.apps[min(starts, key=len)]
        words = [n for n in names if re.search(r"\b" + re.escape(want) + r"\b", n)]
        if words:
            return self.apps[min(words, key=len)]
        close = difflib.get_close_matches(want, names, n=1, cutoff=0.72)
        if close:
            return self.apps[close[0]]
        return None

    # ---------- do things ----------
    @staticmethod
    def launch(app_id):
        try:
            subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app_id],
                             creationflags=NO_WINDOW)
            return True
        except Exception:
            return False

    @staticmethod
    def open_folder(word):
        word = word.replace(" folder", "").strip()
        sub = FOLDERS.get(word)
        if not sub:
            return False
        path = os.path.join(os.path.expanduser("~"), sub)
        if not os.path.isdir(path):                      # OneDrive moves these sometimes
            alt = os.path.join(os.path.expanduser("~"), "OneDrive", sub)
            path = alt if os.path.isdir(alt) else path
        try:
            os.startfile(path)
            return True
        except Exception:
            return False

    @staticmethod
    def close(spoken):
        """Politely ask a running app to close (like clicking the X). Returns its name or None."""
        if not IS_WINDOWS:
            return None
        raw = spoken.lower().strip()
        nick = NICKNAMES.get(raw, raw)
        wants = {w.replace(" ", "") for w in (raw, nick, nick.split()[-1]) if len(w.replace(" ", "")) >= 3}
        if not wants:
            return None
        try:
            out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True,
                                 text=True, timeout=10, creationflags=NO_WINDOW).stdout
        except Exception:
            return None
        procs = {line.split('","')[0].strip('"') for line in out.splitlines() if line}
        hit = [p for p in procs if p.lower() not in PROTECTED
               and any(w in p.lower().replace(" ", "") for w in wants)]
        if not hit:
            return None
        exe = min(hit, key=len)
        subprocess.run(["taskkill", "/IM", exe], capture_output=True, creationflags=NO_WINDOW)
        return exe[:-4] if exe.lower().endswith(".exe") else exe


def parse_open(cmd):
    """'can you open up discord for me' -> 'discord'"""
    m = re.match(r"(?:open|launch|start|run)\s+(?:up\s+)?(?:the\s+|my\s+)?(.+)", cmd)
    if not m:
        return None
    name = m.group(1)
    name = re.sub(r"\b(app|application|program|please|for me|now)\b", "", name)
    return re.sub(r"\s+", " ", name).strip(" .?!") or None


def parse_close(cmd):
    m = re.match(r"(?:close|quit|exit|kill)\s+(?:out of\s+)?(?:the\s+|my\s+)?(.+)", cmd)
    if not m:
        return None
    name = re.sub(r"\b(app|application|program|please|for me|now)\b", "", m.group(1))
    return re.sub(r"\s+", " ", name).strip(" .?!") or None
