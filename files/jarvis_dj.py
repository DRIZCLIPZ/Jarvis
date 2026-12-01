"""
DJ JARVIS
- Builds playlists from what you listen to and like (+ the AI's picks, if the AI brain is on).
- "Mixes" songs: fades the current song out near the end and the next one in.
- Hype announcements between songs (music ducks down while he talks).
"""

import datetime
import json
import random
import re
import threading
import time

import jarvis_spotify as spot

ANNOUNCE = [
    "Now spinning {t} by {a}.",
    "Coming in hot. {t}, by {a}!",
    "Keep it locked, sir. This is {t}.",
    "Here's {a} with {t}.",
    "Turning it up with {t}.",
    "DJ Jarvis on the decks. Next up, {t} by {a}.",
    "Oh, this one's a banger, sir. {t}.",
]
INTROS = [
    "DJ mode engaged. DJ Jarvis is in the house, sir!",
    "Switching to DJ mode. Let's get this party started, sir.",
    "DJ mode online. The decks are warm and the bass is ready, sir.",
]

MOOD_WORDS = ("hype", "chill", "happy", "sad", "workout", "gaming", "focus", "coding", "study", "party",
              "relaxing", "energetic", "throwback", "new", "summer", "winter", "christmas", "sleep", "rap",
              "pop", "rock", "lofi", "edm", "country", "road trip", "morning", "night", "upbeat", "calm")


def _key(track):
    return track.get("id") or track.get("uri")


def _label(track):
    artists = ", ".join(a["name"] for a in track.get("artists", [])[:2])
    return f"{track.get('name')} - {artists}"


def _spread(tracks):
    """Order so the same artist doesn't play twice in a row."""
    tracks = tracks[:]
    random.shuffle(tracks)
    out = []
    while tracks:
        last = out[-1]["artists"][0]["name"] if out and out[-1].get("artists") else None
        pick = next((t for t in tracks if not t.get("artists") or t["artists"][0]["name"] != last), tracks[0])
        tracks.remove(pick)
        out.append(pick)
    return out


