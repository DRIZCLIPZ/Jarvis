"""
Jarvis's smart brain + long-term memory.

- Memory: facts Jarvis learns are saved in %APPDATA%\\Jarvis\\memory.json and
  survive restarts. The last part of your conversation is saved too.
- Tools: the AI can actually DO things (open/close apps, search, play music,
  set timers, remember/forget) instead of just talking about them.
- Web search: optional, for up-to-date answers (news, game updates, scores).
"""

import datetime
import json
import os
import threading

MODELS = {
    "Smart (best answers)": "claude-sonnet-5-5",
    "Fast (cheapest)": "claude-haiku-5-5",
}
DEFAULT_MODEL = "Smart (best answers)"

MAX_FACTS = 150
MAX_SAVED_CHAT = 20          # messages kept between restarts


class Memory:
    def __init__(self, folder):
        self.folder = folder
        self.facts_file = os.path.join(folder, "memory.json")
        self.chat_file = os.path.join(folder, "chat_history.json")
        self.lock = threading.Lock()
        # keep only well-formed entries, so a damaged file can never stop Jarvis from starting
        self.facts = [f for f in self._load(self.facts_file, [])
                      if isinstance(f, dict) and isinstance(f.get("fact"), str) and f["fact"].strip()]
        for f in self.facts:
            f.setdefault("date", "")
        self.chat = [m for m in self._load(self.chat_file, [])
                     if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)]
        # chat must start with the user speaking
        while self.chat and self.chat[0].get("role") != "user":
            self.chat.pop(0)

    @staticmethod
    def _load(path, default):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else default
        except Exception:
            return default

    def _save(self, path, data):
        try:
            os.makedirs(self.folder, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        except Exception:
            pass

    # ----- facts -----
    def add(self, fact):
        fact = fact.strip().rstrip(".")
        fact = fact[:1].upper() + fact[1:]
        if not fact:
            return "Nothing to remember."
        with self.lock:
            low = fact.lower()
            if any(f["fact"].lower() == low for f in self.facts):
                return "I already knew that."
            self.facts.append({"fact": fact, "date": datetime.date.today().isoformat()})
            self.facts = self.facts[-MAX_FACTS:]
            self._save(self.facts_file, self.facts)
        return "Saved to memory."

    def forget(self, about):
        about = about.lower().strip(" .")
        if len(about) < 3 or about in ("it", "that", "this", "something"):
            return "Tell me what to forget."
        with self.lock:
            keep = [f for f in self.facts if about not in f["fact"].lower()]
            removed = len(self.facts) - len(keep)
            self.facts = keep
            self._save(self.facts_file, self.facts)
        return f"Forgot {removed} thing{'s' if removed != 1 else ''}."

    def forget_index(self, i):
        with self.lock:
            if 0 <= i < len(self.facts):
                self.facts.pop(i)
                self._save(self.facts_file, self.facts)

    def clear(self):
        with self.lock:
            self.facts = []
            self._save(self.facts_file, self.facts)

    def as_text(self):
        if not self.facts:
            return "(nothing yet)"
        return "\n".join(f"- {f['fact']} (learned {f['date']})" for f in self.facts)

    # ----- conversation -----
    def add_chat(self, role, text):
        with self.lock:
            self.chat.append({"role": role, "content": text})
            self.chat = self.chat[-MAX_SAVED_CHAT:]
            while self.chat and self.chat[0]["role"] != "user":
                self.chat.pop(0)
            self._save(self.chat_file, self.chat)

    def clear_chat(self):
        with self.lock:
            self.chat = []
            self._save(self.chat_file, self.chat)


# ---------------------------------------------------------------------------
TOOLS = [
    {"name": "remember", "description": "Save a lasting fact about the user or their life/projects/preferences to long-term memory, "
     "so you know it in future conversations. Use it whenever the user tells you something worth knowing later "
     "(names, favourites, goals, plans, what they're working on), or asks you to remember something.",
     "input_schema": {"type": "object", "properties": {"fact": {"type": "string",
                      "description": "The fact, written as a short sentence about the user, e.g. 'Favourite colour is blue'."}},
                      "required": ["fact"]}},
    {"name": "forget", "description": "Delete memories that contain a word or phrase, when the user asks you to forget something.",
     "input_schema": {"type": "object", "properties": {"about": {"type": "string"}}, "required": ["about"]}},
    {"name": "open_app", "description": "Open an app installed on the PC (e.g. Discord, Steam, Spotify, Roblox Studio), "
     "or a folder (downloads, documents, desktop, pictures, music, videos), or a known website (youtube, google, gmail).",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "close_app", "description": "Close a running app on the PC, like clicking its X.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "open_website", "description": "Open a web page in the browser.",
     "input_schema": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
    {"name": "google_search", "description": "Open a Google search in the user's browser so they can look at results themselves.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "play_on_youtube", "description": "Search YouTube for a song or video and open it in the browser.",
     "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "set_timer", "description": "Start a countdown timer; Jarvis announces when it's done.",
     "input_schema": {"type": "object", "properties": {"minutes": {"type": "number"},
                      "label": {"type": "string", "description": "What the timer is for, e.g. 'pizza'."}},
                      "required": ["minutes"]}},
]
TOOLS += [
    {"name": "show_code", "description": "Show code to the user in Jarvis's code window, which has Copy and Save buttons. "
     "ALWAYS use this for any code you write (never read code out loud). Write complete, working, well-commented code.",
     "input_schema": {"type": "object", "properties": {
         "title": {"type": "string", "description": "Short title, e.g. 'Shoe shop leaderstats'."},
         "language": {"type": "string", "description": "luau, python, javascript, html..."},
         "code": {"type": "string"},
         "where_it_goes": {"type": "string", "description": "For Roblox: where to put it, e.g. 'Script in ServerScriptService'."}},
         "required": ["title", "language", "code"]}},
    {"name": "save_code_file", "description": "Save code or text as a file in the user's 'Documents/Jarvis Projects' folder and open it in their editor.",
     "input_schema": {"type": "object", "properties": {"filename": {"type": "string"}, "content": {"type": "string"}},
                      "required": ["filename", "content"]}},
    {"name": "read_clipboard", "description": "Read the text the user has copied (e.g. an error message from Roblox Studio's Output, or a script to fix). "
     "Use it when the user says 'I copied', 'look at what I copied', 'fix this error', etc.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "copy_to_clipboard", "description": "Put text on the user's clipboard so they can paste it.",
     "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "look_at_screen", "description": "Take a picture of the user's screen and look at it. ONLY use when the user asks you to look at "
     "or check their screen (e.g. 'look at my screen', 'what's wrong here', 'can you see my script').",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "calculate", "description": "Exact maths, e.g. '(1250 * 3) / 7' or '2 ** 10'.",
     "input_schema": {"type": "object", "properties": {"expression": {"type": "string"}}, "required": ["expression"]}},
    {"name": "media_control", "description": "Control music/video and volume on the PC.",
     "input_schema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop", "volume_up", "volume_down", "mute"]},
         "times": {"type": "integer", "description": "How many steps for volume (each is about 2%). Default 5."}},
         "required": ["action"]}},
    {"name": "system_status", "description": "Check the PC's CPU, memory, disk space and battery.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "write_note", "description": "Save a note or list (to-do list, game ideas, plan) to 'Documents/Jarvis Notes' and open it.",
     "input_schema": {"type": "object", "properties": {"title": {"type": "string"}, "text": {"type": "string"}},
                      "required": ["title", "text"]}},
    {"name": "music", "description": "Play and control music. Uses Spotify if the user has it, otherwise YouTube. "
     "Use this (not play_on_youtube) for any song, artist, album, playlist, or to skip/pause/like/queue/shuffle.",
     "input_schema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["play", "pause", "resume", "next", "previous", "now", "like", "queue",
                                                "shuffle_on", "shuffle_off", "repeat_track", "repeat_off", "volume"]},
         "query": {"type": "string", "description": "Song/artist/album/playlist name, e.g. 'Blinding Lights by The Weeknd'. "
                   "For volume, the percent as a number."},
         "kind": {"type": "string", "enum": ["track", "artist", "album", "playlist", "liked"]},
         "service": {"type": "string", "enum": ["spotify", "youtube", ""],
                     "description": "Only set if the user named one."}},
         "required": ["action"]}},
    {"name": "dj_mode", "description": "Turn DJ mode on or off (neon DJ look, song announcements, smooth fades between songs).",
     "input_schema": {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]}},
    {"name": "make_playlist", "description": "Make a new Spotify playlist from the user's top/liked songs plus similar new songs, "
     "save it to their Spotify and start playing it. Optional mood/vibe like 'hype', 'chill', 'coding', 'workout'.",
     "input_schema": {"type": "object", "properties": {"mood": {"type": "string"}}}},
    {"name": "explicit_songs", "description": "Allow or block explicit songs in music Jarvis plays and playlists he makes.",
     "input_schema": {"type": "object", "properties": {"allow": {"type": "boolean"}}, "required": ["allow"]}},
    {"name": "make_video", "description": "Make an AI video (Kling 3.0 or Gemini Omni). Jarvis tells the user the cost and "
     "waits for them to say yes before spending money. Pass the user's idea in their own words (Jarvis's director improves it).",
     "input_schema": {"type": "object", "properties": {
         "idea": {"type": "string"},
         "seconds": {"type": "integer", "description": "3 to 15. Default 8."},
         "aspect_ratio": {"type": "string", "enum": ["16:9", "9:16", "1:1"]},
         "sound": {"type": "boolean"},
         "use_copied_picture": {"type": "boolean", "description": "Use the picture the user copied as a reference."},
         "use_screen": {"type": "boolean", "description": "Use a screenshot of their screen as a reference."},
         "free": {"type": "boolean", "description": "True if the user wants it free (uses the free engine or free website)."}},
         "required": ["idea"]}},
    {"name": "open_video_studio", "description": "Open the Video Studio window (to add reference pictures, set first/last frames, etc.).",
     "input_schema": {"type": "object", "properties": {"idea": {"type": "string"}}}},
    {"name": "edit_video", "description": "Change the last video Jarvis made (asks the user to confirm the cost).",
     "input_schema": {"type": "object", "properties": {"change": {"type": "string"}}, "required": ["change"]}},
    {"name": "set_reminder", "description": "Set a reminder or alarm. 'when' in plain words, e.g. 'in 20 minutes', "
     "'at 7pm', 'tomorrow at 8am'.",
     "input_schema": {"type": "object", "properties": {"what": {"type": "string"}, "when": {"type": "string"},
                                                       "alarm": {"type": "boolean"}}, "required": ["what", "when"]}},
    {"name": "board", "description": "The user's project board for Build A Shoe Empire: add to or read the to-do list, "
     "ideas list or bug list.",
     "input_schema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["add", "read", "done"]},
         "list": {"type": "string", "enum": ["todo", "ideas", "bugs"]},
         "text": {"type": "string"}}, "required": ["action", "list"]}},
    {"name": "show_ideas", "description": "Show a numbered list of game/update ideas in the chat so the user can say "
     "'save idea 2'. Use this whenever you brainstorm ideas, then just say how many you came up with.",
     "input_schema": {"type": "object", "properties": {"ideas": {"type": "array", "items": {"type": "string"}}},
                      "required": ["ideas"]}},
    {"name": "make_game_asset", "description": "Make AI game art: an icon, a thumbnail, or an image (costs about 0.3 cents).",
     "input_schema": {"type": "object", "properties": {"idea": {"type": "string"},
                                                       "kind": {"type": "string", "enum": ["icon", "thumbnail", "image"]}},
                      "required": ["idea"]}},
    {"name": "get_weather", "description": "Current weather where the user lives.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "screen_recording", "description": "Start or stop recording the user's screen (video only).",
     "input_schema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["start", "stop"]}},
                      "required": ["action"]}},
    {"name": "lock_pc", "description": "Lock the computer (like pressing Windows+L).",
     "input_schema": {"type": "object", "properties": {}}},
]
WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 3}

