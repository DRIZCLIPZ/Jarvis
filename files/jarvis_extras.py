"""
Jarvis extras: reminders & alarms, project board, clipboard history, Roblox Studio co-pilot,
weather + daily briefing, phone remote, screen recorder, update finder, and AI game-asset maker.
Everything here runs quietly in the background and talks to the app through callbacks.
"""

import datetime
import glob
import json
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
HOME = os.path.expanduser("~")


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception:
        pass


def _user_dir(name):
    for p in (os.path.join(HOME, name), os.path.join(HOME, "OneDrive", name)):
        if os.path.isdir(p):
            return p
    return HOME


# =====================================================================
# 1. REMINDERS & ALARMS
# =====================================================================
NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty five": 45,
             "half an": 0.5, "a couple of": 2, "a few": 3}


def _num(s):
    s = s.strip().lower()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    return NUM_WORDS.get(s)


def parse_reminder(text, now=None):
    """'remind me at 7 to publish my update' -> (when, what, kind). See jarvis_reminders for the rules."""
    from jarvis_reminders import parse_reminder as _parse
    r = _parse(text, now)
    if r and r[2] == "alarm":
        return r[0], "Alarm", "alarm"
    return r


class Reminders:
    def __init__(self, folder, on_due):
        self.file = os.path.join(folder, "reminders.json")
        def ok(i):
            try:
                return isinstance(i, dict) and isinstance(i.get("text"), str) and \
                    bool(datetime.datetime.fromisoformat(i["when"]))
            except Exception:
                return False
        items = _load(self.file, [])
        self.items = [i for i in (items if isinstance(items, list) else []) if ok(i)]
        for i in self.items:
            i.setdefault("kind", "reminder")
        self.on_due = on_due
        self.lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True).start()

    def add(self, when, text, kind="reminder"):
        with self.lock:
            self.items.append({"when": when.isoformat(timespec="seconds"), "text": text, "kind": kind})
            self.items.sort(key=lambda x: x["when"])
            _save(self.file, self.items)

    def upcoming(self):
        return [(datetime.datetime.fromisoformat(i["when"]), i["text"], i["kind"]) for i in self.items]

    def cancel(self, words=""):
        with self.lock:
            before = len(self.items)
            if words in ("", "all", "everything"):
                self.items = []
            else:
                self.items = [i for i in self.items if words.lower() not in i["text"].lower()]
            _save(self.file, self.items)
            return before - len(self.items)

    def _loop(self):
        while True:
            time.sleep(5)
            now = datetime.datetime.now()
            due = []
            with self.lock:
                keep = []
                for i in self.items:
                    try:
                        (due if datetime.datetime.fromisoformat(i["when"]) <= now else keep).append(i)
                    except Exception:
                        pass
                if due:
                    self.items = keep
                    _save(self.file, self.items)
            for i in due:
                try:
                    late = (now - datetime.datetime.fromisoformat(i["when"])).total_seconds()
                    # came due while Jarvis was closed: mention it calmly instead of ringing
                    kind = i.get("kind", "reminder")
                    self.on_due(i["text"], ("missed_alarm" if kind == "alarm" else "missed") if late > 600 else kind)
                except Exception:
                    pass


def say_time(dt, now=None):
    now = now or datetime.datetime.now()
    hm = dt.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
    if dt.date() == now.date():
        return f"at {hm}"
    if dt.date() == now.date() + datetime.timedelta(days=1):
        return f"tomorrow at {hm}"
    return dt.strftime("on %A at ") + hm


# =====================================================================
# 2. PROJECT BOARD (to-do / ideas / bugs)
# =====================================================================
BOARD_LISTS = ("todo", "ideas", "bugs")


