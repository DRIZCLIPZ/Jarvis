"""
Free AI brains for Jarvis, made to look exactly like the Claude client to the rest of the app
(client.messages.create(...) -> response with .content blocks and .stop_reason), so every feature
that uses the brain (chat, tools, DJ picks, video prompt help) works with them unchanged.

  * "ollama": a free AI model that runs ON YOUR PC (no account, no key, works offline).
  * "gemini": Google's Gemini with a free API key from aistudio.google.com (needs internet).
"""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
import uuid

OLLAMA_URL = "http://127.0.0.1:11434"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"

# name shown in Jarvis -> (Ollama model, download size)
OLLAMA_MODELS = {
    "Smart (needs 16 GB RAM, 5 GB download)": ("qwen3:8b", "5.2 GB"),
    "Fast (any PC, 2.5 GB download)": ("qwen3:4b", "2.6 GB"),
}
GEMINI_DEFAULT = "gemini-flash-latest"


class FreeAIError(Exception):
    pass


# ---------------------------------------------------------------- response objects (Claude-shaped)
class _Block:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def model_dump(self, **_):
        return {k: v for k, v in self.__dict__.items() if v is not None}


class _Resp:
    def __init__(self, content, stop_reason):
        self.content, self.stop_reason = content, stop_reason


def _clean(text):
    """Small local models sometimes 'think out loud' in <think> tags; Jarvis shouldn't say that."""
    text = re.sub(r"(?s)<think>.*?</think>", "", text or "")
    return re.sub(r"(?s)^.*?</think>", "", text).strip()


# ---------------------------------------------------------------- helpers
def _http(url, body=None, headers=None, timeout=120, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data else "GET"),
                                 headers=dict({"Content-Type": "application/json", "User-Agent": "Jarvis"},
                                              **(headers or {})))
    return urllib.request.urlopen(req, timeout=timeout)


def _why(e):
    """A short, useful reason for a network error (so the message isn't just 'internet?')."""
    r = getattr(e, "reason", e)
    t = f"{type(r).__name__}: {r}"
    if "CERTIFICATE" in t.upper() or "SSL" in t.upper():
        return "a security certificate problem (" + str(r)[:90] + "). Update Jarvis, or open google.com in Edge once"
    if "timed out" in t.lower() or "timeout" in t.lower():
        return "it took too long to answer (slow or blocked internet)"
    if "getaddrinfo" in t or "Name or service" in t or "11001" in t:
        return "your PC couldn't find Google's server (no internet, or it's blocked on this network)"
    if "refused" in t.lower() or "10061" in t:
        return "the connection was refused (a firewall, VPN or parental control might be blocking it)"
    if "reset" in t.lower() or "10054" in t or "forcibly closed" in t:
        return "the connection was cut off (a firewall, VPN or parental control might be blocking it)"
    return t[:140]


def _tools_openai(tools, strict_schema=False):
    out = []
    for t in tools or []:
        if "input_schema" in t:                       # skip Claude-only tools like web search
            fn = {"name": t["name"], "description": t.get("description", "")}
            schema = t["input_schema"]
            if schema.get("properties") or not strict_schema:
                fn["parameters"] = schema             # Gemini rejects empty parameter lists, so leave those out
            out.append({"type": "function", "function": fn})
    return out


def _text_of(content):
    if isinstance(content, str):
        return content
    parts = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            parts.append(b.get("text", ""))
    return "\n".join(parts)


def _images_of(content):
    if isinstance(content, str):
        return []
    return [b["source"]["data"] for b in content or []
            if isinstance(b, dict) and b.get("type") == "image" and b.get("source", {}).get("data")]


# ---------------------------------------------------------------- Ollama (runs on the PC)
def ollama_running(timeout=2):
    try:
        with _http(OLLAMA_URL + "/api/version", timeout=timeout) as r:
            return json.loads(r.read().decode()).get("version") or True
    except Exception:
        return False


def _ollama_exe():
    for p in (os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama app.exe"),
              os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"),
              os.path.join(os.environ.get("ProgramFiles", ""), "Ollama", "ollama app.exe")):
        if p and os.path.exists(p):
            return p
    return None


def ollama_installed():
    import shutil
    return bool(_ollama_exe() or shutil.which("ollama"))


def start_ollama(wait=20):
    """Starts Ollama if it's installed but not running. Returns True when it answers."""
    if ollama_running():
        return True
    import shutil
    exe = _ollama_exe() or shutil.which("ollama")
    if not exe:
        return False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if exe.lower().endswith("ollama.exe"):
            subprocess.Popen([exe, "serve"], creationflags=flags, close_fds=True)
        else:
            subprocess.Popen([exe], creationflags=flags, close_fds=True)
    except Exception:
        return False
    end = time.time() + wait
    while time.time() < end:
        if ollama_running():
            return True
        time.sleep(0.7)
    return False