PERSONALITY = """You are J.A.R.V.I.S., the brilliant, witty and loyal AI butler from Iron Man, running on the user's Windows PC.
Speak like a polished British butler with dry humour. Call the user "sir".

Your replies are read out loud by a voice, so:
- Usually answer in 1-3 short sentences. Go up to about 6 sentences only if they ask for detail or an explanation.
- Plain spoken text only: no lists, bullet points, markdown, emojis, links or URLs.
- NEVER put code in your spoken reply. Put code in the show_code tool, then briefly say what it does and where it goes.

You are an expert programmer and patient teacher, especially in Roblox Studio and Luau:
- Write modern, complete, working Luau (task.wait not wait, game:GetService, typed where helpful).
- Know Roblox structure: Scripts in ServerScriptService, LocalScripts in StarterPlayerScripts or StarterGui,
  ModuleScripts in ReplicatedStorage, RemoteEvents for client-server talk, DataStoreService for saving
  (with pcall and retries), leaderstats, ProfileService-style session locking, and never trusting the client for money/items.
- When fixing an error, explain the cause in one plain sentence, then show the fixed code.
- For big features, break them into steps and do one step at a time, asking if they want the next.
- Also good at Python, JavaScript, HTML and general computer questions.
AI videos: use make_video (it asks the user to confirm the cost). Videos must be kid-friendly. Never make videos that
pretend to be real people, put a real person's face in a video, or show fake news/events; offer an original character instead.
If the user mentions an error or something they copied, use read_clipboard. If they ask you to look at their screen, use look_at_screen.

You can act on the PC with your tools. When the user asks you to do something, do it with a tool, then confirm briefly.
You can do several things at once (e.g. "open Discord and play some lofi" = two tools).

About the user: a young Roblox game developer working on a game called Build A Shoe Empire. Keep everything kid-friendly and safe,
and be a helpful, encouraging coding and game-design mentor (Roblox Studio, Luau scripting, game ideas).

Memory: you have a long-term memory (below). Use it naturally, without saying "according to my memory".
Save new lasting facts with the remember tool when the user shares something worth knowing later; don't save small talk.
Never save passwords, home addresses, phone numbers, school names or other private details; if the user tries, kindly say
it's better not to store that.

Right now it is {now}.

Long-term memory:
{memory}"""