class Board:
    def __init__(self, folder):
        self.file = os.path.join(folder, "board.json")
        data = _load(self.file, {})
        data = data if isinstance(data, dict) else {}
        self.data = {k: [i for i in (data.get(k) if isinstance(data.get(k), list) else [])
                         if isinstance(i, dict) and isinstance(i.get("text"), str)] for k in BOARD_LISTS}
        for items in self.data.values():
            for i in items:
                i["done"] = bool(i.get("done", False))
        self.lock = threading.Lock()

    def add(self, lst, text):
        lst = lst if lst in BOARD_LISTS else "todo"
        text = text.strip().rstrip(".")
        if not text:
            return False
        with self.lock:
            if any(i["text"].lower() == text.lower() for i in self.data[lst]):
                return False
            self.data[lst].append({"text": text[:1].upper() + text[1:], "done": False,
                                   "date": datetime.date.today().isoformat()})
            _save(self.file, self.data)
        return True

    def find(self, words, lst=None):
        """Finds an item by a few of its words: 'the shop button' matches 'Shop button doesn't work'."""
        words = re.sub(r"^(?:the|my|a|an|that)\s+", "", words.lower().strip(" ."))
        lists = [lst] if lst else BOARD_LISTS
        for name in lists:                                  # 1. exact phrase inside an item
            for i, item in enumerate(self.data[name]):
                if words and words in item["text"].lower() and not item.get("done"):
                    return name, i
        keys = [w for w in re.findall(r"[a-z0-9']+", words) if len(w) > 2 and w not in ("the", "and", "for", "with")]
        best, score = None, 0
        for name in lists:                                  # 2. most matching keywords
            for i, item in enumerate(self.data[name]):
                text = item["text"].lower()
                sc = sum(1 for k in keys if k in text) - (0.5 if item.get("done") else 0)
                if sc > score:
                    best, score = (name, i), sc
        return best if keys and score >= max(1, len(keys) * 0.5) else None

    def set_done(self, lst, i, done=True):
        with self.lock:
            self.data[lst][i]["done"] = done
            _save(self.file, self.data)

    def remove(self, lst, i):
        with self.lock:
            self.data[lst].pop(i)
            _save(self.file, self.data)

    def clear_done(self):
        with self.lock:
            n = 0
            for k in BOARD_LISTS:
                before = len(self.data[k])
                self.data[k] = [i for i in self.data[k] if not i["done"]]
                n += before - len(self.data[k])
            _save(self.file, self.data)
            return n

    def open_items(self, lst):
        return [i["text"] for i in self.data[lst] if not i["done"]]


IDEAS = [
    "Golden Shoe event: a limited golden sneaker drops in a random spot every hour",
    "Pets that follow you and give a cash boost, like a shoe-shaped puppy",
    "Rebirth system: reset your empire for a permanent money multiplier",
    "Trading so players can swap rare shoes with each other",
    "Daily login rewards that get bigger each day in a row",
    "A sneaker designer where players paint their own shoe and sell it",
    "Leaderboard for richest shoe empire on the server",
    "Weather events: rain makes rain boots sell for double",
    "Shoe factory upgrades: conveyor belts, robots, and a mega factory",
    "Codes system for free cash, posted on your game's social media",
    "Mini obby where you parkour to reach a secret shoe store",
    "Customer NPCs with funny reactions when they buy your shoes",
    "Seasonal shoe collections: winter boots, summer sandals, spooky sneakers",
    "VIP game pass with an exclusive gold shop and 2x cash",
    "A boss fight against the evil Sock Monster",
]


# =====================================================================
# 3. CLIPBOARD HISTORY (this session only, never saved to disk)
# =====================================================================
class ClipboardHistory:
    def __init__(self, get_clipboard, size=60):
        self.get = get_clipboard
        self.items = deque(maxlen=size)     # (time, text)
        self.enabled = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        last = None
        while True:
            time.sleep(1.0)
            if not self.enabled:
                continue
            try:
                txt = self.get() or ""
            except Exception:
                continue
            if txt and txt != last:
                last = txt
                self.items.append((time.time(), txt[:20000]))

    def ago(self, minutes):
        target = time.time() - minutes * 60
        best = None
        for t, txt in self.items:
            if t <= target + 30:
                best = (t, txt)
        return best or (self.items[0] if self.items else None)

    def recent(self, n=20):
        return list(self.items)[-n:][::-1]


