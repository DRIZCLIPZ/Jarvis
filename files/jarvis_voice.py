"""
Jarvis's voice: Microsoft's natural British neural voices (free, needs internet)
plus a subtle holographic "AI" effect. Falls back to the built-in Windows voice
when offline.
"""

import asyncio
import os
import tempfile
import time
import wave

import numpy as np

VOICES = {
    "Jarvis - British AI (Ryan)":   ("en-GB-RyanNeural", True),
    "Jarvis - British AI (Thomas)": ("en-GB-ThomasNeural", True),
    "British, no effect (Ryan)":    ("en-GB-RyanNeural", False),
    "Offline Windows voice":        (None, False),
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
