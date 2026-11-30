"""
The Jarvis Galaxy: a glowing, colourful "memory galaxy" with Jarvis's core in the middle.
Each cluster is a topic; every memory Jarvis saves becomes a bright star in its cluster.
Rendered with numpy + Pillow (no GPU needed).
"""

import math
import re

import numpy as np
from PIL import Image, ImageFilter

# name, colour, keywords used to sort memories into the cluster, action when clicked
CLUSTERS = [
    ("SHOE EMPIRE", (255, 196, 64), ("shoe", "empire", "game", "roblox", "tycoon", "simulator"), "galaxy"),
    ("CODING",      (64, 220, 255), ("code", "script", "luau", "lua", "python", "bug", "error", "datastore"), "code"),
    ("MUSIC",       (255, 79, 216), ("music", "song", "spotify", "playlist", "artist", "band", "dj"), "dj"),
    ("VIDEO",       (255, 110, 64), ("video", "film", "clip", "animation", "trailer", "youtube"), "studio"),
    ("GAMES",       (124, 255, 110), ("play", "minecraft", "fortnite", "steam", "xbox", "console"), "galaxy"),
    ("PEOPLE",      (170, 130, 255), ("friend", "mom", "dad", "brother", "sister", "family", "teacher", "named"), "galaxy"),
    ("FAVOURITES",  (255, 90, 110), ("favorite", "favourite", "love", "like", "best"), "galaxy"),
    ("NOTES",       (220, 230, 255), (), "notes"),
]


def _saturate(a, amount=1.7):
    """Punchier neon colours. Applied once to the colours instead of to every pixel every frame."""
    lum = a.mean(axis=-1, keepdims=True)
    return np.maximum(lum + (a - lum) * amount, 0).astype(np.float32)


# tone-map lookup table: maps brightness 0..8 to 0..255 with a soft filmic curve (no exp() per pixel)
_TONE = (255 * (1.0 - np.exp(-np.arange(2048, dtype=np.float32) / 256.0 * 1.25))).astype(np.uint8)


def cluster_for(text):
    t = text.lower()
    best, score = len(CLUSTERS) - 1, 0
    for i, (_, _, words, _) in enumerate(CLUSTERS):
        s = sum(1 for w in words if re.search(r"\b" + w, t))
        if s > score:
            best, score = i, s
    return best