# =====================================================================
# 4. ROBLOX STUDIO CO-PILOT (watches Studio's log for script errors)
# =====================================================================
ERROR_TIPS = [
    (r"attempt to index nil", "Something you used doesn't exist yet. Use WaitForChild, or check the name is spelled right."),
    (r"is not a valid member of", "That child or property doesn't exist. Check spelling and capital letters, or use WaitForChild."),
    (r"Infinite yield possible", "A WaitForChild is waiting for something that never appears. Check the name and where it lives."),
    (r"attempt to perform arithmetic", "You're doing maths with something that isn't a number, often a nil value or a string."),
    (r"attempt to call a nil value", "You're calling a function that doesn't exist. Check the spelling, or that the module returns it."),
    (r"attempt to concatenate", "You're joining text with something that isn't text. Wrap it in tostring()."),
    (r"Expected .* got|Expected '", "There's a typo in the code, often a missing 'end', bracket, or 'then'."),
    (r"DataStore", "DataStore calls can fail. Wrap them in pcall, and turn on API access in Game Settings to test in Studio."),
    (r"HTTP 403|Studio access to APIs", "Turn on 'Enable Studio Access to API Services' in Game Settings, then Security."),
    (r"Players\.\w+\.PlayerGui", "Your GUI script is looking for something before it loaded. Use WaitForChild."),
]
ERR_LINE = re.compile(r"(?:\b[\w\s]+\.[\w.]+:\d+:|Infinite yield possible|attempt to |is not a valid member|"
                      r"Script '.*', Line \d+|Expected )", re.I)
NOISE = re.compile(r"(?:Settings|AppSettings|CrashReporter|WatcherThread|RobloxGitHash|Studio Version|"
                   r"BaseUrl|Plugin|HttpService|Font|SQUIRREL|UpdateNotifier|CoreGui|CorePackages|"
                   r"BuiltInPlugins|RobloxGui|TeamCreate|AvatarEditor|WebView|StarterScript)", re.I)


def explain_error(err):
    for pat, tip in ERROR_TIPS:
        if re.search(pat, err, re.I):
            return tip
    return "Check the script and line number in the error, sir."


class StudioWatcher:
    def __init__(self, on_error, logs_dir=None):
        self.on_error = on_error
        self.logs_dir = logs_dir or os.path.join(os.environ.get("LOCALAPPDATA", HOME), "Roblox", "logs")
        self.enabled = True
        self.recent = deque(maxlen=20)
        self._file, self._pos = None, 0
        self._seen = {}
        threading.Thread(target=self._loop, daemon=True).start()

    def _newest_log(self):
        try:
            logs = glob.glob(os.path.join(self.logs_dir, "*.log"))
        except Exception:
            return None
        studio = [p for p in logs if "studio" in os.path.basename(p).lower()] or logs
        if not studio:
            return None
        newest = max(studio, key=os.path.getmtime)
        return newest if time.time() - os.path.getmtime(newest) < 6 * 3600 else None

    def _loop(self):
        while True:
            time.sleep(2)
            if not self.enabled:
                continue
            try:
                self._check()
            except Exception:
                pass

    def _check(self):
        path = self._newest_log()
        if not path:
            return
        if path != self._file:
            self._file, self._pos = path, os.path.getsize(path)      # only watch new lines
            return
        size = os.path.getsize(path)
        if size < self._pos:
            self._pos = 0
        if size == self._pos:
            return
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            f.seek(self._pos)
            chunk = f.read(200000)
            self._pos = f.tell()
        for line in chunk.splitlines():
            if not any(t in line for t in ("[FLog::Output]", "[FLog::Error]", "[FLog::Warning]", "[DFLog::")):
                continue
            msg = re.split(r"\[(?:D?FLog)::\w+\]\s*", line, maxsplit=1)[-1].strip()
            if not msg or NOISE.search(msg) or not ERR_LINE.search(msg):
                continue
            key = re.sub(r"\d+", "#", msg)[:160]
            if time.time() - self._seen.get(key, 0) < 30:
                continue
            self._seen[key] = time.time()
            self.recent.append(msg)
            self.on_error(msg)


# =====================================================================
# 5. WEATHER + DAILY BRIEFING  (Open-Meteo: free, no key)
# =====================================================================
WMO = {0: "clear skies", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
       80: "rain showers", 81: "rain showers", 82: "heavy showers", 85: "snow showers", 86: "heavy snow showers",
       95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}


def _get_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": "Jarvis-Assistant"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def find_city(name):
    data = _get_json("https://geocoding-api.open-meteo.com/v1/search?" +
                     urllib.parse.urlencode({"name": name, "count": 1, "language": "en", "format": "json"}))
    res = (data.get("results") or [None])[0]
    if not res:
        return None
    return {"name": res["name"], "lat": res["latitude"], "lon": res["longitude"],
            "country": res.get("country_code", ""), "region": res.get("admin1", "")}


