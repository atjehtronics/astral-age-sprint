#!/usr/bin/env python3
"""Astral Age Sprint - One Minute of Star Magic.

A program that writes ONE vertical MP4 video (540x960, 20 fps, 60 seconds),
the pilot for an 80s New Age space-magic fantasy series, PLUS a poster
still of the finale scene at /output/entry.png. The bounty judges entries
by comparing entry.png images, so the program writes both: the video is
the entry's program output, the poster is the frame the judge compares.
Everything in the video is generated end to end by this program itself:
original characters, original visuals, original audio. No real people, no
borrowed clips, art, music, logos or characters from other properties.

Five scenes, twelve seconds each:
  1. Opening hook - the hooded traveller on a chrome ridge under a nebula,
     title card "ASTRAL AGE".
  2. Nebula drift - magenta/teal clouds, a chrome tetrahedron adrift.
  3. Sigil ritual - glowing concentric sigils, runes orbiting, the traveller
     walking on.
  4. Chrome geometry - synthwave sun, striped horizon, chrome icosahedron,
     perspective grid.
  5. Finale - the traveller returns, facing a bright portal; "TO BE CONTINUED".

Visuals: still frames are painted pixel by pixel with the Python standard
library only (seeded, deterministic), then ffmpeg animates them (slow zooms,
crossfades) and encodes the video. The program probes the ffmpeg build at
runtime and adapts: it picks the best video/audio encoder actually present
(libx264/aac first, then native fallbacks such as mpeg4 and mp3/PCM) and the
richest transition path the filters allow (zoompan+xfade, else zoompan with
hard cuts, else plain still holds, else a single still held for the minute),
so a minimal ffmpeg build still yields a genuine 60 s vertical MP4 instead
of dying on a missing encoder or filter. Audio: a four-chord synth pad
(Am9 - Fmaj7 - Cmaj7 - G6) with a pentatonic sparkle arpeggio, synthesised
sample by sample with the standard library only, plus a simple echo.

Running this program writes the video and the poster still and prints
their paths:

    python3 main.py            # writes output/astral-age-sprint.mp4
                               # and output/entry.png
    MAKEFUN_OUTPUT_DIR=/output python3 main.py

Requires ffmpeg to render the video. A static ffmpeg binary is vendored
in this repository as ./ffmpeg (johnvansickle.com static build 7.0.2,
verified against the publisher's checksum) and is used first; a ffmpeg
found on PATH is only a fallback. The grader image is not assumed to
provide ffmpeg at all. The program adapts to whatever encoders and
filters that build actually ships, and fails loudly rather than writing
a broken or empty file if none can produce a video. Deterministic: a
fixed seed, no wall-clock input, so two runs produce the same video.
"""

import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from array import array

# ---------------------------------------------------------------- constants
W, H = 270, 480                 # still-frame canvas (upscaled 2x by ffmpeg)
OUT_W, OUT_H = 540, 960         # final video size
FPS = 20
DURATION = 60                   # seconds
SCENE_FRAMES = 256              # 12.8 s per scene at 20 fps
FADE_FRAMES = 20                # 1 s crossfade between scenes
N_SCENES = 5
SEED = 20261207
OUT_NAME = "astral-age-sprint.mp4"
POSTER_NAME = "entry.png"
POSTER_MAX_BYTES = 1048576      # judge gate: at most 1 MiB
# Poster sizes tried in order (vertical, within the 1024x1024 gate):
# 540x960 first, then smaller until the PNG fits under 1 MiB.
POSTER_SIZES = [(540, 960), (480, 854), (432, 768)]
SR = 16000                      # audio sample rate (Hz), mono

# ------------------------------------------------------------------- PNG
def write_png(path, px, w, h):
    """Write an RGB bytearray as a PNG (filter 0 rows, zlib)."""
    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)
        raw += px[y * stride:(y + 1) * stride]
    comp = zlib.compress(bytes(raw), 6)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        c += struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        return c

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", ihdr)
    png += chunk(b"IDAT", comp)
    png += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def scale_canvas(px, w, h, tw, th):
    """Bilinear resample of an RGB bytearray to tw x th.

    Used to upscale the 270x480 finale still to the poster's 540x960
    (the video's resolution), so the poster is the same frame the video
    shows, at the same size, rather than a blocky nearest-neighbour copy.
    """
    out = bytearray(tw * th * 3)
    xs = []
    for x in range(tw):
        sx = (x + 0.5) * w / tw - 0.5
        x0 = int(math.floor(sx))
        fx = sx - x0
        if x0 < 0:
            x0, fx = 0, 0.0
        x1 = x0 + 1 if x0 + 1 < w else w - 1
        xs.append((x0, x1, fx))
    ys = []
    for y in range(th):
        sy = (y + 0.5) * h / th - 0.5
        y0 = int(math.floor(sy))
        fy = sy - y0
        if y0 < 0:
            y0, fy = 0, 0.0
        y1 = y0 + 1 if y0 + 1 < h else h - 1
        ys.append((y0, y1, fy))
    for y in range(th):
        y0, y1, fy = ys[y]
        r0, r1 = y0 * w * 3, y1 * w * 3
        orow = y * tw * 3
        for x in range(tw):
            x0, x1, fx = xs[x]
            i00, i01 = r0 + x0 * 3, r0 + x1 * 3
            i10, i11 = r1 + x0 * 3, r1 + x1 * 3
            o = orow + x * 3
            for c in range(3):
                top = px[i00 + c] + (px[i01 + c] - px[i00 + c]) * fx
                bot = px[i10 + c] + (px[i11 + c] - px[i10 + c]) * fx
                out[o + c] = int(top + (bot - top) * fy + 0.5)
    return out


