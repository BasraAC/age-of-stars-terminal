"""moonrise — the intro: the Age of Stars, told in about ten seconds. Press any key to skip.

  darkness · the stars kindle one by one · the stars of fate join into constellations ·
  a great star falls (Radahn) · the heavens begin to turn again, trailing light ·
  a Carian sigil writes itself · the Dark Moon rises into its heart · AGE OF STARS

Stars are drawn every frame at sub-pixel positions (no strobing), the sigil is vector-drawn
at full resolution with cairo, and the moon and title are sprites moved by kitty at 60 fps.
The sigil, the conjuring and the forming moon are each drawn in their own processes (hx.Workers),
so they render in parallel on separate cores and the 60 fps loop never waits for them.
Options: text ("AGE OF STARS"), subtitle ("the stars move once more").
"""
import math
import os
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import numpy as np

import hackerfx as hx

try:
    import cairo
except ImportError:
    cairo = None

TITLE = "MOONRISE"
FPS = 60
CHROME = "none"
DURATION = 11.4
RES = 0.5   # the sky: soft by nature; converted on a worker thread
SKIPPABLE = True
ASYNC = True  # the sky is converted and sent on a worker thread
INSCRIPTION = "BY THE COLD LIGHT OF THE DARK MOON · THE STARS OF FATE MOVE ONCE MORE · AGE OF STARS · "
T_FALL, T_TURN, T_SIGIL, T_TITLE, T_OUT = 2.6, 3.3, 3.6, 8.7, 10.6
# The Dark Moon isn't seen rising: it is conjured. Carian sorcery draws on the stars, so the turning
# heavens pour their light into the sigil, it condenses into one cold point, and the moon swells
# out of it (as Ranni's Dark Moon swells in her hand before it is loosed).
T_GATHER, T_SPARK, T_BORN, GROW = 5.5, 6.8, 7.0, 1.4  # resonance · stars descend · birth · formation
FLIGHT = 0.9   # seconds the shooting star lives
# While the moon is born the sigil holds still (its turning eases to a stop, then resumes), so its big picture
# needn't be re-sent: kitty has the forming moon, the vortex, the shockwave and the closing ring to take in.
HOLD0, HOLD1, EASE = 6.95, 8.7, 0.5
RING0, RING1 = T_BORN + GROW - 0.7, T_BORN + GROW + 0.3  # the gold ring closing round the moon (own layer)
ARC = ((0.9, 0.07), (0.5, 0.07), (0.27, 0.6))  # a curved path (fractions of the screen): level at first, bending down


def spin(t):
    """Seconds the sigil has turned for by time t: 1 per second, easing to 0 over [HOLD0 - EASE, HOLD0],
    still until HOLD1, easing back over [HOLD1, HOLD1 + EASE]. (S is smoothstep's integral.)"""
    S = lambda x: x ** 3 - x ** 4 / 2
    a = HOLD0 - EASE
    if t <= a:
        return t - T_SIGIL
    held = (a - T_SIGIL) + EASE * 0.5
    if t <= HOLD0:
        x = (t - a) / EASE
        return (a - T_SIGIL) + EASE * (x - S(x))
    if t <= HOLD1:
        return held
    if t <= HOLD1 + EASE:
        return held + EASE * S((t - HOLD1) / EASE)
    return held + EASE * 0.5 + (t - HOLD1 - EASE)


def arc_at(k, W, H):
    """Point on the shooting star's curve at k (0..1), in screen pixels."""
    (x0, y0), (x1, y1), (x2, y2) = ARC
    a, b, c = (1 - k) ** 2, 2 * (1 - k) * k, k * k
    return (a * x0 + b * x1 + c * x2) * W, (a * y0 + b * y1 + c * y2) * H


def clamp(x):
    return max(0.0, min(1.0, x))