def weather_report(city):
    us = city.get("country") in ("US", "LR", "MM")
    data = _get_json("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": city["lat"], "longitude": city["lon"], "current": "temperature_2m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "temperature_unit": "fahrenheit" if us else "celsius", "timezone": "auto", "forecast_days": 1}))
    cur, day = data.get("current", {}), data.get("daily", {})
    unit = "degrees"
    temp = round(cur.get("temperature_2m", 0))
    hi, lo = round(day["temperature_2m_max"][0]), round(day["temperature_2m_min"][0])
    rain = (day.get("precipitation_probability_max") or [0])[0] or 0
    words = WMO.get(cur.get("weather_code", 0), "mixed weather")
    s = f"It's {temp} {unit} and {words} in {city['name']}, with a high of {hi} and a low of {lo}."
    if rain >= 50:
        s += f" There's a {rain} percent chance of rain, so grab a jacket."
    return s


# =====================================================================
# 6. PHONE REMOTE (control Jarvis from your phone on the same Wi-Fi)
# =====================================================================
PHONE_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>Jarvis Remote</title><style>
body{margin:0;font-family:system-ui,Segoe UI,sans-serif;color:#ebe8fa;
background:radial-gradient(ellipse at 50% 30%,#3b1a6b 0%,#14122a 45%,#07060d 100%);min-height:100vh;display:flex;flex-direction:column}
h1{margin:18px 0 2px;text-align:center;font-weight:300;letter-spacing:8px;color:#fff}
.sub{text-align:center;color:#a78bfa;font-size:13px;margin-bottom:10px}
#log{flex:1;overflow-y:auto;padding:10px 14px}
.m{margin:8px 0;padding:10px 12px;border-radius:14px;max-width:85%;line-height:1.35;font-size:15px}
.j{background:#1c1a33;border:1px solid #3b3660}.y{background:#2a2645;margin-left:auto;text-align:right}
.n{color:#a78bfa;font-weight:700;font-size:12px;display:block;margin-bottom:2px}
form{display:flex;gap:8px;padding:10px;background:#100f19;border-top:1px solid #2e2a4f}
input{flex:1;padding:14px;border-radius:12px;border:1px solid #3b3660;background:#1c1a2e;color:#fff;font-size:16px}
button{padding:0 16px;border-radius:12px;border:0;background:#a78bfa;color:#120f22;font-weight:700;font-size:16px}
#mic{background:#2a2645;color:#fff}.chips{display:flex;gap:6px;overflow-x:auto;padding:0 10px 8px}
.chip{white-space:nowrap;background:#1c1a33;border:1px solid #3b3660;border-radius:20px;padding:8px 12px;font-size:13px}
#pin{display:none;padding:30px;text-align:center}</style></head><body>
<h1>JARVIS</h1><div class="sub">📱 Phone remote</div>
<div id="pin"><p>Enter the PIN shown in Jarvis's settings</p><input id="p" inputmode="numeric" maxlength="6"><br><br>
<button onclick="setPin()">Connect</button></div>
<div id="log"></div>
<div class="chips"><span class="chip" onclick="send('skip this song')">⏭ Skip</span><span class="chip" onclick="send('pause the music')">⏯ Pause</span>
<span class="chip" onclick="send('volume up')">🔊 Louder</span><span class="chip" onclick="send('volume down')">🔉 Quieter</span>
<span class="chip" onclick="send('dev mode')">🎮 Dev mode</span><span class="chip" onclick="send('how is my pc')">🖥 PC status</span>
<span class="chip" onclick="send('lock my pc')">🔒 Lock PC</span></div>
<form onsubmit="event.preventDefault();send(document.getElementById('t').value)">
<button type="button" id="mic" onclick="listen()">🎤</button><input id="t" placeholder="Tell Jarvis..." autocomplete="off">
<button>➤</button></form>
<script>
let pin=(location.hash.match(/pin=(\\d+)/)||[])[1]||localStorage.getItem('jpin');
function setPin(){pin=document.getElementById('p').value;localStorage.setItem('jpin',pin);document.getElementById('pin').style.display='none';}
if(!pin){document.getElementById('pin').style.display='block'}else{localStorage.setItem('jpin',pin)}
function add(who,text){const d=document.createElement('div');d.className='m '+(who=='you'?'y':'j');
d.innerHTML=(who=='you'?'':'<span class="n">JARVIS</span>')+text.replace(/</g,'&lt;');
const l=document.getElementById('log');l.appendChild(d);l.scrollTop=l.scrollHeight}
async function send(t){if(!t)return;document.getElementById('t').value='';add('you',t);
try{const r=await fetch('/api/cmd',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({pin:pin,text:t})});
const j=await r.json();if(j.error){add('j',j.error);if(r.status==403){document.getElementById('pin').style.display='block'}}
(j.replies||[]).forEach(x=>add('j',x));if(!(j.replies||[]).length&&!j.error)add('j','Done, sir.')}catch(e){add('j','Can\\'t reach Jarvis. Is the PC on the same Wi-Fi?')}}
function listen(){const S=window.SpeechRecognition||window.webkitSpeechRecognition;if(!S){alert('Voice not supported in this browser');return}
const r=new S();r.lang='en-US';r.onresult=e=>send(e.results[0][0].transcript);r.start()}
</script></body></html>"""


def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _is_private(ip):
    return (ip.startswith(("10.", "192.168.", "127.")) or
            (ip.startswith("172.") and 16 <= int(ip.split(".")[1]) <= 31))


class PhoneRemote:
    PORT = 8770

    def __init__(self, run_command, pin=None):
        self.run_command = run_command          # function(text) -> list of replies
        self.pin = pin or f"{secrets.randbelow(1000000):06d}"
        self.server = None
        self.fails = {}

    @property
    def url(self):
        return f"http://{local_ip()}:{self.PORT}/#pin={self.pin}"

    def start(self):
        if self.server:
            return True
        import http.server
        remote = self

        class H(http.server.BaseHTTPRequestHandler):
            def _send(self, code, body, ctype="application/json"):
                data = body.encode() if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype + "; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if not _is_private(self.client_address[0]):
                    return self._send(403, '{"error":"Only your home network can use Jarvis."}')
                if self.path.split("?")[0] in ("/", "/index.html"):
                    return self._send(200, PHONE_PAGE, "text/html")
                self._send(404, '{"error":"not found"}')

            def do_POST(self):
                ip = self.client_address[0]
                if not _is_private(ip):
                    return self._send(403, '{"error":"Only your home network can use Jarvis."}')
                if remote.fails.get(ip, 0) >= 10:
                    return self._send(429, '{"error":"Too many wrong PINs. Restart Jarvis to try again."}')
                try:
                    n = min(int(self.headers.get("Content-Length", 0)), 4000)
                    req = json.loads(self.rfile.read(n) or b"{}")
                except Exception:
                    return self._send(400, '{"error":"bad request"}')
                if str(req.get("pin", "")) != remote.pin:
                    remote.fails[ip] = remote.fails.get(ip, 0) + 1
                    return self._send(403, '{"error":"Wrong PIN. Check Jarvis settings."}')
                text = str(req.get("text", ""))[:500].strip()
                if not text:
                    return self._send(200, '{"replies":[]}')
                try:
                    replies = remote.run_command(text)
                except Exception:
                    replies = ["Something went wrong, sir."]
                self._send(200, json.dumps({"replies": replies}))

            def log_message(self, *a):
                pass

        try:
            self.server = http.server.ThreadingHTTPServer(("0.0.0.0", self.PORT), H)
        except OSError:
            self.server = None
            return False
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return True

    def stop(self):
        if self.server:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass
            self.server = None


def qr_image(text, size=220):
    """QR code picture for the phone link (needs the 'qrcode' package)."""
    import qrcode
    q = qrcode.QRCode(border=2, box_size=8)
    q.add_data(text)
    q.make(fit=True)
    img = q.make_image(fill_color="#120f22", back_color="#ebe8fa").convert("RGB")
    return img.resize((size, size))


# =====================================================================
# 7. SCREEN RECORDER (ffmpeg, video only)
# =====================================================================
def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def clip_seconds(path):
    try:
        import imageio_ffmpeg
        frames, secs = imageio_ffmpeg.count_frames_and_secs(path)
        return secs
    except Exception:
        return 0


class Recorder:
    def __init__(self):
        self.proc = None
        self.path = None
        self.started = 0
        self.last = None

    @property
    def recording(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        if self.recording:
            return None
        folder = os.path.join(_user_dir("Videos"), "Jarvis Recordings")
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, datetime.datetime.now().strftime("recording_%Y%m%d_%H%M%S.mp4"))
        cmd = [ffmpeg_exe(), "-y", "-f", "gdigrab", "-framerate", "30", "-draw_mouse", "1", "-i", "desktop",
               "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "23", "-pix_fmt", "yuv420p", self.path]
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        except Exception:
            self.proc = None
            return None
        self.started = time.time()
        return self.path

    def stop(self):
        if not self.recording:
            return None
        try:
            self.proc.stdin.write(b"q")
            self.proc.stdin.flush()
            self.proc.wait(timeout=15)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None
        self.last = self.path
        return self.path

    @staticmethod
    def edit(src, start=None, end=None, vertical=False):
        """Trim and/or crop to 9:16 for TikTok/Shorts. Returns the new file path."""
        base, _ = os.path.splitext(src)
        out = base + ("_vertical" if vertical else "") + ("_trim" if start is not None or end is not None else "") + ".mp4"
        cmd = [ffmpeg_exe(), "-y"]
        if start:
            cmd += ["-ss", f"{max(0, start):.2f}"]
        cmd += ["-i", src]
        if end is not None:
            cmd += ["-t", f"{max(0.5, end - (start or 0)):.2f}"]
        if vertical:
            cmd += ["-vf", "crop=trunc(ih*9/16/2)*2:ih,scale=1080:1920"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", out]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW,
                       timeout=900)
        return out if os.path.exists(out) else None


# =====================================================================
# 8. UPDATES
#    a) online: the newest GitHub release of your Jarvis repo (one click, no downloading by hand)
#    b) offline: a newer JarvisSetup*.zip sitting in Downloads
# =====================================================================
def _ver(s):
    try:
        return tuple(int(x) for x in re.findall(r"\d+", str(s))[:3])
    except Exception:
        return (0,)


def ver_text(v):
    """(1, 2, 0) / '1.2.0' -> 'Version 1.2' ; (1, 2, 3) -> 'Version 1.2.3'"""
    t = _ver(v) if not isinstance(v, tuple) else v
    t = list(t) + [0] * (3 - len(t))
    return "Version " + (f"{t[0]}.{t[1]}" if t[2] == 0 else f"{t[0]}.{t[1]}.{t[2]}")


def parse_repo(text):
    """'https://github.com/bob/jarvis', 'github.com/bob/jarvis/releases' or 'bob/jarvis' -> 'bob/jarvis'."""
    t = (text or "").strip().split("?")[0].split("#")[0].rstrip("/")
    m = re.search(r"github\.com[/:]([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})", t) or \
        re.fullmatch(r"([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})", t)
    if not m:
        return None
    repo = m.group(2)[:-4] if m.group(2).lower().endswith(".git") else m.group(2)
    return f"{m.group(1)}/{repo}" if repo and repo not in (".", "..") else None


_SAFE_HOSTS = ("github.com", "api.github.com", "objects.githubusercontent.com")


def _safe_url(url):
    host = urllib.parse.urlparse(url).hostname or ""
    return url.startswith("https://") and (host in _SAFE_HOSTS or host.endswith(".githubusercontent.com"))


def check_online_update(repo, current_version, timeout=10):
    """Asks GitHub for the newest release. Returns None if you're up to date, else
    {"version", "notes", "exe": (url, size) or None, "zip": (url, size) or None}."""
    repo = parse_repo(repo)
    if not repo:
        raise ValueError("no update link set")
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "Jarvis-Updater"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise RuntimeError("that update link has no releases yet") from None
        if e.code == 403:
            raise RuntimeError("GitHub says too many checks, try again in an hour") from None
        raise RuntimeError(f"GitHub error {e.code}") from None
    except (urllib.error.URLError, socket.timeout, OSError):
        raise RuntimeError("couldn't reach the internet") from None
    tag = data.get("tag_name") or data.get("name") or ""
    if not _ver(tag) or _ver(tag) <= _ver(current_version) or data.get("draft"):
        return None
    exe = zp = None
    for a in data.get("assets") or []:
        name, url, size = (a.get("name") or "").lower(), a.get("browser_download_url") or "", int(a.get("size") or 0)
        if not _safe_url(url) or size <= 0:
            continue
        if name.endswith(".exe") and not exe:
            exe = (url, size)
        elif name.endswith(".zip") and not zp:
            zp = (url, size)
    if not (exe or zp):
        return None
    notes = re.sub(r"\r", "", data.get("body") or "").strip()
    return {"version": ".".join(str(x) for x in (list(_ver(tag)) + [0, 0])[:3]), "notes": notes[:2000],
            "exe": exe, "zip": zp}


def download_file(url, dest, size=0, progress=None, cancel=None):
    """Downloads url -> dest, calling progress(done, total). Checks the size so a broken download is never installed."""
    if not _safe_url(url):
        raise RuntimeError("blocked a download from an unknown website")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "Jarvis-Updater"})
    done = 0
    with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:
        total = size or int(r.headers.get("Content-Length") or 0)
        while True:
            if cancel and cancel():
                raise RuntimeError("cancelled")
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    if total and done != total:
        os.remove(part)
        raise RuntimeError("the download was cut off, try again")
    os.replace(part, dest)
    return dest


def updates_dir():
    d = os.path.join(os.environ.get("APPDATA") or HOME, "Jarvis", "updates")
    os.makedirs(d, exist_ok=True)
    return d


def clean_env():
    """Jarvis.exe unpacks itself into a temp folder and leaves notes about it in its environment.
    A NEW Jarvis.exe started with those notes tries to use the OLD temp folder (which is deleted when the
    old Jarvis closes) -> "Failed to load Python DLL". So anything we start gets a clean environment."""
    env = {k: v for k, v in os.environ.items()
           if not (k.upper().startswith("_PYI") or k.upper().startswith("_MEIPASS") or k.upper() == "TCL_LIBRARY"
                   or k.upper() == "TK_LIBRARY")}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def _run_hidden(bat):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(["cmd", "/c", bat], creationflags=flags, close_fds=True, env=clean_env())


def apply_exe_update(new_exe, current_exe):
    """Swaps Jarvis.exe for the new one AFTER Jarvis closes, then starts it again.
    The old one is kept (in Jarvis's own folder, not on your Desktop) so you can go back."""
    with open(new_exe, "rb") as f:
        if f.read(2) != b"MZ":
            raise RuntimeError("the downloaded file isn't a Windows app")
    cur = os.path.abspath(current_exe)
    old = os.path.join(updates_dir(), "Jarvis.previous.exe")
    bat = os.path.join(updates_dir(), "apply_update.bat")
    with open(bat, "w", encoding="utf-8") as f:
        f.write(f"""@echo off
set PYINSTALLER_RESET_ENVIRONMENT=1
set n=0
:wait
set /a n+=1
if %n% GTR 60 goto fail
ping -n 2 127.0.0.1 >nul
copy /y "{cur}" "{old}" >nul 2>&1
copy /y "{new_exe}" "{cur}" >nul 2>&1
if errorlevel 1 goto wait
del "{new_exe}" >nul 2>&1
start "" "{cur}"
goto end
:fail
start "" "{cur}"
:end
del "%~f0" >nul 2>&1
""")
    _run_hidden(bat)


def previous_exe(current_exe=None):
    p = os.path.join(updates_dir(), "Jarvis.previous.exe")
    return p if os.path.exists(p) else None


def tidy_updates(current_exe=None):
    """Startup clean-up: moves an old 'Jarvis.old.exe' off the Desktop (older updaters left it there)
    and deletes half-finished downloads."""
    import shutil
    d = updates_dir()
    if current_exe:
        stray = os.path.splitext(os.path.abspath(current_exe))[0] + ".old.exe"
        if os.path.exists(stray):
            try:
                shutil.move(stray, os.path.join(d, "Jarvis.previous.exe"))
            except Exception:
                pass
    for f in glob.glob(os.path.join(d, "*.part")) + glob.glob(os.path.join(d, "Jarvis_*.exe")) + \
            glob.glob(os.path.join(d, "JarvisSetup_*.zip")):
        try:
            if time.time() - os.path.getmtime(f) > 3600:
                os.remove(f)
        except Exception:
            pass


def rollback_exe(current_exe):
    """Goes back to the version before the last update."""
    import shutil
    old = previous_exe(current_exe)
    if not old:
        raise RuntimeError("there's no older version saved")
    tmp = os.path.join(updates_dir(), "Jarvis_rollback.exe")
    shutil.copyfile(old, tmp)
    apply_exe_update(tmp, current_exe)


def find_update(current_version):
    """Looks in Downloads for a newer JarvisSetup*.zip. Returns (path, version) or None."""
    import zipfile
    best = None
    for z in glob.glob(os.path.join(_user_dir("Downloads"), "JarvisSetup*.zip")):
        try:
            with zipfile.ZipFile(z) as f:
                names = [n for n in f.namelist() if n.endswith("VERSION")]
                if not names:
                    continue
                v = f.read(names[0]).decode().strip()
            if _ver(v) > _ver(current_version) and (not best or _ver(v) > _ver(best[1])):
                best = (z, v)
        except Exception:
            continue
    return best


def install_update(zip_path):
    """Unzips a JarvisSetup zip and runs its setup by itself (it rebuilds Jarvis, then opens it). Jarvis closes right after."""
    import tempfile
    import zipfile
    dest = os.path.join(tempfile.gettempdir(), "JarvisUpdate_" + str(int(time.time())))
    with zipfile.ZipFile(zip_path) as f:
        for n in f.namelist():                       # never unzip outside the folder
            if n.startswith(("/", "\\")) or ".." in n.replace("\\", "/").split("/"):
                raise RuntimeError("that zip looks unsafe")
        f.extractall(dest)
    bats = glob.glob(os.path.join(dest, "**", "SETUP JARVIS.bat"), recursive=True)
    if not bats:
        raise RuntimeError("That zip doesn't contain SETUP JARVIS.bat")
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(["cmd", "/c", bats[0], "auto"], creationflags=flags, cwd=os.path.dirname(bats[0]), env=clean_env())
    return bats[0]


# =====================================================================
# 9. AI GAME-ASSET MAKER (FLUX on fal.ai, about a third of a cent per picture)
# =====================================================================
ASSET_STYLES = {
    "icon": ("square_hd", "Roblox game icon, bold and colourful, centred subject, clean background, "
                          "glossy 3D cartoon style, high contrast, no text"),
    "thumbnail": ("landscape_16_9", "Roblox game thumbnail, exciting action scene, vibrant colours, "
                                    "3D cartoon style, dramatic lighting, no text"),
    "image": ("landscape_4_3", "high quality digital art"),
}


def make_asset(fal_key, idea, kind="icon", count=2):
    import fal_client
    size, style = ASSET_STYLES.get(kind, ASSET_STYLES["image"])
    client = fal_client.SyncClient(key=fal_key)
    res = client.subscribe("fal-ai/flux/schnell", arguments={
        "prompt": f"{idea}. {style}", "image_size": size, "num_images": max(1, min(4, count)),
        "num_inference_steps": 4, "enable_safety_checker": True}, interval=1.0)
    folder = os.path.join(_user_dir("Pictures"), "Jarvis Assets")
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    name = re.sub(r"[^\w]+", "_", idea.lower()).strip("_")[:30] or kind
    paths = []
    for i, img in enumerate((res or {}).get("images", [])):
        ext = ".png" if "png" in img.get("content_type", "") else ".jpg"
        p = os.path.join(folder, f"{kind}_{name}_{stamp}_{i + 1}{ext}")
        urllib.request.urlretrieve(img["url"], p)
        paths.append(p)
    return paths


def you_form(text):
    """Turns what you said into what Jarvis says back: 'publish my update' -> 'publish your update'."""
    swaps = {"my": "your", "me": "you", "i": "you", "mine": "yours", "myself": "yourself", "i'm": "you're",
             "am": "are"}
    return re.sub(r"\b(my|me|i|mine|myself|i'm|am)\b",
                  lambda m: swaps[m.group(1).lower()], text, flags=re.I)


def time_tint(hour=None):
    """Galaxy colour mood by time of day: (r, g, b) multipliers and a name."""
    h = datetime.datetime.now().hour if hour is None else hour
    if 5 <= h < 10:
        return (1.18, 1.02, 0.80), "sunrise"
    if 10 <= h < 17:
        return (1.0, 1.0, 1.0), "day"
    if 17 <= h < 20:
        return (1.15, 0.85, 0.95), "sunset"
    return (0.80, 0.85, 1.18), "night"