class Galaxy:
    def __init__(self, width=760, height=560, seed=11):
        self.w, self.h = width, height
        self.rng = np.random.default_rng(seed)
        rng = self.rng
        self.cx, self.cy = width / 2, height * 0.54      # a little low, so the title has room
        n = len(CLUSTERS)
        # cluster centres on a tilted ellipse around the core, like a galaxy disc
        self.centres = []
        for i in range(n):
            a = -math.pi / 2 + i * 2 * math.pi / n + rng.uniform(-0.15, 0.15)
            r = rng.uniform(0.30, 0.38)
            self.centres.append((self.cx + math.cos(a) * width * r,
                                 self.cy + math.sin(a) * height * r * 0.82))

        # ---- static nebula (soft coloured clouds) ----
        small = (width // 4, height // 4)
        neb = np.zeros((small[1], small[0], 3), np.float32)
        yy, xx = np.mgrid[0:small[1], 0:small[0]]
        for (x, y), (_, col, _, _) in zip(self.centres, CLUSTERS):
            for _ in range(3):
                ox, oy = x / 4 + rng.normal(0, 6), y / 4 + rng.normal(0, 5)
                sx, sy = rng.uniform(12, 24), rng.uniform(9, 17)
                blob = np.exp(-(((xx - ox) / sx) ** 2 + ((yy - oy) / sy) ** 2))
                neb += blob[..., None] * np.array(col, np.float32) / 255 * rng.uniform(0.13, 0.22)
        # faint purple disc + core glow
        d = np.sqrt(((xx - self.cx / 4) / (small[0] * 0.55)) ** 2 + ((yy - self.cy / 4) / (small[1] * 0.42)) ** 2)
        neb += np.exp(-d ** 2 * 2.0)[..., None] * np.array([0.13, 0.05, 0.28], np.float32)
        neb_img = Image.fromarray(np.clip(neb * 255, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(6))
        neb = np.asarray(neb_img.resize((width, height), Image.BICUBIC), np.float32) / 255
        # deep-space background gradient
        Y, X = np.mgrid[0:height, 0:width]
        vign = np.clip(1 - (((X - self.cx) / width) ** 2 + ((Y - self.cy) / height) ** 2) * 1.6, 0, 1)
        bg = np.stack([0.025 + 0.02 * vign, 0.022 + 0.015 * vign, 0.06 + 0.05 * vign], -1).astype(np.float32)
        self.base = _saturate(bg + neb)

        # ---- particles: dust in each cluster + spiral arms + far stars ----
        px, py, pc, pb, ph = [], [], [], [], []
        for i, ((x, y), (_, col, _, _)) in enumerate(zip(self.centres, CLUSTERS)):
            k = 1600
            r = np.abs(rng.normal(0, 1, k)) ** 0.85 * 34
            a = rng.uniform(0, 2 * math.pi, k)
            px.append(x + np.cos(a) * r * 1.5)
            py.append(y + np.sin(a) * r)
            c = np.array(col, np.float32) / 255
            mix = rng.uniform(0, 0.2, k)[:, None]
            pc.append(c * (1 - mix) + mix)
            pb.append(rng.uniform(0.35, 1.0, k) ** 1.6 * 1.3)
            ph.append(rng.uniform(0, 6.28, k))
        # spiral arms (white-violet)
        k = 4500
        t = rng.uniform(0.12, 1.0, k)
        arm = rng.integers(0, 3, k)
        ang = t * 4.2 + arm * 2.094 + rng.normal(0, 0.18, k)
        rad = t * min(width, height) * 0.47
        px.append(self.cx + np.cos(ang) * rad * 1.25)
        py.append(self.cy + np.sin(ang) * rad * 0.78)
        pc.append(np.repeat(np.array([[0.78, 0.72, 1.0]], np.float32), k, 0) * rng.uniform(0.6, 1, (k, 1)))
        pb.append(rng.uniform(0.1, 0.8, k) ** 2)
        ph.append(rng.uniform(0, 6.28, k))
        # far background stars
        k = 900
        px.append(rng.uniform(0, width, k))
        py.append(rng.uniform(0, height, k))
        pc.append(np.ones((k, 3), np.float32))
        pb.append(rng.uniform(0.05, 0.5, k) ** 3)
        ph.append(rng.uniform(0, 6.28, k))
        self.px, self.py = np.concatenate(px), np.concatenate(py)
        self.pc, self.pb, self.ph = np.concatenate(pc), np.concatenate(pb), np.concatenate(ph)
        self.pc = _saturate(self.pc.astype(np.float32))
        # swirl data: each particle slowly orbits the galaxy core
        self.pr = np.hypot((self.px - self.cx) / 1.25, (self.py - self.cy) / 0.78)
        self.pa = np.arctan2((self.py - self.cy) / 0.78, (self.px - self.cx) / 1.25)
        self.far = np.zeros(len(self.px), bool)
        self.far[-900:] = True
        # Big Bang data: inner stars launch first, each with a little random spin on the way out
        span = max(1.0, float(self.pr.max()))
        self.delay = 0.09 + np.clip(self.pr / span, 0, 1) * 0.33 + rng.uniform(0, 0.12, len(self.px))
        self.delay[self.far] = rng.uniform(0.4, 0.65, int(self.far.sum()))
        self.twist = rng.normal(0, 1.2, len(self.px))

        self.nodes = []          # (x, y, colour, text, cluster_index) for memory stars
        self.t = 0.0

    # --------------------------------------------------------------
    def set_memories(self, facts):
        rng = np.random.default_rng(5)
        nodes = []
        for f in facts:
            i = cluster_for(f)
            (x, y), col = self.centres[i], CLUSTERS[i][1]
            r, a = abs(rng.normal(0, 1)) * 22, rng.uniform(0, 2 * math.pi)
            nodes.append((x + math.cos(a) * r * 1.5, y + math.sin(a) * r, col, f, i))
        self.nodes = nodes            # swap in one go: the window reads this list from another thread

    def counts(self):
        return len(self.nodes), len({n[4] for n in self.nodes})

    def node_at(self, x, y, radius=9):
        best, bd = None, radius
        for n in self.nodes:
            d = math.hypot(n[0] - x, n[1] - y)
            if d < bd:
                best, bd = n, d
        return best

    def cluster_at(self, x, y, radius=55):
        best, bd = None, radius
        for i, (cx, cy) in enumerate(self.centres):
            d = math.hypot((cx - x) / 1.4, cy - y)
            if d < bd:
                best, bd = i, d
        return best

    # --------------------------------------------------------------
    def frame(self, dt=0.04, energy=1.0, orb_img=None, highlight=None, dj=False, bang=1.0, tint=None):
        """bang goes 0 -> 1 during the Big Bang intro (1 = normal galaxy)."""
        self.t += dt
        t, w, h = self.t, self.w, self.h
        # nebula clouds fade in after the blast
        neb_in = 1.0 if bang >= 1 else max(0.0, min(1.0, (bang - 0.25) / 0.6)) ** 1.5
        out = self.base * (0.25 + 0.75 * neb_in) if neb_in < 1 else self.base.copy()
        if tint is not None:                          # mood colours: sunrise / day / sunset / night
            out *= np.array(tint, np.float32)
        if dj:   # shift the nebula colours a little with the beat
            beat = math.exp(-((t * 2.0) % 1.0) * 6)
            out *= 1.0 + 0.35 * beat

        # slow differential rotation (inner stars orbit faster)
        spin = 0.018 / (0.35 + self.pr / (min(w, h) * 0.5))
        a = self.pa + t * spin * np.where(self.far, 0.0, 1.0)
        x = self.cx + np.cos(a) * self.pr * 1.25
        y = self.cy + np.sin(a) * self.pr * 0.78
        x = np.where(self.far, self.px, x)
        y = np.where(self.far, self.py, y)
        tw = 0.55 + 0.45 * np.sin(t * 2.2 + self.ph)
        b = self.pb * tw * energy
        if bang < 1:
            # every star starts in the centre and is blasted out to its place
            k = np.clip((bang - self.delay) / 0.55, 0, 1)
            ease = 1 - (1 - k) ** 4                          # fast out, gentle landing
            over = ease + np.sin(k * math.pi) * 0.12         # slight overshoot like a shockwave
            ang = np.arctan2(y - self.cy, x - self.cx) + self.twist * (1 - ease) * 0.9
            dist = np.hypot(x - self.cx, y - self.cy) * over
            x = self.cx + np.cos(ang) * dist
            y = self.cy + np.sin(ang) * dist
            # hot while flying, then settle to normal brightness; unlaunched stars are hidden
            b = b * np.where(k > 0, 1 + 2.5 * (1 - ease), 0.0)
        xi, yi = x.astype(np.int32), y.astype(np.int32)
        ok = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
        xi, yi = xi[ok], yi[ok]
        wts = self.pc[ok] * b[ok, None]
        # add every star into the picture in one go (much faster than np.add.at)
        idx = yi * w + xi
        pts = np.empty((h * w, 3), np.float32)
        for ch in range(3):
            pts[:, ch] = np.bincount(idx, wts[:, ch], minlength=h * w)
        pts = pts.reshape(h, w, 3)
        hw2, hh2 = w // 2, h // 2
        hidx = np.minimum(yi // 2, hh2 - 1) * hw2 + np.minimum(xi // 2, hw2 - 1)
        half = np.empty((hh2 * hw2, 3), np.float32)
        for ch in range(3):
            half[:, ch] = np.bincount(hidx, wts[:, ch], minlength=hh2 * hw2)
        half = half.reshape(hh2, hw2, 3) * 0.25

        # memory stars: big bright dots (they pop in at the end of the Big Bang)
        for nx, ny, col, _, ci in (self.nodes if bang >= 0.8 else []):
            ix, iy = int(nx), int(ny)
            if 2 <= ix < w - 2 and 2 <= iy < h - 2:
                c = _saturate(np.array(col, np.float32) / 255)
                pulse = 1.6 + 0.6 * math.sin(t * 3 + nx)
                pts[iy - 2:iy + 3, ix - 1:ix + 2] += c * pulse * 0.7
                pts[iy - 1:iy + 2, ix - 2:ix + 3] += c * pulse * 0.7
                pts[iy, ix] += 2.0
                hx, hy = min(ix // 2, hw2 - 2), min(iy // 2, hh2 - 2)
                half[hy - 1:hy + 2, hx - 1:hx + 2] += c * pulse * 0.45

        # glow pass at half size
        hal = Image.fromarray(np.minimum(half * 255, 255).astype(np.uint8))
        glow = np.asarray(hal.filter(ImageFilter.GaussianBlur(2.2)).resize((w, h), Image.BILINEAR), np.float32)
        out += pts * 1.1
        out += glow * (3.0 / 255)

        if bang < 1:
            yy, xx = np.ogrid[0:h, 0:w]
            d2 = ((xx - self.cx) ** 2 + (yy - self.cy) ** 2) / (min(w, h) * 0.08) ** 2
            # the singularity: a tiny point that swells and shivers in the dark...
            if bang < 0.09:
                grow = bang / 0.09
                core = (0.4 + 2.5 * grow ** 2) * (1 + 0.25 * math.sin(t * 40))
                out = out * (0.4 * grow)
                out += np.exp(-d2 / (0.02 + 0.25 * grow))[..., None] * core * np.array([1.0, 0.9, 1.0], np.float32)
            else:
                # ...then BOOM: a burst of light from the centre that fades fast
                q = bang - 0.09
                flash = math.exp(-(q / 0.045) ** 2)
                out += np.exp(-d2 / (2 + 60 * q))[..., None] * (4.0 * flash + 0.6 * max(0, 0.3 - q)) \
                    * np.array([1.0, 0.9, 1.0], np.float32)
                out += 0.35 * flash
            # shockwave ring racing outward
            if 0.09 < bang < 0.8:
                q = (bang - 0.09) / 0.71
                rr = q * max(w, h) * 0.85
                dd = np.sqrt((xx - self.cx) ** 2 / 1.25 ** 2 + (yy - self.cy) ** 2 / 0.85 ** 2)
                ring = np.exp(-((dd - rr) / (4 + 10 * q)) ** 2) * (1 - q) ** 1.4 * 1.3
                out += ring[..., None] * np.array([0.75, 0.6, 1.0], np.float32)

        # filmic tone-map: bright areas stay colourful instead of turning white
        np.multiply(out, 256.0, out=out)
        np.clip(out, 0, 2047, out=out)
        out8 = _TONE[out.astype(np.uint16)]                     # filmic tone-map via lookup table

        # highlight lines from a hovered memory to the others in its cluster (like a graph view)
        img = Image.fromarray(out8)
        if highlight is not None:
            from PIL import ImageDraw
            d = ImageDraw.Draw(img, "RGBA")
            hx, hy, col, _, ci = highlight
            for nx, ny, c2, _, cj in self.nodes:
                if cj == ci and (nx, ny) != (hx, hy):
                    d.line((hx, hy, nx, ny), fill=col + (150,), width=1)
            d.line((hx, hy, self.cx, self.cy), fill=(255, 255, 255, 70), width=1)
            d.ellipse((hx - 6, hy - 6, hx + 6, hy + 6), outline=(255, 255, 255, 230), width=2)

        # Jarvis's core in the middle (screen blend so it glows into the galaxy)
        if orb_img is not None:
            ow, oh = orb_img.size
            ox, oy = int(self.cx - ow / 2), int(self.cy - oh / 2)
            region = np.asarray(img.crop((ox, oy, ox + ow, oy + oh)), np.float32) / 255
            o = np.asarray(orb_img.convert("RGB"), np.float32) / 255
            o = np.clip((o - 0.015) / 0.985, 0, 1)        # drop the orb's background floor (no square edge)
            blended = 1 - (1 - region) * (1 - o)
            img.paste(Image.fromarray((blended * 255).astype(np.uint8)), (ox, oy))
        return img
