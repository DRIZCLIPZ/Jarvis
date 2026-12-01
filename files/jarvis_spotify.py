"""
Spotify control for Jarvis.

Connected mode (Spotify Web API, one-time setup in Settings):
  play any song / artist / album / playlist / liked songs, pause, resume, skip,
  previous, volume, shuffle, repeat, queue, like, "what's playing".
  Playback control needs Spotify Premium (that's Spotify's rule).

Fallback mode (no setup): opens the search in the Spotify app, uses the
keyboard media keys, and reads the song name from Spotify's window title.
"""

import base64
import hashlib
import http.server
import json
import os
import re
import secrets
import socketserver
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

REDIRECT_URI = "http://127.0.0.1:8765/callback"
SCOPES = ("user-read-playback-state user-modify-playback-state user-read-currently-playing "
          "user-library-read user-library-modify playlist-read-private playlist-read-collaborative "
          "user-top-read user-read-recently-played playlist-modify-private playlist-modify-public")
SCOPE_VERSION = 2       # bump when SCOPES changes so old logins get asked to reconnect
API = "https://api.spotify.com/v1"
DEV_DASHBOARD = "https://developer.spotify.com/dashboard"


class SpotifyError(Exception):
    pass


class Spotify:
    def __init__(self, folder, launch_app=None):
        """launch_app: function that opens the Spotify desktop app (returns True/False)."""
        self.file = os.path.join(folder, "spotify.json")
        self.folder = folder
        self.launch_app = launch_app
        self.allow_explicit = False       # set from Jarvis settings
        self._blocked = False             # last search only found explicit versions
        self.lock = threading.Lock()
        self.data = {}
        try:
            with open(self.file, encoding="utf-8") as f:
                self.data = json.load(f)
        except Exception:
            self.data = {}

    # ================================================================ setup
    @property
    def connected(self):
        return bool(self.data.get("refresh_token") and self.data.get("client_id"))

    @property
    def needs_reconnect(self):
        """Older logins don't have the DJ-mode permissions."""
        return self.connected and self.data.get("scope_version", 1) < SCOPE_VERSION

    def _save(self):
        os.makedirs(self.folder, exist_ok=True)
        with open(self.file, "w", encoding="utf-8") as f:
            json.dump(self.data, f)

    def disconnect(self):
        cid = self.data.get("client_id", "")
        self.data = {"client_id": cid} if cid else {}
        self._save()

    def connect(self, client_id, timeout=180):
        """Opens the Spotify login page; waits for the user to approve. Returns (ok, message)."""
        client_id = client_id.strip()
        if not re.fullmatch(r"[0-9a-fA-F]{32}", client_id):
            return False, "That doesn't look like a Spotify Client ID (it should be 32 letters and numbers)."
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(16)
        result = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if q.get("state", [""])[0] == state:
                    result["code"] = q.get("code", [""])[0]
                    result["error"] = q.get("error", [""])[0]
                ok = bool(result.get("code"))
                page = ("<h1 style='font-family:sans-serif;color:#e8a33a;background:#000;padding:40px'>"
                        + ("Jarvis is connected to Spotify! You can close this tab." if ok else
                           "Spotify connection cancelled.") + "</h1>")
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(page.encode())

            def log_message(self, *a):
                pass

        try:
            server = socketserver.TCPServer(("127.0.0.1", 8765), Handler)
        except OSError:
            return False, "Port 8765 is busy. Close other apps and try again."
        server.timeout = 1
        url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT_URI,
            "code_challenge_method": "S256", "code_challenge": challenge,
            "scope": SCOPES, "state": state})
        webbrowser.open(url)
        end = time.time() + timeout
        try:
            while time.time() < end and "code" not in result and "error" not in result:
                server.handle_request()
        finally:
            server.server_close()
        if not result.get("code"):
            return False, "Spotify login was cancelled or timed out."
        try:
            tok = self._token_request({"grant_type": "authorization_code", "code": result["code"],
                                       "redirect_uri": REDIRECT_URI, "client_id": client_id,
                                       "code_verifier": verifier})
        except Exception as e:
            return False, f"Spotify said no: {e}"
        self.data = {"client_id": client_id, "refresh_token": tok["refresh_token"], "scope_version": SCOPE_VERSION,
                     "access_token": tok["access_token"], "expires": time.time() + tok.get("expires_in", 3600) - 60}
        self._save()
        try:
            me = self._api("GET", "/me")
            self.data["name"] = me.get("display_name") or me.get("id")
            self.data["user_id"] = me.get("id")
            self.data["country"] = me.get("country") or "US"
            self.data["premium"] = me.get("product") == "premium"
            self._save()
        except Exception:
            pass
        return True, "Connected to Spotify" + (f" as {self.data.get('name')}" if self.data.get("name") else "") + "."

    # ================================================================ HTTP
    @staticmethod
    def _token_request(fields):
        req = urllib.request.Request("https://accounts.spotify.com/api/token",
                                     data=urllib.parse.urlencode(fields).encode(),
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise SpotifyError(e.read().decode(errors="replace")[:200])

    def _token(self):
        with self.lock:
            if self.data.get("access_token") and time.time() < self.data.get("expires", 0):
                return self.data["access_token"]
            tok = self._token_request({"grant_type": "refresh_token", "client_id": self.data["client_id"],
                                       "refresh_token": self.data["refresh_token"]})
            self.data["access_token"] = tok["access_token"]
            self.data["expires"] = time.time() + tok.get("expires_in", 3600) - 60
            if tok.get("refresh_token"):
                self.data["refresh_token"] = tok["refresh_token"]
            self._save()
            return self.data["access_token"]

    def _api(self, method, path, params=None, body=None):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else (b"" if method in ("PUT", "POST") else None)
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Authorization": "Bearer " + self._token(),
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")
            if e.code == 404 and "NO_ACTIVE_DEVICE" in msg or (e.code == 404 and "device" in msg.lower()):
                raise SpotifyError("NO_DEVICE")
            if e.code == 403 and ("PREMIUM" in msg.upper() or "subscription" in msg.lower()):
                raise SpotifyError("PREMIUM")
            if e.code in (401, 403) and "scope" in msg.lower():
                raise SpotifyError("RECONNECT")
            if e.code == 401:
                self.data["expires"] = 0
            raise SpotifyError(f"{e.code}: {msg[:150]}")

    # ================================================================ devices
    def _device_id(self, wake=True):
        devs = self._api("GET", "/me/player/devices").get("devices", [])
        active = [d for d in devs if d.get("is_active")]
        if active:
            return active[0]["id"]
        computer = [d for d in devs if d.get("type") == "Computer"]
        if computer or devs:
            return (computer or devs)[0]["id"]
        if wake and self.launch_app and self.launch_app():
            for _ in range(15):                       # wait for Spotify to start up
                time.sleep(1)
                devs = self._api("GET", "/me/player/devices").get("devices", [])
                if devs:
                    return devs[0]["id"]
        raise SpotifyError("NO_DEVICE")

    def _player(self, method, path, params=None, body=None):
        """Player call that wakes Spotify up if nothing is playing anywhere."""
        try:
            return self._api(method, path, params, body)
        except SpotifyError as e:
            if str(e) != "NO_DEVICE":
                raise
        params = dict(params or {}, device_id=self._device_id())
        return self._api(method, path, params, body)

    # ================================================================ actions
    def search(self, query, kind="track"):
        kind = kind if kind in ("track", "artist", "album", "playlist") else "track"
        self._blocked = False
        res = self._api("GET", "/search", {"q": query, "type": kind, "limit": 10})
        items = [i for i in res.get(kind + "s", {}).get("items", []) if i]
        if not items:
            return None
        if kind == "track" and not self.allow_explicit:
            clean = [i for i in items if not i.get("explicit")]
            if not clean:
                self._blocked = True          # only explicit versions exist
                return None
            # prefer the clean version of the same song if there is one
            top = items[0]["name"].lower()
            same = [i for i in clean if i["name"].lower() == top]
            return (same or clean)[0]
        return items[0]

    def _clean(self, tracks):
        return tracks if self.allow_explicit else [t for t in tracks if t and not t.get("explicit")]

    def _explicit_msg(self, query):
        return (f"The only version of {query} on Spotify is explicit, sir. "
                "You can turn on explicit songs in settings.")

    def my_playlist(self, name):
        name = name.lower().strip()
        res = self._api("GET", "/me/playlists", {"limit": 50})
        best = None
        for p in res.get("items", []):
            if not p:
                continue
            pn = (p.get("name") or "").lower()
            if pn == name:
                return p
            if name in pn or pn in name:
                best = best or p
        return best

    def play(self, query="", kind="track"):
        """Returns what Jarvis should say."""
        query = query.strip()
        if kind == "liked" or re.search(r"\b(liked|saved|favou?rite) songs\b", query.lower()):
            tracks = self._api("GET", "/me/tracks", {"limit": 50}).get("items", [])
            uris = [t["track"]["uri"] for t in tracks if t.get("track") and self._clean([t["track"]])]
            if not uris:
                return ("You don't have any liked songs yet, sir." if not tracks else
                        "All your recent liked songs are explicit, sir. You can turn on explicit songs in settings.")
            self._player("PUT", "/me/player/play", body={"uris": uris})
            return "Playing your liked songs, sir."
        if not query:
            self._player("PUT", "/me/player/play")
            return "Resuming, sir."
        if kind == "playlist":
            mine = self.my_playlist(query)
            item = mine or self.search(query, "playlist")
        else:
            q = query
            m = re.fullmatch(r"(.+?) by (.+)", query)
            if kind == "track" and m:
                q = f"track:{m.group(1)} artist:{m.group(2)}"
            item = self.search(q, kind) or (self.search(query, kind) if q != query else None)
        if not item:
            return self._explicit_msg(query) if self._blocked else f"I couldn't find {query} on Spotify, sir."
        if kind == "artist" and not self.allow_explicit:
            # play the artist's clean songs instead of everything
            uris = [t["uri"] for t in self._clean(self.artist_top_tracks(item["id"], item.get("name")))]
            if not uris:
                return f"All of {item['name']}'s top songs are explicit, sir. You can turn on explicit songs in settings."
            self._player("PUT", "/me/player/play", body={"uris": uris})
            return f"Playing {item['name']}'s clean hits, sir."
        if kind == "track":
            self._player("PUT", "/me/player/play", body={"uris": [item["uri"]]})
            artist = ", ".join(a["name"] for a in item.get("artists", [])[:2])
            return f"Playing {item['name']} by {artist}, sir."
        self._player("PUT", "/me/player/play", body={"context_uri": item["uri"]})
        return f"Playing the {kind} {item['name']}, sir."

    def pause(self):
        self._player("PUT", "/me/player/pause")
        return "Paused, sir."

    def resume(self):
        self._player("PUT", "/me/player/play")
        return "Resuming, sir."

    def next(self):
        self._player("POST", "/me/player/next")
        time.sleep(0.6)
        now = self.now_playing(short=True)
        return "Skipped, sir." + (f" Now playing {now}." if now else "")

    def previous(self):
        self._player("POST", "/me/player/previous")
        return "Going back, sir."

    def volume(self, percent):
        percent = max(0, min(100, int(percent)))
        self._player("PUT", "/me/player/volume", {"volume_percent": percent})
        return f"Spotify volume set to {percent} percent, sir."

    def shuffle(self, on=True):
        self._player("PUT", "/me/player/shuffle", {"state": "true" if on else "false"})
        return "Shuffle " + ("on" if on else "off") + ", sir."

    def repeat(self, mode="track"):
        self._player("PUT", "/me/player/repeat", {"state": mode})
        return {"track": "Repeating this song, sir.", "context": "Repeating, sir.", "off": "Repeat off, sir."}[mode]

    def queue(self, query):
        item = self.search(query, "track")
        if not item:
            return self._explicit_msg(query) if self._blocked else f"I couldn't find {query} on Spotify, sir."
        self._player("POST", "/me/player/queue", {"uri": item["uri"]})
        return f"Added {item['name']} to the queue, sir."

    def now_playing(self, short=False):
        cur = self._api("GET", "/me/player/currently-playing")
        item = cur.get("item") if cur else None
        if not item:
            return "" if short else "Nothing is playing on Spotify right now, sir."
        artist = ", ".join(a["name"] for a in item.get("artists", [])[:2])
        text = f"{item['name']} by {artist}"
        return text if short else f"This is {text}, sir."

    # ================================================================ DJ mode helpers
    def playback(self):
        """Full player state (progress, duration, volume, track), or None."""
        st = self._api("GET", "/me/player")
        return st or None

    def set_volume_quiet(self, percent):
        self._api("PUT", "/me/player/volume", {"volume_percent": max(0, min(100, int(percent)))})

    def skip_quiet(self):
        self._api("POST", "/me/player/next")

    def _items(self, path, params, key=None):
        res = self._api("GET", path, params)
        items = res.get("items", []) or []
        return [i[key] if key else i for i in items if i and (not key or i.get(key))]

    def top_tracks(self, time_range="short_term", limit=30):
        return self._items("/me/top/tracks", {"time_range": time_range, "limit": limit})

    def top_artists(self, time_range="medium_term", limit=15):
        return self._items("/me/top/artists", {"time_range": time_range, "limit": limit})

    def recently_played(self, limit=40):
        return self._items("/me/player/recently-played", {"limit": limit}, "track")

    def saved_tracks(self, limit=50):
        return self._items("/me/tracks", {"limit": limit}, "track")

    def search_tracks(self, query, pages=2):
        """Up to 10 x pages songs (Spotify now gives at most 10 per search)."""
        out = []
        for p in range(pages):
            res = self._api("GET", "/search", {"q": query, "type": "track", "limit": 10, "offset": p * 10})
            items = [i for i in (res.get("tracks") or {}).get("items", []) if i]
            out += items
            if len(items) < 10:
                break
        return out

    def artist_top_tracks(self, artist_id, name=None):
        """An artist's popular songs. Spotify removed the 'top tracks' feature for apps made after
        February 2026, so if it's refused, search for the artist's songs instead."""
        if not self.data.get("no_top_tracks"):
            try:
                res = self._api("GET", f"/artists/{artist_id}/top-tracks", {"market": self.data.get("country", "US")})
                return res.get("tracks", []) or []
            except SpotifyError as e:
                if not str(e).startswith(("403", "404")):
                    raise
                self.data["no_top_tracks"] = True          # remember: don't ask again
        if not name:
            try:
                name = self._api("GET", f"/artists/{artist_id}").get("name")
            except SpotifyError:
                return []
        tracks = self.search_tracks(f'artist:"{name}"')
        mine = [t for t in tracks if any(a.get("id") == artist_id for a in t.get("artists", []))]
        return sorted(mine or tracks, key=lambda t: -int(t.get("popularity") or 0))

    def user_id(self):
        if not self.data.get("user_id"):
            me = self._api("GET", "/me")
            self.data["user_id"] = me.get("id")
            self.data["country"] = me.get("country") or "US"
            self._save()
        return self.data["user_id"]

    def create_playlist(self, name, description, uris):
        """Uses Spotify's new playlist endpoints (Feb 2026), and the old ones for older apps."""
        body = {"name": name, "description": description, "public": False}
        try:
            pl = self._api("POST", "/me/playlists", body=body)
        except SpotifyError as e:
            if not str(e).startswith(("404", "405")):
                raise
            pl = self._api("POST", f"/users/{self.user_id()}/playlists", body=body)
        for i in range(0, len(uris), 100):
            chunk = {"uris": uris[i:i + 100]}
            try:
                self._api("POST", f"/playlists/{pl['id']}/items", body=chunk)
            except SpotifyError as e:
                if not str(e).startswith(("404", "405")):
                    raise
                self._api("POST", f"/playlists/{pl['id']}/tracks", body=chunk)
        return pl

    def play_context(self, uri):
        self._player("PUT", "/me/player/play", body={"context_uri": uri})

    def like(self):
        cur = self._api("GET", "/me/player/currently-playing")
        item = cur.get("item") if cur else None
        if not item:
            return "Nothing is playing to like, sir."
        try:
            self._api("PUT", "/me/library", {"uris": item["uri"]})          # new way (Feb 2026)
        except SpotifyError as e:
            if not str(e).startswith(("403", "404", "405")):
                raise
            self._api("PUT", "/me/tracks", {"ids": item["id"]})
        return f"Added {item['name']} to your liked songs, sir."


# ==================================================================== fallback
def window_title_song():
    """Reads 'Artist - Song' from the Spotify window title (works without connecting)."""
    try:
        import psutil
        import win32gui
        import win32process
    except Exception:
        return ""
    pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "spotify.exe"}
    found = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            title = win32gui.GetWindowText(hwnd)
            if pid in pids and title and title.lower() not in ("spotify", "spotify premium", "spotify free"):
                if " - " in title:
                    found.append(title)
        return True
    try:
        win32gui.EnumWindows(cb, None)
    except Exception:
        pass
    return found[0] if found else ""