def install_ollama(log=None):
    """Installs Ollama with winget (Windows' own app installer). Takes a few minutes."""
    if ollama_installed():
        return True
    log and log("Installing the free AI engine (Ollama)… this takes a few minutes.")
    try:
        r = subprocess.run(["winget", "install", "-e", "--id", "Ollama.Ollama", "--silent",
                            "--accept-package-agreements", "--accept-source-agreements"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError:
        raise FreeAIError("couldn't find Windows' app installer (winget). Install Ollama from ollama.com, "
                          "then press SET UP again") from None
    except subprocess.TimeoutExpired:
        raise FreeAIError("installing Ollama took too long. Install it from ollama.com, then press SET UP again") from None
    if not ollama_installed() and r.returncode != 0:
        raise FreeAIError("Ollama didn't install (" + (r.stdout or r.stderr or "").strip()[-160:] + ")")
    return True


def ollama_has(model):
    try:
        with _http(OLLAMA_URL + "/api/tags", timeout=5) as r:
            names = [m.get("name", "") for m in json.loads(r.read().decode()).get("models", [])]
        return any(n == model or n == model + ":latest" for n in names)
    except Exception:
        return False


MY_MODEL = "Use my model: "


def my_ollama_models():
    """Models you already have in Ollama that can use tools (open apps, show code...). Biggest first."""
    try:
        with _http(OLLAMA_URL + "/api/tags", timeout=4) as r:
            models = json.loads(r.read().decode()).get("models", [])
    except Exception:
        return []
    out = []
    for m in sorted(models, key=lambda m: -int(m.get("size") or 0)):
        name = m.get("name", "")
        if not name or "embed" in name:
            continue
        try:
            with _http(OLLAMA_URL + "/api/show", {"model": name}, timeout=6) as r:
                caps = json.loads(r.read().decode()).get("capabilities")
        except Exception:
            caps = None
        if caps is None or "tools" in caps:          # older Ollama doesn't say: allow it
            out.append(name)
    return out


def model_for(choice):
    """Dropdown text -> Ollama model name."""
    if choice and choice.startswith(MY_MODEL):
        return choice[len(MY_MODEL):]
    return OLLAMA_MODELS.get(choice, (choice,))[0]


def pull_ollama(model, progress=None, cancel=None):
    """Downloads a model into Ollama. progress(done_bytes, total_bytes, status_text)."""
    try:
        r = _http(OLLAMA_URL + "/api/pull", {"model": model, "stream": True}, timeout=60)
    except Exception as e:
        raise FreeAIError(f"couldn't talk to Ollama ({e})") from None
    with r:
        for line in r:
            if cancel and cancel():
                raise FreeAIError("cancelled")
            try:
                d = json.loads(line.decode())
            except Exception:
                continue
            if d.get("error"):
                raise FreeAIError(d["error"])
            if progress:
                progress(int(d.get("completed") or 0), int(d.get("total") or 0), d.get("status", ""))
    if not ollama_has(model):
        raise FreeAIError("the download didn't finish, try again")
    return True


def warm_up(model):
    """Loads the model into memory in the background, so the first question gets a fast answer."""
    try:
        if ollama_running(timeout=1):
            _http(OLLAMA_URL + "/api/generate", {"model": model, "keep_alive": "30m"}, timeout=120).read()
    except Exception:
        pass


def pick_ollama_model():
    """Bigger model only on PCs with plenty of memory."""
    try:
        import psutil
        gb = psutil.virtual_memory().total / 2 ** 30
    except Exception:
        gb = 8
    return list(OLLAMA_MODELS)[0] if gb >= 15 else list(OLLAMA_MODELS)[1]


# ---------------------------------------------------------------- the client
class FreeAI:
    """Use like anthropic.Anthropic(): client.messages.create(model=..., system=..., messages=..., tools=...)."""

    def __init__(self, provider, model=None, key=None):
        self.provider = provider
        self.key = key
        self.model = model or (OLLAMA_MODELS[pick_ollama_model()][0] if provider == "ollama" else GEMINI_DEFAULT)
        self.messages = self
        self._gemini_models_tried = False

    @property
    def label(self):
        return (f"the free brain on your PC ({self.model})" if self.provider == "ollama"
                else f"free Gemini ({self.model})")

    # Claude-style entry point. `model` from the caller is ignored (it's a Claude model name).
    def create(self, model=None, max_tokens=1024, system="", messages=(), tools=None, on_text=None, **_):
        if self.provider == "ollama":
            return self._ollama(system, messages, tools, max_tokens, on_text)
        r = self._gemini(system, messages, tools, max_tokens)
        if on_text:
            for b in r.content:
                if b.type == "text":
                    on_text(b.text)
        return r

    # ----- convert Claude-style messages -----
    def _convert(self, system, messages, native):
        out = [{"role": "system", "content": system}] if system else []
        id_to_name = {}
        for m in messages:
            role, content = m.get("role"), m.get("content")
            if role == "assistant":
                text, calls = [], []
                for b in (content if isinstance(content, list) else [{"type": "text", "text": content or ""}]):
                    if b.get("type") == "text" and b.get("text"):
                        text.append(b["text"])
                    elif b.get("type") == "tool_use":
                        id_to_name[b.get("id")] = b.get("name")
                        args = b.get("input") or {}
                        calls.append({"function": {"name": b.get("name"), "arguments": args}} if native else
                                     {"id": b.get("id"), "type": "function",
                                      "function": {"name": b.get("name"), "arguments": json.dumps(args)}})
                msg = {"role": "assistant", "content": " ".join(text)}
                if calls:
                    msg["tool_calls"] = calls
                out.append(msg)
                continue
            # user turn: plain text, pictures, or tool results
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content or ""}]
            later_images = []
            for b in blocks:
                if b.get("type") == "tool_result":
                    res = b.get("content")
                    imgs = _images_of(res)
                    txt = _text_of(res) if not isinstance(res, str) else res
                    if imgs:
                        txt = (txt + " (The screenshot is attached below.)").strip()
                        later_images += imgs
                    if native:
                        out.append({"role": "tool", "content": txt or "done",
                                    "tool_name": id_to_name.get(b.get("tool_use_id"), "")})
                    else:
                        out.append({"role": "tool", "tool_call_id": b.get("tool_use_id"), "content": txt or "done"})
            text = _text_of([b for b in blocks if b.get("type") == "text"])
            imgs = _images_of(blocks) + later_images
            if text or imgs:
                if native:
                    msg = {"role": "user", "content": text or "Here is the screenshot."}
                    if imgs:
                        msg["images"] = imgs
                elif imgs:
                    msg = {"role": "user", "content": ([{"type": "text", "text": text}] if text else []) +
                           [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + i}} for i in imgs]}
                else:
                    msg = {"role": "user", "content": text}
                out.append(msg)
        return out

    @staticmethod
    def _response(text, calls):
        content = []
        text = _clean(text)
        if text:
            content.append(_Block(type="text", text=text))
        for name, args, cid in calls:
            content.append(_Block(type="tool_use", id=cid or ("toolu_" + uuid.uuid4().hex[:20]),
                                  name=name, input=args if isinstance(args, dict) else {}))
        return _Resp(content, "tool_use" if calls else "end_turn")

    # ----- Ollama -----
    def _ollama(self, system, messages, tools, max_tokens, on_text=None):
        if not ollama_running() and not start_ollama():
            raise FreeAIError("the free AI engine (Ollama) isn't running. Open Settings, Free AI brain, and press SET UP")
        body = {"model": self.model, "messages": self._convert(system, messages, native=True), "stream": False,
                "options": {"num_ctx": 12288, "num_predict": max(256, min(int(max_tokens), 4096)), "temperature": 0.6},
                "keep_alive": "30m"}
        ot = _tools_openai(tools)
        if ot:
            body["tools"] = ot
        if self.model.startswith(("qwen3", "deepseek-r1")):
            body["think"] = False                     # answer straight away (much faster)
        has_images = any(m.get("images") for m in body["messages"])
        if on_text and not has_images:
            try:
                return self._ollama_stream(body, on_text)
            except FreeAIError:
                raise
            except urllib.error.HTTPError:
                pass                                   # fall through to the normal request for a clear error
            except (urllib.error.URLError, OSError) as e:
                raise FreeAIError("couldn't reach the free AI engine: " + _why(e)) from None
        try:
            with _http(OLLAMA_URL + "/api/chat", body, timeout=300) as r:
                d = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")
            if has_images:                            # this model can't see pictures: drop them and explain
                for m in body["messages"]:
                    if m.pop("images", None):
                        m["content"] += " (Screenshot not available: this free brain can't see images. Tell the user.)"
                with _http(OLLAMA_URL + "/api/chat", body, timeout=300) as r:
                    d = json.loads(r.read().decode())
            elif "not found" in msg:
                raise FreeAIError(f"the free AI model ({self.model}) isn't downloaded yet. "
                                  "Open Settings, Free AI brain, and press SET UP") from None
            else:
                raise FreeAIError(f"the free AI engine had a problem: {msg[:160]}") from None
        except (urllib.error.URLError, OSError) as e:
            raise FreeAIError("couldn't reach the free AI engine: " + _why(e)) from None
        m = d.get("message") or {}
        calls = []
        for c in m.get("tool_calls") or []:
            f = c.get("function") or {}
            args = f.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            calls.append((f.get("name", ""), args or {}, c.get("id")))
        return self._response(m.get("content", ""), calls)

    def _ollama_stream(self, body, on_text):
        """Same as a normal request, but passes the words on as Ollama writes them."""
        body = dict(body, stream=True)
        text, calls, in_think = [], [], False
        with _http(OLLAMA_URL + "/api/chat", body, timeout=300) as r:
            for line in r:
                try:
                    d = json.loads(line.decode())
                except Exception:
                    continue
                if d.get("error"):
                    raise FreeAIError("the free AI engine had a problem: " + str(d["error"])[:160])
                m = d.get("message") or {}
                piece = m.get("content") or ""
                if piece:
                    text.append(piece)
                    # don't speak a model's hidden <think> notes
                    if "<think>" in piece:
                        in_think = True
                    if not in_think:
                        on_text(piece)
                    if "</think>" in piece:
                        in_think = False
                        after = piece.split("</think>", 1)[1]
                        if after.strip():
                            on_text(after)
                for c in m.get("tool_calls") or []:
                    f = c.get("function") or {}
                    args = f.get("arguments")
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    calls.append((f.get("name", ""), args or {}, c.get("id")))
                if d.get("done"):
                    break
        return self._response("".join(text), calls)

    # ----- Gemini (OpenAI-compatible endpoint) -----
    def _gemini_pick_model(self):
        """If the default name stops working, ask Google which Flash models this key can use."""
        self._gemini_models_tried = True
        try:
            with _http(GEMINI_URL + "/models", headers={"Authorization": "Bearer " + (self.key or "")}, timeout=15) as r:
                ids = [m.get("id", "").replace("models/", "") for m in json.loads(r.read().decode()).get("data", [])]
        except Exception:
            return None
        good = [i for i in ids if "flash" in i and not re.search(r"image|tts|audio|live|embed|lite", i)]

        def ver(i):
            n = re.findall(r"\d+(?:\.\d+)?", i)
            return ("preview" not in i and "exp" not in i, float(n[0]) if n else 0)   # stable first, then newest
        good.sort(key=ver, reverse=True)
        return good[0] if good else None

    def _gemini(self, system, messages, tools, max_tokens):
        if not self.key:
            raise FreeAIError("no Gemini key set")
        body = {"model": self.model, "messages": self._convert(system, messages, native=False),
                "max_tokens": int(max_tokens)}
        ot = _tools_openai(tools, strict_schema=True)
        if ot:
            body["tools"] = ot
        for attempt in range(2):
            try:
                with _http(GEMINI_URL + "/chat/completions", body,
                           headers={"Authorization": "Bearer " + self.key}, timeout=120) as r:
                    d = json.loads(r.read().decode())
                break
            except urllib.error.HTTPError as e:
                msg = e.read().decode("utf-8", "replace")
                if e.code in (400, 404) and "model" in msg.lower() and not self._gemini_models_tried:
                    new = self._gemini_pick_model()
                    if new and new != self.model:
                        self.model = body["model"] = new
                        continue
                if e.code in (401, 403) or "API key" in msg:
                    raise FreeAIError("the Gemini key is wrong") from None
                if e.code == 429:
                    raise FreeAIError("the free Gemini limit is used up for now. Try again in a minute "
                                      "(or tomorrow if it's the daily limit)") from None
                raise FreeAIError(f"Gemini error {e.code}: {msg[:160]}") from None
            except (urllib.error.URLError, OSError) as e:
                raise FreeAIError("couldn't reach Gemini: " + _why(e)) from None
        ch = (d.get("choices") or [{}])[0]
        m = ch.get("message") or {}
        calls = []
        for c in m.get("tool_calls") or []:
            f = c.get("function") or {}
            try:
                args = json.loads(f.get("arguments") or "{}")
            except Exception:
                args = {}
            calls.append((f.get("name", ""), args, c.get("id")))
        content = m.get("content")
        if isinstance(content, list):
            content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
        return self._response(content or "", calls)


def test_brain(client):
    """Quick 'are you there?' check. Returns the reply text or raises FreeAIError."""
    r = client.messages.create(system="You are Jarvis. Reply in five words or fewer.",
                               messages=[{"role": "user", "content": "Say hello."}], max_tokens=60)
    return " ".join(b.text for b in r.content if getattr(b, "type", "") == "text") or "(no words)"

