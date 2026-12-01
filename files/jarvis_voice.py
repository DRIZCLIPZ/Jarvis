"""
Jarvis's voice: Microsoft's natural British neural voices (free, needs internet)
plus a subtle holographic "AI" effect. Falls back to the built-in Windows voice
when offline.
"""

import asyncio
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
import wave

import numpy as np

VOICES = {
    "Jarvis - British AI (Ryan)":   ("en-GB-RyanNeural", True),
    "Jarvis - British AI (Thomas)": ("en-GB-ThomasNeural", True),
    "British, no effect (Ryan)":    ("en-GB-RyanNeural", False),
    "Custom voice (Fish Audio / ElevenLabs)": ("custom", False),
    "Offline Windows voice":        (None, False),
}
CUSTOM_VOICE = "Custom voice (Fish Audio / ElevenLabs)"
CUSTOM_PROVIDERS = {
    "Fish Audio": "fish.audio: pick any voice in their library (or make your own), copy its link",
    "ElevenLabs": "elevenlabs.io: Voices, pick a voice, copy its Voice ID",
}
DEFAULT_VOICE = "Jarvis - British AI (Ryan)"
RATE = 24000


def ai_effect(x, rate=RATE):
    """Subtle chorus + small metallic room = smooth AI butler."""
    n = len(x)
    # gentle high-pass (removes boom, adds clarity)
    y = np.empty_like(x)
    a = 0.985
    prev_x = prev_y = 0.0
    for i in range(0, n, 4096):                  # chunked loop, quick enough for speech
        seg = x[i:i + 4096]
        out = np.empty_like(seg)
        for k, v in enumerate(seg):
            prev_y = a * (prev_y + v - prev_x)
            prev_x = v
            out[k] = prev_y
        y[i:i + 4096] = out
    x = 0.75 * x + 0.25 * y

    # slow chorus: a slightly delayed, gently wobbling copy
    t = np.arange(n)
    d = (0.009 + 0.0015 * np.sin(2 * np.pi * 0.6 * t / rate)) * rate
    chorus = np.interp(t - d, t, x, left=0)
    out = x + 0.32 * chorus

    # tiny holographic room
    for ms, g in ((23, 0.16), (41, 0.10), (67, 0.07), (97, 0.04)):
        k = int(rate * ms / 1000)
        out[k:] += g * x[:-k]

    out /= max(1e-6, np.abs(out).max())
    return np.tanh(out * 1.15) * 0.92


def _write_wav(path, samples, rate=RATE):
    data = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)


def neural_wav(text, voice_name):
    """Make a .wav of Jarvis saying `text`. Raises if offline."""
    import edge_tts
    import miniaudio

    voice, fx = VOICES.get(voice_name, VOICES[DEFAULT_VOICE])

    async def grab():
        buf = bytearray()
        comm = edge_tts.Communicate(text, voice, rate="+4%", pitch="-4Hz")
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                buf.extend(chunk["data"])
        return bytes(buf)

    mp3 = asyncio.run(grab())
    dec = miniaudio.decode(mp3, output_format=miniaudio.SampleFormat.SIGNED16,
                           nchannels=1, sample_rate=RATE)
    x = np.array(dec.samples, dtype=np.float32) / 32768
    x = np.concatenate([np.zeros(int(RATE * 0.05), np.float32), x])
    if fx:
        x = ai_effect(x)
    path = os.path.join(tempfile.gettempdir(), f"jarvis_say_{int(time.time() * 1000)}.wav")
    _write_wav(path, x)
    return path


# ------------------------------------------------------------------
# Custom voices: Fish Audio or ElevenLabs (your own key, saved only on this PC)
# ------------------------------------------------------------------
def parse_voice_id(provider, text):
    """Accepts a voice's link or its bare ID.
    Fish Audio: https://fish.audio/m/<id>/ (or /app/m/<id>) ; ElevenLabs: the 20-character Voice ID."""
    t = (text or "").strip()
    if provider == "Fish Audio":
        m = re.search(r"fish\.audio/(?:[a-z-]+/)*m/([0-9a-fA-F]{16,64})", t) or re.fullmatch(r"([0-9a-fA-F]{16,64})", t)
    else:
        m = re.search(r"(?i:voice[_-]?id=|voices/)([A-Za-z0-9]{16,40})", t) or re.fullmatch(r"([A-Za-z0-9]{16,40})", t)
    return m.group(1) if m else None