def open_search(query):
    """Opens Spotify's own search page for the query (no setup needed)."""
    uri = "spotify:search:" + urllib.parse.quote(query)
    try:
        os.startfile(uri)
        return True
    except Exception:
        webbrowser.open("https://open.spotify.com/search/" + urllib.parse.quote(query))
        return False


# ==================================================================== parsing
def parse_music(cmd):
    """
    Understands music requests. Returns (action, query, kind, service) or None.
    action: play / pause / resume / next / previous / now / like / queue / shuffle_on / shuffle_off /
            repeat_track / repeat_off / volume
    service: 'spotify', 'youtube' or '' (use the default)
    """
    c = cmd.lower().strip()
    service = ""
    if re.search(r"\bon spotify\b|\bin spotify\b|\bspotify\b", c):
        service = "spotify"
    if re.search(r"\bon youtube\b|\bin youtube\b", c):
        service = "youtube"
    c = re.sub(r"\s*\b(?:on|in|using|with) (?:spotify|youtube)\b", "", c).strip()
    c = re.sub(r"^spotify\s+", "", c)

    if re.fullmatch(r"(?:what(?:'s| is) (?:this|the|that)? ?(?:song|track|playing)|what song is (?:this|playing|that)|"
                    r"what(?:'s| is) playing|who sings this(?: song)?|name (?:of )?this song)", c):
        return ("now", "", "", service)
    if re.fullmatch(r"(?:like|save|heart) (?:this|the|that) ?(?:song|track)?|add (?:this|the) song to (?:my )?liked songs", c):
        return ("like", "", "", service)
    if re.fullmatch(r"(?:turn )?shuffle(?: on)?|shuffle (?:my )?music|turn on shuffle", c):
        return ("shuffle_on", "", "", service)
    if re.fullmatch(r"(?:turn )?(?:off shuffle|shuffle off)|stop shuffl(?:e|ing)", c):
        return ("shuffle_off", "", "", service)
    if re.fullmatch(r"(?:repeat|loop) (?:this|the|that) ?(?:song|track)?|put (?:this|it) on repeat", c):
        return ("repeat_track", "", "", service)
    if re.fullmatch(r"(?:turn )?(?:off repeat|repeat off)|stop (?:repeating|looping)", c):
        return ("repeat_off", "", "", service)
    m = re.fullmatch(r"(?:add|queue|put) (.+?) (?:to|in|on) (?:the |my )?queue|queue (?:up )?(.+)", c)
    if m:
        return ("queue", (m.group(1) or m.group(2)).strip(), "track", service)
    m = re.fullmatch(r"(?:set |turn )?(?:the )?(?:spotify |music )?volume (?:to )?(\d{1,3})(?: percent|%)?", c)
    if m:
        return ("volume", m.group(1), "", service)
    if service == "spotify" and re.fullmatch(r"(?:pause|stop)(?: the)?(?: music| song)?", c):
        return ("pause", "", "", service)
    if service == "spotify" and re.fullmatch(r"(?:skip|next)(?: song| track)?", c):
        return ("next", "", "", service)

    m = re.match(r"(?:play|put on|listen to|start playing|blast)\s+(.*)", c)
    if not m:
        return None
    q = m.group(1).strip(" .")
    q = re.sub(r"^(?:me |us |some |a song called |the song |song )", "", q)
    if not q or q in ("music", "some music", "a song", "something"):
        return ("play", "", "liked" if service == "spotify" else "", service or "")
    if re.search(r"\b(?:my )?(?:liked|saved|favou?rite) songs\b", q):
        return ("play", "", "liked", service or "spotify")
    pm = re.match(r"(?:my |the )?(.+?) playlist$|(?:my |the )?playlist (.+)", q)
    if pm:
        return ("play", (pm.group(1) or pm.group(2)).strip(), "playlist", service)
    am = re.match(r"(?:the )?album (.+)|(.+?) album$", q)
    if am:
        return ("play", (am.group(1) or am.group(2)).strip(), "album", service)
    ar = re.match(r"(?:songs|music|stuff|tracks) (?:by|from) (.+)|(?:the )?artist (.+)|(.+?)'s (?:songs|music)$", q)
    if ar:
        return ("play", (ar.group(1) or ar.group(2) or ar.group(3)).strip(), "artist", service)
    return ("play", q, "track", service)
