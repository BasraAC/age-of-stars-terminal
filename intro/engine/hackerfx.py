#!/usr/bin/env python3
"""hackerfx: the engine behind hacker-mode widgets.

    hacker-fx WIDGET ['{"json": "options"}']

A widget is one Python file in ~/.config/hacker-mode/widgets/ with a
draw(fx) function. ~/.config/hacker-mode/README.md documents everything a
widget can use; `hacker-mode new NAME` starts one from the template.
"""
from __future__ import annotations

import base64
import colorsys
import copy
import fcntl
import functools
import importlib.util
import json
import math
import os
import random
import shutil
import struct
import sys
import termios
import time
import tomllib
import traceback
import zlib
from collections import deque
from pathlib import Path

try:
    import numpy as np  # only the real-pixel Canvas needs it
except ImportError:
    np = None

HOME = Path(__file__).resolve().parent.parent  # ~/.config/hacker-mode
WIDGETS, THEMES, LAYOUTS = HOME / "widgets", HOME / "themes", HOME / "layouts"

# ── glyph sets widgets can borrow ─────────────────────────────────────
KANA = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾛﾜﾝ"
HEXDIGITS = "0123456789ABCDEF"
SCRAMBLE = "!<>-_\\/[]{}=+*^?#$%&@0123456789ABCDEF"
BLOCKS = "░▒▓█"
ARCANE = "ΔΘΛΞΠΣΦΨΩαβγδθλξπσφψω∴∵◇◈"
STARS = "✦✧⋆·"
TICKER = ["NEURAL LINK STABLE", "ICE BREACHED", "DAEMON UPLOADED", "SUBNET 0xA7 ONLINE",
          "PROXY CHAIN 7/7", "ENCRYPTION ROTATING", "FIREWALL INTEGRITY 99.7%", "TRACE EVADED",
          "SYNAPSE BUFFER 87%", "UPLINK SECURE", "ZERO-DAY CACHED", "GHOST PROTOCOL ARMED"]

WHITE = (255, 255, 255)
BLANK = (" ", None, None, False)  # an empty cell: (char, fg, bg, bold)


# ── config & themes ───────────────────────────────────────────────────
def load_toml(path, default=None):
    """Read a TOML file. With a default, a missing/broken file returns it instead of raising."""
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        if default is None:
            raise
        return default


_CONFIG = [0.0, None]


def config():
    """config.toml, re-read at most every few seconds (omens ask for it every frame)."""
    if _CONFIG[1] is None or time.monotonic() - _CONFIG[0] > 5:
        _CONFIG[:] = [time.monotonic(), load_toml(HOME / "config.toml", {})]
    return _CONFIG[1]


@functools.lru_cache(maxsize=1)
def wallpaper_colors():
    """DMS/matugen palette for the current wallpaper (role -> '#rrggbb')."""
    try:
        data = json.loads((Path.home() / ".cache/dms/dms-colors.json").read_text())
        return data["colors"][data.get("mode", "dark")]
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def hex_to_rgb(value):
    v = value.strip().lstrip("#")
    if len(v) != 6:
        raise ValueError(value)
    return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16))


def rgb_to_hex(c):
    return "#{:02x}{:02x}{:02x}".format(*c)


def color(value, fallback="#ff00ff"):
    """'#rrggbb' or 'wallpaper:<role>' -> (r, g, b)."""
    if isinstance(value, str) and value.startswith("wallpaper:"):
        value = wallpaper_colors().get(value.split(":", 1)[1], fallback)
    try:
        return hex_to_rgb(value)
    except (ValueError, AttributeError):
        return hex_to_rgb(fallback)


def color_hex(value, fallback="#ff00ff"):
    return rgb_to_hex(color(value, fallback))


# Every theme provides these roles (missing ones fall back to these).
ROLES = {"bg": "#0b0221", "fg": "#e6f7ff", "dim": "#3d2b63", "primary": "#ff2a6d",
         "secondary": "#05d9e8", "tertiary": "#9d4edd", "highlight": "#f9f002",
         "alert": "#ff003c", "ok": "#00ff9f"}


class Palette:
    """Theme colors as (r, g, b): fx.pal.primary or fx.pal["primary"]."""

    def __init__(self, colors):
        self.__dict__.update(colors)

    def __getitem__(self, name):
        return self.__dict__[name]

    def get(self, name, default="#ff00ff"):
        """An optional role (e.g. "gold"), else `default` (a hex string, role name or (r, g, b))."""
        if name in self.__dict__:
            return self.__dict__[name]
        if isinstance(default, str) and default in self.__dict__:
            return self.__dict__[default]
        return default if isinstance(default, tuple) else color(default)


def load_theme(name=None):
    """-> (Palette, raw theme dict). Name defaults to $HACKERFX_THEME, then config.toml."""
    name = name or os.environ.get("HACKERFX_THEME") or config().get("theme", "cyberpunk")
    data = load_toml(THEMES / f"{name}.toml", {})
    colors = {role: color(data.get(role, default), default) for role, default in ROLES.items()}
    for key, value in data.items():  # extra roles a theme defines
        if key not in colors and isinstance(value, str):
            colors[key] = color(value)
    return Palette(colors), data


# ── color math ────────────────────────────────────────────────────────
def mix(a, b, t):
    """Blend color a toward b; t=0 gives a, t=1 gives b."""
    t = 0.0 if t < 0 else 1.0 if t > 1 else t
    return (round(a[0] + (b[0] - a[0]) * t), round(a[1] + (b[1] - a[1]) * t),
            round(a[2] + (b[2] - a[2]) * t))


def ramp(stops, n=32):
    """n colors flowing evenly through the given color stops."""
    if len(stops) == 1 or n <= 1:
        return [stops[0]] * max(1, n)
    out = []
    for i in range(n):
        pos = i / (n - 1) * (len(stops) - 1)
        k = min(int(pos), len(stops) - 2)
        out.append(mix(stops[k], stops[k + 1], pos - k))
    return out


def scale(c, k):
    """Brighten (k>1) or darken (k<1) a color."""
    return tuple(max(0, min(255, round(v * k))) for v in c)