def build_mix(sp, picker=None, mood="", size=30, allow_explicit=False, log=None):
    """
    sp: jarvis_spotify.Spotify (connected)
    picker: function(profile_text, mood, n) -> ["Song - Artist", ...]  (AI brain), or None
    Returns (playlist dict, list of tracks).
    """
    favourites, seen = [], set()

    def add(tracks, into):
        for t in tracks:
            if not t or not t.get("uri", "").startswith("spotify:track:"):
                continue
            if t.get("explicit") and not allow_explicit:
                continue
            k = _key(t)
            if k not in seen:
                seen.add(k)
                into.append(t)

    # 1. what you actually listen to
    for fetch in (lambda: sp.top_tracks("short_term"), lambda: sp.top_tracks("medium_term"),
                  lambda: sp.saved_tracks(50), lambda: sp.recently_played(40)):
        try:
            add(fetch(), favourites)
        except spot.SpotifyError as e:
            if str(e) == "RECONNECT":
                raise
        except Exception:
            pass
    try:
        artists = sp.top_artists()
    except Exception:
        artists = []
    if not favourites and not artists:
        raise spot.SpotifyError("NO_HISTORY")

    picks = []
    # 2. the AI DJ picks songs that fit your taste + the mood
    if picker:
        profile = ("Top artists: " + ", ".join(a["name"] for a in artists[:12]) + "\n"
                   "Favourite songs: " + "; ".join(_label(t) for t in favourites[:30]))
        try:
            names = picker(profile, mood, size)
        except Exception:
            names = []
        for n in names[:size + 10]:
            m = re.match(r"\s*(.+?)\s+-\s+(.+)", n)
            q = f"track:{m.group(1)} artist:{m.group(2)}" if m else n
            try:
                item = sp.search(q, "track") or (sp.search(n.replace(" - ", " "), "track") if m else None)
            except Exception:
                item = None
            if item:
                add([item], picks)
            if len(picks) >= size:
                break

    # 3. fill up with favourites + top songs from your top artists
    if len(picks) < size:
        extra = []
        for a in artists[:8]:
            try:
                add(sp.artist_top_tracks(a["id"], a.get("name"))[:4], extra)
            except Exception:
                pass
        pool = favourites[:]
        random.shuffle(pool)
        mix_share = size - len(picks)
        picks += pool[: mix_share // 2] + extra[: mix_share - mix_share // 2]
        if len(picks) < size:
            picks += [t for t in pool + extra if t not in picks][: size - len(picks)]

    tracks = _spread(picks[:size])
    if not tracks:
        raise spot.SpotifyError("NO_HISTORY")
    title = ("Jarvis " + mood.title() + " Mix") if mood else "Jarvis Mix"
    title += " · " + datetime.date.today().strftime("%b %d")
    desc = ("Mixed by DJ Jarvis from the songs you love" + (f" ({mood})" if mood else "") +
            ("." if allow_explicit else ". Clean versions only."))
    pl = sp.create_playlist(title, desc, [t["uri"] for t in tracks])
    return pl, tracks


def ai_picker(client, model, allow_explicit=False):
    """Makes a picker function that asks the AI to choose songs."""
    def pick(profile, mood, n):
        rule = ("Explicit songs are allowed." if allow_explicit else
                "Only clean, kid-friendly songs (no explicit versions).")
        prompt = (f"{profile}\n\nPick {n} songs for a playlist" + (f" with a {mood} vibe" if mood else "") +
                  ". About a third should be songs this listener already loves (from the list above), the rest "
                  "NEW songs they'd probably like by similar or the same artists. " + rule +
                  " Order them like a DJ set: build energy, keep flow. "
                  'Reply with ONLY a JSON array of strings like ["Song Title - Artist", ...].')
        resp = client.messages.create(model=model, max_tokens=2500,
                                      system="You are an expert music DJ and playlist curator.",
                                      messages=[{"role": "user", "content": prompt}])
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        m = re.search(r"\[.*\]", text, re.S)
        return [str(x) for x in json.loads(m.group())] if m else []
    return pick


class DJ:
    """Runs while DJ mode is on: tracks the song, fades between songs, announces."""

    def __init__(self, app):
        self.app = app
        self.active = False
        self.talk = True
        self.smooth = True
        self.now = None              # {"title", "artist", "progress", "duration", "playing"}
        self._last_id = None
        self._busy = False
        self._thread = None

    def start(self):
        self.active = True
        self._last_id = None
        if not (self._thread and self._thread.is_alive()):
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def stop(self):
        self.active = False
        self.now = None

    # ------------------------------------------------------------------
    def _loop(self):
        while self.active:
            sp = self.app.spotify
            try:
                if sp.connected:
                    st = sp.playback()
                    item = (st or {}).get("item")
                    if item:
                        self.now = {"title": item["name"],
                                    "artist": ", ".join(a["name"] for a in item.get("artists", [])[:2]),
                                    "progress": st.get("progress_ms", 0), "duration": item.get("duration_ms", 1),
                                    "playing": st.get("is_playing", False), "at": time.time()}
                        vol = ((st.get("device") or {}).get("volume_percent"))
                        if self._last_id and item["id"] != self._last_id and self.talk and not self._busy:
                            self._announce(item, vol)
                        self._last_id = item["id"]
                        left = item.get("duration_ms", 0) - st.get("progress_ms", 0)
                        if (self.smooth and st.get("is_playing") and 0 < left < 7000 and not self._busy
                                and vol is not None and self.app.spotify.data.get("premium", True)):
                            self._fade_to_next(vol)
                    else:
                        self.now = None
                else:
                    song = spot.window_title_song()
                    if song:
                        a, _, t = song.partition(" - ")
                        self.now = {"title": t, "artist": a, "progress": None, "duration": None, "playing": True}
                        if self._last_id and song != self._last_id and self.talk:
                            self.app.jarvis_says(random.choice(ANNOUNCE).format(t=t, a=a))
                        self._last_id = song
            except Exception:
                pass
            time.sleep(1.5)

    def _announce(self, item, vol):
        """Duck the music, hype the song, bring it back."""
        self._busy = True
        try:
            line = random.choice(ANNOUNCE).format(t=item["name"], a=item["artists"][0]["name"])
            ducked = False
            if vol and vol > 15:
                try:
                    self.app.spotify.set_volume_quiet(vol * 0.35)
                    ducked = True
                except Exception:
                    pass
            self.app.jarvis_says(line)
            time.sleep(0.5)
            end = time.time() + 12
            while self.app.voice.busy() and time.time() < end:
                time.sleep(0.2)
            if ducked:
                self.app.spotify.set_volume_quiet(vol)
        except Exception:
            pass
        finally:
            self._busy = False

    def _fade_to_next(self, vol):
        """The 'mix': fade out the end of this song, skip, fade the next one in."""
        self._busy = True
        sp = self.app.spotify
        try:
            for f in (0.8, 0.6, 0.4, 0.25, 0.12):
                sp.set_volume_quiet(vol * f)
                time.sleep(0.45)
            sp.skip_quiet()
            time.sleep(0.9)
            for f in (0.3, 0.55, 0.8, 1.0):
                sp.set_volume_quiet(vol * f)
                time.sleep(0.4)
        except Exception:
            try:
                sp.set_volume_quiet(vol)
            except Exception:
                pass
        finally:
            self._busy = False

    def drop(self):
        """'Drop the beat' = mix into the next song right now."""
        sp = self.app.spotify
        if not sp.connected:
            return False
        try:
            st = sp.playback() or {}
            vol = (st.get("device") or {}).get("volume_percent") or 60
            threading.Thread(target=self._fade_to_next, args=(vol,), daemon=True).start()
            return True
        except Exception:
            return False