def smooth(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def ease_out(x):
    return 1 - (1 - clamp(x)) ** 3


def span(t, a, b):
    return clamp((t - a) / (b - a))


# ── setup ───────────────────────────────────────────────────────────
def setup(fx):
    p = fx.pal
    cw, ch = fx.cell_px
    W, H = int(fx.w * cw), int(fx.h * ch)
    fx.W, fx.H = W, H
    fx.ccx, fx.ccy = W / 2, H * 0.42  # the heart of everything: the pole, the sigil, the moon
    fx.frame_n = 0

    black = np.zeros((8, 8, 4), np.uint8)
    black[..., 3] = 255
    fx.sprite("veil", black, fades=48)
    night = black.copy()
    night[..., :3] = (4, 5, 10)
    night[..., 3] = 240
    fx.sprite("night", night)
    nw, nh = W // 4, H // 4  # a domain-warped nebula behind the stars, stretched to fill the screen
    nc = hx.Canvas(nw, nh, 1, 1)
    ny, nx = np.mgrid[0:nh, 0:nw].astype(np.float32)
    nband = np.exp(-(((ny - nh * (0.6 - 0.3 * nx / nw)) / (nh * 0.4)) ** 2))  # a milky way across the sky
    nc.rgb[:] = hx.nebula(nw, nh, p, seed=11, scale=5.0, period=False, band=nband) * 0.2
    nc.edge_fade = 0.08
    fx.sprite("nebula", nc.to_rgba(), fades=16)

    cv = fx.canvas()  # the stars: polar coordinates around the pole, so the sky can turn
    cv.exposure = 1.1
    cv.edge_fade = 0.0
    k = cv.w / W
    fx.pole = (fx.ccx * k, fx.ccy * k)
    cv.threads = 3  # its tone mapping runs on the sender thread: split it so a frame never waits
    rmax = max(math.hypot(fx.pole[0] - x, fx.pole[1] - y) for x in (0, cv.w) for y in (0, cv.h))
    rng = np.random.default_rng(7)
    n = int(math.pi * rmax * rmax / 420)
    fx.sr = np.sqrt(rng.uniform(0, 1, n)) * rmax
    fx.sa = rng.uniform(0, math.tau, n)
    fx.sb = (rng.uniform(0, 1, n) ** 3.2 * 1.9 + 0.08).astype(np.float32)
    fx.kindle = (0.2 + rng.uniform(0, 1, n) ** 0.7 * 2.4 - fx.sb * 0.5).astype(np.float32)  # bright stars first
    fx.sph = rng.uniform(0, 6.3, n).astype(np.float32)
    pick = rng.random(n)
    pale, warm, blue = (hx.c01(hx.mix(p.secondary, hx.WHITE, 0.6)), hx.c01(p.get("parchment", "fg")), hx.c01(p.primary))
    fx.scol = np.where((pick < 0.1)[:, None], warm, np.where((pick < 0.3)[:, None], blue, pale)).astype(np.float32)
    fx.consts = constellations(fx, rng, cv)
    # the conjuring (shader-dev: particle-system, polar-uv-manipulation, domain-warping)
    CS = 0.75  # the conjuring is drawn at 3/4 resolution, then scaled up smoothly by kitty (no blockiness)
    fx.box = int(min(W * 0.9, H * 0.8) * 0.47 * 0.78 * 2 * 1.25)  # its box on screen, in pixels
    fx.Rv = Rv = min(W * 0.9, H * 0.8) * 0.47 * 0.78 * CS     # the sigil's inner circle, in its own pixels
    fx.Nc = Nc = int(fx.box * CS) // 2 * 2
    fx.cj = hx.Canvas(Nc, Nc, 1, 1)
    fx.pool, fx.jobs = ThreadPoolExecutor(2), {}  # the sigil and the conjuring render off the animation loop
    fx.cj.edge_fade = 0.06
    fx.cj.threads = 3  # its tone mapping is split across threads inside its render process
    nm = 72  # stars that break from the sky and fall inward along spirals
    fx.m_r0 = rng.uniform(0.55, 1.15, nm) * Rv
    fx.m_a0 = rng.uniform(0, math.tau, nm)
    fx.m_ts = T_GATHER + 0.3 + rng.uniform(0, 1, nm) ** 0.8 * 1.5
    fx.m_L = rng.uniform(0.9, 1.35, nm)
    fx.m_turn = rng.uniform(1.0, 2.0, nm)
    fx.m_b = rng.uniform(0.6, 1.0, nm).astype(np.float32)
    r1, r2 = rng.random(nm), rng.random(nm)  # (the same draws, in the same order, as ever)
    fx.m_ci = np.where(r1 < 0.2, 0, np.where(r2 < 0.35, 1, 2))
    fx.m_c = np.array([warm, blue, pale], np.float32)[fx.m_ci]
    fx.m_arrive = np.sort(fx.m_ts + fx.m_L)  # when each lands (u = 1): the core and ripples follow from t alone
    NR, NT = 160, 768
    gy_, gx_ = np.mgrid[0:NR, 0:NT].astype(np.float32)  # a vortex of warped mist, stored in polar form
    F = hx.warp(gx_ / NT * 6, gy_ / NR * 2.5, 5, period=6, seed=21)[0]
    fx.vfield = ((F - F.min()) / (np.ptp(F) or 1)).astype(np.float32)
    px_ = py_ = Nc / 2
    x0, y0 = int(max(0, px_ - Rv)), int(max(0, py_ - Rv))
    x1, y1 = int(min(Nc, px_ + Rv + 1)), int(min(Nc, py_ + Rv + 1))
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    rr = np.hypot(xx - px_, yy - py_) / Rv
    fx.vbox = (slice(y0, y1), slice(x0, x1))
    fx.vri = np.clip(rr * (NR - 1), 0, NR - 1).astype(np.int32)
    fx.vti = ((np.arctan2(yy - py_, xx - px_) / math.tau % 1.0) * NT).astype(np.int32)
    inner, outer = np.clip((rr - 0.06) / 0.25, 0, 1), np.clip((1.0 - rr) / 0.3, 0, 1)
    fx.venv = (inner * inner * (3 - 2 * inner) * outer * outer * (3 - 2 * outer)).astype(np.float32)
    fx.vtwist = (np.arange(NR) / (NR - 1) * NT * 0.8).astype(np.int32)  # the outer arms lag: a spiral
    fx.vgain = (np.clip(1 - rr, 0, 1) ** 0.8).astype(np.float32)      # brighter toward the heart
    Fn = fx.vfield  # precomputed so each frame is only a lookup: luminous ridges + a little body
    fx.vlook = ((1 - np.abs(2 * Fn - 1)) ** 6 * 0.9 + np.clip(Fn - 0.5, 0, 1) * 0.25).astype(np.float32).ravel()
    fx.vweight = (fx.venv * (0.35 + 0.65 * fx.vgain)).astype(np.float32)
    fx.vnt, fx.vnr = NT, NR  # bilinear lookups (no nearest-sample beading): fractional ring and angle
    rf = np.clip(rr * (NR - 1), 0, NR - 1.001)
    fx.vr0 = rf.astype(np.int32)
    fx.vfr = (rf - fx.vr0).astype(np.float32)
    fx.vaf = ((np.arctan2(yy - py_, xx - px_) / math.tau % 1.0) * NT - rf / (NR - 1) * NT * 0.8).astype(np.float32)
    fx.cj_glows = {r: glow_patch(fx.cj, px_, py_, Rv * r) for r in (0.18, 0.32)}  # same light, computed once
    cols_ = max(1, int(round(fx.box / cw)))
    fx.cj_cols, fx.cj_scale = cols_, cols_ * cw / Nc       # conjuring pixels -> screen pixels
    fx.cj_at = (round(fx.ccx - cols_ * cw / 2), round(fx.ccy - cols_ * cw / 2))
    star_sprites(fx, (warm, blue, pale))

    R = int(min(W, H) * 0.13)  # the Dark Moon, crisp at full resolution
    fx.R_moon, fx.mtex, fx.conj_done = R, hx.crater_texture(384, craters=40, seed=7), False
    M = int(R * 2 * 1.5) // 2 * 2  # the moon's formation: drawn once, then revealed by a dissolve
    c0 = M / 2
    mc2 = hx.Canvas(M, M, 1, 1)
    hx.sphere(mc2, c0, c0, R, hx.scale(hx.mix(p.secondary, hx.WHITE, 0.15), 0.88), light=(-0.35, -0.3, 0.88), texture=fx.mtex,
              rim=hx.mix(p.secondary, p.bg, 0.35), ambient=0.05, limb=0.35)
    moon = mc2.to_rgba().astype(np.float32) / 255
    hc = hx.Canvas(M, M, 1, 1)
    hc.edge_fade = 0.3
    hc.glow(c0, c0, R * 0.95, hx.mix(p.primary, p.secondary, 0.4), 0.22)
    halo = hc.to_rgba().astype(np.float32) / 255
    yy, xx = np.mgrid[0:M, 0:M].astype(np.float32)
    d = np.hypot(xx - c0, yy - c0) / R
    n = hx.fbm(xx / (R * 0.1), yy / (R * 0.1), 5, seed=17)  # fine noise: frost forms in islands that merge
    n = (n - n.min()) / (np.ptp(n) or 1)
    fx.dz = {"pm": moon[..., :3] * moon[..., 3:4], "a": moon[..., 3], "hpm": halo[..., :3] * halo[..., 3:4],
             "ha": halo[..., 3], "D": np.where(d <= 1.02, 0.45 * d + 0.55 * n, 9.0).astype(np.float32),
             "ring": np.exp(-((d - 1) / (2.5 / R)) ** 2).astype(np.float32), "inside": (d <= 1.02).astype(np.float32)}
    fx.dz_size = M
    fx.conj_final = forming_moon(fx, T_BORN + GROW, 1.0)  # formation complete: simply the moon
    S = int(R * 2 * 3.0)
    mc = hx.Canvas(S, S, 1, 1)
    mc.edge_fade = 0.3
    mc.glow(S / 2, S / 2, R * 0.72, hx.mix(p.primary, p.secondary, 0.4), 0.07)  # only a faint rim of light: the conjuring's glow fades away
    hx.sphere(mc, S / 2, S / 2, R, hx.mix(p.secondary, hx.WHITE, 0.3), light=(-0.35, -0.3, 0.88),
              texture=hx.crater_texture(384, craters=40, seed=7), rim=hx.mix(p.secondary, p.bg, 0.35), ambient=0.05,
              limb=0.35)
    fx.sprite("moon", mc.to_rgba())
    fx.moon_size = S
    fc = hx.Canvas(S, S, 1, 1)  # the moon's last flare before the dark
    fc.edge_fade = 0.3
    fc.glow(S / 2, S / 2, R * 1.15, hx.mix(p.primary, p.secondary, 0.5), 0.26)
    fc.glow(S / 2, S / 2, R * 0.6, hx.WHITE, 0.1)
    fx.sprite("flare", fc.to_rgba(), fades=12)

    fx.mL = W * 0.24           # the shooting star's longest tail (see falling_star)
    pts = [arc_at(i / 200, W, H) for i in range(201)]
    fx.arc_len = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    pad = int(min(W, H) * 0.07)
    fx.mw = int(fx.mL) + 2 * pad      # the tail always trails up and to the right of the head
    fx.mh = int(fx.mL * 0.9) + 2 * pad
    fx.mhead = (pad, fx.mh - pad)     # where the head sits inside its picture
    fx.msurf = cairo.ImageSurface(cairo.FORMAT_ARGB32, fx.mw, fx.mh) if cairo else None
    fx.sparks, fx.mprev, fx.exit, fx.train_live = [], None, None, False
    fx.train = hx.Canvas(cv.w, cv.h, 1, 1)  # the glowing train a meteor leaves, fading slowly
    fx.acc = hx.Canvas(cv.w, cv.h, 1, 1)    # the stars' long exposure
    fx.gbuf_live = True

    fx.S = S = int(min(W * 0.9, H * 0.8))  # the sigil, drawn with cairo every other frame
    fx.sigil_ok = cairo is not None
    if fx.sigil_ok:
        fx.surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, S, S)
        ctx = cairo.Context(fx.surf)
        ctx.select_font_face("Cinzel", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        R0 = S * 0.47
        ctx.set_font_size(R0 * 0.05)
        widths = [ctx.text_extents(c).x_advance for c in INSCRIPTION]
        circ = math.tau * R0 * 0.885
        reps = max(1, int(circ // (sum(widths) * 1.05)))
        text = INSCRIPTION * reps
        widths = widths * reps
        spread = circ / sum(widths)
        fx.letters, pos, c0 = [], 0.0, S / 2
        for ch, w in zip(text, widths):  # each letter's outline, cached as a path (unrotated)
            ang = (pos + w * spread / 2) / (R0 * 0.885) - math.pi / 2
            pos += w * spread
            if ch == " ":
                continue
            ctx.new_path()
            ctx.save()
            ctx.translate(c0 + math.cos(ang) * R0 * 0.885, c0 + math.sin(ang) * R0 * 0.885)
            ctx.rotate(ang + math.pi / 2)
            ctx.move_to(-w / 2, R0 * 0.017)
            ctx.text_path(ch)
            ctx.restore()
            fx.letters.append(ctx.copy_path())
        ctx.new_path()
        for i in range(120):  # the tick marks, cached the same way
            a = -math.pi / 2 + i * math.tau / 120
            ctx.move_to(c0 + math.cos(a) * R0 * 0.965, c0 + math.sin(a) * R0 * 0.965)
            r2 = R0 * (0.918 if i % 10 == 0 else 0.946)
            ctx.line_to(c0 + math.cos(a) * r2, c0 + math.sin(a) * r2)
        fx.ticks = ctx.copy_path()
        tick_paths = []
        for n_shown in range(0, 121):
            ctx.new_path()
            for i in range(n_shown):
                a = -math.pi / 2 + i * math.tau / 120
                ctx.move_to(c0 + math.cos(a) * R0 * 0.965, c0 + math.sin(a) * R0 * 0.965)
                r2 = R0 * (0.918 if i % 10 == 0 else 0.946)
                ctx.line_to(c0 + math.cos(a) * r2, c0 + math.sin(a) * r2)
            tick_paths.append(ctx.copy_path())
        fx.tick_paths = tick_paths
        img, fx.streak_at = streak(fx)
        fx.sprite("streak", img, fades=24)
    fx.sig_at = (round(fx.ccx - S / 2), round(fx.ccy - S / 2))  # the sigil's corner: wave and streak line up on it

    T = hx.Type(W, H, fx.cell_px)  # the title
    word = str(fx.opt("text", "AGE OF STARS"))
    size = T.fit(word, "title", H * 0.075, W * 0.62, 0.16)
    ty = H * 0.875
    T.rect(0, ty - size * 1.3, W, ty + size * 1.6, (0, 0, 0), 0.6, "vertical")
    T.text(W / 2, ty, word, "title", size, p.get("announce", "highlight"), 1, "mm", 0.16, glow=0.3)
    img = T.render(W, H)
    box = img.getbbox()
    fx.sprite("title", img.crop(box), fades=16)
    fx.title_at = box[:2]
    T.clear()
    sub = str(fx.opt("subtitle", "the stars move once more"))
    T.text(W / 2, ty + size * 0.85, sub, "lore", size * 0.4, p.get("ash", "#948b78"), 1, "ma")
    img = T.render(W, H)
    box = img.getbbox()
    fx.sprite("sub", img.crop(box), fades=12)
    fx.sub_at = box[:2]

    fx.fps_scale = 1.0  # the intro always runs at full speed (battery mode is for the panels)
    fx.jobs_last, fx.jobs_t = {}, {}
    two = 2 if (os.cpu_count() or 1) >= 6 else 1  # stateless jobs take turns across two processes
    fx.workers = hx.Workers(sigil=(partial(sigil, fx), two), cj=(partial(render_conjuring, fx), two),
                            conj=partial(forming_moon, fx), wave=partial(wave, fx),
                            ring=partial(ring, fx)) if fx.sigil_ok else None


def glow_patch(cv, x, y, radius):
    """Canvas.glow's gaussian at a fixed place and size, precomputed: (box, (h, w, 1) weights)."""
    b = cv._box(x - radius * 4, y - radius * 4, x + radius * 4, y + radius * 4)
    dx, dy = cv.gx[b] - x, cv.gy[b] - y
    return b, np.exp(-(dx * dx + dy * dy) / (2 * radius * radius)).astype(np.float32)


def add_glow(cv, patch, color, strength):
    b, e = patch
    c = hx.c01(color) * np.float32(strength)
    v = cv.rgb[b]
    for i in range(3):  # a channel at a time (much faster than broadcasting over the colour axis)
        v[..., i] += e * c[i]


def constellations(fx, rng, cv):
    """A few figures among the bright stars that are on screen."""
    x = fx.pole[0] + np.cos(fx.sa) * fx.sr
    y = fx.pole[1] + np.sin(fx.sa) * fx.sr
    ok = np.nonzero((fx.sb > 0.6) & (x > cv.w * 0.08) & (x < cv.w * 0.92) & (y > cv.h * 0.08) & (y < cv.h * 0.9)
                    & (np.hypot(x - fx.pole[0], y - fx.pole[1]) > cv.h * 0.3))[0]
    out, used = [], set()
    for _ in range(5):
        free = [i for i in ok if i not in used]
        if len(free) < 5:
            break
        a = free[int(rng.integers(len(free)))]
        near = sorted(free, key=lambda i: math.hypot(x[i] - x[a], y[i] - y[a]))[:int(rng.integers(4, 7))]
        path = [near.pop(0)]
        while near:
            j = min(near, key=lambda i: math.hypot(x[i] - x[path[-1]], y[i] - y[path[-1]]))
            path.append(j)
            near.remove(j)
        used.update(path)
        out.append(([(x[i], y[i]) for i in path], 0.9 + len(out) * 0.35))
    return out


# ── the sigil ─────────────────────────────────────────────────────────
def sigil(fx, t):
    """Draw the Carian sigil for time t. Returns RGBA bytes kitty can take as they are: colours are
    given to cairo with red and blue swapped, so its BGRA memory comes out in RGBA order."""
    S, surf = fx.S, fx.surf
    ctx = cairo.Context(surf)
    ctx.set_operator(cairo.OPERATOR_CLEAR)
    ctx.paint()
    ctx.set_operator(cairo.OPERATOR_OVER)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    c, R = S / 2, S * 0.47
    blue, gold = (1.0, 0.87, 0.80), (0.53, 0.77, 0.87)  # (b, g, r): swapped on purpose
    close = smooth(span(t, T_OUT - 1.0, T_OUT + 0.6))  # at the end it gathers itself into the moon
    fade = (1 - 0.35 * span(t, T_TITLE, T_TITLE + 1.0)) * (1 - 0.3 * close)  # the veil does the rest
    rot = spin(t) * 0.035 + close * 0.6
    sc = 1 - 0.55 * close
    ctx.translate(c, c)
    ctx.scale(sc, sc)
    ctx.translate(-c, -c)
    base = ctx.get_matrix()

    def stroke(width, rgb, alpha):
        alpha *= fade
        ctx.set_source_rgba(*rgb, alpha * 0.35)  # a soft glow under every line...
        ctx.set_line_width(width * 4.5)
        ctx.stroke_preserve()
        ctx.set_source_rgba(*rgb, alpha)  # ...and the line itself
        ctx.set_line_width(width)
        ctx.stroke()

    def turned(angle):  # rotate everything drawn next about the centre
        ctx.set_matrix(base)
        ctx.translate(c, c)
        ctx.rotate(angle)
        ctx.translate(-c, -c)

    def polar(r, a):
        return c + math.cos(a) * r, c + math.sin(a) * r

    def partial(pts, k):  # a closed figure, drawn on along its length
        segs = list(zip(pts, pts[1:] + pts[:1]))
        lens = [math.dist(a, b) for a, b in segs]
        left = sum(lens) * k
        ctx.move_to(*pts[0])
        for (a, b), ln in zip(segs, lens):
            if left <= 0:
                break
            f = min(1.0, left / ln)
            ctx.line_to(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
            left -= ln

    k = ease_out(span(t, T_SIGIL, T_SIGIL + 1.3))  # outer rings sweep closed
    if k > 0:
        for r, w, a in ((R, 1.7, 0.85), (R * 0.965, 0.9, 0.6)):
            ctx.new_path()
            ctx.arc(c, c, r, -math.pi / 2 + rot, -math.pi / 2 + rot + math.tau * k)
            stroke(w, blue, a)
    shown = int(120 * span(t, T_SIGIL + 0.6, T_SIGIL + 1.9))  # tick marks run round
    if shown:
        turned(rot)
        ctx.new_path()
        ctx.append_path(fx.tick_paths[shown])
        stroke(0.9, blue, 0.55)
        ctx.set_matrix(base)
    n = len(fx.letters)  # the inscription writes itself, then turns slowly the other way
    shown = span(t, T_SIGIL + 1.3, T_SIGIL + 3.3) * n  # (done just before the birth, so the sigil can rest)
    if shown > 0:
        turned(-rot * 0.6)
        full = int(shown) - 5
        if full > 0:
            ctx.new_path()
            for path in fx.letters[:full]:
                ctx.append_path(path)
            ctx.set_source_rgba(*gold, 0.9 * fade)
            ctx.fill()
        for i in range(max(0, full), min(n, int(math.ceil(shown)))):  # the newest letters fade in
            ctx.new_path()
            ctx.append_path(fx.letters[i])
            ctx.set_source_rgba(*gold, 0.9 * fade * clamp((shown - i) / 6))
            ctx.fill()
        ctx.set_matrix(base)
    k = ease_out(span(t, T_SIGIL + 0.9, T_SIGIL + 1.8))  # inner ring
    if k > 0:
        ctx.new_path()
        ctx.arc_negative(c, c, R * 0.83, math.pi / 2 - rot, math.pi / 2 - rot - math.tau * k)
        stroke(1.0, blue, 0.55)
    k = span(t, T_SIGIL + 1.2, T_SIGIL + 2.8)  # a hexagram, drawn on
    if k > 0:
        for j in range(2):
            pts = [polar(R * 0.8, rot + j * math.pi / 3 + i * math.tau / 3 - math.pi / 2) for i in range(3)]
            ctx.new_path()
            partial(pts, k)
            stroke(1.1, blue, 0.7)
    k = span(t, T_SIGIL + 2.0, T_SIGIL + 3.4)  # an eight-pointed star turning the other way
    if k > 0:
        pts = [polar(R * 0.64, -rot * 1.8 + i * 3 * math.tau / 8 - math.pi / 2) for i in range(8)]
        ctx.new_path()
        partial(pts, k)
        stroke(0.9, gold, 0.55)
    for i in range(6):  # nodes where the hexagram meets the ring
        k = smooth(span(t, T_SIGIL + 1.9 + i * 0.12, T_SIGIL + 2.3 + i * 0.12))
        if k > 0:
            x, y = polar(R * 0.8, rot + i * math.tau / 6 - math.pi / 2)
            ctx.new_path()
            ctx.arc(x, y, R * 0.028 * k, 0, math.tau)
            stroke(1.0, blue, 0.8)
            ctx.new_path()
            ctx.arc(x, y, R * 0.009 * k, 0, math.tau)
            ctx.set_source_rgba(*gold, 0.9 * fade)
            ctx.fill()
    ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    for i in range(4):  # four crescent moons at the quarters
        k = smooth(span(t, T_SIGIL + 2.3 + i * 0.15, T_SIGIL + 2.8 + i * 0.15))
        if k > 0:
            a = -rot * 0.6 + i * math.pi / 2 - math.pi / 4
            x, y = polar(R * 0.735, a)
            r = R * 0.038
            ctx.new_path()
            ctx.arc(x, y, r, 0, math.tau)
            ctx.new_sub_path()
            ctx.arc_negative(x + math.cos(a) * r * 0.45, y + math.sin(a) * r * 0.45, r * 0.86, math.tau, 0)
            ctx.set_source_rgba(*gold, 0.85 * k * fade)
            ctx.fill()
    k = ease_out(span(t, RING0, RING1))  # a last ring closes around the moon (drawn by ring() until it's whole)
    if k > 0 and t >= RING1:
        ctx.new_path()
        ctx.arc(c, c, R * 0.5, -math.pi / 2, -math.pi / 2 + math.tau * k)
        stroke(1.0, gold, 0.6)
    # (the birth's shockwave and light streak move fast, so they are their own sprites: see wave())
    surf.flush()  # cairo stores premultiplied colour; kitty wants straight (every edge kept as drawn)
    return hx.straight(np.ndarray((S, S, 4), np.uint8, surf.get_data()))


# ── the birth: a shockwave and its echo, at 60 fps ───────────────────
WAVES = ((0.0, 2.6, 0.9), (0.12, 1.4, 0.5))  # (delay, line width, strength)
WAVE_END = T_BORN + WAVES[-1][0] + 0.8
BLUE_BGR = (1.0, 0.87, 0.80)  # the sigil's blue, red and blue swapped for cairo (see sigil())


WAVE_PX = 520  # the shockwave's picture never exceeds this; kitty scales it up to size


def wave_box(fx, t):
    """Where the shockwave's picture goes at time t: (offset in sigil px, text columns it spans, its side in
    picture px). Its on-screen side is a whole number of columns, so kitty can scale it exactly."""
    cw = fx.cell_px[0]
    e = span(t, T_BORN, T_BORN + 0.8)
    r = fx.S * 0.47 * (0.06 + 0.95 * ease_out(e))
    pad = (WAVES[0][1] * (1 - e) + 0.6) * 4.5 / 2 + 3
    cols = int(math.ceil(min(fx.S, 2 * (r + pad) + 4) / cw))
    return int(math.floor(fx.S / 2 - cols * cw / 2)), cols, min(WAVE_PX, int(round(cols * cw)))


def wave(fx, t):
    """The birth's rings, cropped to wave_box(): small enough to redraw every frame. Drawn exactly as
    the sigil draws its lines (a soft glow under each), on top of it."""
    x0, cols, side = wave_box(fx, t)
    q = side / (cols * fx.cell_px[0])  # picture px per screen px
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, side, side)
    ctx = cairo.Context(surf)
    ctx.scale(q, q)
    c, R = fx.S / 2 - x0, fx.S * 0.47
    for delay, width, strength in WAVES:
        e = span(t, T_BORN + delay, T_BORN + delay + 0.8)
        if 0 < e < 1:
            w, a = width * (1 - e) + 0.6, strength * (1 - e) ** 1.6
            ctx.new_path()
            ctx.arc(c, c, R * (0.06 + 0.95 * ease_out(e)), 0, math.tau)
            ctx.set_source_rgba(*BLUE_BGR, a * 0.35)
            ctx.set_line_width(w * 4.5)
            ctx.stroke_preserve()
            ctx.set_source_rgba(*BLUE_BGR, a)
            ctx.set_line_width(w)
            ctx.stroke()
    surf.flush()
    return hx.straight(np.ndarray((side, side, 4), np.uint8, surf.get_data()))


def ring(fx, t):
    """The gold ring closing round the newborn moon, cropped to its own square, while the sigil holds still."""
    S, R = fx.S, fx.S * 0.47
    side = int(2 * (R * 0.5 + 9)) // 2 * 2 + 4
    x0 = (S - side) // 2
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, side, side)
    ctx = cairo.Context(surf)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    c = S / 2 - x0
    k = ease_out(span(t, RING0, RING1))
    if k > 0:
        gold = (0.53, 0.77, 0.87)  # (b, g, r), as in sigil()
        ctx.arc(c, c, R * 0.5, -math.pi / 2, -math.pi / 2 + math.tau * k)
        ctx.set_source_rgba(*gold, 0.6 * 0.35)
        ctx.set_line_width(4.5)
        ctx.stroke_preserve()
        ctx.set_source_rgba(*gold, 0.6)
        ctx.set_line_width(1.0)
        ctx.stroke()
    surf.flush()
    return hx.straight(np.ndarray((side, side, 4), np.uint8, surf.get_data()))


def ring_offset(fx):
    return (fx.S - (int(2 * (fx.S * 0.47 * 0.5 + 9)) // 2 * 2 + 4)) // 2


def streak(fx):
    """The anamorphic streak of light through the birth (a lens-flare cue): its shape never changes,
    only its strength, so it is drawn once and faded by kitty. Returns (picture, offset in sigil px)."""
    S, R = fx.S, fx.S * 0.47
    c, L = S / 2, R * 1.05
    ox, oy = int(math.floor(c - L - 3)), int(math.floor(c - 8))
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(2 * L) + 8, 17)
    ctx = cairo.Context(surf)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    cx, cy = c - ox, c - oy
    for width, alpha in ((9.0, 0.22), (2.2, 0.9)):
        grad = cairo.LinearGradient(cx - L, cy, cx + L, cy)
        grad.add_color_stop_rgba(0, *BLUE_BGR, 0)
        grad.add_color_stop_rgba(0.5, *BLUE_BGR, alpha)
        grad.add_color_stop_rgba(1, *BLUE_BGR, 0)
        ctx.new_path()
        ctx.move_to(cx - L, cy)
        ctx.line_to(cx + L, cy)
        ctx.set_line_width(width)
        ctx.set_source(grad)
        ctx.stroke()
    surf.flush()
    return hx.straight(np.ndarray((surf.get_height(), surf.get_width(), 4), np.uint8, surf.get_data())), (ox, oy)


# ── the conjured moon ─────────────────────────────────────────────────
def draw_conjuring(fx, t, g, px, py):
    """The gathering, on the sky canvas: a vortex of warped mist turning inside the sigil, stars
    falling inward along spirals with short motion-blurred tails, a core fed by every arrival, a ripple
    each time one lands, and a flash at the moon's birth."""
    Rv = fx.Rv
    v = smooth(span(t, T_GATHER, T_GATHER + 0.9)) * (1 - smooth(span(t, T_BORN + 0.5, T_BORN + GROW + 0.2)))
    if v > 0:  # polar domain warp: rotate by shifting the angle index, twist by radius
        NT = fx.vnt
        pa = fx.vaf - ((t - T_GATHER) * 0.8 + sky_angle(t)) / math.tau * NT  # turning = shifting the angle
        i0 = np.floor(pa)
        fa = (pa - i0).astype(np.float32)
        i0 = i0.astype(np.int32) % NT
        i1 = (i0 + 1) % NT
        r0 = fx.vr0 * NT
        r1 = r0 + NT
        L = fx.vlook  # the field's ridges: thin luminous filaments, blended between samples
        top = L.take(r0 + i0) * (1 - fa) + L.take(r0 + i1) * fa
        bot = L.take(r1 + i0) * (1 - fa) + L.take(r1 + i1) * fa
        haze = top + (bot - top) * fx.vfr
        haze *= fx.vweight
        haze *= v
        v = g.rgb[fx.vbox]
        for i, c in enumerate((0.55, 0.63, 1.0)):  # a channel at a time: ~10x faster than broadcasting
            v[..., i] += haze * np.float32(c)

    u = (t - fx.m_ts) / fx.m_L  # the falling stars: kitty sprites now (place_stars), unless asked to paint them
    live = (u > 0) & (u < 1)
    if live.any() and getattr(fx, "paint_stars", False):
        idx = np.nonzero(live)[0]
        uu = u[idx]
        J = 40  # enough samples along each tail that fast stars draw a continuous streak, not dots
        js = np.arange(J, dtype=np.float32) / J
        us = np.clip(uu[:, None] - js[None, :] * 0.11, 0, 1)  # a short tail behind each head
        r = fx.m_r0[idx, None] * (1 - us) ** 1.8               # quickening as it nears the centre
        a = fx.m_a0[idx, None] + sky_angle(t) + fx.m_turn[idx, None] * us ** 1.4
        b = (fx.m_b[idx, None] * (1 - js[None, :]) ** 2 * smooth_arr(uu / 0.12)[:, None]
             * (0.6 + 0.8 * uu[:, None])).astype(np.float32)
        xs, ys = px + np.cos(a) * r, py + np.sin(a) * r
        tail_c = np.repeat(fx.m_c[idx], J, axis=0)
        hb = b[:, 0] * 0.35  # each head: a soft little cross of light around its brightest point
        cross = ((1, 0), (-1, 0), (0, 1), (0, -1), (0.7, 0.7), (-0.7, -0.7), (0.7, -0.7), (-0.7, 0.7))
        g.splat(np.concatenate([xs.ravel(), xs.ravel() + 0.5] + [xs[:, 0] + ox for ox, _ in cross]),  # all at once
                np.concatenate([ys.ravel(), ys.ravel()] + [ys[:, 0] + oy for _, oy in cross]),
                np.concatenate([tail_c, tail_c] + [fx.m_c[idx]] * len(cross)),
                np.concatenate([b.ravel() * 0.68, b.ravel() * 0.27] + [hb] * len(cross)))  # (+0.5: a touch wider)
    landed = fx.m_arrive[fx.m_arrive <= t]  # arrivals: each feeds the core and sends out a ripple
    for ta in landed[-14:]:
        e = (t - ta) / 0.6
        if 0 <= e < 1:
            g.ring(px, py, 3 + Rv * 0.14 * e, (205, 220, 255), 1.2, 0.3 * (1 - e) ** 1.5)
    core = smooth(span(t, T_GATHER + 0.6, T_BORN)) * (1 - smooth(span(t, T_BORN + 0.3, T_BORN + 1.2)))
    if core > 0:
        fed = min(1.0, len(landed) / 40)
        pulse = 1 + 0.2 * math.sin(t * 11)
        g.glow(px, py, 2.5 + 4.5 * fed, (240, 246, 255), (0.5 + 0.9 * fed) * core * pulse)
        add_glow(g, fx.cj_glows[0.18], (130, 165, 255), 0.1 * core * (0.5 + fed))
    flash = span(t, T_BORN - 0.05, T_BORN + 0.05) * (1 - span(t, T_BORN + 0.05, T_BORN + 0.6))
    if flash > 0:  # the birth
        add_glow(g, fx.cj_glows[0.32], (200, 220, 255), 0.55 * flash)


DASH_DIRS = 8  # tail dashes come in 8 directions (a dash is symmetric: 22.5 degree steps over a half turn)


def star_sprites(fx, colours):
    """The falling stars as particles kitty moves itself. Per colour: a head (a white-hot point in a soft
    cross of light) and a thin 7 px dash in 8 directions for the tail, each drawn once at full resolution
    with 12 strengths. Placing them costs nothing per frame; nothing is re-sent."""
    for ci, col in enumerate(colours):
        c8 = tuple(int(v * 255) for v in col)
        for d in range(DASH_DIRS):
            th = d * math.pi / DASH_DIRS
            g = hx.Canvas(15, 15, 1, 1)
            k = np.arange(-3.6, 3.61, 0.2)
            for off in (0.0, 0.5):  # a fine line of light, a touch wider, like the old painted tail
                g.splat(7.5 + np.cos(th) * k - np.sin(th) * off, 7.5 + np.sin(th) * k + np.cos(th) * off, c8, 0.19)
            fx.sprite(f"sd{ci}_{d}", g.to_rgba(), fades=12)
        h = hx.Canvas(15, 15, 1, 1)
        h.glow(7.5, 7.5, 0.7, c8, 2.0)
        for ox, oy in ((1, 0), (-1, 0), (0, 1), (0, -1), (0.7, 0.7), (-0.7, -0.7), (0.7, -0.7), (-0.7, 0.7)):
            h.glow(7.5 + ox * 1.34, 7.5 + oy * 1.34, 0.55, c8, 0.3)
        fx.sprite(f"sh{ci}", h.to_rgba(), fades=12)


def place_stars(fx, t):
    """Stars breaking from the sky and falling inward along spirals, 60 times a second: each is a head and a
    chain of short dashes following its last stretch of path (the same path and fading as the old painted
    streaks), placed by kitty."""
    u = (t - fx.m_ts) / fx.m_L
    live = np.nonzero((u > 0) & (u < 1))[0]
    if not len(live):
        return
    uu = u[live]
    K = 24
    js = np.arange(K + 1, dtype=np.float32) / K
    us = np.clip(uu[:, None] - js[None, :] * 0.11, 0, 1)
    r = fx.m_r0[live, None] * (1 - us) ** 1.8
    a = fx.m_a0[live, None] + sky_angle(t) + fx.m_turn[live, None] * us ** 1.4
    c, sc = fx.Nc / 2, fx.cj_scale
    X = fx.cj_at[0] + (c + np.cos(a) * r) * sc
    Y = fx.cj_at[1] + (c + np.sin(a) * r) * sc
    cum = np.concatenate([np.zeros((len(live), 1)), np.cumsum(np.hypot(np.diff(X, axis=1), np.diff(Y, axis=1)), axis=1)], 1)
    b0 = fx.m_b[live] * smooth_arr(uu / 0.12) * (0.6 + 0.8 * uu)
    L = cum[:, -1]
    for i, star in enumerate(live):  # heads
        fx.place(f"sh{fx.m_ci[star]}", X[i, 0] - 7, Y[i, 0] - 7, 2, alpha=min(1.0, b0[i] * 0.95), inst=star * 64)
    n = np.where(L < 2.0, 0, np.clip(L / 6.0, 1, 24)).astype(int)  # tail dashes per star, ~6 px apart
    if not n.sum():
        return
    row = np.repeat(np.arange(len(live)), n)  # every dash at once: its star, its place along the tail
    j = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    step = L[row] / n[row]
    mid = (j + 0.5) * step
    f = mid / L[row]
    al = b0[row] * (1 - f) ** 2 * np.minimum(3.0, 48.0 / L[row])  # the old line was brighter the denser it was
    big = 1e6  # find each dash's segment on its own star's path with one searchsorted over all of them
    flat = (cum + np.arange(len(live))[:, None] * big).ravel()
    seg = np.clip(np.searchsorted(flat, mid + row * big) - 1, 0, flat.size - 2)
    seg = np.minimum(seg, row * (K + 1) + K - 1)
    w = (mid + row * big - flat[seg]) / np.maximum(flat[seg + 1] - flat[seg], 1e-6)
    Xf, Yf = X.ravel(), Y.ravel()
    x = Xf[seg] + (Xf[seg + 1] - Xf[seg]) * w
    y = Yf[seg] + (Yf[seg + 1] - Yf[seg]) * w
    d = np.round((np.arctan2(Yf[seg + 1] - Yf[seg], Xf[seg + 1] - Xf[seg]) % math.pi) / math.pi * DASH_DIRS).astype(int) % DASH_DIRS
    ci = fx.m_ci[live][row]
    stars = live[row]
    for k in np.nonzero(al >= 0.04)[0]:
        fx.place(f"sd{ci[k]}_{d[k]}", x[k] - 7.5, y[k] - 7.5, 2, alpha=min(1.0, al[k]), inst=stars[k] * 64 + 1 + j[k])


def smooth_arr(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def forming_moon(fx, t, pf):
    """The moon at formation progress pf (0..1): a dissolve shader. Its outline glows first; then its
    surface crystallises outward from the centre through a noise-shaped front that burns cold blue;
    a halo of conjuring light ebbs as it sets. At pf = 1 it is simply the moon."""
    z = fx.dz
    th = pf * 1.3 - 0.12
    ghost = 0.28 * smooth(span(t, T_BORN, T_BORN + 0.5)) * (1 - pf)  # a faint ghost of the whole moon first...
    m = np.maximum(np.clip((th - z["D"]) / 0.06, 0, 1), ghost)        # ...and it sets out of the ghost in islands
    front = np.exp(-((z["D"] - th) / 0.02) ** 2) * z["inside"] * (1 - smooth((pf - 0.85) / 0.15))
    ol = smooth(span(t, T_BORN - 0.1, T_BORN + 0.3)) * (1 - pf)  # the outline: first sign of the moon
    hl = 0.12 + 0.88 * (1 - pf) * smooth(span(t, T_BORN - 0.1, T_BORN + 0.4))
    ring = z["ring"] * (ol * 0.8)
    a = 1 - (1 - z["a"] * m) * (1 - front) * (1 - z["ha"] * hl) * (1 - ring)
    inv = 255 / np.maximum(a, 1e-3)
    out = np.empty(a.shape + (4,), np.uint8)
    for i, (fc, rc) in enumerate(((0.62, 0.75), (0.78, 0.85), (1.0, 1.0))):  # a channel at a time (fast)
        pm = z["pm"][..., i] * m + front * fc + z["hpm"][..., i] * hl + ring * rc
        pm *= inv
        out[..., i] = np.clip(pm, 0, 255)
    out[..., 3] = np.clip(a, 0, 1) * 255
    return out


# ── the falling star ──────────────────────────────────────────────────
def falling_star(fx, m, wx, wy, trail):
    """The shooting star at progress m (0..1), head at screen (wx, wy); `trail` = the points it just
    passed through (screen pixels, head first), so the tail follows its curve. It ignites, brightens,
    then blinks: one sharp burst, and it's gone."""
    ctx = cairo.Context(fx.msurf)
    ctx.set_operator(cairo.OPERATOR_CLEAR)
    ctx.paint()
    ctx.set_operator(cairo.OPERATOR_OVER)
    hx0, hy0 = fx.mhead
    pts = [(px - wx + hx0, py - wy + hy0) for px, py in trail]
    alive = m <= 1.0
    life = smooth(m / 0.25) * (0.75 + 0.35 * m) if alive else 0.0         # ignites, burns brighter as it falls
    blink = math.exp(-((m - 0.96) / 0.03) ** 2)                            # the final blink
    life *= 1 - smooth((m - 0.975) / 0.025)                                  # ...and gone
    size = min(fx.W, fx.H) / 1200

    def rgba(r, g, b, a):  # cairo writes BGRA: hand it colours swapped so memory reads RGBA
        return b, g, r, a

    def ribbon(width, stops):
        """A tapering band along the curve, head first."""
        n = len(pts)
        if n < 2 or math.dist(pts[0], pts[-1]) < 1:
            return
        left, right = [], []
        for i, (px, py) in enumerate(pts):
            ax, ay = pts[max(0, i - 1)]
            bx, by = pts[min(n - 1, i + 1)]
            tx, ty = bx - ax, by - ay
            ln = math.hypot(tx, ty) or 1
            nx, ny = -ty / ln, tx / ln
            w = width * (1 - i / (n - 1)) ** 0.9
            left.append((px + nx * w, py + ny * w))
            right.append((px - nx * w, py - ny * w))
        ctx.new_path()
        ctx.move_to(*left[0])
        for q in left[1:] + right[::-1]:
            ctx.line_to(*q)
        ctx.close_path()
        grad = cairo.LinearGradient(pts[0][0], pts[0][1], pts[-1][0], pts[-1][1])
        for off, (r, g, b, a) in stops:
            grad.add_color_stop_rgba(off, *rgba(r, g, b, a))
        ctx.set_source(grad)
        ctx.fill()

    if life > 0.01:
        ribbon(12 * size, [(0, (0.55, 0.7, 1.0, 0.3 * life)), (0.5, (0.42, 0.5, 1.0, 0.1 * life)),
                           (1, (0.3, 0.3, 0.8, 0))])                                    # outer glow
        ribbon(3.6 * size, [(0, (1, 1, 1, 0.95 * life)), (0.25, (0.85, 0.92, 1, 0.65 * life)),
                            (0.7, (0.6, 0.72, 1, 0.18 * life)), (1, (0.5, 0.6, 1, 0))])  # hot core

    for sx, sy, _, _, age, span_ in fx.sparks:  # sparks: white, then gold, then embers
        u = age / span_
        x, y = sx - wx + hx0, sy - wy + hy0
        r, g, b = (1, 1, 1) if u < 0.2 else (1, 0.82, 0.5) if u < 0.55 else (1, 0.5, 0.3)
        ctx.new_path()
        ctx.arc(x, y, (1.6 - u) * size, 0, math.tau)
        ctx.set_source_rgba(*rgba(r, g, b, (1 - u) ** 1.4 * 0.85))
        ctx.fill()

    head = max(life, blink * 1.2)
    if head > 0.01:
        R = 26 * size * (1 + 1.4 * blink)  # the head: white-hot core, cold corona; swells in the blink
        grad = cairo.RadialGradient(hx0, hy0, 0, hx0, hy0, R)
        for off, c in ((0, (1, 1, 1, min(1, head))), (0.07, (1, 1, 1, 0.95 * min(1, head))),
                       (0.18, (0.8, 0.88, 1, 0.5 * head)), (0.35, (0.62, 0.75, 1, 0.2 * head)),
                       (0.55, (0.5, 0.62, 1, 0.07 * head)), (0.78, (0.45, 0.55, 1, 0.018 * head)),
                       (1, (0.4, 0.5, 1, 0))):
            grad.add_color_stop_rgba(off, *rgba(*c))
        ctx.new_path()
        ctx.arc(hx0, hy0, R, 0, math.tau)
        ctx.set_source(grad)
        ctx.fill()
        spike = (12 + 70 * blink) * size * min(1.0, head)  # star-glints, flashing out in the blink
        ctx.set_line_width((1.1 + 0.8 * blink) * size)
        for q in range(4):
            a = q * math.pi / 2 + math.pi / 4
            ex, ey = hx0 + math.cos(a) * spike, hy0 + math.sin(a) * spike
            grad = cairo.LinearGradient(hx0, hy0, ex, ey)
            grad.add_color_stop_rgba(0, *rgba(1, 1, 1, 0.9 * min(1, head)))
            grad.add_color_stop_rgba(1, *rgba(0.7, 0.8, 1, 0))
            ctx.new_path()
            ctx.move_to(hx0, hy0)
            ctx.line_to(ex, ey)
            ctx.set_source(grad)
            ctx.stroke()

    fx.msurf.flush()  # straight alpha for kitty (cairo's is premultiplied)
    return hx.straight(np.ndarray((fx.mh, fx.mw, 4), np.uint8, fx.msurf.get_data()))


# ── each frame ───────────────────────────────────────────────────────
def background(fx, key, *args, every=1 / 30):
    """Render sprite `key` = JOBS[key](fx, *args) in its render process (or, without those, on a
    worker thread), at most `every` seconds apart. The newest finished picture is shown; the 60 fps
    loop never waits for it."""
    every /= getattr(fx, "fps_scale", 1.0)
    w = getattr(fx, "workers", None)
    if w is not None and w.ok:
        got = w.result(key)
        if got is not None:
            fx.sprite(key, got[1])
            setattr(fx, f"{key}_t", got[0])
        if fx.t - fx.jobs_last.get(key, -1.0) >= every * 0.8 and w.submit(key, *args):  # (frame jitter)
            fx.jobs_last[key] = fx.t
        return
    job, last = fx.jobs.get(key, (None, -1.0))
    if job is not None and job.done():
        try:
            fx.sprite(key, job.result())
            setattr(fx, f"{key}_t", fx.jobs_t.get(key, fx.t))
        except Exception:
            pass  # a bad frame is skipped, never fatal to the intro
        job = None
    if job is None and fx.t - last >= every:
        job, last = fx.pool.submit(JOBS[key], fx, *args), fx.t
        fx.jobs_t[key] = args[0] if args else fx.t
    fx.jobs[key] = (job, last)


def render_conjuring(fx, t):
    fx.cj.clear()
    draw_conjuring(fx, t, fx.cj, fx.Nc / 2, fx.Nc / 2)
    return fx.cj.to_rgba()


JOBS = {"sigil": sigil, "cj": render_conjuring, "conj": forming_moon, "wave": wave, "ring": ring}  # what background() can draw


def k_cv(fx):
    """Screen pixels -> sky-canvas pixels."""
    return fx.cv.w / fx.W


def sky_angle(t):
    """How far the heavens have turned: still until the star falls, then gathering speed."""
    turn = max(0.0, t - T_TURN)
    return 0.15 * turn * turn / (turn + 1.5)

def draw(fx):
    t, W, H, cv = fx.t, fx.W, fx.H, fx.cv
    fx.scr.clear()
    fx.frame_n += 1
    fx.place("night", 0, 0, -10, cells=(fx.w, fx.h))

    if fx.frame_n % 3 == 0:  # the sky, 20 fps: three layers, added together each frame
        turn = max(0.0, t - T_TURN)
        trail = 0.935 * smooth(turn / 1.2)
        acc = fx.acc  # 1. the stars: a long exposure once the heavens turn
        if trail > 0:
            acc.rgb *= trail
        else:
            acc.rgb[:] = 0
        dawn = smooth(t / 2.6)  # the night fades in: the stars brighten together, each kindling at its own pace
        kin = np.clip((t - fx.kindle) / 1.4, 0, 1) ** 1.5 * dawn
        tw = 0.75 + 0.25 * np.sin(t * 2.2 + fx.sph) * (1 - smooth(turn))  # twinkle until they move
        bright = fx.sb * kin * tw
        px, py = fx.pole
        if trail > 0:  # enough sub-steps that the outermost stars move under ~1.5 px per step: no dashes
            moved = (sky_angle(t) - sky_angle(t - 3 / 60)) * float(fx.sr.max())
            n = int(min(6, max(2, math.ceil(moved / 1.5))))
            steps = [i / n for i in range(n)]
        else:
            steps = [0.0]
        a = np.concatenate([fx.sa + sky_angle(t - back * 3 / 60) for back in steps])  # every sub-step in one pass
        acc.splat(px + np.cos(a) * np.tile(fx.sr, len(steps)), py + np.sin(a) * np.tile(fx.sr, len(steps)),
                  np.tile(fx.scol, (len(steps), 1)), np.tile(bright * (1.3 / len(steps) if trail > 0 else 1.0), len(steps)))
        for pts, start in fx.consts:  # the stars of fate join hands, then let go when the sky turns
            k = span(t, start, start + 1.1)
            fade = 1 - smooth((t - T_TURN) / 0.8)
            if k <= 0 or fade <= 0:
                continue
            drawn = k * (len(pts) - 1)
            for i in range(int(math.ceil(drawn))):
                (x0, y0), (x1, y1) = pts[i], pts[i + 1]
                f = min(1.0, drawn - i)
                acc.line(x0, y0, x0 + (x1 - x0) * f, y0 + (y1 - y0) * f, (235, 225, 200), 0.8, 0.22 * fade)
            for x, y in pts[:int(drawn) + 1]:
                acc.glow(x, y, 1.3, (255, 240, 210), 0.5 * fade)

        if fx.train_live:  # 2. the shooting star's train, and the spark where it burst: they fade on their own
            fx.train.rgb *= 0.88
        if fx.exit is not None:
            ex, ey, et = fx.exit
            flash = span(t, et - 0.03, et + 0.05) * (1 - span(t, et + 0.05, et + 0.45))
            if flash > 0:
                fx.train.glow(ex * k_cv(fx), ey * k_cv(fx), cv.h * 0.012, (215, 228, 255), 0.25 * flash)
            if t > et + 1.5 and fx.train_live:
                fx.train.rgb[:] = 0
                fx.train_live = False

        cv.rgb[:] = acc.rgb  # the sky picture: stars + the meteor's train
        if fx.train_live:
            cv.rgb += fx.train.rgb
    else:
        cv.unchanged = True
    if fx.sigil_ok and t > T_SIGIL:  # the sigil, rendered off the loop. Held still while the moon is born:
        still = HOLD0 + 0.05 <= t < HOLD1 and getattr(fx, "sigil_t", 0.0) >= HOLD0  # nothing new to send
        if not still:  # 20 a second once the conjuring's own layers are busy (its motion is sub-pixel by then)
            background(fx, "sigil", t, every=1 / 20 if T_GATHER <= t < HOLD1 + EASE else 1 / 30)
    if fx.sigil_ok and RING0 <= t and getattr(fx, "sigil_t", 0.0) < RING1:  # the closing ring, until the sigil has it
        background(fx, "ring", t)
        if "ring" in fx._sizes:
            o = ring_offset(fx)
            fx.place("ring", fx.sig_at[0] + o, fx.sig_at[1] + o, 2)
    if fx.sigil_ok and T_BORN <= t <= WAVE_END:  # the birth's shockwave: its own small layer
        background(fx, "wave", t)
        if "wave" in fx._sizes:
            x0, cols, _ = wave_box(fx, getattr(fx, "wave_t", t))
            fx.place("wave", fx.sig_at[0] + x0, fx.sig_at[1] + x0, 3, cells=(cols, None))
    f = span(t, T_BORN - 0.04, T_BORN + 0.04) * (1 - span(t, T_BORN + 0.04, T_BORN + 0.7))
    if f > 0 and fx.sigil_ok:
        fx.place("streak", fx.sig_at[0] + fx.streak_at[0], fx.sig_at[1] + fx.streak_at[1], 3, alpha=f)

    m = (t - T_FALL) / FLIGHT  # a shooting star: it arcs down, flares, blinks out mid-sky
    if 0 <= m <= 1.8 and fx.msurf is not None:
        k = min(m, 1.0) ** 1.15
        x, y = arc_at(k, W, H)
        if fx.mprev is not None and m <= 1.0:  # shed sparks (and its train) while it burns
            px_, py_ = fx.mprev
            vx, vy = (x - px_) / max(fx.dt, 1e-3), (y - py_) / max(fx.dt, 1e-3)
            for _ in range(int(2 + 7 * m)):
                f = np.random.uniform(0, 1)
                fx.sparks.append([x - (x - px_) * f, y - (y - py_) * f,
                                  vx * np.random.uniform(0.1, 0.3) + np.random.normal(0, 50),
                                  vy * np.random.uniform(0.1, 0.3) + np.random.normal(0, 50) + 30,
                                  0.0, np.random.uniform(0.25, 0.6)])
            kk = k_cv(fx)
            fx.train.line(px_ * kk, py_ * kk, x * kk, y * kk, (120, 140, 235), 2.0, 0.13 * smooth(m / 0.3))
            fx.train_live = True
        if fx.exit is None and m >= 0.97:  # where it burst: a brief flash in the sky
            fx.exit = (x, y, t)
        fx.mprev = (x, y)
        for sp in fx.sparks:
            sp[4] += fx.dt
            sp[0] += sp[2] * fx.dt
            sp[1] += sp[3] * fx.dt
            sp[3] += 120 * fx.dt
        fx.sparks = [sp for sp in fx.sparks if sp[4] < sp[5]]
        if m <= 1.0 or fx.sparks:
            if fx.frame_n % 3 != 0:  # redrawn on the frames the sky doesn't use
                tail = fx.mL * smooth(m / 0.35) * (1 - smooth((m - 0.95) / 0.12))  # it shrinks to nothing as it dies
                span_k = tail / fx.arc_len
                trail = [arc_at(max(0.0, k - span_k * q / 23), W, H) for q in range(24)]
                fx.sprite("meteor", falling_star(fx, m, x, y, trail))
            if "meteor" in fx._sizes:
                fx.place("meteor", x - fx.mhead[0], y - fx.mhead[1], 1)

    if T_GATHER <= t <= T_BORN + GROW + 0.8:  # 3. the conjuring: full resolution, redrawn from nothing each time
        background(fx, "cj", t, every=1 / 24)  # only soft mist, ripples and the core now
        if "cj" in fx._sizes:
            fx.place("cj", fx.cj_at[0], fx.cj_at[1], 1, cells=(fx.cj_cols, None))
        place_stars(fx, t)

    S = fx.moon_size  # the Dark Moon swells out of the gathered starlight
    if t > T_BORN - 0.1:  # the moon forms in place, at full size: its outline first, then its surface
        pf = smooth(span(t, T_BORN + 0.15, T_BORN + GROW))
        if not fx.conj_done:
            if pf >= 1:  # whole: its last frame stays up as the moon
                fx.sprite("conj", fx.conj_final)
                fx.conj_done = True
            else:
                background(fx, "conj", t, pf)
        if "conj" in fx._sizes:
            n = fx._sizes["conj"][0]
            fx.place("conj", fx.ccx - n / 2, fx.ccy - n / 2, 4)  # above the sigil: the moon occludes it
    flare = span(t, T_OUT - 1.0, T_OUT - 0.3) * (1 - span(t, T_OUT - 0.3, T_OUT + 0.6))  # a last cold flare
    if flare > 0 and t > T_BORN + GROW:
        fx.place("flare", fx.ccx - S / 2, fx.ccy - S / 2, 5, alpha=smooth(flare))
    if "sigil" in fx._sizes:
        fx.place("sigil", fx.sig_at[0], fx.sig_at[1], 2)  # behind the moon

    fx.place("title", fx.title_at[0], fx.title_at[1], 5, alpha=smooth((t - T_TITLE) / 1.2))
    fx.place("sub", fx.sub_at[0], fx.sub_at[1], 5, alpha=smooth((t - T_TITLE - 0.7) / 1.0))
    neb = smooth(t / 2.6) * (1 - 0.8 * smooth((t - T_TURN) / 1.8))  # fades in with the stars; dims as they turn
    fx.place("nebula", 0, 0, -9, alpha=neb, cells=(fx.w, fx.h))
    veil = max(1 - smooth(t / 0.9), smooth((t - (T_OUT - 0.6)) / 1.2))  # one fade over everything at once
    fx.place("veil", 0, 0, 50, alpha=veil, cells=(fx.w, fx.h))