def hsv(h, s=1.0, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return (round(r * 255), round(g * 255), round(b * 255))


def smooth_noise(w, h, scale=8, octaves=2, seed=None):
    """Smooth value noise in 0..1 as rows[y][x] (nebulae, mist, terrain).
    It tiles left-to-right, so you can scroll it sideways with (x + offset) % w."""
    rnd = random.Random(seed)
    out = [[0.0] * w for _ in range(h)]
    amp, total, sc = 1.0, 0.0, max(1, scale)
    for _ in range(max(1, octaves)):
        cols = max(1, round(w / sc))
        step_x = w / cols
        grid = [[rnd.random() for _ in range(cols)] for _ in range(h // sc + 2)]
        for y in range(h):
            gy = int(y / sc)
            fy = y / sc - gy
            fy = fy * fy * (3 - 2 * fy)
            r0, r1, row = grid[gy], grid[gy + 1], out[y]
            for x in range(w):
                gx = int(x / step_x)
                f = x / step_x - gx
                f = f * f * (3 - 2 * f)
                g0, g1 = gx % cols, (gx + 1) % cols
                a = r0[g0] + (r0[g1] - r0[g0]) * f
                b = r1[g0] + (r1[g1] - r1[g0]) * f
                row[x] += (a + (b - a) * fy) * amp
        total += amp
        amp *= 0.5
        sc = max(1, sc // 2)
    for row in out:
        for i in range(w):
            row[i] /= total
    return out


def vitals():
    """Live system numbers: cpu (0..1 load), mem (0..1 used), pwr (0..1 battery or None),
    charging (bool), up (seconds since boot). Cheap enough to call every second or two."""
    v = {"cpu": 0.0, "mem": 0.0, "pwr": None, "charging": False, "up": 0.0}
    try:
        v["cpu"] = min(1.0, os.getloadavg()[0] / (os.cpu_count() or 1))
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            if rest.split():
                mem[key] = int(rest.split()[0])
        v["mem"] = 1 - mem["MemAvailable"] / mem["MemTotal"]
        v["up"] = float(Path("/proc/uptime").read_text().split()[0])
        bats = sorted(Path("/sys/class/power_supply").glob("BAT*"))
        if bats:
            v["pwr"] = int((bats[0] / "capacity").read_text()) / 100
            v["charging"] = (bats[0] / "status").read_text().strip() in ("Charging", "Full")
    except (OSError, ValueError, KeyError, ZeroDivisionError):
        pass
    return v


# ── big block font (variable width, 5 rows) ───────────────────────────
_FONT = {
    "A": ".#.|#.#|###|#.#|#.#", "B": "##.|#.#|##.|#.#|##.", "C": ".##|#..|#..|#..|.##",
    "D": "##.|#.#|#.#|#.#|##.", "E": "###|#..|##.|#..|###", "F": "###|#..|##.|#..|#..",
    "G": ".##|#..|#.#|#.#|.##", "H": "#.#|#.#|###|#.#|#.#", "I": "###|.#.|.#.|.#.|###",
    "J": "..#|..#|..#|#.#|.#.", "K": "#.#|#.#|##.|#.#|#.#", "L": "#..|#..|#..|#..|###",
    "M": "#...#|##.##|#.#.#|#...#|#...#", "N": "#..#|##.#|#.##|#..#|#..#",
    "O": ".#.|#.#|#.#|#.#|.#.", "P": "##.|#.#|##.|#..|#..", "Q": ".#.|#.#|#.#|##.|.##",
    "R": "##.|#.#|##.|#.#|#.#", "S": ".##|#..|.#.|..#|##.", "T": "###|.#.|.#.|.#.|.#.",
    "U": "#.#|#.#|#.#|#.#|###", "V": "#.#|#.#|#.#|#.#|.#.", "W": "#...#|#...#|#.#.#|##.##|#...#",
    "X": "#.#|#.#|.#.|#.#|#.#", "Y": "#.#|#.#|.#.|.#.|.#.", "Z": "###|..#|.#.|#..|###",
    "0": "###|#.#|#.#|#.#|###", "1": ".#.|##.|.#.|.#.|###", "2": "###|..#|###|#..|###",
    "3": "###|..#|###|..#|###", "4": "#.#|#.#|###|..#|..#", "5": "###|#..|###|..#|###",
    "6": "###|#..|###|#.#|###", "7": "###|..#|..#|..#|..#", "8": "###|#.#|###|#.#|###",
    "9": "###|#.#|###|..#|###", " ": "..|..|..|..|..", ":": ".|#|.|#|.", ".": ".|.|.|.|#",
    ",": ".|.|.|#|#", "-": "...|...|###|...|...", "_": "...|...|...|...|###",
    "/": "..#|..#|.#.|#..|#..", "!": "#|#|#|.|#", "?": "###|..#|.##|...|.#.",
    ">": "#..|.#.|..#|.#.|#..", "<": "..#|.#.|#..|.#.|..#", "#": "#.#|###|#.#|###|#.#",
    "%": "#.#|..#|.#.|#..|#.#", "'": "#|#|.|.|.",
}
FONT = {k: v.split("|") for k, v in _FONT.items()}


def big_width(text, sx=1):
    """Width in cells of Screen.big(text) at horizontal scale sx."""
    text = str(text).upper()
    if not text:
        return 0
    return sum(len(FONT.get(ch, FONT["?"])[0]) + 1 for ch in text) * sx - sx


# ── Screen: what widgets draw on ──────────────────────────────────────
class Screen:
    """A grid of cells. Each cell is (char, fg, bg, bold); colors are (r, g, b) or None.
    It keeps whatever you drew until you clear() it (handy for trails)."""

    def __init__(self, w, h):
        self.w, self.h = max(1, int(w)), max(1, int(h))
        self.clear()

    def clear(self):
        self.grid = [[BLANK] * self.w for _ in range(self.h)]

    def cell(self, x, y, ch, fg=None, bg=None, bold=False):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            self.grid[y][x] = (ch, fg, bg, bold)

    def put(self, x, y, text, fg=None, bg=None, bold=False):
        x, y = int(x), int(y)
        if not 0 <= y < self.h:
            return
        row = self.grid[y]
        for i, ch in enumerate(text):
            if 0 <= x + i < self.w:
                row[x + i] = (ch, fg, bg, bold)

    def center(self, y, text, fg=None, bg=None, bold=False):
        self.put((self.w - len(text)) // 2, y, text, fg, bg, bold)

    def overlay(self, x, y, text, fg=None, bold=False):
        """Like put(), but keeps the background already there (e.g. Pixels art), so text
        floats on the picture instead of punching dark boxes into it."""
        x, y = int(x), int(y)
        if not 0 <= y < self.h:
            return
        row = self.grid[y]
        for i, ch in enumerate(text):
            if 0 <= x + i < self.w:
                old, ofg, obg, _ = row[x + i]
                under = obg or (ofg if old in "█▀▄" else None)
                row[x + i] = (ch, fg, under, bold)

    def overlay_center(self, y, text, fg=None, bold=False):
        self.overlay((self.w - len(text)) // 2, y, text, fg, bold)

    def fill(self, x, y, w, h, ch=" ", fg=None, bg=None):
        c = (ch, fg, bg, False)
        for yy in range(max(0, int(y)), min(self.h, int(y + h))):
            row = self.grid[yy]
            for xx in range(max(0, int(x)), min(self.w, int(x + w))):
                row[xx] = c

    def hline(self, x, y, w, ch="━", fg=None):
        self.put(x, y, ch * int(w), fg)

    def box(self, x, y, w, h, fg=None, title=None):
        if w < 2 or h < 2:
            return
        self.put(x, y, "┏" + "━" * (w - 2) + "┓", fg)
        for yy in range(y + 1, y + h - 1):
            self.cell(x, yy, "┃", fg)
            self.cell(x + w - 1, yy, "┃", fg)
        self.put(x, y + h - 1, "┗" + "━" * (w - 2) + "┛", fg)
        if title:
            self.put(x + 2, y, f" {title} ", fg, None, True)

    def bar(self, x, y, width, frac, colors, empty=None):
        """Segmented meter ▰▰▰▱▱. colors = one color or a list (gradient along the bar)."""
        colors = colors if isinstance(colors, list) else [colors]
        filled = round(max(0.0, min(1.0, frac)) * width)
        for i in range(int(width)):
            if i < filled:
                self.cell(x + i, y, "▰", colors[min(len(colors) - 1, i * len(colors) // max(1, width))])
            else:
                self.cell(x + i, y, "▱", empty)

    def big(self, x, y, text, fg, sx=1, sy=1, bg=None):
        """Giant block letters. fg may be a function of row position 0..1 (for gradients).
        Only the lit blocks are drawn, so overlapping copies make an RGB-split look.
        Returns the width drawn (same as big_width)."""
        cx = int(x)
        for ch in str(text).upper():
            glyph = FONT.get(ch, FONT["?"])
            for r, bits in enumerate(glyph):
                c = fg(r / 4) if callable(fg) else fg
                for i, bit in enumerate(bits):
                    if bit == "#":
                        for dy in range(sy):
                            self.put(cx + i * sx, y + r * sy + dy, "█" * sx, c, bg)
            cx += (len(glyph[0]) + 1) * sx
        return cx - int(x) - sx


# ── Pixels: double vertical resolution with half blocks ──────────────
class Pixels:
    """A pixel canvas: every terminal cell shows two (roughly square) pixels.
    Pixel colors are (r, g, b) or None (see-through). Draw, then blit() onto a Screen."""

    def __init__(self, w, rows):
        self.w, self.rows = max(1, int(w)), max(1, int(rows))
        self.h = self.rows * 2
        self.clear()

    def clear(self, c=None):
        self.px = [[c] * self.w for _ in range(self.h)]

    def set(self, x, y, c):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            self.px[y][x] = c

    def get(self, x, y):
        x, y = int(x), int(y)
        return self.px[y][x] if 0 <= x < self.w and 0 <= y < self.h else None

    def line(self, x0, y0, x1, y1, c):
        x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            self.set(x0, y0, c)
            if x0 == x1 and y0 == y1:
                return
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def circle(self, cx, cy, r, c, fill=False):
        if fill:
            for y in range(int(cy - r), int(cy + r) + 1):
                half = math.sqrt(max(0.0, r * r - (y - cy) ** 2))
                for x in range(int(cx - half), int(cx + half) + 1):
                    self.set(x, y, c)
            return
        steps = max(12, int(r * 7))
        for i in range(steps):
            a = math.tau * i / steps
            self.set(cx + math.cos(a) * r, cy + math.sin(a) * r, c)

    def rect(self, x, y, w, h, c):
        for yy in range(int(y), int(y + h)):
            for xx in range(int(x), int(x + w)):
                self.set(xx, yy, c)

    def blit(self, scr, x0=0, y0=0):
        """Copy onto a Screen, top-left at cell (x0, y0)."""
        px = self.px
        for r in range(self.rows):
            y = y0 + r
            if not 0 <= y < scr.h:
                continue
            top, bot, row = px[2 * r], px[2 * r + 1], scr.grid[y]
            for x in range(max(0, -x0), min(self.w, scr.w - x0)):
                t, b = top[x], bot[x]
                if t is None:
                    row[x0 + x] = BLANK if b is None else ("▄", b, None, False)
                elif b is None:
                    row[x0 + x] = ("▀", t, None, False)
                elif t == b:
                    row[x0 + x] = ("█", t, None, False)
                else:
                    row[x0 + x] = ("▀", t, b, False)


# ── Canvas: real pixels under the text (numpy + kitty graphics) ──────
def _add_light(dst, w, color):
    """dst (h, w, 3) += w (h, w) * color, one channel at a time: numpy broadcasting over a 3-wide
    last axis runs ~10x slower than three flat passes."""
    for i in range(3):
        dst[..., i] += w * color[i]


@functools.lru_cache(maxsize=512)
def c01(color):
    """(r, g, b) 0..255 -> numpy float color 0..1 (cached, read-only)."""
    a = np.asarray(color, np.float32) / 255.0
    a.setflags(write=False)
    return a


def blur(a, r):
    """Fast blur (two box passes per axis ≈ gaussian). a: (h, w) or (h, w, c) float array."""
    r = int(r)
    if r < 1:
        return a
    for axis in (0, 1):
        for _ in range(2):
            pad = [(0, 0)] * a.ndim
            pad[axis] = (r + 1, r)
            c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis, dtype=np.float32)
            n = a.shape[axis]
            a = (np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
                 - np.take(c, np.arange(n), axis=axis)) / (2 * r + 1)
    return a


def noise(w, h, scale=32, octaves=4, seed=None):
    """Smooth fractal noise in 0..1, shape (h, w): clouds, nebulae, mist, moon rock.
    It wraps left-right, so np.roll(n, k, axis=1) scrolls it forever without a seam."""
    rng = np.random.default_rng(seed)
    out = np.zeros((h, w), np.float32)
    amp, total, s = 1.0, 0.0, float(scale)
    for _ in range(octaves):
        gw = max(1, int(round(w / s)))
        gh = int(h / s) + 2
        g = rng.random((gh + 1, gw + 1), dtype=np.float32)
        g[:, gw] = g[:, 0]  # wrap
        xs = np.arange(w, dtype=np.float32) * gw / w
        ys = np.arange(h, dtype=np.float32) / s
        ix, iy = xs.astype(int), ys.astype(int)
        fx_, fy = xs - ix, ys - iy
        fx_, fy = fx_ * fx_ * (3 - 2 * fx_), fy * fy * (3 - 2 * fy)
        r0, r1 = g[iy], g[iy + 1]
        top = r0[:, ix] + (r0[:, ix + 1] - r0[:, ix]) * fx_
        bot = r1[:, ix] + (r1[:, ix + 1] - r1[:, ix]) * fx_
        out += (top + (bot - top) * fy[:, None]) * amp
        total += amp
        amp *= 0.5
        s = max(1.0, s / 2)
    return out / total


_LATTICE = {}


def vnoise(x, y, period=None, seed=0):
    """Value noise sampled at any float coordinates (numpy arrays), Hermite-smoothed.
    period=px makes it tile horizontally every px lattice cells (for skies that scroll around)."""
    tab = _LATTICE.get(seed)
    if tab is None:
        tab = _LATTICE[seed] = np.random.default_rng(seed + 9001).random((256, 256)).astype(np.float32)
    xi, yi = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = (x - xi).astype(np.float32), (y - yi).astype(np.float32)
    u, v = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    x0, x1 = (xi % period, (xi + 1) % period) if period else (xi, xi + 1)
    x0, x1, y0, y1 = x0 & 255, x1 & 255, yi & 255, (yi + 1) & 255
    a, b, c, d = tab[y0, x0], tab[y0, x1], tab[y1, x0], tab[y1, x1]
    return (a + (b - a) * u) + ((c + (d - c) * u) - (a + (b - a) * u)) * v


def fbm(x, y, octaves=5, period=None, seed=0):
    """Fractal sum of vnoise octaves (each half as strong, twice as fine). Roughly 0..1."""
    total, amp, freq, norm = 0.0, 0.5, 1.0, 0.0
    for o in range(octaves):
        total = total + amp * vnoise(x * freq, y * freq, period * int(freq) if period else None, seed + o * 31)
        norm += amp
        amp, freq = amp * 0.5, freq * 2
    return total / norm


def warp(x, y, octaves=5, period=None, seed=0, amount=4.0):
    """Domain warping, f(p + 4·fbm(p + 4·fbm(p))): organic, filamentary structure (gas, smoke, nebulae).
    Returns (f, q, r): the field plus the two warp layers, handy for colouring."""
    q = (fbm(x, y, octaves, period, seed), fbm(x + 5.2, y + 1.3, octaves, period, seed + 1))
    r = (fbm(x + amount * q[0] + 1.7, y + amount * q[1] + 9.2, octaves, period, seed + 2),
         fbm(x + amount * q[0] + 8.3, y + amount * q[1] + 2.8, octaves, period, seed + 3))
    f = fbm(x + amount * r[0], y + amount * r[1], octaves, period, seed + 4)
    return f, q, r


def nebula(w, h, pal, seed=0, scale=3.0, period=True, band=None):
    """A domain-warped nebula as emitted light, (h, w, 3): filaments where warped noise is dense,
    coloured from the warp layers (night violet into moon blue, a cold teal in the eddies, pale where
    it thickens). Tiles horizontally when period=True. Rendered at half size and smoothed up."""
    from PIL import Image as _Img
    hw, hh = max(8, w // 2), max(8, h // 2)
    gy, gx = np.mgrid[0:hh, 0:hw].astype(np.float32)
    P = int(scale)
    f, q, r = warp(gx / hw * P, gy / hw * P + 7.0, 5, P if period else None, seed)
    up = lambda a: np.asarray(_Img.fromarray(a.astype(np.float32), "F").resize((w, h), _Img.BILINEAR))
    f, qn, rx = up(f), up(np.hypot(q[0], q[1])), up(r[0])
    dens = np.clip((f - 0.44) / 0.28, 0, 1) ** 1.5
    if band is not None:
        dens = dens * band
    violet = np.array(c01(pal.tertiary), np.float32) * 0.8
    blue = np.array(c01(mix(pal.primary, pal.tertiary, 0.35)), np.float32)
    teal = np.array((0.22, 0.5, 0.58), np.float32)
    pale = np.array(c01(pal.secondary), np.float32)
    col = violet + (blue - violet) * np.clip(f * f * 3, 0, 1)[..., None]
    col = col + (teal - col) * (np.clip(qn - 0.75, 0, 1) * 0.5)[..., None]
    col = col + (pale - col) * (np.clip(rx - 0.45, 0, 1) * 0.6)[..., None]
    ridge = (1 - np.abs(2 * f - 1)) ** 10  # thin bright filaments along the ridges
    return (col * dens[..., None] + pale * (ridge * dens * 0.6)[..., None]).astype(np.float32)


def crater_texture(size=256, craters=26, seed=None):
    """Rocky 0..1 texture with soft maria and rimmed craters, for sphere(texture=...)."""
    rng = np.random.default_rng(seed)
    tex = noise(size, size, scale=size // 5, octaves=5, seed=rng.integers(1 << 30))
    yy, xx = np.mgrid[0:size, 0:size]
    for _ in range(craters):
        cx, cy, r = rng.uniform(0, size), rng.uniform(0, size), rng.uniform(size / 64, size / 11)
        d = np.hypot(xx - cx, yy - cy) / r
        tex += -0.28 * np.exp(-(d * 1.3) ** 4) + 0.12 * np.exp(-((d - 1.0) * 4) ** 2)
    return np.clip(tex, 0, 1).astype(np.float32)


def font_mask(text, scale=4):
    """hx.FONT text as a float mask (h, w), `scale` pixels per font pixel."""
    rows = [""] * 5
    for i, ch in enumerate(str(text).upper()):
        glyph = FONT.get(ch, FONT["?"])
        for r in range(5):
            rows[r] += ("." if i else "") + glyph[r]
    bits = np.array([[c == "#" for c in row] for row in rows], np.float32)
    return np.kron(bits, np.ones((scale, scale), np.float32))


class Canvas:
    """Real pixels shown with kitty's graphics protocol *under* the widget's text.

    cv.rgb is a float32 (h, w, 3) array of emitted light: 0 = nothing (see-through to the
    panel's glass), 1 = full color, more = blown-out glow. Draw, and the engine shows it every
    frame. cv.sx / cv.sy = canvas pixels per text cell; cv.gx / cv.gy = pixel coordinate grids.
    """

    def __init__(self, w, h, cols, rows):
        self.w, self.h, self.cols, self.rows = max(2, int(w)), max(2, int(h)), cols, rows
        self.rgb = np.zeros((self.h, self.w, 3), np.float32)
        self.gy, self.gx = np.mgrid[0:self.h, 0:self.w].astype(np.float32)
        self.sx, self.sy = self.w / cols, self.h / rows
        self.alpha_floor, self.alpha_gain = 0.0, 1.6  # how opaque the picture is over the glass
        self.exposure = 1.3  # tone mapping: bright light rolls off softly instead of clipping to white
        self.edge_fade = 0.0  # fade the picture out over this fraction of the panel at its edges
        self._edge = None
        self.unchanged = False  # set True in draw() when the picture didn't change: it isn't re-sent
        self.fade = 1.0  # overall brightness multiplier applied on output (crossfades)

    def cell(self, x, y):
        """Canvas pixel -> text cell (x, y)."""
        return x / self.sx, y / self.sy

    def px(self, cx, cy):
        """Text cell -> canvas pixel."""
        return cx * self.sx, cy * self.sy

    def _box(self, x0, y0, x1, y1):
        X0, X1 = max(0, int(min(x0, x1))), min(self.w, int(max(x0, x1)) + 2)
        Y0, Y1 = max(0, int(min(y0, y1))), min(self.h, int(max(y0, y1)) + 2)
        return (slice(Y0, Y1), slice(X0, X1)) if X0 < X1 and Y0 < Y1 else None

    def _paint(self, b, a, color, add):
        c = c01(color)
        v = self.rgb[b]
        if add:
            _add_light(v, a, c)
        else:
            keep = 1 - a
            for i in range(3):
                v[..., i] *= keep
                v[..., i] += a * c[i]

    def clear(self, color=(0, 0, 0)):
        if color == (0, 0, 0):
            self.rgb.fill(0)  # a plain memset: 10x faster than broadcasting a colour
        else:
            self.rgb[:] = c01(color)

    def vgradient(self, stops):
        """Fill top-to-bottom with a gradient through the given colors."""
        cols = np.array([c01(c) for c in stops] * (2 if len(stops) == 1 else 1))
        t = np.linspace(0, len(cols) - 1, self.h)
        k = np.minimum(t.astype(int), len(cols) - 2)
        f = (t - k)[:, None]
        self.rgb[:] = (cols[k] * (1 - f) + cols[k + 1] * f)[:, None, :]

    def glow(self, x, y, radius, color, strength=1.0, squash=1.0):
        """Additive soft light (a gaussian blob). squash < 1 flattens it into an ellipse."""
        b = self._box(x - radius * 4, y - radius * 4 * squash, x + radius * 4, y + radius * 4 * squash)
        if b is None or radius <= 0:
            return
        dx, dy = self.gx[b] - x, (self.gy[b] - y) / squash
        _add_light(self.rgb[b], np.exp(-(dx * dx + dy * dy) / (2 * radius * radius)) * strength, c01(color))

    def disc(self, x, y, r, color, alpha=1.0, add=False):
        """Filled, anti-aliased circle (painted over, or added as light with add=True)."""
        b = self._box(x - r - 1, y - r - 1, x + r + 1, y + r + 1)
        if b is not None:
            self._paint(b, np.clip(r - np.hypot(self.gx[b] - x, self.gy[b] - y) + 0.5, 0, 1) * alpha, color, add)

    def ring(self, x, y, r, color, width=1.0, strength=1.0, squash=1.0):
        """Thin glowing circle (additive). squash < 1 makes an ellipse."""
        e = r + width + 1
        b = self._box(x - e, y - e * squash, x + e, y + e * squash)
        if b is not None:
            d = np.hypot(self.gx[b] - x, (self.gy[b] - y) / squash)
            _add_light(self.rgb[b], np.clip(width / 2 - np.abs(d - r) + 0.5, 0, 1) * strength, c01(color))

    def line(self, x0, y0, x1, y1, color, width=1.0, strength=1.0):
        """Anti-aliased glowing line (additive)."""
        pad = width + 1
        b = self._box(min(x0, x1) - pad, min(y0, y1) - pad, max(x0, x1) + pad, max(y0, y1) + pad)
        if b is None:
            return
        px, py = self.gx[b] - x0, self.gy[b] - y0
        dx, dy = x1 - x0, y1 - y0
        t = np.clip((px * dx + py * dy) / (dx * dx + dy * dy or 1e-6), 0, 1)
        d = np.hypot(px - t * dx, py - t * dy)
        _add_light(self.rgb[b], np.clip(width / 2 - d + 0.5, 0, 1) * strength, c01(color))

    def rect(self, x0, y0, x1, y1, color, alpha=1.0, add=False):
        b = self._box(x0, y0, x1 - 1, y1 - 1)
        if b is not None:
            self._paint(b, np.full(self.rgb[b].shape[:2], alpha, np.float32), color, add)

    def triangle(self, p0, p1, p2, color, alpha=1.0, add=False):
        """Filled anti-aliased triangle; points are (x, y)."""
        xs, ys = (p0[0], p1[0], p2[0]), (p0[1], p1[1], p2[1])
        b = self._box(min(xs) - 1, min(ys) - 1, max(xs) + 1, max(ys) + 1)
        if b is None:
            return
        gx, gy = self.gx[b], self.gy[b]
        area = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
        if abs(area) < 1e-6:
            return
        sign = -1.0 if area > 0 else 1.0
        cov = None
        for a, c in ((p0, p1), (p1, p2), (p2, p0)):
            ex, ey = c[0] - a[0], c[1] - a[1]
            d = sign * ((gx - a[0]) * ey - (gy - a[1]) * ex) / (math.hypot(ex, ey) or 1e-6)
            cov = d if cov is None else np.minimum(cov, d)
        self._paint(b, np.clip(cov + 0.5, 0, 1) * alpha, color, add)

    def points(self, xs, ys, color, strength=1.0):
        """Add many single-pixel lights at once. color: one color or an (n, 3) 0..1 array."""
        xs, ys = np.asarray(xs).astype(int), np.asarray(ys).astype(int)
        ok = (xs >= 0) & (xs < self.w) & (ys >= 0) & (ys < self.h)
        col = c01(color) if isinstance(color, tuple) else np.asarray(color)[ok]
        s = np.asarray(strength, np.float32)
        s = s[ok] if s.ndim else s
        np.add.at(self.rgb, (ys[ok], xs[ok]), (col * (s[:, None] if np.ndim(s) else s)))

    def splat(self, xs, ys, color, strength=1.0):
        """Like points(), but each light is shared between the 4 nearest pixels by its sub-pixel
        position, so slow-moving stars glide instead of hopping from pixel to pixel."""
        xs, ys = np.asarray(xs, np.float32).ravel() - 0.5, np.asarray(ys, np.float32).ravel() - 0.5
        if xs.size == 0:
            return
        x0f, y0f = np.floor(xs), np.floor(ys)
        fx_, fy_ = xs - x0f, ys - y0f
        x0, y0 = x0f.astype(np.intp), y0f.astype(np.intp)
        col = c01(color) if isinstance(color, tuple) else np.asarray(color, np.float32)
        s = np.broadcast_to(np.asarray(strength, np.float32), xs.shape)
        X = np.concatenate((x0, x0 + 1, x0, x0 + 1))  # the four corners of every light at once
        Y = np.concatenate((y0, y0, y0 + 1, y0 + 1))
        w = np.concatenate(((1 - fx_) * (1 - fy_), fx_ * (1 - fy_), (1 - fx_) * fy_, fx_ * fy_))
        w *= np.tile(s, 4)
        ok = (X >= 0) & (X < self.w) & (Y >= 0) & (Y < self.h)
        if not ok.any():
            return
        X, Y, w = X[ok], Y[ok], w[ok]
        per = col.ndim == 2
        if per:
            col = np.tile(col, (4, 1))[ok]
        X0, Y0 = int(X.min()), int(Y.min())
        bw, bh = int(X.max()) + 1 - X0, int(Y.max()) + 1 - Y0
        if len(X) * 32 < bw * bh:  # a few lights spread wide: add them one by one
            np.add.at(self.rgb, (Y, X), w[:, None] * col)
            return
        idx = (Y - Y0) * bw + (X - X0)  # many lights: sum them per pixel in one pass (4-10x faster)
        dst = self.rgb[Y0:Y0 + bh, X0:X0 + bw]
        if per:
            for c in range(3):
                dst[..., c] += np.bincount(idx, w * col[:, c], bw * bh).reshape(bh, bw)
        else:
            _add_light(dst, np.bincount(idx, w, bw * bh).astype(np.float32).reshape(bh, bw), col)

    def text(self, x, y, text, color, scale=4, strength=1.0, glow=0.0, center=False):
        """Glowing pixel-font text. Returns its (width, height) in canvas pixels."""
        m = font_mask(text, scale) * strength
        h, w = m.shape
        if center:
            x -= w / 2
        x, y = int(x), int(y)
        if glow > 0:
            pad = scale * 3
            self.stamp(blur(np.pad(m, pad), scale) * glow, x - pad, y - pad, color)
        self.stamp(m, x, y, color)
        return w, h

    def stamp(self, mask, x, y, color):
        """Add a (h, w) light mask with its top-left at canvas pixel (x, y), clipped to the canvas."""
        x, y = int(x), int(y)
        h, w = mask.shape
        X0, Y0, X1, Y1 = max(0, x), max(0, y), min(self.w, x + w), min(self.h, y + h)
        if X0 < X1 and Y0 < Y1:
            _add_light(self.rgb[Y0:Y1, X0:X1], mask[Y0 - y:Y1 - y, X0 - x:X1 - x], c01(color))

    def bloom(self, strength=0.8, radius=None, threshold=0.25):
        """Make everything bright bleed light around it. Cheap: blurs at quarter size."""
        if self.h < 16 or self.w < 16:
            return
        small = _down2(_down2(self.rgb))
        small = blur(np.maximum(small - threshold, 0), max(1, int((radius or min(self.w, self.h) * 0.05) / 4)))
        big = _up2(_up2(small))
        self.rgb[:big.shape[0], :big.shape[1]] += big * strength

    threads = 1  # >1: to_rgba() splits the picture across that many threads (numpy lets go of the GIL)

    def to_rgba(self, row_gain=None):
        """Emitted light -> straight-alpha RGBA bytes: dark = see-through, bright = glowing."""
        k = self.exposure * 1.5 * self.fade
        edge = None
        if self.edge_fade > 0:  # soft edges, so the picture never ends in a visible rectangle
            if self._edge is None or self._edge[0] != self.edge_fade:
                f = self.edge_fade * min(self.w, self.h)
                ex = np.clip(np.minimum(self.gx + 0.5, self.w - 0.5 - self.gx) / f, 0, 1)
                ey = np.clip(np.minimum(self.gy + 0.5, self.h - 0.5 - self.gy) / f, 0, 1)
                m = ex * ey
                self._edge = (self.edge_fade, (m * m * (3 - 2 * m))[..., None].astype(np.float32))
            edge = self._edge[1]
        dither = self._dither()
        out = np.empty((self.h, self.w, 4), np.uint8)
        n = max(1, min(int(self.threads), self.h // 64))
        if n == 1:
            self._tone(0, self.h, k, row_gain, edge, dither, out)
        else:
            cuts = [self.h * i // n for i in range(n + 1)]
            list(_tone_pool(n).map(lambda i: self._tone(cuts[i], cuts[i + 1], k, row_gain, edge, dither, out),
                                   range(n)))
        return out

    def _tone(self, y0, y1, k, row_gain, edge, dither, out):
        """to_rgba() for rows y0..y1, written into out."""
        src = self.rgb[y0:y1]
        rgb = src * k if row_gain is None else src * (row_gain[y0:y1] * k)[:, None, None].astype(np.float32)
        if edge is not None:
            e = edge[y0:y1, :, 0]
            for i in range(3):
                rgb[..., i] *= e
        np.maximum(rgb, 0, out=rgb)
        m = np.maximum(np.maximum(rgb[..., 0], rgb[..., 1]), rgb[..., 2])  # 20x faster than max(axis=2)
        # ACES filmic curve (Narkowicz fit) on the brightest channel: a toe that keeps blacks deep instead
        # of hazy, a shoulder that rolls highlights off, and the hue left intact
        k = _ACES_GAIN[np.minimum(m * 512, 8191).astype(np.int32)]  # looked up: 4x faster than computing it
        np.minimum(k, 1.0 / np.maximum(m, 1e-6), out=k)  # beyond the table's range: white, never past it
        a = m * k
        a *= self.alpha_gain
        a += self.alpha_floor
        np.clip(a, 1e-3, 1.0, out=a)
        k *= 255.0  # tone curve and un-premultiply in one multiply; colours can't pass 255, so no clamp
        k /= a
        for i in range(3):  # one channel at a time: broadcasting over a 3-wide axis is ~10x slower
            rgb[..., i] *= k
        out[y0:y1, :, :3] = rgb
        a *= 255.0
        a += dither[y0:y1]  # ordered dithering: dark gradients and faint glows stop banding
        np.clip(a, 0, 255, out=a)
        out[y0:y1, :, 3] = a

    def _dither(self):
        """A 4x4 Bayer matrix tiled over the canvas, centred on zero (±0.5 of an 8-bit step)."""
        d = getattr(self, "_bayer", None)
        if d is None or d.shape != (self.h, self.w):
            bayer = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.float32)
            d = np.tile((bayer + 0.5) / 16 - 0.5, (self.h // 4 + 1, self.w // 4 + 1))[:self.h, :self.w]
            self._bayer = d
        return d


_TONE_POOLS = {}


def _tone_pool(n):
    """Threads for Canvas.to_rgba, made on first use in each process (a forked one gets its own)."""
    key = (os.getpid(), n)
    pool = _TONE_POOLS.get(key)
    if pool is None:
        from concurrent.futures import ThreadPoolExecutor
        pool = _TONE_POOLS[key] = ThreadPoolExecutor(n)
    return pool


def scroll_x(a, shift):
    """Scroll a (h, w[, c]) array left by a fractional number of pixels, wrapping around."""
    i = int(math.floor(shift))
    f = shift - i
    base = np.roll(a, -i, axis=1)
    return base if f < 1e-3 else base * (1 - f) + np.roll(base, -1, axis=1) * f


def _aces_gain():
    """ACES (Narkowicz fit) as a gain per brightness level: curve(m) / m, for m = i / 512."""
    if np is None:
        return None
    m = np.arange(8192, dtype=np.float64) / 512 + 1e-6
    mm = m * 0.6  # exposure matched to the old curve's midtones: same brightness, deeper blacks, punchier highlights
    curve = np.minimum((mm * (2.51 * mm + 0.03)) / (mm * (2.43 * mm + 0.59) + 0.14), 1.0)  # never past white
    return (curve / m).astype(np.float32)


_ACES_GAIN = _aces_gain()


def _down2(a):
    """Half size (average of 2x2 blocks)."""
    h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
    a = a[0:h:2] + a[1:h:2]
    return (a[:, 0:w:2] + a[:, 1:w:2]) * 0.25


def _up2(a):
    """Double size with linear interpolation."""
    for axis in (0, 1):
        n = a.shape[axis]
        p = np.concatenate([np.take(a, [0], axis), a, np.take(a, [n - 1], axis)], axis)
        mid, lo, hi = (np.take(p, np.arange(s, s + n), axis) for s in (1, 0, 2))
        shape = list(a.shape)
        shape[axis] = 2 * n
        out = np.empty(shape, np.float32)
        even = [slice(None)] * a.ndim
        odd = [slice(None)] * a.ndim
        even[axis], odd[axis] = slice(0, None, 2), slice(1, None, 2)
        out[tuple(even)] = 0.75 * mid + 0.25 * lo
        out[tuple(odd)] = 0.75 * mid + 0.25 * hi
        a = out
    return a


def sphere(cv, cx, cy, r, color, light=(-0.4, -0.35, 0.85), texture=None, rim=None, ambient=0.15, limb=0.0):
    """A lit ball (moon, planet) painted onto a Canvas. light = direction toward the light
    (x right, y down, z toward you). texture = crater_texture() etc. rim = edge glow color."""
    b = cv._box(cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1)
    if b is None:
        return
    dx, dy = (cv.gx[b] - cx) / r, (cv.gy[b] - cy) / r
    d2 = dx * dx + dy * dy
    z = np.sqrt(np.clip(1 - d2, 0, 1))
    L = np.asarray(light, np.float32)
    L = L / (np.linalg.norm(L) or 1)
    shade = ambient + (1 - ambient) * np.clip(dx * L[0] + dy * L[1] + z * L[2], 0, 1)
    if texture is not None:
        th, tw = texture.shape
        u = ((np.arcsin(np.clip(dx, -1, 1)) / np.pi + 0.5) * (tw - 1)).astype(int)
        v = ((np.arcsin(np.clip(dy, -1, 1)) / np.pi + 0.5) * (th - 1)).astype(int)
        shade = shade * (0.65 + 0.55 * texture[v, u])
    if limb:  # limb darkening: the edge of a real moon is dimmer than its face, which makes it read as a ball
        shade = shade * ((1 - limb) + limb * z ** 0.6)
    col = shade[..., None] * c01(color)
    if rim is not None:
        col = col + ((1 - z) ** 3 * 0.9)[..., None] * c01(rim)
    a = np.clip((1 - np.sqrt(d2)) * r + 0.5, 0, 1)[..., None]
    cv.rgb[b] = cv.rgb[b] * (1 - a) + col * a


# ── Log: scrolling, optionally "typed" text ──────────────────────────
def _segment(s):
    if isinstance(s, str):
        return (s, None, False, None)
    s = tuple(s)
    return (s[0], s[1] if len(s) > 1 else None, s[2] if len(s) > 2 else False,
            s[3] if len(s) > 3 else None)


class Log:
    """Terminal-style scrolling text. Lines are made of segments:
    "text" or (text, fg) or (text, fg, bold) or (text, fg, bold, bg).

        log.push(("ERR ", pal.alert, True), "disk on fire")
        log.push(*segments, typed=True)   # types out at log.cps characters/second
        log.push(*segments, delay=0.3)    # appears 0.3 s after the previous line
        log.update(fx.dt); log.draw(fx.scr)
    """

    def __init__(self, cps=120, keep=400):
        self.cps = cps
        self.lines = deque(maxlen=keep)
        self.pending = deque()
        self._chars = 0.0

    def push(self, *segments, typed=False, skip=0, delay=0.0):
        segs = [_segment(s) for s in segments]
        total = sum(len(s[0]) for s in segs)
        # entry: [segments, chars shown, total chars, delay left, started]
        self.pending.append([segs, min(skip, total) if typed else total, total, delay, False])

    @property
    def busy(self):
        return bool(self.pending)

    def update(self, dt):
        self._chars += dt * self.cps
        wait = dt
        while self.pending:
            e = self.pending[0]
            if e[3] > 0:
                e[3] -= wait
                wait = 0
                if e[3] > 0:
                    break
            if not e[4]:
                self.lines.append(e)
                e[4] = True
            n = min(e[2] - e[1], int(self._chars))
            e[1] += n
            self._chars -= n
            if e[1] < e[2]:
                break
            self.pending.popleft()
        if not self.pending:
            self._chars = 0.0

    def draw(self, scr, x=0, y=0, w=None, h=None, cursor=None):
        """Draw the newest lines, bottom-aligned, into the given area."""
        w = scr.w - x if w is None else w
        h = scr.h - y if h is None else h
        scr.fill(x, y, w, h)
        if h <= 0:
            return
        rows = list(self.lines)[-h:]
        top = y + h - len(rows)
        right = x + w
        for i, (segs, shown, total, _, _) in enumerate(rows):
            col, left = x, shown
            for text, fg, bold, bg in segs:
                if left <= 0 or col >= right:
                    break
                part = text[:min(left, right - col)]
                scr.put(col, top + i, part, fg, bg, bold)
                col += len(part)
                left -= len(text)
            if shown < total and col < right:
                scr.cell(col, top + i, "█", cursor)


# ── omens: lore events every pane agrees on (they're keyed to the wall clock) ──
OMENS = {  # name: (every N seconds, lasting M seconds, offset)
    "starfall": (420, 18, 40),    # Radahn falls; the stars of fate move again: meteor showers
    "darkmoon": (600, 50, 260),   # Rennala's full moon gives way to Ranni's dark moon
    "dragon": (360, 20, 150),     # a glintstone dragon crosses the moon over Liurnia
}


def omen(name, now=None):
    """0..1 progress through omen `name` if it's happening right now, else None.
    HACKERFX_OMEN=name forces one on (to preview it); config.toml [omens] can retime them."""
    period, dur, off = config().get("omens", {}).get(name, OMENS[name])
    now = time.time() if now is None else now
    if os.environ.get("HACKERFX_OMEN") == name:
        return (now % dur) / dur
    x = (now - off) % period
    return x / dur if x < dur else None


def omen_level(name, fade=3.0, now=None):
    """0..1 strength of an omen, easing in and out over `fade` seconds (0 when it isn't happening)."""
    k = omen(name, now)
    if k is None:
        return 0.0
    dur = config().get("omens", {}).get(name, OMENS[name])[1]
    return envelope(k * dur, 0.0, dur, fade, fade)


# ── crisp typography: a full-resolution layer above the Canvas ────────
try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont  # only the Type layer needs it
except ImportError:
    Image = None

FONT_DIR = Path.home() / ".local/share/fonts/EldenStyle"
FACES = {  # face -> (font file, weight). A theme's [type] table can swap any of them.
    "title": (FONT_DIR / "Cinzel[wght].ttf", 500),                     # carved capitals
    "lore": (FONT_DIR / "CormorantGaramond-Italic[wght].ttf", 500),    # item-description italic
    "body": (FONT_DIR / "CormorantGaramond[wght].ttf", 500),           # menu text
}


@functools.lru_cache(maxsize=256)
def type_font(path, weight, size):
    try:
        font = ImageFont.truetype(path, size)
        try:
            font.set_variation_by_axes([weight])
        except (OSError, ValueError, AttributeError):
            pass  # not a variable font
        return font
    except OSError:
        for fallback in ("DejaVuSerif.ttf", "LiberationSerif-Regular.ttf"):
            try:
                return ImageFont.truetype(fallback, size)
            except OSError:
                pass
        return ImageFont.load_default()


def _q(a):
    """Quantize an alpha so tiny changes don't force a re-render."""
    return round(max(0.0, min(1.0, float(a))) * 48) / 48


def _blit(img, layer, x, y):
    """alpha_composite that tolerates layers hanging off any edge."""
    x, y = int(round(x)), int(round(y))
    lw, lh = layer.size
    X0, Y0, X1, Y1 = max(0, x), max(0, y), min(img.width, x + lw), min(img.height, y + lh)
    if X0 < X1 and Y0 < Y1:
        img.alpha_composite(layer.crop((X0 - x, Y0 - y, X1 - x, Y1 - y)), (X0, Y0))


def _tinted(mask, color, alpha):
    layer = Image.new("RGBA", mask.size, tuple(color) + (255,))
    layer.putalpha(mask if alpha >= 1 else mask.point(lambda v: int(v * alpha)))
    return layer


def envelope(t, start, end, fade_in=1.0, fade_out=1.0):
    """0..1 for an event shown from `start` to `end` seconds, easing in and out."""
    if t <= start or t >= end:
        return 0.0
    k = min(1.0, (t - start) / fade_in if fade_in else 1.0, (end - t) / fade_out if fade_out else 1.0)
    return k * k * (3 - 2 * k)


class Type:
    """Crisp text, hairlines and flat shapes at full screen resolution: above the Canvas, below
    terminal text. Like the Screen, issue everything every frame; the engine only re-renders and
    re-sends the layer when something actually changed, so static type costs nothing.

    Coordinates are screen pixels from the widget's top-left; fx.type.w / fx.type.h is its size and
    fx.type.cw / .ch one text cell. face: "title" (Cinzel caps), "lore" (Cormorant italic),
    "body" (Cormorant), or any face a theme's [type] table adds.
    """

    def __init__(self, w, h, cell=(8.0, 16.0), oy=0, faces=None):
        self.w, self.h, self.oy = int(w), int(h), int(oy)
        self.cw, self.ch = cell
        self.faces = faces or FACES
        self.ops, self.shown = [], None

    def clear(self):
        self.ops = []

    def font(self, face, size):
        path, weight = self.faces.get(face, self.faces["body"])
        return type_font(str(path), int(weight), max(4, int(size)))

    def measure(self, text, face="title", size=16, tracking=0.0):
        """Width in pixels. tracking = extra letter spacing as a fraction of the size."""
        f = self.font(face, size)
        if not tracking:
            return f.getlength(text)
        return sum(f.getlength(c) for c in text) + tracking * size * max(0, len(text) - 1)

    def fit(self, text, face, size, width, tracking=0.0, smallest=6):
        """The largest size <= `size` at which `text` fits in `width` pixels."""
        size = int(size)
        while size > smallest and self.measure(text, face, size, tracking) > width:
            size -= 1
        return size

    def wrap(self, text, face, size, width):
        """Word-wrap into lines no wider than `width`; "\\n" starts a new paragraph."""
        lines = []
        for para in str(text).split("\n"):
            line = ""
            for word in para.split():
                trial = f"{line} {word}".strip()
                if line and self.measure(trial, face, size) > width:
                    lines.append(line)
                    line = word
                else:
                    line = trial
            lines.append(line)
        return lines

    def text(self, x, y, text, face="title", size=16, color=(230, 220, 195), alpha=1.0, anchor="la",
             tracking=0.0, glow=0.0):
        """anchor: l/m/r horizontally + a (top) / m (middle of the capitals) / s (baseline)."""
        if text and alpha > 0.01:
            self.ops.append(("text", round(x), round(y) + self.oy, str(text), face, int(size),
                             tuple(map(int, color)), _q(alpha), anchor, float(tracking), _q(glow)))

    def rule(self, x0, x1, y, color, alpha=1.0, lozenge=4, taper="both"):
        """A hairline fading out at its ends (taper "both", "right", "left", "none"), with a lozenge."""
        if alpha > 0.01:
            self.ops.append(("rule", round(x0), round(x1), round(y) + self.oy, tuple(map(int, color)), _q(alpha),
                             int(lozenge), taper))

    def rect(self, x0, y0, x1, y1, color, alpha=1.0, fade="none"):
        """Flat fill. fade: "right"/"left" (menu highlight), "vertical" (soft top and bottom), "none"."""
        if alpha > 0.01:
            self.ops.append(("rect", round(x0), round(y0) + self.oy, round(x1), round(y1) + self.oy,
                             tuple(map(int, color)), _q(alpha), fade))

    def frame(self, x0, y0, x1, y1, color, alpha=1.0):
        """A one-pixel outline."""
        for a, b, c, d in ((x0, y0, x1, y0 + 1), (x0, y1 - 1, x1, y1), (x0, y0, x0 + 1, y1), (x1 - 1, y0, x1, y1)):
            self.rect(a, b, c, d, color, alpha)

    def diamond(self, x, y, r, color, alpha=1.0, fill=None):
        """A lozenge centered on (x, y): outlined in `color` and filled with `fill`, or solid if fill is None."""
        if alpha > 0.01:
            self.ops.append(("diamond", round(x * 2) / 2, round(y * 2) / 2 + self.oy, float(r),
                             tuple(map(int, color)), _q(alpha), tuple(map(int, fill)) if fill else None))

    _ALPHA = {"text": 7, "rule": 5, "rect": 6, "diamond": 5, "crescent": 5}

    def fade(self, k):
        """Scale the opacity of everything issued so far this frame (crossfades)."""
        if k >= 1:
            return
        out = []
        for op in self.ops:
            i = self._ALPHA[op[0]]
            a = _q(op[i] * k)
            if a > 0.01:
                out.append(op[:i] + (a,) + op[i + 1:])
        self.ops = out

    def crescent(self, x, y, r, color, alpha=1.0):
        """A small Carian crescent moon centred on (x, y)."""
        if alpha > 0.01:
            self.ops.append(("crescent", round(x * 2) / 2, round(y * 2) / 2 + self.oy, float(r),
                             tuple(map(int, color)), _q(alpha)))

    def header(self, title, color, line, t, height, emblem=None):
        """The serif panel header (themes with [chrome] style = "serif"), drawn above the widget."""
        oy, self.oy = self.oy, 0
        a = envelope(t, 0.0, 1e9, 1.2, 1)
        size = self.fit(title, "title", max(8, self.ch * 0.8), self.w * 0.8, 0.22)
        self.text(self.w / 2, height * 0.56, title, "title", size, color, a, "ms", 0.22)
        if emblem == "crescent":  # the rule parts around a small Carian moon
            r = max(3.0, self.ch * 0.32)
            y = height * 0.8
            self.rule(self.w * 0.1, self.w / 2 - r * 2.2, y, line, a, 0, "left")
            self.rule(self.w / 2 + r * 2.2, self.w * 0.9, y, line, a, 0, "right")
            self.crescent(self.w / 2, y + 0.5, r, line, a)
        else:
            self.rule(self.w * 0.1, self.w * 0.9, height * 0.8, line, a, max(3, int(self.ch * 0.2)))
        self.oy = oy

    # ── rendering (engine side) ──
    def render(self, W, H):
        img = Image.new("RGBA", (int(W), int(H)), (0, 0, 0, 0))
        for op in self.ops:
            getattr(self, "_" + op[0])(img, *op[1:])
        self.shown = list(self.ops)
        return img

    def _text(self, img, x, y, text, face, size, color, alpha, anchor, tracking, glow):
        f = self.font(face, size)
        width = self.measure(text, face, size, tracking)
        asc, desc = f.getmetrics()
        _, cap_top, _, base = f.getbbox("H", anchor="la")
        top = y - {"a": 0, "m": (cap_top + base) / 2, "s": base}.get(anchor[1:2], 0)
        left = x - {"l": 0, "m": width / 2, "r": width}.get(anchor[:1], 0)
        pad = int(size * (0.3 + glow))
        mask = Image.new("L", (int(width) + 2 * pad + 2, asc + desc + 2 * pad), 0)
        d = ImageDraw.Draw(mask)
        if tracking:
            cx = pad
            for ch in text:
                d.text((cx, pad), ch, font=f, fill=255, anchor="la")
                cx += f.getlength(ch) + tracking * size
        else:
            d.text((pad, pad), text, font=f, fill=255, anchor="la")
        if glow:
            halo = mask.filter(ImageFilter.GaussianBlur(max(1.0, size * 0.3)))
            _blit(img, _tinted(halo, color, alpha * glow), left - pad, top - pad)
        _blit(img, _tinted(mask, color, alpha), left - pad, top - pad)

    def _rule(self, img, x0, x1, y, color, alpha, lozenge, taper):
        n = max(1, x1 - x0)
        u = np.linspace(0, 1, n, dtype=np.float32)
        a = {"both": np.clip(np.minimum(u, 1 - u) / 0.35, 0, 1) * (0.6 + 0.4 * (1 - np.abs(u - 0.5) * 2)),
             "right": np.clip((1 - u) / 0.7, 0, 1), "left": np.clip(u / 0.7, 0, 1)}.get(taper, np.ones(n, np.float32))
        row = np.zeros((1, n, 4), np.uint8)
        row[..., :3] = color
        row[0, :, 3] = a * alpha * 255
        _blit(img, Image.fromarray(row, "RGBA"), x0, y)
        if lozenge and taper == "both":
            self._diamond(img, (x0 + x1) / 2, y + 0.5, lozenge, color, alpha, (7, 8, 11))

    def _rect(self, img, x0, y0, x1, y1, color, alpha, fade):
        w, h = max(1, x1 - x0), max(1, y1 - y0)
        if fade == "right":
            a = np.broadcast_to((1 - np.linspace(0, 1, w, dtype=np.float32)) ** 1.3, (h, w))
        elif fade == "left":
            a = np.broadcast_to(np.linspace(0, 1, w, dtype=np.float32) ** 1.3, (h, w))
        elif fade == "vertical":
            v = np.linspace(0, 1, h, dtype=np.float32)
            a = np.broadcast_to(np.clip(np.minimum(v, 1 - v) / 0.25, 0, 1)[:, None], (h, w))
        else:
            a = np.ones((h, w), np.float32)
        px = np.zeros((h, w, 4), np.uint8)
        px[..., :3] = color
        px[..., 3] = a * alpha * 255
        _blit(img, Image.fromarray(px, "RGBA"), x0, y0)

    def _crescent(self, img, x, y, r, color, alpha):
        k = 4  # supersampled: a disc with an offset disc taken out of it
        size = int(r * 2 + 4)
        m = Image.new("L", (size * k, size * k), 0)
        d = ImageDraw.Draw(m)
        c = size * k / 2
        d.ellipse([c - r * k, c - r * k, c + r * k, c + r * k], fill=255)
        o = r * k * 0.45
        d.ellipse([c - r * k * 0.88 + o, c - r * k * 0.88 - o * 0.4, c + r * k * 0.88 + o, c + r * k * 0.88 - o * 0.4], fill=0)
        m = m.resize((size, size), Image.LANCZOS)
        _blit(img, _tinted(m, color, alpha), x - size / 2, y - size / 2)

    def _diamond(self, img, x, y, r, color, alpha, fill):
        k = 4  # supersample: PIL polygons aren't antialiased
        size = int(r * 2 + 4)
        c = size * k / 2

        def mask(rr):
            m = Image.new("L", (size * k, size * k), 0)
            ImageDraw.Draw(m).polygon([(c, c - rr * k), (c + rr * k, c), (c, c + rr * k), (c - rr * k, c)], fill=255)
            return m.resize((size, size), Image.LANCZOS)

        _blit(img, _tinted(mask(r), color, alpha), x - size / 2, y - size / 2)
        if fill is not None:
            _blit(img, _tinted(mask(max(0.5, r - 1.2)), fill, 1.0), x - size / 2, y - size / 2)


# ── panel chrome: header bar + ticker ─────────────────────────────────
class Chrome:
    """Header bar + ticker. A theme's [chrome] table restyles it (see README).
    style = "serif" swaps them for an Elden-style title over a tapered hairline (no ticker)."""

    def __init__(self, mode, title, pal, style=None):
        style = style or {}
        self.mode = {True: "full", False: "none"}.get(mode, mode)
        self.title, self.pal = title, pal
        self.top = 1 if self.mode in ("full", "header") else 0
        self.bottom = 1 if self.mode == "full" else 0
        self.serif = style.get("style") == "serif" and Image is not None and np is not None
        if self.serif:
            self.top, self.bottom = (int(style.get("header_rows", 3)) if self.top else 0), 0

            def pick(key, role, default):
                v = style.get(key) or role
                return pal.__dict__.get(v) or color(v if v.startswith("#") else default)

            self.title_color = pick("title_color", "ash", "#948b78")
            self.line_color = pick("line_color", "gold", "#c9ad72")
        self.brackets = list(style.get("brackets", ["◢", "◣"])) + ["", ""]
        self.line = style.get("line", "━")
        self.live = " " + style.get("live", "● LIVE")
        self.node = f"{style.get('node', 'NODE')}-{os.getpid() & 0xFFFF:04X}"
        words = list(style.get("ticker", TICKER))
        random.shuffle(words)
        sep = f"  {style.get('separator', '◆')}  "
        self.ticker = sep.join(words) + sep

    def header(self, w, t):
        p, row = self.pal, Screen(w, 1)
        title = self.title
        if t < 0.9:  # title decrypts itself when the panel opens
            k = int(len(title) * t / 0.9)
            title = title[:k] + "".join(random.choice(SCRAMBLE) for _ in title[k:])
        label = f" {self.brackets[0]} {title} {self.brackets[1]} "
        row.put(0, 0, label, p.bg, p.primary, True)
        right = f" {self.node}  {time.strftime('%H:%M:%S')} "
        start, end = len(label), w - len(right) - len(self.live)
        span = max(0, end - start)
        if span:  # a light that scans along the header line
            scan = (t * 40) % (span + 24) - 12
            for i in range(span):
                row.cell(start + i, 0, self.line, mix(p.dim, p.secondary, 1 - abs(i - scan) / 8))
        row.put(end, 0, self.live, p.alert if int(t * 2) % 2 == 0 else p.dim)
        row.put(w - len(right), 0, right, p.secondary)
        return row.grid[0]

    def footer(self, w, t):
        p, row = self.pal, Screen(w, 1)
        n = len(self.ticker)
        off = int(t * 12) % n
        text = (self.ticker[off:] + self.ticker * (w // n + 2))[: max(0, w - 2)]
        row.cell(0, 0, "▐", p.primary)
        row.put(2, 0, text, mix(p.dim, p.secondary, 0.45))
        return row.grid[0]


# ── synchronized glitches ────────────────────────────────────────────
def apply_glitch(grid, amount, pal):
    """Every panel seeds its dice from the wall clock, so they all glitch together."""
    h = len(grid)
    w = len(grid[0]) if h else 0
    if not w:
        return
    now = time.time()
    storm = random.Random(int(now // 8) * 7919).random() < 0.3 * amount
    shared = random.Random(int(now * 8) * 104729)
    if shared.random() >= (0.3 if storm else 0.035) * amount:
        return
    kind = shared.choice(("shift", "shift", "split", "noise", "invert"))
    rnd = random.Random()
    y0 = rnd.randrange(h)
    rows = range(y0, min(h, y0 + rnd.randint(1, max(1, h // (3 if storm else 6)))))
    if kind == "shift":
        for y in rows:
            dx = rnd.randint(1, 8) * rnd.choice((-1, 1)) % w
            grid[y] = grid[y][w - dx:] + grid[y][:w - dx]
    elif kind == "split":
        for i, y in enumerate(rows):
            c = (pal.primary, pal.secondary)[i % 2]
            row = [(ch, c if ch != " " else f, b, bo) for ch, f, b, bo in grid[y]]
            grid[y] = row[1:] + row[:1] if i % 2 else row[-1:] + row[:-1]
    elif kind == "invert":
        for y in rows:
            grid[y] = [(ch, b or pal.bg, f or pal.fg, bo) for ch, f, b, bo in grid[y]]
    else:  # noise
        colors = (pal.primary, pal.secondary, pal.highlight)
        for _ in range(int(w * h * (0.06 if storm else 0.02)) + 1):
            grid[rnd.randrange(h)][rnd.randrange(w)] = (rnd.choice(BLOCKS), rnd.choice(colors), None, False)


def apply_shimmer(grid, amount, pal):
    """The calm alternative (theme [chrome] glitch_style = "shimmer"): every ~9 s a band of
    moonlight sweeps down all panels at once, and stray sparkles twinkle in empty space."""
    h = len(grid)
    w = len(grid[0]) if h else 0
    if not w:
        return
    cyc = time.time() % 9.0
    if cyc < 3.0:
        band = cyc / 3.0 * (h + 8) - 4
        for y in range(max(0, int(band) - 3), min(h, int(band) + 4)):
            k = 1 + 0.6 * amount * max(0.0, 1 - abs(y - band) / 4)
            grid[y] = [(ch, scale(f, k) if f else f, scale(b, k) if b else b, bo) for ch, f, b, bo in grid[y]]
    rnd = random.Random()
    spark = mix(pal.secondary, WHITE, 0.5)
    for _ in range(int(w * h * 0.002 * amount) + (rnd.random() < amount)):
        y, x = rnd.randrange(h), rnd.randrange(w)
        if grid[y][x][0] == " " and grid[y][x][2] is None:
            grid[y][x] = (rnd.choice(STARS), spark, None, False)


def straight(mem):
    """cairo's premultiplied pixels (already in RGBA byte order) -> the straight alpha kitty wants.
    Pillow does it in C, ~10x faster than numpy; every anti-aliased edge stays as cairo drew it."""
    h, w = mem.shape[:2]
    if Image is not None:
        return np.asarray(Image.frombuffer("RGBa", (w, h), np.ascontiguousarray(mem), "raw", "RGBa", 0, 1)
                          .convert("RGBA"))
    out = mem.copy()
    a = mem[..., 3]
    edge = (a > 0) & (a < 255)
    px = mem[edge]
    px[:, :3] = np.minimum(px[:, :3].astype(np.float32) * (255.0 / px[:, 3:4].astype(np.float32)), 255)
    out[edge] = px
    return out


# ── render processes: heavy sprites drawn in parallel, off the GIL ───
class ShmFrame:
    """A picture a render process already wrote to /dev/shm; kitty reads it from there itself."""
    __slots__ = ("name", "w", "h", "size")

    def __init__(self, name, w, h, size):
        self.name, self.w, self.h, self.size = name, w, h, size

    def read(self):
        """The bytes themselves, for when kitty can't take shared memory (the file is removed)."""
        path = f"/dev/shm/{self.name}"
        with open(path, "rb") as f:
            data = f.read()
        self.discard()
        return data

    def discard(self):
        try:
            os.unlink(f"/dev/shm/{self.name}")
        except OSError:
            pass


class Workers:
    """Draw sprites in forked processes, so heavy layers run on their own CPU cores at the same time
    instead of taking turns under Python's GIL.

        fx.workers = hx.Workers(sigil=lambda t: draw_sigil(fx, t), cj=(render_cj, 2))   # end of setup()
        fx.workers.submit("sigil", t)   # starts a frame if one of its processes is free (else False)
        got = fx.workers.result("sigil")   # newest finished frame as (t, ShmFrame), else None
        fx.sprite("sigil", got[1])

    Each job is a function returning an (h, w, 4) uint8 array; (fn, n) gives it n processes, which take
    turns (only for jobs whose picture depends on nothing but their arguments). The processes are
    forked when Workers() is made, so they hold everything setup() built. They write each frame
    straight into /dev/shm for kitty and die with the widget. HACKERFX_WORKERS=0, or no fork(),
    gives ok = False: the caller should draw on threads instead."""

    def __init__(self, **jobs):
        self.ok = (os.environ.get("HACKERFX_WORKERS", "1") != "0" and hasattr(os, "fork")
                   and np is not None)
        self.procs = {}   # key -> [[pid, conn, busy_since_t or None], ...]
        self.newest = {}  # key -> t of the newest frame handed out
        if not self.ok:
            return
        import multiprocessing
        import signal
        import warnings
        parent = os.getpid()
        try:
            for key, job in jobs.items():
                fn, n = job if isinstance(job, tuple) else (job, 1)
                for i in range(max(1, int(n))):
                    a, b = multiprocessing.Pipe()
                    with warnings.catch_warnings():  # forking with a sender thread alive is fine here
                        warnings.simplefilter("ignore")
                        pid = os.fork()
                    if pid == 0:  # the render process
                        try:
                            a.close()
                            for p in (p for ps in self.procs.values() for p in ps):
                                p[1].close()  # the other processes' pipes belong to the widget
                            self._serve(b, fn, f"hfx-{parent}-{key}{i}-", signal)
                        finally:
                            os._exit(0)
                    b.close()
                    self.procs.setdefault(key, []).append([pid, a, None])
        except OSError:
            self.close()
            self.ok = False

    @staticmethod
    def _serve(conn, fn, prefix, signal):
        for sig in (signal.SIGHUP, signal.SIGTERM):
            signal.signal(sig, signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:  # PR_SET_PDEATHSIG: die if the widget dies, however it dies
            import ctypes
            ctypes.CDLL(None).prctl(1, signal.SIGKILL)
        except Exception:
            pass
        try:
            os.nice(5)  # the 60 fps loop and kitty itself come first; these fill in the rest
        except OSError:
            pass
        null = os.open(os.devnull, os.O_RDWR)  # never touch the terminal
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        n = 0
        while True:
            try:
                msg = conn.recv()
            except (EOFError, OSError):
                return
            if msg is None:
                return
            t, args = msg
            try:
                arr = np.ascontiguousarray(fn(t, *args), np.uint8)
                h, w = arr.shape[:2]
                n += 1
                name = f"{prefix}{n}"
                try:
                    fd = os.open(f"/dev/shm/{name}", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    try:
                        os.write(fd, arr.data)
                    finally:
                        os.close(fd)
                    conn.send(("shm", t, name, w, h, arr.nbytes))
                except OSError:
                    conn.send(("raw", t, arr.tobytes(), w, h, arr.nbytes))
            except Exception as e:  # a bad frame is skipped, never fatal
                conn.send(("err", t, repr(e), 0, 0, 0))

    def submit(self, key, t, *args):
        """Start drawing frame t on a free process of `key`. False if they're all busy."""
        for p in self.procs.get(key, ()):
            if p[2] is None:
                try:
                    p[1].send((t, args))
                except OSError:
                    return False
                p[2] = t
                return True
        return False

    def busy(self, key):
        return all(p[2] is not None for p in self.procs.get(key, ()))

    def result(self, key):
        """The newest finished frame of `key` as (t, ShmFrame or array), or None. Frames
        that finish after a newer one (processes taking turns) are dropped, so time never steps back."""
        best = None
        for p in self.procs.get(key, ()):
            if p[2] is None or not p[1].poll():
                continue
            try:
                kind, t, data, w, h, size = p[1].recv()
            except (EOFError, OSError):
                continue
            p[2] = None
            frame = (ShmFrame(data, w, h, size) if kind == "shm" else
                     np.frombuffer(data, np.uint8).reshape(h, w, 4) if kind == "raw" else None)
            if frame is None or t <= self.newest.get(key, -1e9) or (best and t <= best[0]):
                if isinstance(frame, ShmFrame):
                    frame.discard()
                continue
            if best and isinstance(best[1], ShmFrame):
                best[1].discard()
            best = (t, frame)
        if best:
            self.newest[key] = best[0]
        return best

    def close(self):
        procs, self.procs = self.procs, {}
        for p in (p for ps in procs.values() for p in ps):
            try:
                p[1].send(None)
                p[1].close()
            except OSError:
                pass
        deadline = time.monotonic() + 0.3
        for p in (p for ps in procs.values() for p in ps):
            while True:
                try:
                    done, _ = os.waitpid(p[0], os.WNOHANG)
                except ChildProcessError:
                    break
                if done or time.monotonic() > deadline:
                    if not done:
                        try:
                            os.kill(p[0], 9)
                            os.waitpid(p[0], 0)
                        except (OSError, ChildProcessError):
                            pass
                    break
                time.sleep(0.005)


# ── terminal output (only changed cells are sent) ────────────────────
class Terminal:
    def __init__(self, out=sys.stdout):
        self.out, self.prev, self._sgr = out, None, {}
        self.img_id = 2
        self.img_shown = False
        self.lock = __import__("threading").Lock()
        self.type_id = 0  # 0 = no type layer showing, else 3 or 4
        self.shm = os.environ.get("HACKERFX_SHM", "1") != "0"  # kitty shared-memory transfer
        self.sprite_ids, self.sprite_at = {}, {}  # sprite key -> image id / where it's placed
        self.shm_n = 0

    def cell_pixels(self):
        """Size of one character cell in screen pixels (kitty reports it), else a guess."""
        try:
            rows, cols, xp, yp = struct.unpack("HHHH", fcntl.ioctl(self.out.fileno(), termios.TIOCGWINSZ, b"\0" * 8))
            if xp and yp and cols and rows:
                return xp / cols, yp / rows
        except OSError:
            pass
        return 8.0, 16.0

    def image(self, cv, row, col, row_gain=None):
        """Show a Canvas at a cell position, under the text (kitty graphics protocol).
        Double-buffered: place the new image, then delete the previous one."""
        old, new = self.img_id, 1 if self.img_id == 2 else 2
        self._place(cv.to_rgba(row_gain).tobytes(), cv.w, cv.h, cv.cols, cv.rows, row, col, -2, new, old)
        self.img_id = new

    def type_layer(self, img, cols, rows):
        """Show a Type layer's image above the Canvas, cropped to what's drawn. None hides it."""
        old = self.type_id
        box = img.getbbox() if img is not None else None
        if box is None:
            if old:
                self.write(f"\x1b_Ga=d,d=I,i={old},q=2\x1b\\")
            self.type_id = 0
            return
        new = 4 if old == 3 else 3
        crop = img.crop(box)
        self._upload(crop.tobytes(), crop.width, crop.height, new)
        cw, ch = self.cell_pixels()
        self._put(new, box[0], box[1], -1, cw, ch, cols * cw, rows * ch, crop.width, crop.height)
        if old:
            self.write(f"\x1b_Ga=d,d=I,i={old},q=2\x1b\\")
        self.type_id = new

    # ── sprites: pictures uploaded once, then placed anywhere every frame almost for free ──
    def _upload(self, rgba, w, h, iid):
        if isinstance(rgba, ShmFrame):  # a render process already wrote it to shared memory
            if self.shm is not False:
                key = base64.standard_b64encode(rgba.name.encode()).decode()
                self.write(f"\x1b_Ga=t,t=s,f=32,s={w},v={h},S={rgba.size},i={iid},q=2;{key}\x1b\\")
                return
            rgba = rgba.read()
        key = self._shm(rgba)
        if key is not None:
            self.write(f"\x1b_Ga=t,t=s,f=32,s={w},v={h},S={len(rgba)},i={iid},q=2;{key}\x1b\\")
            return
        payload = base64.standard_b64encode(zlib.compress(rgba, 1))
        parts, n = [], len(payload)
        for i in range(0, n, 4096):
            chunk, more = payload[i:i + 4096].decode(), int(i + 4096 < n)
            head = f"a=t,f=32,o=z,s={w},v={h},i={iid},q=2," if i == 0 else ""
            parts.append(f"\x1b_G{head}m={more};{chunk}\x1b\\")
        self.write("".join(parts))

    def _put(self, iid, x, y, z, cw, ch, W, H, w, h, cells=None, pid=1, out=None):
        """Place image iid with its top-left at screen pixel (x, y), cropping what falls off-screen.
        Returns False if nothing is visible."""
        sx, sy = max(0, -int(x)), max(0, -int(y))
        x, y = max(0, int(x)), max(0, int(y))
        W, H, w, h = int(W), int(H), int(w), int(h)  # kitty only accepts whole numbers in these keys
        if cells is None:
            sw, sh = min(w - sx, W - x), min(h - sy, H - y)
            if sw <= 0 or sh <= 0 or x >= W or y >= H:
                return False
            size = f"x={sx},y={sy},w={sw},h={sh}"
        else:  # stretched over text cells; give only a width (rows None) to keep its shape
            size = ",".join(f"{k}={v}" for k, v in (("c", cells[0]), ("r", cells[1])) if v)
        col, row = int(x // cw), int(y // ch)
        X, Y = int(x - col * cw), int(y - row * ch)
        cmd = f"\x1b7\x1b[{row + 1};{col + 1}H\x1b_Ga=p,i={iid},p={pid},X={X},Y={Y},{size},z={z},C=1,q=2\x1b\\\x1b8"
        if out is not None:
            out.append(cmd)  # batched by sprites(): one write per frame, not one per sprite
        else:
            self.write(cmd)
        return True

    def sprites(self, uploads, places, top, cols, rows):
        """Upload new sprites, then place this frame's sprites; ones not placed are hidden.
        A placed key "name@n" is instance n of sprite "name": one picture shown in many places."""
        cw, ch = self.cell_pixels()
        for key, (arr, w, h) in uploads.items():
            iid = self.sprite_ids.get(key)
            if iid is None:
                iid = self.sprite_ids[key] = 100 + len(self.sprite_ids)
            self._upload(arr, w, h, iid)
            for k in [k for k in self.sprite_at if k == key or k.startswith(key + "@")]:
                del self.sprite_at[k]  # re-place after a re-upload
        W, H = cols * cw, rows * ch
        out = []

        def ident(key):
            base, _, inst = key.partition("@")
            return self.sprite_ids.get(base), (int(inst) + 2 if inst else 1)

        def hide(key):
            iid, pid = ident(key)
            out.append(f"\x1b_Ga=d,d=i,i={iid},p={pid},q=2\x1b\\" if pid > 1 else f"\x1b_Ga=d,d=i,i={iid},q=2\x1b\\")

        for key, (x, y, z, cells, w, h) in places.items():
            spot = (round(x), round(y + top), z, cells)
            iid, pid = ident(key)
            if self.sprite_at.get(key) != spot and iid is not None:
                if self._put(iid, spot[0], spot[1], z, cw, ch, W, H, w, h, cells, pid, out):
                    self.sprite_at[key] = spot
                elif key in self.sprite_at:
                    hide(key)
                    del self.sprite_at[key]
        for key in [k for k in self.sprite_at if k not in places]:
            hide(key)
            del self.sprite_at[key]
        if out:
            self.write("".join(out))

    def _shm(self, rgba):
        """Hand kitty the pixels through shared memory (no zlib, no base64). None if unavailable."""
        if self.shm is False:
            return None
        self.shm_n += 1
        name = f"hfx-{os.getpid()}-{self.shm_n}"
        try:
            fd = os.open(f"/dev/shm/{name}", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, rgba)
            finally:
                os.close(fd)
        except OSError:
            self.shm = False
            return None
        return base64.standard_b64encode(name.encode()).decode()

    def cleanup_shm(self):
        """Remove any frames kitty never picked up (e.g. the window closed mid-frame)."""
        try:
            for f in os.listdir("/dev/shm"):
                if f.startswith(f"hfx-{os.getpid()}-"):
                    os.unlink(f"/dev/shm/{f}")
        except OSError:
            pass

    def _place(self, rgba, w, h, cols, rows, row, col, z, new, old):
        key = self._shm(rgba)
        if key is not None:
            parts = [f"\x1b7\x1b[{row + 1};{col + 1}H\x1b_Ga=T,t=s,f=32,s={w},v={h},S={len(rgba)},i={new},p=1,"
                     f"c={cols},r={rows},z={z},C=1,q=2;{key}\x1b\\"]
            if old:
                parts.append(f"\x1b_Ga=d,d=I,i={old},q=2\x1b\\")
            parts.append("\x1b8")
            self.write("".join(parts))
            return
        payload = base64.standard_b64encode(zlib.compress(rgba, 1))
        parts, n = [f"\x1b7\x1b[{row + 1};{col + 1}H"], len(payload)
        for i in range(0, n, 4096):
            chunk, more = payload[i:i + 4096].decode(), int(i + 4096 < n)
            if i == 0:
                parts.append(f"\x1b_Ga=T,f=32,o=z,s={w},v={h},i={new},p=1,c={cols},"
                             f"r={rows},z={z},C=1,q=2,m={more};{chunk}\x1b\\")
            else:
                parts.append(f"\x1b_Gm={more};{chunk}\x1b\\")
        if old:
            parts.append(f"\x1b_Ga=d,d=I,i={old},q=2\x1b\\")
        parts.append("\x1b8")
        self.write("".join(parts))

    def clear_images(self):
        self.write("\x1b_Ga=d,d=A,q=2\x1b\\")
        self.type_id = 0
        self.sprite_ids, self.sprite_at = {}, {}
        self.img_shown = False

    def size(self):
        try:
            s = os.get_terminal_size(self.out.fileno())
        except (OSError, ValueError):
            s = shutil.get_terminal_size((80, 24))
        return s.columns, s.lines

    def write(self, s):
        with self.lock:  # whole escape sequences only: a background thread may be sending a picture
            self.out.write(s)
            self.out.flush()

    def enter(self):
        self.write("\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[2J")

    def leave(self):
        self.write("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")

    def reset(self):
        self.prev = None
        self.write("\x1b[0m\x1b[2J")

    def sgr(self, st):
        s = self._sgr.get(st)
        if s is None:
            fg, bg, bold = st
            parts = ["0"]
            if bold:
                parts.append("1")
            if fg:
                parts.append("38;2;%d;%d;%d" % tuple(fg))
            if bg:
                parts.append("48;2;%d;%d;%d" % tuple(bg))
            s = "\x1b[" + ";".join(parts) + "m"
            if len(self._sgr) > 4096:
                self._sgr.clear()
            self._sgr[st] = s
        return s

    def render(self, rows):
        prev = self.prev
        if prev is not None and (len(prev) != len(rows) or (rows and len(prev[0]) != len(rows[0]))):
            prev = None
        out, style, at = [], None, None
        for y, row in enumerate(rows):
            old = prev[y] if prev is not None else None
            if old == row:
                continue
            for x, cell in enumerate(row):
                if old is not None and old[x] == cell:
                    continue
                if at != (x, y):
                    out.append(f"\x1b[{y + 1};{x + 1}H")
                st = (cell[1], cell[2], cell[3])
                if st != style:
                    out.append(self.sgr(st))
                    style = st
                out.append(cell[0])
                at = (x + 1, y)
        self.prev = rows
        if out:
            self.write("".join(out))


# ── what a widget receives ───────────────────────────────────────────
class Fx:
    """fx.scr: Screen to draw on    fx.w, fx.h: its size in cells
    fx.pal: theme colors           fx.t: seconds since start   fx.dt: seconds since last frame
    fx.frame: frame counter        fx.opts / fx.opt(key, default): options from the layout
    Store your own state on it too (fx.stars = [...])."""

    def __init__(self, name, opts, pal):
        self.name, self.opts, self.pal = name, opts, pal
        self.scr = Screen(1, 1)
        self.t = self.dt = 0.0
        self.frame = 0
        self.cv = None              # set by fx.canvas()
        self.type = None            # Type layer: crisp serif text + hairlines (None without Pillow)
        self._uploads, self._places, self._sizes, self._fades = {}, {}, {}, {}  # sprites
        self.cell_px = (8.0, 16.0)  # screen pixels per text cell
        self.res = 0.5              # canvas resolution vs. the real screen
        self.edge_fade = 0.0        # theme [chrome] canvas_fade: soft canvas edges

    def canvas(self, res=None):
        """A real-pixel Canvas covering the widget, drawn under its text. Call it in setup().
        res = fraction of full screen resolution (lower = faster, softer)."""
        if np is None:
            raise RuntimeError("real-pixel widgets need numpy:  pip install --user numpy")
        res = res or self.res
        cw, ch = self.cell_px
        self.cv = Canvas(self.w * cw * res, self.h * ch * res, self.w, self.h)
        self.cv.edge_fade = self.edge_fade
        return self.cv

    @property
    def w(self):
        return self.scr.w

    @property
    def h(self):
        return self.scr.h

    def opt(self, key, default=None):
        return self.opts.get(key, default)

    # ── sprites ──
    def sprite(self, key, img, fades=0):
        """Upload a picture once: a PIL RGBA image or an (h, w, 4) uint8 array, at real screen
        resolution. Then fx.place() it anywhere every frame: kitty moves it on the GPU, so motion is
        smooth and costs almost nothing. fades=N also uploads N see-through steps for place(alpha=).
        img may also be a ShmFrame from Workers: kitty then reads it straight from shared memory."""
        old = self._uploads.get(key)
        if old is not None and isinstance(old[0], ShmFrame):
            old[0].discard()  # replaced before it was ever sent
        if isinstance(img, ShmFrame):
            if not fades:
                self._sizes[key] = (img.w, img.h)
                self._fades.pop(key, None)
                self._uploads[key] = (img, img.w, img.h)
                return img.w, img.h
            img = np.frombuffer(img.read(), np.uint8).reshape(img.h, img.w, 4)
        arr = img if isinstance(img, np.ndarray) else np.asarray(img.convert("RGBA"))
        arr = np.ascontiguousarray(arr, np.uint8)
        h, w = arr.shape[:2]
        self._sizes[key] = (w, h)
        if fades:
            self._fades[key] = fades
            for k in range(1, fades + 1):
                step = arr.copy()
                step[..., 3] = (arr[..., 3].astype(np.float32) * (k / fades)).astype(np.uint8)
                self._uploads[f"{key}#{k}"] = (step.tobytes(), w, h)
        else:
            self._fades.pop(key, None)
            self._uploads[key] = (arr.tobytes(), w, h)
        return w, h

    def place(self, key, x, y, z=-3, alpha=1.0, cells=None, inst=None):
        """Show sprite `key` this frame with its top-left at (x, y) screen pixels from the widget's
        top-left. z: -3 under the Canvas (-2) and Type (-1); 0+ above terminal text.
        cells=(cols, rows) stretches it over that many text cells instead (veils, backdrops);
        cells=(cols, None) scales it to that width and keeps its shape (things that grow).
        inst=n shows another copy of the same picture (particles): each n is its own placement."""
        n = self._fades.get(key)
        if n:
            k = int(round(max(0.0, min(1.0, alpha)) * n))
            if k <= 0:
                return
            key = f"{key}#{k}"
        elif alpha <= 0:
            return
        w, h = self._sizes[key.split("#")[0]]
        self._places[key if inst is None else f"{key}@{inst}"] = (x, y, z, cells, w, h)

    def pixels(self, rows=None):
        """A Pixels canvas covering the whole widget (or `rows` cells tall)."""
        return Pixels(self.w, self.h if rows is None else rows)


def load_widget(name):
    path = WIDGETS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"hackerfx_widget_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not callable(getattr(mod, "draw", None)):
        raise SystemExit(f"{path} needs a draw(fx) function")
    return mod


def run(name, opts):
    cfg = config()
    pal, theme = load_theme()
    style = theme.get("chrome", {})
    mod = load_widget(name)
    fx = Fx(name, opts, pal)
    fx.edge_fade = float(opts.get("canvas_fade", style.get("canvas_fade", 0.0)))
    duration = opts.get("duration", getattr(mod, "DURATION", None))
    scale = 1.0 if duration else float(cfg.get("fps_scale", 1.0))  # battery mode slows the panels, never an intro
    fps = float(opts.get("fps", getattr(mod, "FPS", 20))) * scale
    frame_time = 1.0 / max(1.0, fps)
    chrome = Chrome(opts.get("chrome", getattr(mod, "CHROME", "full")),
                    str(opts.get("title", getattr(mod, "TITLE", name.upper()))), pal, style)
    glitch = float(opts.get("glitch", cfg.get("glitch", 0.5)))
    effect = apply_shimmer if style.get("glitch_style") == "shimmer" else apply_glitch
    faces = dict(FACES)
    for face, spec in theme.get("type", {}).items():  # [type] title = ["~/fonts/X.ttf", 500]
        spec = [spec] if isinstance(spec, str) else list(spec)
        faces[face] = (Path(spec[0]).expanduser(), int(spec[1]) if len(spec) > 1 else 400)
    term = Terminal()
    async_canvas = bool(opts.get("async", getattr(mod, "ASYNC", False)))
    skip_tty = None  # SKIPPABLE intros end at the first key press
    if duration and opts.get("skippable", getattr(mod, "SKIPPABLE", False)) and sys.stdin.isatty():
        import select
        import tty
        skip_tty = termios.tcgetattr(sys.stdin.fileno())
        tty.setcbreak(sys.stdin.fileno())
    pool, sender = None, None
    if async_canvas:
        from concurrent.futures import ThreadPoolExecutor
        pool = ThreadPoolExecutor(1)

    def _quit(*_):  # kitty closing sends SIGHUP: unwind so the cleanup below still runs
        raise KeyboardInterrupt

    import signal
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, _quit)
    term.enter()
    prof = [] if duration and os.environ.get("HACKERFX_PROFILE", "1") != "0" else None  # intros log their pacing
    size = None
    start = last = time.monotonic()
    try:
        while True:
            now = time.monotonic()
            cur = term.size()
            if cur != size:
                size = cur
                fx.scr = Screen(cur[0], max(1, cur[1] - chrome.top - chrome.bottom))
                term.reset()
                if fx.cv is not None or term.type_id or term.sprite_ids:
                    term.clear_images()
                fx.cv = None
                fx._uploads, fx._places = {}, {}
                fx.cell_px = cw, ch = term.cell_pixels()
                if Image is not None and np is not None:
                    fx.type = Type(cur[0] * cw, fx.scr.h * ch, (cw, ch), chrome.top * ch, faces)
                fx.res = float(opts.get("res", getattr(mod, "RES", cfg.get("hires_scale", 0.5))))
                fx.t = now - start
                if getattr(fx, "workers", None) is not None:  # a resize re-runs setup(): new processes
                    fx.workers.close()
                    fx.workers = None
                if callable(getattr(mod, "setup", None)):
                    mod.setup(fx)
            fx.dt, last = min(0.25, now - last), now
            fx.t = now - start
            if fx.type is not None:
                fx.type.clear()
            mod.draw(fx)
            title = getattr(fx, "title", None)  # a widget may retitle its pane (e.g. cycle)
            if title is not None and title != chrome.title:
                chrome.title, chrome.title_t = title, fx.t
            if chrome.serif and chrome.top:
                fx.type.header(chrome.title, chrome.title_color, chrome.line_color, fx.t - getattr(chrome, "title_t", 0.0),
                               chrome.top * fx.cell_px[1], style.get("emblem"))
                rows = [[BLANK] * cur[0] for _ in range(chrome.top)]
            else:
                rows = [chrome.header(cur[0], fx.t)] if chrome.top else []
            rows.extend(r[:] for r in fx.scr.grid)
            if chrome.bottom:
                rows.append(chrome.footer(cur[0], fx.t))
            if glitch > 0:
                effect(rows, glitch, pal)
            term.render(rows)
            if fx.cv is not None and not (fx.cv.unchanged and term.img_shown):
                gain = shimmer_rows(fx.cv.h, glitch) if glitch > 0 and effect is apply_shimmer else None
                if async_canvas:  # convert + send on a worker thread; the main loop keeps 60 fps
                    if sender is None or sender.done():
                        snap = copy.copy(fx.cv)
                        snap.rgb = fx.cv.rgb.copy()
                        sender = pool.submit(term.image, snap, chrome.top, 0, gain)
                else:
                    term.image(fx.cv, chrome.top, 0, gain)
                term.img_shown = True
            if fx.cv is not None:
                fx.cv.unchanged = False
            elif term.img_shown:  # the widget dropped its picture (e.g. cycle moved to a text-only widget)
                term.write(f"\x1b_Ga=d,d=I,i={term.img_id},q=2\x1b\\")
                term.img_shown = False
            if fx._uploads or fx._places or term.sprite_at:
                term.sprites(fx._uploads, fx._places, chrome.top * fx.cell_px[1], cur[0], cur[1])
                fx._uploads, fx._places = {}, {}
            if fx.type is not None and fx.type.ops != fx.type.shown:
                cw, ch = fx.cell_px
                img = fx.type.render(cur[0] * cw, cur[1] * ch) if fx.type.ops else None
                fx.type.shown = list(fx.type.ops)
                term.type_layer(img, cur[0], cur[1])
            fx.frame += 1
            if prof is not None:
                prof.append((round(fx.t, 4), round((time.monotonic() - now) * 1000, 2), _cpu_ticks()))
            if duration and fx.t >= float(duration):
                return 0
            if skip_tty is not None and select.select([sys.stdin], [], [], 0)[0]:
                return 0
            time.sleep(max(0.0, frame_time - (time.monotonic() - now)))
    except KeyboardInterrupt:
        return 0
    except Exception:
        term.leave()
        traceback.print_exc()
        print(f"\n[{name}] crashed. Fix {WIDGETS / (name + '.py')} and try: hacker-mode preview {name}")
        sys.stdout.flush()
        try:
            time.sleep(3 if duration else 3600)
        except KeyboardInterrupt:
            pass
        return 1
    finally:
        if getattr(fx, "workers", None) is not None:
            fx.workers.close()
        if pool is not None:
            pool.shutdown(wait=True)
        if skip_tty is not None:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, skip_tty)
        try:
            if fx.cv is not None or term.type_id or term.sprite_ids:
                term.clear_images()
            term.leave()
        except OSError:
            pass  # the window is already gone
        term.cleanup_shm()
        if prof:
            try:
                (Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"hackerfx-{name}-profile.json").write_text(
                    json.dumps({"kitty": os.getppid(), "frames": prof}))
            except OSError:
                pass


def _cpu_ticks():
    """(kitty's CPU ticks, all CPUs' busy ticks, all CPUs' total ticks): for intro profiles."""
    try:
        with open(f"/proc/{os.getppid()}/stat") as f:
            st = f.read().rsplit(")", 1)[1].split()
        kitty = int(st[11]) + int(st[12])
        with open("/proc/stat") as f:
            cpu = [int(x) for x in f.readline().split()[1:]]
        return kitty, sum(cpu) - cpu[3] - cpu[4], sum(cpu)
    except (OSError, ValueError, IndexError):
        return 0, 0, 0


def shimmer_rows(h, amount):
    """Per-row brightness for the synced moonlight sweep, applied to Canvas images."""
    cyc = time.time() % 9.0
    if cyc >= 3.0:
        return None  # no sweep right now: skip the extra work
    band = cyc / 3.0 * (h * 1.2) - h * 0.1
    y = np.arange(h, dtype=np.float32)
    return 1 + 0.6 * amount * np.clip(1 - np.abs(y - band) / (h * 0.08), 0, 1)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    name = argv[0]
    if not (WIDGETS / f"{name}.py").is_file():
        print(f"No widget named {name!r} in {WIDGETS}", file=sys.stderr)
        return 2
    opts = json.loads(argv[1]) if len(argv) > 1 else {}
    return run(name, opts)


if __name__ == "__main__":
    sys.modules.setdefault("hackerfx", sys.modules[__name__])  # widgets `import hackerfx`
    sys.exit(main())