class VoiceError(Exception):
    pass


def _post(url, headers, body, timeout=25):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers=dict(headers, **{"Content-Type": "application/json",
                                                          "User-Agent": "Jarvis"}))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8", "replace"))
            msg = msg.get("message") or (msg.get("detail") or {}).get("message") or str(msg)
        except Exception:
            msg = ""
        raise VoiceError({401: "the voice key is wrong", 402: "the voice account is out of credit",
                          403: "that key isn't allowed to use this voice", 404: "that voice wasn't found",
                          422: "that voice ID looks wrong", 429: "too many voice requests, slow down"}
                         .get(e.code, f"voice service error {e.code}") + (f" ({msg[:120]})" if msg else "")) from None
    except (urllib.error.URLError, OSError) as e:
        raise VoiceError("couldn't reach the voice service (" + str(getattr(e, "reason", e))[:100] + ")") from None


def custom_audio(text, cfg):
    provider, key = cfg.get("provider", "Fish Audio"), (cfg.get("key") or "").strip()
    vid = parse_voice_id(provider, cfg.get("voice_id", ""))
    if not key:
        raise VoiceError("no voice key set")
    if not vid:
        raise VoiceError("no voice picked")
    if provider == "Fish Audio":
        body = {"text": text, "reference_id": vid, "format": "wav", "latency": "balanced",
                "prosody": {"speed": float(cfg.get("speed", 1.0))}}
        try:
            return _post("https://api.fish.audio/v1/tts", {"Authorization": "Bearer " + key}, body)
        except VoiceError as e:
            if "out of credit" not in str(e):
                raise
            # no paid credit: try Fish Audio's free developer model instead
            return _post("https://api.fish.audio/v1/tts", {"Authorization": "Bearer " + key,
                                                            "model": "s2.1-pro-free"}, body)
    body = {"text": text, "model_id": cfg.get("model") or "eleven_flash_v2_5",
            "voice_settings": {"stability": 0.5, "similarity_boost": 0.8}}
    pcm = _post(f"https://api.elevenlabs.io/v1/text-to-speech/{vid}?output_format=pcm_24000",
                {"xi-api-key": key, "Accept": "audio/pcm"}, body)
    return ("pcm", pcm)


def decode_audio(data):
    """WAV, raw 24 kHz PCM, or (if the mp3 decoder is available) MP3 -> float samples at RATE.
    WAV and PCM need nothing extra, so custom voices work even without miniaudio."""
    import io
    if isinstance(data, tuple):                      # ("pcm", bytes): 16-bit mono at 24 kHz
        raw = data[1][: len(data[1]) // 2 * 2]
        return np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    if data[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(data)) as w:
                ch, sw, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
                frames = w.readframes(n)
        except Exception:
            frames = None
        if frames is not None and sw == 2:
            x = np.frombuffer(frames[: len(frames) // (2 * ch) * 2 * ch], "<i2").astype(np.float32) / 32768
            if ch > 1:
                x = x.reshape(-1, ch).mean(1)
            if rate != RATE and len(x):
                x = np.interp(np.arange(0, len(x), rate / RATE), np.arange(len(x)), x).astype(np.float32)
            return x
    try:
        import miniaudio
        dec = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=RATE)
        return np.array(dec.samples, dtype=np.float32) / 32768
    except ImportError:
        raise VoiceError("Jarvis's audio decoder is missing (update Jarvis)") from None
    except Exception:
        raise VoiceError("the voice service sent back something that isn't audio") from None


def custom_wav(text, cfg):
    """Make a .wav of Jarvis saying `text` in your custom voice. Raises VoiceError with a friendly reason."""
    x = decode_audio(custom_audio(text, cfg))
    if not len(x):
        raise VoiceError("the voice came back empty")
    x = np.concatenate([np.zeros(int(RATE * 0.05), np.float32), x])
    if cfg.get("fx"):
        x = ai_effect(x)
    path = os.path.join(tempfile.gettempdir(), f"jarvis_say_{int(time.time() * 1000)}.wav")
    _write_wav(path, x)
    return path
