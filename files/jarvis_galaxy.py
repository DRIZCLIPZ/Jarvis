"""
The Jarvis Galaxy: a glowing, colourful "memory galaxy" with Jarvis's core in the middle.
Each cluster is a topic; every memory Jarvis saves becomes a bright star in its cluster.
Rendered with numpy + Pillow (no GPU needed).

Two layers, so it looks sharp at any window size without being slow:
  * a soft layer (nebula clouds, glow, Big Bang light) drawn at half size - it's blurry on purpose,
    so drawing it smaller and stretching it costs nothing in quality
  * a sharp layer (every star, memory stars, Jarvis's core) drawn at the window's real size, with
    anti-aliased sub-pixel stars so they glide smoothly instead of jumping pixel to pixel
"""

import math
import re

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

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
    SOFT = 0.25         # size of the soft layer compared with the window

    def __init__(self, width=760, height=560, seed=11):
        self.w, self.h = int(width), int(height)
        width, height = self.w, self.h
        self.rng = np.random.default_rng(seed)
        rng = self.rng
        u = self.u = max(0.5, min(width, height) / 420.0)     # 1 unit = how big things were in the original design
        dn = min(2.6, max(1.0, u)) ** 0.85                     # more stars on bigger windows, so it never looks sparse
        self.dn = dn
        self.cx, self.cy = width / 2, height * 0.54      # a little low, so the title has room
        n = len(CLUSTERS)
        # cluster centres on a tilted ellipse around the core, like a galaxy disc
        self.centres = []
        for i in range(n):
            a = -math.pi / 2 + i * 2 * math.pi / n + rng.uniform(-0.15, 0.15)
            r = rng.uniform(0.30, 0.38)
            self.centres.append((self.cx + math.cos(a) * width * r,
                                 self.cy + math.sin(a) * height * r * 0.82))

        # ---- static nebula (soft coloured clouds), built small then smoothly enlarged ----
        G = 8
        small = (max(8, width // G), max(8, height // G))
        neb = np.zeros((small[1], small[0], 3), np.float32)
        yy, xx = np.mgrid[0:small[1], 0:small[0]]
        for (x, y), (_, col, _, _) in zip(self.centres, CLUSTERS):
            for _ in range(3):
                ox, oy = x / G + rng.normal(0, 3 * u), y / G + rng.normal(0, 2.5 * u)
                sx, sy = rng.uniform(6, 12) * u, rng.uniform(4.5, 8.5) * u
                blob = np.exp(-(((xx - ox) / sx) ** 2 + ((yy - oy) / sy) ** 2))
                neb += blob[..., None] * np.array(col, np.float32) / 255 * rng.uniform(0.13, 0.22)
        d = np.sqrt(((xx - self.cx / G) / (small[0] * 0.55)) ** 2 + ((yy - self.cy / G) / (small[1] * 0.42)) ** 2)
        neb += np.exp(-d ** 2 * 2.0)[..., None] * np.array([0.13, 0.05, 0.28], np.float32)
        neb_img = Image.fromarray(np.clip(neb * 255, 0, 255).astype(np.uint8)).filter(
            ImageFilter.GaussianBlur(max(1.5, 3 * u)))
        self.lw, self.lh = max(8, int(width * self.SOFT)), max(8, int(height * self.SOFT))
        lw, lh = self.lw, self.lh
        neb = np.asarray(neb_img.resize((lw, lh), Image.BICUBIC), np.float32) / 255
        Y, X = np.mgrid[0:lh, 0:lw]
        lcx, lcy = self.cx * lw / width, self.cy * lh / height
        vign = np.clip(1 - (((X - lcx) / lw) ** 2 + ((Y - lcy) / lh) ** 2) * 1.6, 0, 1)
        bg = np.stack([0.025 + 0.02 * vign, 0.022 + 0.015 * vign, 0.06 + 0.05 * vign], -1).astype(np.float32)
        self.base = _saturate(bg + neb)
        self._base_planes = None

        # ---- particles: dust in each cluster + spiral arms + far stars ----
        px, py, pc, pb, ph = [], [], [], [], []
        for i, ((x, y), (_, col, _, _)) in enumerate(zip(self.centres, CLUSTERS)):
            k = int(1600 * dn)
            r = np.abs(rng.normal(0, 1, k)) ** 0.85 * 34 * u
            a = rng.uniform(0, 2 * math.pi, k)
            px.append(x + np.cos(a) * r * 1.5)
            py.append(y + np.sin(a) * r)
            c = np.array(col, np.float32) / 255
            mix = rng.uniform(0, 0.2, k)[:, None]
            pc.append(c * (1 - mix) + mix)
            pb.append(rng.uniform(0.35, 1.0, k) ** 1.6 * 1.3)
            ph.append(rng.uniform(0, 6.28, k))
        k = int(4500 * dn)                               # spiral arms (white-violet)
        t = rng.uniform(0.12, 1.0, k)
        arm = rng.integers(0, 3, k)
        ang = t * 4.2 + arm * 2.094 + rng.normal(0, 0.18, k)
        rad = t * min(width, height) * 0.47
        px.append(self.cx + np.cos(ang) * rad * 1.25)
        py.append(self.cy + np.sin(ang) * rad * 0.78)
        pc.append(np.repeat(np.array([[0.78, 0.72, 1.0]], np.float32), k, 0) * rng.uniform(0.6, 1, (k, 1)))
        pb.append(rng.uniform(0.1, 0.8, k) ** 2)
        ph.append(rng.uniform(0, 6.28, k))
        nfar = int(900 * dn * 1.3)                       # far background stars
        px.append(rng.uniform(0, width, nfar))
        py.append(rng.uniform(0, height, nfar))
        pc.append(np.ones((nfar, 3), np.float32))
        pb.append(rng.uniform(0.05, 0.5, nfar) ** 3)
        ph.append(rng.uniform(0, 6.28, nfar))
        self.px, self.py = np.concatenate(px), np.concatenate(py)
        self.pc, self.pb, self.ph = np.concatenate(pc), np.concatenate(pb), np.concatenate(ph)
        self.pc = _saturate(self.pc.astype(np.float32))
        self.pr = np.hypot((self.px - self.cx) / 1.25, (self.py - self.cy) / 0.78)
        self.pa = np.arctan2((self.py - self.cy) / 0.78, (self.px - self.cx) / 1.25)
        self.far = np.zeros(len(self.px), bool)
        self.far[-nfar:] = True
        # a few stars are big and bright (they get a soft little halo)
        self.big = self.pb > np.quantile(self.pb, 0.965)
        span = max(1.0, float(self.pr.max()))
        self.delay = 0.09 + np.clip(self.pr / span, 0, 1) * 0.33 + rng.uniform(0, 0.12, len(self.px))
        self.delay[self.far] = rng.uniform(0.4, 0.65, int(self.far.sum()))
        self.twist = rng.normal(0, 1.2, len(self.px))

        # memory-star sprites (one per cluster colour): a sharp bright centre with a soft halo
        R = max(3, int(round(4 * u)))
        yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
        d2 = (xx ** 2 + yy ** 2) / (R * 0.42) ** 2
        mask = np.exp(-d2) * 0.9 + np.exp(-(xx ** 2 + yy ** 2) / 0.9) * 1.2
        self._sprites = []
        for _, col, _, _ in CLUSTERS:
            cc = _saturate(np.array(col, np.float32) / 255)
            spr = mask[..., None] * (cc * 0.8 + 0.35)
            self._sprites.append(Image.fromarray(np.clip(spr * 255, 0, 255).astype(np.uint8), "RGB"))
        self._sprite_r = R
        self._orb_lut = [max(0, min(255, int((v - 4) * 255 / 251))) for v in range(256)] * 3

        self.nodes = []          # (x, y, colour, text, cluster_index) for memory stars
        self.t = 0.0

    # --------------------------------------------------------------
    def set_memories(self, facts):
        rng = np.random.default_rng(5)
        nodes = []
        for f in facts:
            i = cluster_for(f)
            (x, y), col = self.centres[i], CLUSTERS[i][1]
            r, a = abs(rng.normal(0, 1)) * 22 * self.u, rng.uniform(0, 2 * math.pi)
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
        radius *= max(1.0, self.u * 0.8)
        best, bd = None, radius
        for i, (cx, cy) in enumerate(self.centres):
            d = math.hypot((cx - x) / 1.4, cy - y)
            if d < bd:
                best, bd = i, d
        return best

    # --------------------------------------------------------------
    @staticmethod
    def _splat(xs, ys, cols, b, w, h):
        """Adds stars into a w x h picture with sub-pixel (anti-aliased) placement.
        Returns three 'L' images (red, green, blue)."""
        ok = (xs >= 0) & (xs < w - 1.001) & (ys >= 0) & (ys < h - 1.001)
        xs, ys, cols, b = xs[ok], ys[ok], cols[ok], b[ok]
        x0, y0 = xs.astype(np.int32), ys.astype(np.int32)
        fx, fy = (xs - x0).astype(np.float32), (ys - y0).astype(np.float32)
        i00 = y0 * w + x0
        idx = np.concatenate([i00, i00 + 1, i00 + w, i00 + w + 1])
        f = [(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy]
        planes = []
        for ch in range(3):
            cb = cols[:, ch] * b
            v = np.bincount(idx, np.concatenate([f[0] * cb, f[1] * cb, f[2] * cb, f[3] * cb]), minlength=w * h)
            np.minimum(v, 255, out=v)
            planes.append(Image.frombuffer("L", (w, h), v.astype(np.uint8), "raw", "L", 0, 1))
        return planes

    def frame(self, dt=0.04, energy=1.0, orb_img=None, highlight=None, dj=False, bang=1.0, tint=None,
              view=None, detail=1.0):
        """bang goes 0 -> 1 during the Big Bang intro (1 = normal galaxy).
        view = (x0, y0, width, height): the part of the galaxy the camera looks at (for zooming in).
        detail (0.5-1): size of the star layer; lower is faster on slow PCs."""
        self.t += dt
        t, w, h, u = self.t, self.w, self.h, self.u
        vx, vy, vw, vh = view if view else (0.0, 0.0, float(w), float(h))
        zs = w / vw                                          # zoom (1 = whole galaxy)
        lw, lh = self.lw, self.lh

        # ===== soft layer (half size) =====
        neb_in = 1.0 if bang >= 1 else max(0.0, min(1.0, (bang - 0.25) / 0.6)) ** 1.5
        if view:
            if self._base_planes is None:
                self._base_planes = [Image.fromarray(np.ascontiguousarray(self.base[..., c]), "F") for c in range(3)]
            k = lw / w
            box = (vx * k, vy * k, (vx + vw) * k, (vy + vh) * k)
            out = np.stack([np.asarray(p.resize((lw, lh), Image.BILINEAR, box=box)) for p in self._base_planes], -1)
        else:
            out = self.base.copy()
        if neb_in < 1:
            out *= (0.25 + 0.75 * neb_in)
        if tint is not None:                          # mood colours: sunrise / day / sunset / night
            out *= np.array(tint, np.float32)
        if dj:   # shift the nebula colours a little with the beat
            beat = math.exp(-((t * 2.0) % 1.0) * 6)
            out *= 1.0 + 0.35 * beat

        # star positions: slow differential rotation (inner stars orbit faster)
        spin = 0.018 / (0.35 + self.pr / (min(w, h) * 0.5))
        a = self.pa + t * spin * np.where(self.far, 0.0, 1.0)
        x = np.where(self.far, self.px, self.cx + np.cos(a) * self.pr * 1.25)
        y = np.where(self.far, self.py, self.cy + np.sin(a) * self.pr * 0.78)
        tw = 0.55 + 0.45 * np.sin(t * 2.2 + self.ph)
        b = self.pb * tw * energy
        if bang < 1:
            k = np.clip((bang - self.delay) / 0.55, 0, 1)
            ease = 1 - (1 - k) ** 4                          # fast out, gentle landing
            over = ease + np.sin(k * math.pi) * 0.12         # slight overshoot like a shockwave
            ang = np.arctan2(y - self.cy, x - self.cx) + self.twist * (1 - ease) * 0.9
            dist = np.hypot(x - self.cx, y - self.cy) * over
            x = self.cx + np.cos(ang) * dist
            y = self.cy + np.sin(ang) * dist
            b = b * np.where(k > 0, 1 + 2.5 * (1 - ease), 0.0)
        # camera: world -> screen
        sx, sy = (x - vx) * zs, (y - vy) * zs

        # glow from the stars, at quarter size
        gw, gh = lw, lh
        gxi, gyi = (sx * (gw / w)).astype(np.int32), (sy * (gh / h)).astype(np.int32)
        ok = (gxi >= 0) & (gxi < gw) & (gyi >= 0) & (gyi < gh)
        gidx = gyi[ok] * gw + gxi[ok]
        gwts = self.pc[ok] * (b[ok] * (0.25 / self.dn))[:, None]
        half = np.empty((gh * gw, 3), np.float32)
        for ch in range(3):
            half[:, ch] = np.bincount(gidx, gwts[:, ch], minlength=gh * gw)
        half = half.reshape(gh, gw, 3)
        nodes = self.nodes if bang >= 0.8 else []
        for nx, ny, col, _, ci in nodes:                     # memory stars glow and pulse
            hx, hy = int((nx - vx) * zs * gw / w), int((ny - vy) * zs * gh / h)
            if 1 <= hx < gw - 1 and 1 <= hy < gh - 1:
                c = _saturate(np.array(col, np.float32) / 255)
                pulse = 1.6 + 0.6 * math.sin(t * 3 + nx)
                half[hy - 1:hy + 2, hx - 1:hx + 2] += c * pulse * 0.45
        hal = Image.fromarray(np.minimum(half * 255, 255).astype(np.uint8))
        glow = np.asarray(hal.filter(ImageFilter.GaussianBlur(max(1.2, 1.1 * u))), np.float32)
        out += glow * (3.0 / 255)

        if bang < 1:
            lcx, lcy = (self.cx - vx) * zs * lw / w, (self.cy - vy) * zs * lh / h
            yy, xx = np.ogrid[0:lh, 0:lw]
            d2 = ((xx - lcx) ** 2 + (yy - lcy) ** 2) / (min(lw, lh) * 0.08) ** 2
            if bang < 0.09:      # the singularity: a tiny point that swells and shivers in the dark...
                grow = bang / 0.09
                core = (0.4 + 2.5 * grow ** 2) * (1 + 0.25 * math.sin(t * 40))
                out = out * (0.4 * grow)
                out += np.exp(-d2 / (0.02 + 0.25 * grow))[..., None] * core * np.array([1.0, 0.9, 1.0], np.float32)
            else:                # ...then BOOM: a burst of light from the centre that fades fast
                q = bang - 0.09
                flash = math.exp(-(q / 0.045) ** 2)
                out += np.exp(-d2 / (2 + 60 * q))[..., None] * (4.0 * flash + 0.6 * max(0, 0.3 - q)) \
                    * np.array([1.0, 0.9, 1.0], np.float32)
                out += 0.35 * flash
            if 0.09 < bang < 0.8:  # shockwave ring racing outward
                q = (bang - 0.09) / 0.71
                rr = q * max(lw, lh) * 0.85
                dd = np.sqrt((xx - lcx) ** 2 / 1.25 ** 2 + (yy - lcy) ** 2 / 0.85 ** 2)
                ring = np.exp(-((dd - rr) / ((4 + 10 * q) * u * self.SOFT)) ** 2) * (1 - q) ** 1.4 * 1.3
                out += ring[..., None] * np.array([0.75, 0.6, 1.0], np.float32)

        np.multiply(out, 256.0, out=out)                     # filmic tone-map via lookup table
        np.clip(out, 0, 2047, out=out)
        soft = Image.fromarray(_TONE[out.astype(np.uint16)]).resize((w, h), Image.BILINEAR)

        # ===== sharp layer (real size) =====
        d = min(1.0, max(0.5, detail))
        sw, sh = max(16, int(w * d)), max(16, int(h * d))
        gain = 255 * 1.05 * zs ** 0.35                       # stars get a little brighter as you fly closer
        gain *= min(1.0, max(0.55, u / 2.0)) ** 0.6           # small (slow-PC) galaxies get stretched: dim to match
        cols = self.pc
        xs, ys, bb = sx * (sw / w), sy * (sh / h), b * gain
        big = self.big & (bb > 45)
        if big.any():                                        # soft halo around the brightest stars
            hx, hy, hb, hc = xs[big], ys[big], bb[big] * 0.3, cols[big]
            off = max(1.0, 0.6 * u * d)
            dg = off * 0.72                                                 # round soft glow, bright centre
            xs = np.concatenate([xs, hx, hx + off, hx - off, hx, hx, hx + dg, hx - dg, hx + dg, hx - dg])
            ys = np.concatenate([ys, hy, hy, hy, hy + off, hy - off, hy + dg, hy + dg, hy - dg, hy - dg])
            bb = np.concatenate([bb, hb * 1.6] + [hb] * 4 + [hb * 0.6] * 4)
            cols = np.concatenate([cols] + [hc] * 9)
        planes = self._splat(xs, ys, cols, bb, sw, sh)
        if (sw, sh) == (w, h):
            sp = soft.split()
            img = Image.merge("RGB", [ImageChops.add(sp[i], planes[i]) for i in range(3)])
        else:
            img = ImageChops.add(soft, Image.merge("RGB", planes).resize((w, h), Image.BILINEAR))

        # memory stars: crisp glowing dots (they pop in at the end of the Big Bang)
        R = self._sprite_r
        for nx, ny, col, _, ci in nodes:
            ix, iy = int((nx - vx) * zs), int((ny - vy) * zs)
            if R <= ix < w - R - 1 and R <= iy < h - R - 1:
                box = (ix - R, iy - R, ix + R + 1, iy + R + 1)
                img.paste(ImageChops.add(img.crop(box), self._sprites[ci]), box)

        # highlight lines from a hovered memory to the others in its cluster (like a graph view)
        if highlight is not None:
            dr = ImageDraw.Draw(img, "RGBA")
            hx, hy, col, _, ci = highlight
            lw2 = max(1, int(round(u * 0.7)))
            for nx, ny, c2, _, cj in self.nodes:
                if cj == ci and (nx, ny) != (hx, hy):
                    dr.line((hx, hy, nx, ny), fill=col + (150,), width=lw2)
            dr.line((hx, hy, self.cx, self.cy), fill=(255, 255, 255, 70), width=lw2)
            rr = 6 * max(1.0, u * 0.8)
            dr.ellipse((hx - rr, hy - rr, hx + rr, hy + rr), outline=(255, 255, 255, 230), width=2)

        # Jarvis's core in the middle (screen blend so it glows into the galaxy, no square edge)
        if orb_img is not None:
            o = orb_img.convert("RGB").point(self._orb_lut)
            if zs > 1.01:
                o = o.resize((int(o.width * zs), int(o.height * zs)), Image.BILINEAR)
            ow, oh = o.size
            ox, oy = int((self.cx - vx) * zs - ow / 2), int((self.cy - vy) * zs - oh / 2)
            x0, y0, x1, y1 = max(0, ox), max(0, oy), min(w, ox + ow), min(h, oy + oh)
            if x1 > x0 and y1 > y0:
                part = o.crop((x0 - ox, y0 - oy, x1 - ox, y1 - oy))
                img.paste(ImageChops.screen(img.crop((x0, y0, x1, y1)), part), (x0, y0))
        return img