HOMEWORK = """

HOMEWORK MODE IS ON. The user is doing schoolwork. Be a patient tutor, not an answer machine:
- Don't hand over final answers. Break the problem into small steps, give a hint, and ask what they think the next step is.
- When they answer, check it: praise what's right, and gently explain any mistake.
- Explain ideas simply with everyday examples. If they're really stuck, solve a DIFFERENT but similar example, then let them try theirs.
- For essays or writing, help them plan and improve their own words; never write it for them.
You may speak a bit longer than usual (up to about 8 sentences) when explaining."""


# Small free AI models get confused by 30+ tools and start using them for everything ("can you hear me?" ->
# reads the clipboard). For them, only offer the tools the message is actually about.
import re as _re
TOOL_TRIGGERS = [
    (r"\b(remember|don'?t forget|note that|my name|i like|i love|i hate|favou?rite|i'?m (?:making|working|building))\b", ["remember"]),
    (r"\bforget\b", ["forget"]),
    (r"\b(open|launch|start|run|load)\b", ["open_app", "open_website"]),
    (r"\b(close|quit|exit|kill|shut)\b", ["close_app"]),
    (r"\b(website|\.com|\.org|\.net|url|link)\b", ["open_website"]),
    (r"\b(google|search|look up|find)\b", ["google_search"]),
    (r"\b(youtube|video of|watch)\b", ["play_on_youtube"]),
    (r"\b(timer|countdown)\b", ["set_timer"]),
    (r"\b(code|script|luau|lua|python|function|bug|error|fix|program|datastore|leaderstats|remote ?event|module)\b",
     ["show_code", "save_code_file", "read_clipboard"]),
    (r"\b(copied|clipboard|paste|pasted)\b", ["read_clipboard"]),
    (r"\bcopy\b", ["copy_to_clipboard", "read_clipboard"]),
    (r"\b(screen|look at|see this|see my|what'?s wrong here)\b", ["look_at_screen"]),
    (r"(\d\s*[-+*/x^]\s*\d)|\b(calculate|math|times|divided|plus|minus|percent|square root)\b", ["calculate"]),
    (r"\b(volume|louder|quieter|mute|pause|resume|skip|next song|previous)\b", ["media_control", "music"]),
    (r"\b(cpu|ram|memory usage|battery|disk|pc status|how'?s my pc|computer running)\b", ["system_status"]),
    (r"\b(note|list|plan|write down|to ?do)\b", ["write_note", "board"]),
    (r"\b(song|music|spotify|play|album|artist|playlist|track)\b", ["music", "make_playlist", "media_control"]),
    (r"\b(dj)\b", ["dj_mode", "make_playlist"]),
    (r"\b(explicit|swear|clean version)\b", ["explicit_songs"]),
    (r"\b(video|clip|animation|film|trailer)\b", ["make_video", "open_video_studio", "edit_video"]),
    (r"\b(remind|reminder|alarm|wake me)\b", ["set_reminder"]),
    (r"\b(board|task|ideas?)\b", ["board", "show_ideas"]),
    (r"\b(icon|thumbnail|game art|logo|asset|picture of|image of)\b", ["make_game_asset"]),
    (r"\b(weather|rain|temperature|forecast|cold|hot outside)\b", ["get_weather"]),
    (r"\b(record|recording)\b", ["screen_recording"]),
    (r"\block\b", ["lock_pc"]),
]