def write_poster(tmpdir, out_dir, portal_cv):
    """Write the finale scene as /output/entry.png, the frame the judge
    compares. Tries 540x960 first, then smaller sizes, until the PNG is
    under the 1 MiB gate. Returns (path, width, height, size_bytes).
    Raises SystemExit if no size fits: a poster that fails the gate is
    never judged, so the program must fail loudly instead of writing
    an oversize file.
    """
    for tw, th in POSTER_SIZES:
        px = scale_canvas(portal_cv.px, portal_cv.w, portal_cv.h, tw, th)
        tmp = os.path.join(tmpdir, "entry.png")
        write_png(tmp, px, tw, th)
        size = os.path.getsize(tmp)
        if size <= POSTER_MAX_BYTES:
            path = os.path.join(out_dir, POSTER_NAME)
            shutil.copyfile(tmp, path)
            os.chmod(path, 0o644)
            return path, tw, th, size
    raise SystemExit("poster PNG exceeds the 1 MiB gate at every size")


# ---------------------------------------------------------------- canvas
class Canvas:
    def __init__(self, w=W, h=H):
        self.w, self.h = w, h
        self.px = bytearray(w * h * 3)

    def set(self, x, y, r, g, b):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i] = r
            self.px[i + 1] = g
            self.px[i + 2] = b

    def add(self, x, y, r, g, b):
        """Additive blend, clamped."""
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i] = min(255, self.px[i] + r)
            self.px[i + 1] = min(255, self.px[i + 1] + g)
            self.px[i + 2] = min(255, self.px[i + 2] + b)

    def fill(self, r, g, b):
        self.px[:] = bytes((r, g, b)) * (self.w * self.h)

    def vgrad(self, top, bottom):
        """Vertical gradient between two RGB colours."""
        w, h = self.w, self.h
        for y in range(h):
            t = y / max(1, h - 1)
            r = int(top[0] + (bottom[0] - top[0]) * t)
            g = int(top[1] + (bottom[1] - top[1]) * t)
            b = int(top[2] + (bottom[2] - top[2]) * t)
            row = bytes((r, g, b)) * w
            self.px[y * w * 3:(y + 1) * w * 3] = row

    def line(self, x0, y0, x1, y1, col):
        r, g, b = col
        dx = abs(x1 - x0)
        dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            self.set(x0, y0, r, g, b)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def circle(self, cx, cy, rad, col, thick=1):
        """Parametric circle outline; thick draws a 2px halo in dim colour."""
        r, g, b = col
        steps = max(48, int(6.2832 * rad))
        for k in range(steps):
            a = 6.2832 * k / steps
            x = int(round(cx + rad * math.cos(a)))
            y = int(round(cy + rad * math.sin(a)))
            if thick > 1:
                self.set(x, y, r // 3, g // 3, b // 3)
                self.set(x + 1, y, r // 3, g // 3, b // 3)
                self.set(x, y + 1, r // 3, g // 3, b // 3)
            self.set(x, y, r, g, b)

    def disc(self, cx, cy, rad, col):
        """Filled disc with soft falloff (radial glow)."""
        r, g, b = col
        for dy in range(-rad, rad + 1):
            for dx in range(-rad, rad + 1):
                d = math.sqrt(dx * dx + dy * dy)
                if d <= rad:
                    f = 1.0 - (d / rad) ** 2
                    self.add(cx + dx, cy + dy,
                             int(r * f), int(g * f), int(b * f))

    def poly(self, pts, col):
        """Scanline-filled polygon, pts = [(x, y), ...]."""
        r, g, b = col
        ys = [p[1] for p in pts]
        ymin, ymax = max(0, int(min(ys))), min(self.h - 1, int(max(ys)))
        n = len(pts)
        for y in range(ymin, ymax + 1):
            xs = []
            for i in range(n):
                x0, y0 = pts[i]
                x1, y1 = pts[(i + 1) % n]
                if (y0 <= y < y1) or (y1 <= y < y0):
                    t = (y + 0.5 - y0) / (y1 - y0)
                    xs.append(x0 + t * (x1 - x0))
            xs.sort()
            for k in range(0, len(xs) - 1, 2):
                for x in range(max(0, int(xs[k])), min(self.w, int(xs[k + 1]) + 1)):
                    self.set(x, y, r, g, b)

    def stars(self, rng, n, ymax=None, bright=1.0):
        ymax = ymax or self.h
        for _ in range(n):
            x = rng.randrange(self.w)
            y = rng.randrange(ymax)
            v = rng.random()
            if v < 0.55:
                c = int(140 * bright)
                self.set(x, y, c, c, int(200 * bright))
            elif v < 0.85:
                c = int(220 * bright)
                self.set(x, y, c, c, c)
                if rng.random() < 0.3:
                    self.set(x + 1, y, c // 2, c // 2, c // 2)
            else:
                c = int(255 * bright)
                self.set(x, y, c, int(200 * bright), int(180 * bright))
                self.set(x - 1, y, c // 2, c // 2, c // 2)
                self.set(x + 1, y, c // 2, c // 2, c // 2)
                self.set(x, y - 1, c // 2, c // 2, c // 2)
                self.set(x, y + 1, c // 2, c // 2, c // 2)


# ------------------------------------------------------------- bitmap font
# 5x7 glyphs, '#' = on. Only the characters the titles need, plus digits.
FONT = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    "-": ("00000", "00000", "00000", "01110", "00000", "00000", "00000"),
    ":": ("00000", "01100", "01100", "00000", "01100", "01100", "00000"),
}


def draw_text(cv, x, y, s, scale, col, glow=None):
    """Draw text with the bitmap font; optional dim halo behind it."""
    if glow is not None:
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            draw_text(cv, x + dx, y + dy, s, scale, glow)
    cx = x
    for ch in s:
        g = FONT.get(ch.upper(), FONT[" "])
        for gy in range(7):
            row = g[gy]
            for gx in range(5):
                if row[gx] == "1":
                    for sy in range(scale):
                        for sx in range(scale):
                            cv.set(cx + gx * scale + sx, y + gy * scale + sy,
                                   col[0], col[1], col[2])
        cx += 6 * scale


def text_width(s, scale):
    return len(s) * 6 * scale - scale


# ------------------------------------------------------------ shared bits
def nebula(cv, rng, palette, strength=1.0):
    """Paint a smooth nebula: layered sines over a precomputed palette."""
    sin = math.sin
    w, h = cv.w, cv.h
    pal = palette
    for y in range(h):
        row = y * w * 3
        fy = y * 0.017
        for x in range(w):
            v = (0.6 * sin(x * 0.021 + 1.7) * sin(fy + 0.6)
                 + 0.4 * sin((x + y) * 0.008 + 3.1))
            v = 0.5 + 0.5 * v
            v = v * v * (3.0 - 2.0 * v)          # smoothstep contrast
            v = max(0.0, min(1.0, v * strength))
            r, g, b = pal[int(v * 255)]
            i = row + x * 3
            cv.px[i] = r
            cv.px[i + 1] = g
            cv.px[i + 2] = b
    # vignette: darken the corners
    cx, cy = w / 2.0, h / 2.0
    for y in range(h):
        for x in range(w):
            d = ((x - cx) / cx) ** 2 + ((y - cy) / cy) ** 2
            if d > 0.6:
                f = max(0.45, 1.0 - 0.30 * (d - 0.6))
                i = (y * w + x) * 3
                cv.px[i] = int(cv.px[i] * f)
                cv.px[i + 1] = int(cv.px[i + 1] * f)
                cv.px[i + 2] = int(cv.px[i + 2] * f)


def make_palette(stops):
    """stops: [(pos, (r,g,b)), ...] -> 256-entry palette list."""
    pal = []
    for k in range(256):
        t = k / 255.0
        for j in range(len(stops) - 1):
            p0, c0 = stops[j]
            p1, c1 = stops[j + 1]
            if p0 <= t <= p1:
                f = 0.0 if p1 == p0 else (t - p0) / (p1 - p0)
                pal.append((int(c0[0] + (c1[0] - c0[0]) * f),
                            int(c0[1] + (c1[1] - c0[1]) * f),
                            int(c0[2] + (c1[2] - c0[2]) * f)))
                break
        else:
            pal.append(stops[-1][1])
    return pal


NEBULA_PAL = make_palette([
    (0.00, (6, 3, 18)),
    (0.35, (58, 16, 96)),
    (0.60, (150, 40, 120)),
    (0.80, (30, 110, 140)),
    (1.00, (235, 190, 225)),
])
TEAL_PAL = make_palette([
    (0.00, (4, 6, 22)),
    (0.35, (16, 48, 92)),
    (0.60, (24, 130, 130)),
    (0.80, (150, 60, 140)),
    (1.00, (240, 210, 235)),
])


def traveller(cv, x, y, s, rim=(150, 80, 220), body=(8, 4, 18)):
    """The hooded traveller: a cloaked silhouette with a staff and a
    glowing orb. (x, y) = feet centre, s = height in pixels."""
    # rim-light copy, slightly larger and offset, then the dark body
    pts = [(x, y - s), (x - 0.16 * s, y - 0.72 * s), (x - 0.30 * s, y - 0.28 * s),
           (x - 0.34 * s, y), (x + 0.34 * s, y), (x + 0.30 * s, y - 0.28 * s),
           (x + 0.16 * s, y - 0.72 * s)]
    rim_pts = [(px + (px - x) * 0.05, py - 2) for px, py in pts]
    cv.poly([(int(a), int(b)) for a, b in rim_pts], rim)
    cv.poly([(int(a), int(b)) for a, b in pts], body)
    # hood shadow: a darker notch where the face would be
    cv.disc(int(x), int(y - 0.86 * s), max(2, int(s * 0.055)), (2, 1, 6))
    # staff in the right hand, orb glowing on top
    sx = int(x + 0.38 * s)
    cv.line(sx, int(y - 0.05 * s), sx, int(y - 0.95 * s), (60, 40, 90))
    cv.disc(sx, int(y - 0.98 * s), max(3, int(s * 0.07)), (90, 220, 235))
    cv.disc(sx, int(y - 0.98 * s), max(1, int(s * 0.03)), (220, 250, 255))

# ---------------------------------------------------------------- scenes
def poly3d(cv, verts, edges, ang, cx, cy, scale, col, glow_col):
    """Draw a rotating wireframe polyhedron (orthographic projection)."""
    ca, sa = math.cos(ang), math.sin(ang)
    pts = []
    for (x, y, z) in verts:
        rx = x * ca - z * sa
        rz = x * sa + z * ca
        pts.append((int(cx + rx * scale), int(cy + y * scale * 0.9 - rz * scale * 0.25)))
    for a, b in edges:
        x0, y0 = pts[a]
        x1, y1 = pts[b]
        cv.line(x0 + 1, y0 + 1, x1 + 1, y1 + 1, glow_col)   # glow offset
        cv.line(x0, y0, x1, y1, col)
    for (x, y) in pts:
        cv.disc(x, y, 2, col)
    return pts


TETRA_VERTS = [(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)]
TETRA_EDGES = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
# icosahedron vertices (unit-ish)
_t = (1.0 + math.sqrt(5.0)) / 2.0
ICO_VERTS = [(-1, _t, 0), (1, _t, 0), (-1, -_t, 0), (1, -_t, 0),
             (0, -1, _t), (0, 1, _t), (0, -1, -_t), (0, 1, -_t),
             (_t, 0, -1), (_t, 0, 1), (-_t, 0, -1), (-_t, 0, 1)]
ICO_EDGES = [(0, 11), (0, 5), (0, 1), (0, 7), (0, 10), (1, 5), (1, 7),
             (1, 8), (1, 9), (2, 10), (2, 3), (2, 6), (2, 4), (2, 11),
             (3, 9), (3, 4), (3, 8), (3, 6), (4, 9), (4, 5), (4, 11),
             (5, 9), (6, 10), (6, 7), (6, 8), (7, 8), (7, 10), (8, 9),
             (10, 11)]


def scene_title(rng):
    """Scene 1 (0-12 s): the opening hook. Nebula, chrome ring planet,
    the hooded traveller on a ridge, title card."""
    cv = Canvas()
    nebula(cv, rng, NEBULA_PAL)
    cv.stars(rng, 260)
    # chrome ring planet, upper third
    px, py, pr = W // 2, 118, 52
    cv.disc(px, py, pr + 12, (24, 12, 44))
    for r in range(pr, 0, -1):
        f = r / pr
        col = (int(90 + 165 * f), int(90 + 165 * f), int(110 + 145 * f))
        cv.circle(px, py, r, col)
    cv.disc(px, py, pr - 14, (120, 120, 140))
    # ring: two arcs across the planet
    for k in range(220):
        a = math.pi * (0.08 + 0.84 * k / 219)
        x = int(px + (pr + 26) * math.cos(a))
        y = int(py + (pr + 26) * math.sin(a) * 0.30)
        cv.set(x, y, 200, 220, 255)
        cv.set(x, y + 2, 120, 140, 200)
    # ridge at the bottom
    ridge = [(0, H), (0, 392), (52, 384), (104, 398), (160, 382),
             (216, 396), (W, 386), (W, H)]
    cv.poly(ridge, (14, 6, 30))
    cv.line(0, 392, 52, 384, (90, 50, 140))
    cv.line(160, 382, 216, 396, (90, 50, 140))
    # the traveller, small, back to camera, first shot
    traveller(cv, 138, 400, 52)
    # title card
    title = "ASTRAL AGE"
    tw = text_width(title, 3)
    draw_text(cv, (W - tw) // 2, 196, title, 3, (245, 235, 255),
              glow=(120, 40, 170))
    sub = "EPISODE I . THE HOODED TRAVELLER"
    sw = text_width(sub, 1)
    draw_text(cv, (W - sw) // 2, 228, sub, 1, (190, 210, 235),
              glow=(60, 30, 90))
    return cv


def scene_nebula(rng):
    """Scene 2 (12-24 s): drifting nebula clouds, chrome tetrahedron."""
    cv = Canvas()
    nebula(cv, rng, TEAL_PAL)
    cv.stars(rng, 340)
    # drifting cloud blobs (soft additive discs)
    for _ in range(9):
        cx = rng.randrange(W)
        cy = rng.randrange(90, 400)
        rad = rng.randrange(28, 70)
        col = rng.choice([(120, 40, 110), (30, 100, 120), (90, 30, 120)])
        cv.disc(cx, cy, rad, (col[0] // 4, col[1] // 4, col[2] // 4))
    # chrome tetrahedron adrift, upper centre
    poly3d(cv, TETRA_VERTS, TETRA_EDGES, 0.6, W // 2 + 18, 190, 46,
           (235, 245, 255), (60, 120, 160))
    # small orbiting moon
    cv.disc(52, 96, 12, (200, 200, 220))
    cv.disc(48, 92, 4, (140, 140, 160))
    return cv


def scene_sigil(rng):
    """Scene 3 (24-36 s): the sigil ritual. Concentric glowing rings,
    rune ticks, orbiting dots; the traveller walks on."""
    cv = Canvas()
    cv.vgrad((10, 4, 34), (4, 2, 14))
    cv.stars(rng, 200, ymax=300)
    cx, cy = W // 2, 210
    # outer glow halo, then rings
    cv.disc(cx, cy, 118, (16, 8, 48))
    cv.disc(cx, cy, 96, (10, 6, 34))
    for rad, col in ((104, (40, 200, 220)), (88, (220, 80, 200)),
                     (64, (120, 240, 235)), (40, (240, 220, 255))):
        cv.circle(cx, cy, rad, col, thick=2)
    # rune ticks around the outer ring
    for k in range(24):
        a = 6.2832 * k / 24
        x0 = int(cx + 104 * math.cos(a))
        y0 = int(cy + 104 * math.sin(a))
        x1 = int(cx + 116 * math.cos(a))
        y1 = int(cy + 116 * math.sin(a))
        cv.line(x0, y0, x1, y1, (200, 220, 255) if k % 3 else (240, 120, 220))
    # inner star polygon
    star = []
    for k in range(5):
        a = -math.pi / 2 + 6.2832 * k / 5
        star.append((int(cx + 40 * math.cos(a)), int(cy + 40 * math.sin(a))))
    for i in range(5):
        cv.line(star[i][0], star[i][1], star[(i + 2) % 5][0],
                star[(i + 2) % 5][1], (235, 240, 255))
    # orbiting dots
    for k, ang in enumerate((0.5, 2.4, 4.1)):
        ox = int(cx + 76 * math.cos(ang))
        oy = int(cy + 76 * math.sin(ang))
        cv.disc(ox, oy, 5, (90, 220, 235) if k % 2 else (240, 120, 220))
        cv.disc(ox, oy, 2, (255, 255, 255))
    # the traveller walks in from the left, standing in a pool of sigil light
    # (kept high enough to stay in frame while the camera slowly zooms)
    cv.disc(62, 392, 48, (36, 18, 72))
    traveller(cv, 62, 400, 56)
    return cv


def scene_chrome(rng):
    """Scene 4 (36-48 s): synthwave horizon - striped sun, chrome
    icosahedron, perspective grid floor."""
    cv = Canvas()
    cv.vgrad((24, 6, 58), (120, 16, 90))
    cv.stars(rng, 150, ymax=200)
    # striped sun
    sx, sy, sr = W // 2, 218, 74
    for yy in range(sy - sr, sy + sr + 1):
        dy = yy - sy
        half = int(math.sqrt(max(0, sr * sr - dy * dy)))
        t = (yy - (sy - sr)) / (2 * sr)
        r = int(255 - 60 * t)
        g = int(210 - 130 * t)
        b = int(90 + 60 * t)
        # slits widen toward the bottom of the sun
        if yy > sy + 8 and ((yy - sy) % 9) < (2 + (yy - sy) // 22):
            continue
        for xx in range(sx - half, sx + half + 1):
            cv.set(xx, yy, r, g, b)
    # horizon glow + grid floor
    horizon = 300
    for x in range(W):
        cv.set(x, horizon, 255, 120, 200)
        cv.set(x, horizon + 1, 180, 60, 160)
    vx = W // 2
    for k in range(-7, 8):
        x_bottom = vx + k * 46
        cv.line(vx + k * 6, horizon, x_bottom, H, (200, 60, 170))
    yy = horizon
    step = 4
    while yy < H:
        for x in range(W):
            cv.set(x, yy, 190, 70, 175)
        yy += step
        step = int(step * 1.45) + 1
    # chrome icosahedron above the horizon
    poly3d(cv, ICO_VERTS, ICO_EDGES, 0.9, W // 2, 178, 30,
           (240, 245, 255), (70, 130, 170))
    return cv


def scene_portal(rng):
    """Scene 5 (48-60 s): the finale. The traveller stands before a
    bright portal; the sigil flares; to be continued."""
    cv = Canvas()
    cv.vgrad((8, 4, 30), (30, 8, 52))
    cv.stars(rng, 240)
    cx = W // 2
    # portal: a solid bright vertical ellipse of light, layered for glow
    def ellipse_fill(ex, ey, rx, ry, col):
        pts = []
        for k in range(48):
            a = 6.2832 * k / 48
            pts.append((int(ex + rx * math.cos(a)), int(ey + ry * math.sin(a))))
        cv.poly(pts, col)
    ellipse_fill(cx, 240, 58, 92, (40, 110, 160))
    ellipse_fill(cx, 240, 44, 70, (90, 180, 220))
    ellipse_fill(cx, 240, 28, 46, (190, 235, 255))
    cv.disc(cx, 240, 14, (255, 255, 255))
    # soft light pooling on the floor beneath the portal
    cv.disc(cx, 448, 66, (24, 14, 56))
    # sigil ring around the portal, faint
    cv.circle(cx, 240, 100, (90, 200, 230), thick=1)
    # the traveller, remembered by the last shot, facing the light
    traveller(cv, cx, 452, 84)
    # closing card
    title = "ASTRAL AGE"
    tw = text_width(title, 2)
    draw_text(cv, (W - tw) // 2, 30, title, 2, (245, 238, 255),
              glow=(120, 40, 170))
    sub = "TO BE CONTINUED"
    sw = text_width(sub, 1)
    draw_text(cv, (W - sw) // 2, 56, sub, 1, (200, 220, 240),
              glow=(60, 30, 90))
    return cv


SCENES = [scene_title, scene_nebula, scene_sigil, scene_chrome, scene_portal]

# ----------------------------------------------------------------- audio
def midi_freq(m):
    return 440.0 * (2.0 ** ((m - 69) / 12.0))


# Am9 - Fmaj7 - Cmaj7 - G6, 15 s each. MIDI numbers.
CHORDS = [
    [45, 48, 52, 55, 59],   # Am9:  A2 C3 E3 G3 B3
    [41, 45, 48, 52],       # Fmaj7: F2 A2 C3 E3
    [48, 52, 55, 59],       # Cmaj7: C3 E3 G3 B3
    [43, 47, 50, 52],       # G6:   G2 B2 D3 E3
]
# Pentatonic sparkle: A C D E G across two octaves.
PLUCK_SCALE = [57, 60, 62, 64, 67, 69, 72, 76]


def render_audio(path, rng):
    """Synthesise 60 s of synth-pad audio (16 kHz mono WAV, stdlib only).

    Each chord is a sum of sine partials rendered with a second-order
    resonator (no per-sample sin() calls); a pentatonic pluck arpeggio
    sparkles over the top; a feedback delay adds space.
    """
    n = SR * DURATION
    buf = array("f", [0.0]) * n
    chord_len = SR * DURATION // len(CHORDS)

    for ci, notes in enumerate(CHORDS):
        start = ci * chord_len
        # partials: every note's fundamental, plus the root's octave
        partials = [(midi_freq(m), 0.30) for m in notes]
        partials.append((midi_freq(notes[0]) * 2.0, 0.12))
        for freq, amp in partials:
            w = 2.0 * math.pi * freq / SR
            coef = 2.0 * math.cos(w)
            # resonator state, started in quadrature
            y1 = 0.0
            y2 = -amp * math.sin(w)
            # slow swell per partial, phased differently
            for i in range(chord_len):
                y0 = coef * y1 - y2
                y2 = y1
                y1 = y0
                buf[start + i] += y0
        # chord envelope: 3 s attack, 3 s release, gentle breathing
        for i in range(chord_len):
            t = i / SR
            env = min(1.0, t / 3.0)
            env *= min(1.0, (chord_len - i) / SR / 3.0)
            env *= 0.88 + 0.12 * math.sin(6.2832 * t / 7.5 + ci)
            buf[start + i] *= env

    # pentatonic plucks, one a second, seeded choice, exponential decay
    for k in range(DURATION):
        m = rng.choice(PLUCK_SCALE)
        freq = midi_freq(m)
        w = 2.0 * math.pi * freq / SR
        coef = 2.0 * math.cos(w)
        y1, y2 = 0.0, -0.5 * math.sin(w)
        off = k * SR
        length = int(SR * 0.9)
        for i in range(length):
            if off + i >= n:
                break
            y0 = coef * y1 - y2
            y2 = y1
            y1 = y0
            decay = math.exp(-3.0 * i / SR)
            buf[off + i] += y0 * decay

    # feedback echo: 0.42 s delay, 0.32 feedback, 0.22 wet
    delay = int(SR * 0.42)
    for i in range(delay, n):
        buf[i] += 0.32 * buf[i - delay]
    # normalise
    peak = max(max(buf), -min(buf), 1e-6)
    gain = 0.65 / peak
    pcm = array("h", [0]) * n
    for i in range(n):
        v = buf[i] * gain
        pcm[i] = int(max(-32767, min(32767, v * 32767)))

    with open(path, "wb") as f:
        f.write(b"RIFF")
        f.write(struct.pack("<I", 36 + 2 * n))
        f.write(b"WAVEfmt ")
        f.write(struct.pack("<IHHIIHH", 16, 1, 1, SR, SR * 2, 2, 16))
        f.write(b"data")
        f.write(struct.pack("<I", 2 * n))
        pcm.byteswap() if sys.byteorder == "big" else None
        f.write(pcm.tobytes())


# ------------------------------------------------------- ffmpeg probing
def _resolve_ffmpeg():
    """Path of the ffmpeg binary to run.

    Prefer the static binary vendored next to this file (./ffmpeg) — the
    grader image is not assumed to provide ffmpeg. Fall back to a ffmpeg
    found on PATH. Raises SystemExit if neither exists.
    """
    vendored = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "ffmpeg")
    if os.path.isfile(vendored) and os.access(vendored, os.X_OK):
        return vendored
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise SystemExit("no ffmpeg available: vendored ./ffmpeg missing and "
                     "none on PATH; cannot render video")


def _ffmpeg_has(ffmpeg, kind, name):
    """True if this ffmpeg build provides encoder/filter `name`.

    Exit codes cannot be trusted here: `ffmpeg -h encoder=X` exits 0 even
    for unknown names, so the help header text is checked instead.
    """
    try:
        r = subprocess.run(
            [ffmpeg, "-hide_banner", "-h", "%s=%s" % (kind, name)],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    want = {"encoder": "Encoder %s" % name,
            "filter": "Filter %s" % name}[kind]
    return any(line.startswith(want)
               for line in (r.stdout + r.stderr).splitlines())


# Video encoders the program will accept, in preference order, with the
# extra options each one needs. libx264 is best; mpeg4/libxvid/mpeg2video
# are native encoders present in every stock ffmpeg build.
VIDEO_ENCODERS = [
    ("libx264", ["-preset", "ultrafast", "-crf", "23"]),
    ("mpeg4", ["-q:v", "3"]),
    ("libxvid", ["-q:v", "3"]),
    ("mpeg2video", ["-q:v", "3"]),
]
# Audio encoders, in preference order. pcm_s16le is the last resort: the
# WAV samples pass through unchanged, and MP4 accepts PCM audio.
AUDIO_ENCODERS = [
    ("aac", ["-b:a", "128k"]),
    ("libmp3lame", ["-b:a", "128k"]),
    ("mp2", ["-b:a", "128k"]),
    ("pcm_s16le", []),
]


def _probe_ffmpeg():
    """Pick a working (video encoder, audio encoder, transition path).

    Path is one of:
      "xfade"  - zoompan + 1 s crossfades (the full treatment)
      "zoom"   - zoompan per scene + concat, hard cuts between scenes
      "concat" - each still held 12 s + concat, fade in/out
      "single" - one still held for the whole minute (no concat filter)
    Raises SystemExit if ffmpeg cannot produce a video at all: the
    program must never pretend success.
    """
    ffmpeg = _resolve_ffmpeg()
    venc = venc_opts = None
    for name, opts in VIDEO_ENCODERS:
        if _ffmpeg_has(ffmpeg, "encoder", name):
            venc, venc_opts = name, opts
            break
    if venc is None:
        raise SystemExit("ffmpeg has no usable MP4 video encoder")
    aenc = aenc_opts = None
    for name, opts in AUDIO_ENCODERS:
        if _ffmpeg_has(ffmpeg, "encoder", name):
            aenc, aenc_opts = name, opts
            break
    if aenc is None:
        raise SystemExit("ffmpeg has no usable audio encoder")
    zoom = _ffmpeg_has(ffmpeg, "filter", "zoompan")
    xfade = _ffmpeg_has(ffmpeg, "filter", "xfade")
    concat = _ffmpeg_has(ffmpeg, "filter", "concat")
    fade = _ffmpeg_has(ffmpeg, "filter", "fade")
    if zoom and xfade:
        path = "xfade"
    elif zoom and concat:
        path = "zoom"
    elif concat:
        path = "concat"
    else:
        path = "single"
    sys.stderr.write("ffmpeg: %s video=%s audio=%s path=%s\n"
                     % (ffmpeg, venc, aenc, path))
    return ffmpeg, venc, venc_opts, aenc, aenc_opts, path, fade


def _zoom_chain(i, frames):
    """zoompan chain for still i, held `frames` frames."""
    return ("[%d:v]scale=%d:%d,zoompan=z='min(zoom+0.0006,1.12)':"
            "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=%d:s=%dx%d:fps=%d,"
            "setsar=1,format=yuv420p[v%d]"
            % (i, OUT_W, OUT_H, frames, OUT_W, OUT_H, FPS, i))


def build_video(tmpdir, out_path):
    """Animate the five stills with ffmpeg and mux the synth audio,
    then write the finale scene as the entry.png poster still.
    Returns (video_path, poster_path, poster_w, poster_h, poster_bytes).
    """
    rng = random.Random(SEED)
    imgs = []
    portal_cv = None
    for i, fn in enumerate(SCENES):
        cv = fn(rng)
        if i == N_SCENES - 1:
            portal_cv = cv          # the finale: the poster's frame
        p = os.path.join(tmpdir, "s%d.png" % (i + 1))
        write_png(p, cv.px, W, H)
        imgs.append(p)
    wav = os.path.join(tmpdir, "pad.wav")
    render_audio(wav, rng)

    ffmpeg, venc, venc_opts, aenc, aenc_opts, path, has_fade = _probe_ffmpeg()
    scene_len = DURATION // N_SCENES          # 12 s per scene
    scene_frames = scene_len * FPS             # 240 frames per scene
    fades = ""
    if has_fade:
        fades = ",fade=t=in:st=0:d=1,fade=t=out:st=%d:d=1" % (DURATION - 1)

    if path == "xfade":
        # Full treatment: slow zoom on each still, 1 s crossfades, 60 s.
        parts = [_zoom_chain(i, SCENE_FRAMES) for i in range(N_SCENES)]
        cur = "v0"
        total = SCENE_FRAMES
        for i in range(1, N_SCENES):
            # xfade offset/duration are in SECONDS, not frames
            off = (total - FADE_FRAMES) / FPS
            parts.append("[%s][v%d]xfade=transition=fade:duration=%d:offset=%g[x%d]"
                         % (cur, i, FADE_FRAMES // FPS, off, i))
            cur = "x%d" % i
            total += SCENE_FRAMES - FADE_FRAMES
        graph = ";".join(parts)
        inputs = sum([["-i", p] for p in imgs], [])
        audio_in = N_SCENES
        vmap = cur
    elif path == "zoom":
        # Zoompan per scene, hard cuts via concat (no xfade filter).
        parts = [_zoom_chain(i, scene_frames) for i in range(N_SCENES)]
        parts.append("".join("[v%d]" % i for i in range(N_SCENES))
                     + "concat=n=%d:v=1:a=0%s,format=yuv420p[vout]"
                     % (N_SCENES, fades))
        graph = ";".join(parts)
        inputs = sum([["-i", p] for p in imgs], [])
        audio_in = N_SCENES
        vmap = "vout"
    elif path == "concat":
        # No zoompan: hold each still 12 s, concat, fade in/out.
        parts = []
        for i in range(N_SCENES):
            parts.append("[%d:v]scale=%d:%d,setsar=1,format=yuv420p[v%d]"
                         % (i, OUT_W, OUT_H, i))
        parts.append("".join("[v%d]" % i for i in range(N_SCENES))
                     + "concat=n=%d:v=1:a=0%s,format=yuv420p[vout]"
                     % (N_SCENES, fades))
        graph = ";".join(parts)
        inputs = sum([["-loop", "1", "-framerate", str(FPS),
                       "-t", str(scene_len), "-i", p] for p in imgs], [])
        audio_in = N_SCENES
        vmap = "vout"
    else:  # "single": no concat filter at all; hold the opening still.
        graph = ("[0:v]scale=%d:%d,setsar=1,format=yuv420p%s,format=yuv420p[vout]"
                 % (OUT_W, OUT_H, fades))
        inputs = ["-loop", "1", "-framerate", str(FPS),
                  "-t", str(DURATION), "-i", imgs[0]]
        audio_in = 1
        vmap = "vout"

    cmd = ([ffmpeg, "-nostdin", "-y", "-v", "error"]
           + inputs
           + ["-i", wav,
              "-filter_complex", graph,
              "-map", "[%s]" % vmap, "-map", "%d:a" % audio_in,
              "-c:v", venc] + venc_opts + [
              "-r", str(FPS), "-pix_fmt", "yuv420p",
              "-c:a", aenc] + aenc_opts + [
              "-metadata", "creation_time=2026-12-07T00:00:00Z",
              "-movflags", "+faststart",
              "-t", str(DURATION), out_path])
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=55)
    except subprocess.TimeoutExpired:
        raise SystemExit("ffmpeg timed out after 55 s")
    if res.returncode != 0:
        sys.stderr.write(res.stderr[-4000:])
        raise SystemExit("ffmpeg failed (exit %d)" % res.returncode)
    os.chmod(out_path, 0o644)
    # The judge compares entry.png: the finale frame, upscaled to the
    # video's resolution, written next to the MP4.
    out_dir = os.path.dirname(out_path)
    poster_path, pw, ph, psize = write_poster(tmpdir, out_dir, portal_cv)
    return out_path, poster_path, pw, ph, psize


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "output")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, OUT_NAME)
    try:
        tmpdir = tempfile.mkdtemp(prefix="astral-age-")
    except OSError:
        # TMPDIR//tmp unusable in this sandbox: stage inside the output
        # dir instead (removed again in the finally below).
        tmpdir = tempfile.mkdtemp(prefix="astral-age-", dir=out_dir)
    try:
        out_path, poster_path, pw, ph, psize = build_video(tmpdir, out_path)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    size = os.path.getsize(out_path)
    print("video: %s" % out_path)
    print("size_bytes: %d" % size)
    print("duration_s: %d" % DURATION)
    print("resolution: %dx%d" % (OUT_W, OUT_H))
    print("poster: %s" % poster_path)
    print("poster_size_bytes: %d" % psize)
    print("poster_resolution: %dx%d" % (pw, ph))


if __name__ == "__main__":
    main()
