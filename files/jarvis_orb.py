"""
Holographic golden orb for Jarvis.
Renders each frame with numpy + Pillow: a 3D shell of glowing debris and
circuit fragments, broken orbit rings, light spokes and a swirling core,
with a bloom/glow pass on top.
"""

import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def _rot(ax, ay, az):
    cx, sx = math.cos(ax), math.sin(ax)
    cy, sy = math.cos(ay), math.sin(ay)
    cz, sz = math.cos(az), math.sin(az)
    rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return rz @ ry @ rx


class Orb:
    # (energy, spin speed, chaos, pulse speed) for each mood
    MOODS = {
        "idle":      (0.75, 0.35, 0.00, 1.5),
        "listening": (1.00, 0.70, 0.05, 4.0),
        "thinking":  (1.10, 1.80, 0.25, 6.0),
        "speaking":  (1.25, 0.90, 0.08, 9.0),
        "dj":        (1.20, 1.10, 0.10, 0.0),
    }

    def __init__(self, size=340, seed=7):
        self.size = size
        rnd = np.random.default_rng(seed)
        random.seed(seed)

        # --- shell of glowing debris (fibonacci sphere + jitter) ---
        n = 1700
        i = np.arange(n) + 0.5
        phi = np.arccos(1 - 2 * i / n)
        theta = math.pi * (1 + 5 ** 0.5) * i
        r = rnd.uniform(0.80, 1.03, n) ** 0.6
        self.pts = np.stack([np.cos(theta) * np.sin(phi) * r,
                             np.sin(theta) * np.sin(phi) * r,
                             np.cos(phi) * r], 1)
        self.pt_bright = rnd.uniform(0.25, 1.0, n) ** 2
        self.pt_twinkle = rnd.uniform(0, 6.28, n)

        # --- circuit fragments: short dashes and L-shapes along the shell ---
        segs = []
        for _ in range(420):
            lat = rnd.uniform(-1.35, 1.35)
            lon = rnd.uniform(0, 6.283)
            rr = rnd.uniform(0.84, 1.02)
            length = rnd.uniform(0.04, 0.20)
            horiz = rnd.random() < 0.65
            pts = [(lat, lon)]
            pts.append((lat, lon + length) if horiz else (lat + length, lon))
            if rnd.random() < 0.35:                      # L-shaped trace
                la, lo = pts[-1]
                pts.append((la + length * 0.6, lo) if horiz else (la, lo + length * 0.6))
            xyz = [(math.cos(a) * math.cos(o) * rr, math.sin(a) * rr, math.cos(a) * math.sin(o) * rr)
                   for a, o in pts]
            segs.append((np.array(xyz), rnd.uniform(0.35, 1.0)))
        self.segs = segs
        # the same circuit lines packed into one array, so they can all be projected at once
        self.seg_pts = np.concatenate([xyz for xyz, _ in segs]).astype(np.float64)
        self.seg_len = np.array([len(xyz) for xyz, _ in segs])
        self.seg_start = np.concatenate([[0], np.cumsum(self.seg_len)[:-1]])
        self.seg_b = np.array([b for _, b in segs])
        self.seg_owner = np.repeat(np.arange(len(segs)), self.seg_len)

        # --- broken orbit rings (tilt, radius, speed, gaps) ---
        self.rings = []
        for tilt, rad, spd, w in ((1.25, 1.12, 0.40, 2), (0.55, 0.98, -0.65, 1),
                                  (1.9, 1.20, 0.25, 1), (0.15, 0.62, 1.1, 2)):
            gaps = sorted(rnd.uniform(0, 6.283, 6))
            self.rings.append((tilt, rad, spd, w, gaps))

        # --- light spokes from the core ---
        self.spokes = [(rnd.uniform(0, 6.283), rnd.uniform(-0.6, 0.6), rnd.uniform(0.9, 1.25))
                       for _ in range(9)]

        # --- background disc (soft) ---
        yy, xx = np.mgrid[0:size, 0:size]
        d = np.hypot(xx - size / 2, yy - size / 2) / (size / 2)
        self.disc = np.clip(1 - d, 0, 1) ** 1.5 * 0.08

        # gold colour ramp: black -> deep orange -> gold -> warm white
        ramp = np.linspace(0, 1, 256)
        self.lut_r = np.clip(ramp * 2.2, 0, 1) * 255
        self.lut_g = np.clip(ramp ** 1.3 * 1.55, 0, 1) * 235
        self.lut_b = np.clip((ramp - 0.55) * 1.9, 0, 1) ** 1.4 * 200

        # DJ palettes: hot magenta and electric cyan, blended over time
        def ramp(r, g, b):
            x = np.linspace(0, 1, 256)
            base = np.clip(x * 2.3, 0, 1)
            hot = np.clip((x - 0.6) * 2.2, 0, 1) ** 1.3          # tips go white-hot
            return [np.clip(base * c + hot * (255 - c), 0, 255) for c in (r, g, b)]
        self.dj_a = ramp(255, 30, 150)
        self.dj_b = ramp(30, 220, 255)
        self.dj_c = ramp(140, 60, 255)

        self.t = 0.0
        self.e = 0.75                    # smoothed energy
        self.mood = "idle"

    # -------------------------------------------------------------
    def frame(self, dt=0.033, mood="idle", boot=1.0, palette="gold", bpm=0):
        """boot goes 0 -> 1 during the boot-up sequence (1 = fully online)."""
        S = self.size
        # --- boot-up phases ---
        conv = min(1.0, boot / 0.4)                      # debris flies in
        spread = 1 + 3.5 * (1 - conv) ** 2
        grow = max(0.0, min(1.0, (boot - 0.38) / 0.3))   # rings + circuits unfold
        grow = 1 - (1 - grow) ** 3
        flash = math.exp(-((boot - 0.43) / 0.05) ** 2) if boot < 1 else 0.0
        if boot < 1:
            mood = "thinking" if boot > 0.4 else "idle"
        tgt_e, spin, chaos, pspeed = self.MOODS.get(mood, self.MOODS["idle"])
        self.e += (tgt_e - self.e) * 0.12
        self.t += dt * spin
        t, e = self.t, self.e
        real_t = getattr(self, "_rt", 0) + dt
        self._rt = real_t
        pulse = 1 + 0.035 * math.sin(real_t * pspeed) * (2 if mood == "speaking" else 1)
        beat = 0.0
        if bpm:                                           # thump on every beat
            beat = math.exp(-((real_t * bpm / 60.0) % 1.0) * 7)
            pulse = 1 + 0.07 * beat + (0.03 * math.sin(real_t * 9) if mood == "speaking" else 0)
            e = e * (0.85 + 0.35 * beat)

        R = _rot(0.35 + 0.15 * math.sin(t * 0.3), t, 0.12)
        scale = S * 0.33 * pulse
        c = S / 2

        # lines are drawn at 2x size and shrunk, so they come out smooth (anti-aliased) instead of jagged
        SS = 2
        lw = max(1.0, S / 260)                             # line thickness grows with the core's size
        W1, W2 = max(1, round(lw * SS)), max(2, round(lw * 2 * SS))
        layer = Image.new("L", (S * SS, S * SS), 0)
        draw = ImageDraw.Draw(layer)

        def proj(xyz):
            p = xyz @ R.T
            persp = 1 / (1 - p[..., 2] * 0.25)
            return (c + p[..., 0] * scale * persp, c + p[..., 1] * scale * persp, p[..., 2])

        # circuit fragments (all projected in one go, then drawn)
        k_seg = spread * (1 + chaos * 0.15 * np.sin(real_t * 7 + self.seg_b * 20)) if chaos else \
            np.full(len(self.seg_b), spread)
        x, y, z = proj(self.seg_pts * k_seg[self.seg_owner][:, None])
        zmean = np.add.reduceat(z, self.seg_start) / self.seg_len
        vals = np.minimum(255, 210 * self.seg_b * (0.35 + 0.65 * (zmean + 1) / 2) * e * (0.25 + 0.75 * grow)).astype(int)
        xs, ys = (x * SS).tolist(), (y * SS).tolist()
        line = draw.line
        for st, ln, v in zip(self.seg_start.tolist(), self.seg_len.tolist(), vals.tolist()):
            line(list(zip(xs[st:st + ln], ys[st:st + ln])), fill=v, width=W1)

        # broken rings
        for tilt, rad, spd, w, gaps in self.rings:
            a = np.linspace(0, 6.283, 260) + t * spd * 2
            ring = np.stack([np.cos(a) * rad, np.zeros_like(a), np.sin(a) * rad], 1) * grow
            ring = ring @ _rot(tilt, 0, tilt * 0.5).T
            x, y, z = proj(ring)
            base = (np.linspace(0, 6.283, 260) % 6.283)
            keep = np.ones(260, bool)
            for g in gaps:
                keep &= ~((base > g) & (base < g + 0.35))
            pts = list(zip((x * SS).tolist(), (y * SS).tolist()))
            seg_ok = keep[:-1] & keep[1:]
            vals = np.minimum(255, (90 + 110 * (z + 1) / 2) * e * grow).astype(int).tolist()
            # draw each unbroken stretch in short runs (few calls, brightness still follows depth)
            k = 0
            while k < 259:
                if not seg_ok[k]:
                    k += 1
                    continue
                end = k
                while end < 259 and seg_ok[end] and end - k < 12:
                    end += 1
                draw.line(pts[k:end + 1], fill=vals[(k + end) // 2], width=max(1, round(w * lw * SS)))
                k = end

        # spokes
        for ang, el, ln in self.spokes:
            a = ang + t * 0.2
            end = np.array([[math.cos(a) * math.cos(el) * ln, math.sin(el) * ln,
                             math.sin(a) * math.cos(el) * ln]])
            x, y, _ = proj(end)
            x = c + (x[0] - c) * grow
            y = c + (y[0] - c) * grow
            draw.line([(c * SS, c * SS), (x * SS, y * SS)], fill=int(70 * e * grow + 160 * flash), width=W1)

        # swirling core ribbon
        u = np.linspace(0, 6.283 * 3, 500)
        rr = 0.22 + 0.05 * np.sin(u * 2.5 + real_t * 3)
        core = np.stack([np.cos(u) * rr, np.sin(u * 1.5 + t * 2) * 0.12, np.sin(u) * rr], 1)
        x, y, _ = proj(core @ _rot(t * 1.7, t * 0.9, 0).T)
        draw.line(list(zip((x * SS).tolist(), (y * SS).tolist())), fill=int(min(255, 240 * e)), width=W2)

        arr = np.asarray(layer.reduce(SS), dtype=np.float32) * (1.25 / 255)   # shrink = smooth edges

        # debris points (additive)
        x, y, z = proj(self.pts * spread * (1 + chaos * 0.08 * np.sin(real_t * 9 + self.pt_twinkle)[:, None]))
        ok = (x >= 1) & (x < S - 2) & (y >= 1) & (y < S - 2)
        tw = 0.6 + 0.4 * np.sin(real_t * 3 + self.pt_twinkle)
        val = (self.pt_bright * tw * (0.25 + 0.75 * (z + 1) / 2) * e * (0.3 + 0.7 * conv))[ok]
        x, y = x[ok], y[ok]
        x0, y0 = x.astype(np.int32), y.astype(np.int32)
        fx, fy = x - x0, y - y0
        i00 = y0 * S + x0
        idx = np.concatenate([i00, i00 + 1, i00 + S, i00 + S + 1])
        wt = np.concatenate([(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy]) * np.tile(val, 4) * 1.3
        arr += np.bincount(idx, wt, minlength=S * S).reshape(S, S).astype(np.float32)

        # hot core glow
        yy, xx = np.ogrid[0:S, 0:S]
        d2 = ((xx - c) ** 2 + (yy - c) ** 2) / (S * 0.06) ** 2
        spark = 0.28 if boot >= 1 else 0.15 + 0.5 * conv * (0.6 + 0.4 * math.sin(real_t * 40))
        arr += np.exp(-d2) * spark * e * pulse
        if flash > 0.01:                                  # the burst
            arr += np.exp(-d2 / (1 + 5 * flash)) * 1.1 * flash
        if 0.4 < boot < 0.95:                             # shockwave ring
            k = (boot - 0.4) / 0.55
            sw = Image.new("L", (S * 2, S * 2), 0)
            rr = (15 + k * S * 0.62) * 2
            ImageDraw.Draw(sw).ellipse((c * 2 - rr, c * 2 - rr, c * 2 + rr, c * 2 + rr),
                                       outline=int(255 * (1 - k) ** 1.5), width=max(3, round(3 * lw * 2)))
            arr += np.asarray(sw.reduce(2), np.float32) / 255

        # bloom: two blur passes done at half size for speed
        small = Image.fromarray(np.clip(arr * 255, 0, 255).astype(np.uint8)).resize((S // 2, S // 2), Image.BILINEAR)
        g1 = np.asarray(small.filter(ImageFilter.GaussianBlur(2 * max(1.0, S / 250))).resize((S, S), Image.BILINEAR), np.float32) / 255
        g2 = np.asarray(small.filter(ImageFilter.GaussianBlur(9 * max(1.0, S / 250))).resize((S, S), Image.BILINEAR), np.float32) / 255
        out = arr * 0.9 + g1 * 1.1 + g2 * 1.4 * e + self.disc

        idx = np.clip(out * 255 * 0.8, 0, 255).astype(np.uint8)
        if palette == "dj":
            k = 0.5 + 0.5 * math.sin(real_t * 1.6)
            j = 0.5 + 0.5 * math.sin(real_t * 0.7 + 2)
            lr, lg, lb = [(a * (1 - k) + b * k) * (1 - 0.35 * j) + c * 0.35 * j
                          for a, b, c in zip(self.dj_a, self.dj_b, self.dj_c)]
        else:
            lr, lg, lb = self.lut_r, self.lut_g, self.lut_b
        rgb = np.stack([lr[idx], lg[idx], lb[idx]], -1)
        rgb = np.maximum(rgb, 3).astype(np.uint8)       # match the window's #030303 background (no visible box)
        return Image.fromarray(rgb, "RGB")


# ------------------------------------------------------------------
# Boot-up sound (made from maths, no sound files needed)
# ------------------------------------------------------------------
BOOT_SECONDS = 3.2


def make_boot_sound(path, rate=44100):
    import wave
    n = int(rate * (BOOT_SECONDS + 1.2))
    t = np.arange(n) / rate
    out = np.zeros(n)
    rng = np.random.default_rng(3)
    hit = BOOT_SECONDS * 0.43                      # same moment as the light burst

    # 1. power-up sweep: rising tone + whoosh until the burst
    rise = np.clip(t / hit, 0, 1)
    env = rise ** 2 * (t < hit)
    freq = 55 + 420 * rise ** 2.5
    phase = 2 * np.pi * np.cumsum(freq) / rate
    out += env * (0.35 * np.sin(phase) + 0.15 * np.sin(phase * 2.01))
    noise = rng.standard_normal(n)
    noise = np.convolve(noise, np.ones(30) / 30, "same")        # soften to a whoosh
    out += env * noise * 0.5

    # 2. the burst: deep boom + sparkle
    after = np.clip(t - hit, 0, None)
    on = t >= hit
    out += on * np.exp(-after * 5) * np.sin(2 * np.pi * (48 + 60 * np.exp(-after * 8)) * after) * 0.9
    out += on * np.exp(-after * 18) * rng.standard_normal(n) * 0.35

    # 3. bright "online" chime (gold chord) that rings out
    ch = hit + 0.25
    a2 = np.clip(t - ch, 0, None)
    for f, v in ((659.3, 0.16), (987.8, 0.12), (1318.5, 0.09), (1975.5, 0.05)):
        out += (t >= ch) * np.exp(-a2 * 1.6) * np.sin(2 * np.pi * f * a2) * v

    # 4. soft hum underneath
    out += (t >= hit) * np.exp(-after * 0.9) * np.sin(2 * np.pi * 110 * t) * 0.06

    fade = np.clip((t[-1] - t) / 0.4, 0, 1)
    out = np.tanh(out * 1.3) * fade * 0.85
    data = (out * 32767).astype("<i2").tobytes()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)
    return path


BOOT_LINES = [
    (0.00, "INITIALIZING CORE..."),
    (0.15, "CALIBRATING HOLOGRAPHIC MATRIX..."),
    (0.30, "LOADING VOICE SYSTEMS..."),
    (0.45, "CORE ONLINE"),
    (0.62, "CONNECTING AI BRAIN..."),
    (0.80, "ALL SYSTEMS GO"),
]


def make_shutdown_sound(path, rate=44100):
    """A short 'powering down' sound: falling tone, soft whoosh, low thud."""
    import wave
    dur = 1.7
    n = int(rate * dur)
    t = np.arange(n) / rate
    rng = np.random.default_rng(9)
    fall = np.clip(t / 1.35, 0, 1)
    freq = 520 * (1 - fall) ** 2 + 45
    phase = 2 * np.pi * np.cumsum(freq) / rate
    env = (1 - fall) ** 0.6 * (t < 1.35)
    out = env * (0.32 * np.sin(phase) + 0.12 * np.sin(phase * 1.5))
    noise = np.convolve(rng.standard_normal(n), np.ones(40) / 40, "same")
    out += env * noise * 0.35
    hit = np.clip(t - 1.3, 0, None)
    out += (t >= 1.3) * np.exp(-hit * 9) * np.sin(2 * np.pi * 42 * hit) * 0.8
    out = np.tanh(out * 1.3) * np.clip((dur - t) / 0.15, 0, 1) * 0.85
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((out * 32767).astype("<i2").tobytes())
    return path