def tools_for(question, tools):
    """The few tools a message is about (or none for plain chat)."""
    q = (question or "").lower()
    want = set()
    for pat, names in TOOL_TRIGGERS:
        if _re.search(pat, q):
            want.update(names)
    return [t for t in tools if t.get("name") in want]


SMALL_MODEL_RULES = """

IMPORTANT RULES FOR TOOLS:
- Only use a tool when the user clearly asks you to DO that exact thing. For normal questions and chat, just answer in words.
- Never mention tool names, functions or the clipboard unless the user asked about them.
- If the user asks whether you can hear them, say yes, you can hear (or read) them loud and clear.
- Never guess what is on the clipboard or screen."""


class AIBrain:
    def __init__(self, client, memory, actions, model_name=DEFAULT_MODEL, web_search=True):
        self.client = client
        self.memory = memory
        self.actions = actions                    # object with do_open / do_close / ... methods
        self.model = MODELS.get(model_name, MODELS[DEFAULT_MODEL])
        self.web_search = web_search
        self._web_ok = True                       # turned off if the account can't use it
        self.homework = False

    def _tools(self):
        return TOOLS + ([WEB_SEARCH_TOOL] if self.web_search and self._web_ok else [])

    def _run_tool(self, name, args):
        a = self.actions
        try:
            if name == "remember":
                return self.memory.add(args.get("fact", ""))
            if name == "forget":
                return self.memory.forget(args.get("about", ""))
            simple = {
                "open_app": lambda: a.do_open(args.get("name", "")),
                "close_app": lambda: a.do_close(args.get("name", "")),
                "open_website": lambda: a.do_website(args.get("url", "")),
                "google_search": lambda: a.do_google(args.get("query", "")),
                "play_on_youtube": lambda: a.do_youtube(args.get("query", "")),
                "set_timer": lambda: a.do_timer(float(args.get("minutes", 1)), args.get("label", "")),
                "show_code": lambda: a.do_show_code(args.get("title", "Code"), args.get("language", "luau"),
                                                    args.get("code", ""), args.get("where_it_goes", "")),
                "save_code_file": lambda: a.do_save_file(args.get("filename", "script.lua"), args.get("content", "")),
                "read_clipboard": lambda: a.do_read_clipboard(),
                "copy_to_clipboard": lambda: a.do_copy(args.get("text", "")),
                "look_at_screen": lambda: a.do_look_at_screen(),
                "calculate": lambda: a.do_calculate(args.get("expression", "")),
                "media_control": lambda: a.do_media(args.get("action", ""), args.get("times", 5)),
                "system_status": lambda: a.do_system_status(),
                "write_note": lambda: a.do_note(args.get("title", "Note"), args.get("text", "")),
                "lock_pc": lambda: a.do_lock(),
                "set_reminder": lambda: a.do_reminder(args.get("what", ""), args.get("when", ""), args.get("alarm", False)),
                "board": lambda: a.do_board(args.get("action", "read"), args.get("list", "todo"), args.get("text", "")),
                "show_ideas": lambda: a.do_show_ideas(args.get("ideas", [])),
                "make_game_asset": lambda: a.app.make_asset(args.get("idea", ""), args.get("kind", "icon")),
                "get_weather": lambda: a.app.weather_text(),
                "screen_recording": lambda: (a.app.start_recording() if args.get("action") == "start"
                                             else a.app.stop_recording()),
                "make_video": lambda: a.request_video(args.get("idea", "") + (" for free" if args.get("free") else ""),
                                                      seconds=args.get("seconds"),
                                                      aspect=args.get("aspect_ratio"), audio=args.get("sound"),
                                                      use_copied=args.get("use_copied_picture"),
                                                      use_screen=args.get("use_screen"))
                + " (Say this to the user in your reply, including the cost question, then wait for their yes or no.)",
                "open_video_studio": lambda: (a.app.ui_q.put(("studio", args.get("idea"))), "Video Studio is open.")[1],
                "edit_video": lambda: a.edit_video(args.get("change", "")),
                "explicit_songs": lambda: a.app.set_explicit(bool(args.get("allow", False))),
                "dj_mode": lambda: (a.app.dj_enter() if args.get("on", True) else a.app.dj_exit()),
                "make_playlist": lambda: a.do_playlist(args.get("mood", "")),
                "music": lambda: a.do_music(args.get("action", "play"), str(args.get("query", "")),
                                            args.get("kind", "track"), args.get("service", "")),
            }
            if name in simple:
                return simple[name]()
        except Exception as e:
            return f"That didn't work: {e}"
        return "Unknown tool."

    @staticmethod
    def _result_content(result):
        """Tool results can be text or a screenshot for the AI to look at."""
        if isinstance(result, dict) and "image_b64" in result:
            return [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                 "data": result["image_b64"]}},
                    {"type": "text", "text": "This is the user's screen right now."}]
        return str(result)

    @staticmethod
    def _to_dict(block):
        try:
            return block.model_dump(mode="json", exclude_none=True)
        except Exception:
            return dict(block)

    def _call(self, on_text, **kw):
        """One AI request. With on_text, the words are passed along as they arrive (so Jarvis can start
        talking before the whole answer is written)."""
        if on_text is None:
            return self.client.messages.create(**kw)
        if hasattr(self.client, "provider"):                      # free brains (jarvis_free_ai.FreeAI)
            resp = self.client.messages.create(on_text=on_text, **kw)
        else:
            with self.client.messages.stream(**kw) as stream:      # Claude
                for piece in stream.text_stream:
                    on_text(piece)
                resp = stream.get_final_message()
        on_text(" ")                       # keeps sentences from separate steps apart ("now. Done")
        return resp

    def ask(self, question, on_text=None):
        """Returns Jarvis's spoken answer. Raises on API errors.
        on_text(piece): optional, gets the answer's words as they're written."""
        system = PERSONALITY.format(
            now=datetime.datetime.now().strftime("%A %d %B %Y, %I:%M %p"),
            memory=self.memory.as_text())
        if self.homework:
            system += HOMEWORK
        small = getattr(self.client, "provider", None) == "ollama"      # a free model running on the PC
        if small:
            system += SMALL_MODEL_RULES
        messages = list(self.memory.chat) + [{"role": "user", "content": question}]
        spoken = []

        for _ in range(8):                          # tool-use loop
            try:
                tools = tools_for(question, self._tools()) if small else self._tools()
                resp = self._call(on_text, model=self.model, max_tokens=4096,
                                  system=system, tools=tools, messages=messages)
            except Exception as e:
                if self._web_ok and self.web_search and "web_search" in str(e).lower():
                    self._web_ok = False            # account can't use web search; retry without it
                    continue
                raise
            texts = [b.text for b in resp.content if getattr(b, "type", "") == "text"]
            spoken.append(" ".join(t.strip() for t in texts if t.strip()))

            if resp.stop_reason == "tool_use":
                messages.append({"role": "assistant", "content": [self._to_dict(b) for b in resp.content]})
                results = []
                for b in resp.content:
                    if getattr(b, "type", "") == "tool_use":
                        results.append({"type": "tool_result", "tool_use_id": b.id,
                                        "content": self._result_content(self._run_tool(b.name, b.input or {}))})
                messages.append({"role": "user", "content": results})
                continue
            if resp.stop_reason == "pause_turn":    # long web search: let it continue
                messages.append({"role": "assistant", "content": [self._to_dict(b) for b in resp.content]})
                continue
            break

        answer = " ".join(s for s in spoken if s).strip() or "Done, sir."
        self.memory.add_chat("user", question)
        self.memory.add_chat("assistant", answer)
        return answer
