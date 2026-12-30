"""Render two original seascapes for the site's masthead. Run with numpy and Pillow."""

import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

W, H = 2560, 800
rng = np.random.default_rng(31)
random.seed(118)
y, x = np.mgrid[0:H, 0:W].astype("f")
u, v = x / W, y / H
coast = int(H * 0.748)


def noise(nx, ny):
    grid = rng.standard_normal((ny, nx), dtype="f")
    return np.array(Image.fromarray(grid).resize((W, H), Image.Resampling.BICUBIC))


def fbm(nx, ny, octaves, f=0.6):
    return sum(f**i * noise(nx << i, ny << i) for i in range(octaves))


def mix(a, b, t):
    t = np.clip(t, 0, 1)[..., None]
    return a * (1 - t) + np.array(b, dtype="f") * t


def ramp(points):
    t, c = zip(*points)
    return np.stack([np.interp(v, t, row) for row in zip(*c)], axis=2).astype("f")


def add(a, c, w):
    a += np.array(c, dtype="f") * w[..., None]


def spot(a, x0, y0, r, c):
    cx, cy = int(x0), int(y0)
    sl = np.s_[max(0, cy - 3 * r) : cy + 3 * r, max(0, cx - 3 * r) : cx + 3 * r]
    add(a[sl], c, np.exp(-((x[sl] - x0) ** 2 + (y[sl] - y0) ** 2) / r**2))


def image(a):
    return Image.fromarray(np.clip(a, 0, 255).astype("uint8"))


def meteor(canvas, x0, y0, n):
    for i in range(n):
        spot(
            canvas,
            x0 + i,
            y0 - i * 0.54,
            2,
            np.array([46, 57, 70]) * (1 - i / n) ** 1.9,
        )
    spot(canvas, x0, y0, 3, [130, 176, 190])
    spot(canvas, x0, y0, 14, [25, 43, 60])


def night():
    a = ramp(
        [
            (0, (6, 14, 39)),
            (0.4, (17, 44, 88)),
            (0.67, (33, 111, 159)),
            (0.75, (135, 144, 192)),
        ]
    )
    n = fbm(9, 9, 7, 0.76)
    dust = fbm(17, 9, 7, 0.78)
    center = u - 0.836 + v * 0.31 + 0.008 * noise(6, 5)
    haze = np.exp(-(((center + 0.015 * n) / 0.087) ** 2))
    ll = np.maximum(0.05, 0.8 + 0.2 * n + 0.1 * dust)
    add(a, [37, 17, 71], np.exp(-(((center - 0.03) / 0.21) ** 2)) * ll)
    add(a, [65, 77, 78], haze * ll**1.55)
    add(
        a,
        [11, 31, 66],
        np.exp(-(((u - 0.51) / 0.22) ** 2)) * np.exp(-(((v - 0.48) / 0.26) ** 2)),
    )
    add(
        a, [120, 82, 84], np.exp(-(((v - 0.72) / 0.07) ** 2) - ((u - 0.72) / 0.19) ** 2)
    )
    add(a, [104, 125, 114], np.maximum(0, noise(W, H) - 1.36) * haze * ll)
    add(a, [12, 26, 27], np.exp(-(((center - 0.023 + 0.015 * n) / 0.03) ** 2)) * ll)
    a = mix(
        a,
        [15, 22, 57],
        0.34 * np.exp(-(((center - 0.006 * dust + 0.013 * n) / 0.021) ** 2)),
    )
    stars = [(200, 220, 255), (139, 213, 255), (255, 244, 201), (172, 205, 255)]
    for i in range(8200):
        xi = random.randint(1, W - 2)
        yi = random.randint(1, coast - 1)
        if random.random() < 0.32 * (v[yi, xi] + 0.1):
            continue
        c = (
            np.asarray(random.choice(stars))
            * (0.16 + random.random() ** 3 * 0.78)
            * (1 - 0.8 * v[yi, xi] ** 4)
        )
        a[yi, xi, :] += c
        if i < 1500:
            spot(a, xi, yi, 1, c * 0.84)
        if i < 138:
            spot(a, xi, yi, 2, c)
            spot(a, xi, yi, 8, c * 0.23)
    for xi, yi in [
        (1832, 187),
        (1687, 400),
        (1378, 154),
        (2120, 67),
        (2201, 327),
        (1208, 328),
    ]:
        spot(a, xi, yi, 12, [36, 52, 108])
        spot(a, xi, yi, 3, [185, 190, 250])
        for d in range(1, 10):
            glow = np.array([147, 174, 210]) * (1 - d / 10) ** 2
            a[yi, xi - d] += glow
            a[yi, xi + d] += glow
            a[yi - d, xi] += glow
            a[yi + d, xi] += glow
    meteor(a, 1448, 293, 196)
    meteor(a, 2084, 217, 107)
    meteor(a, 1731, 122, 62)
    add(
        a,
        [70, 59, 69],
        np.clip((fbm(8, 75, 4) - 0.6) * 0.25, 0, 0.75)
        * np.exp(-(((v - 0.695) / 0.035) ** 2)),
    )
    return a


def sunset():
    a = ramp(
        [
            (0, (31, 48, 92)),
            (0.23, (103, 91, 147)),
            (0.44, (212, 121, 144)),
            (0.62, (255, 165, 96)),
            (0.75, (252, 133, 66)),
        ]
    )
    sx, sy = 0.66, 0.637
    r = np.hypot((u - sx) * W / H, (v - sy))
    add(a, [42, 36, 31], np.exp(-(((u - sx) / 0.28) ** 2) - ((v - sy) / 0.32) ** 2))
    add(a, [59, 39, 19], np.exp(-r * 5))
    cloud = fbm(5, 19, 6, 0.58)
    cloud += fbm(5, 5, 4, 0.46) * 0.55
    h = np.clip((0.68 - v) * 2, 0, 1)
    for j in range(3):
        n = cloud + 0.12 * noise(22, 150)
        if j == 1:
            n = fbm(12, 62, 5, 0.59) * 0.8 + 0.2
        if j == 2:
            n = fbm(6, 82, 5, 0.51)
        offset = (86 * (u - 0.75) ** 2 - 43 * (u - 0.56) + 18 * noise(4, 5)).astype("i")
        p = n[np.clip(y.astype("i") + offset, 0, H - 1), x.astype("i")]
        rim = np.roll(p, 4, axis=0) - p
        if j == 0:
            f = np.clip((p - 0.15) * 1.25, 0, 1) * np.clip((0.68 - v) * 2.8, 0, 0.95)
            ink = mix([245, 101, 104], [45, 46, 92], h * 0.94)
            ink = mix(ink, [255, 149, 120], rim * 0.9 + h * 0.02)
        elif j == 1:
            f = np.clip((p - 0.5) * 0.76, 0, 0.85) * np.exp(-(((v - 0.48) / 0.16) ** 2))
            ink = mix([197, 82, 104], [255, 186, 117], rim * 1.44)
        else:
            f = np.clip((p - 0.2) * 1.15, 0, 0.86) * np.exp(
                -(((v - 0.72) / 0.036) ** 2)
            )
            ink = mix([153, 67, 98], [246, 108, 72], rim * 1.75)
        a = mix(a, ink, f)
    add(a, [63, 68, 93], np.exp(-r * 9))
    add(a, [90, 83, 94], np.exp(-r * 16))
    a = mix(a, [255, 252, 218], np.clip((0.048 - r) * W, 0, 1))
    return a


def ocean(a, day):
    t = np.maximum(0, (y - coast) / (H - coast))
    sea = mix(
        [176, 100, 106] if day else [37, 83, 126],
        [12, 21, 39] if day else [4, 12, 28],
        np.sqrt(t),
    )
    surf = fbm(98, 420, 3, 0.7)
    ripple = surf * 0.53 + noise(17, 430) * 0.35
    light = np.maximum(0, 1 - t) ** 2
    add(sea, [69, 46, 52] if day else [29, 52, 80], (0.33 + ripple * 0.72) * light)
    patch = np.exp(-(((u - 0.66 + 0.0035 * surf) / (0.014 + 0.055 * t)) ** 2))
    if day:
        add(sea, [160, 76, 5], np.exp(-(((u - 0.66) / 0.13) ** 2)) * light)
        add(
            sea,
            [249, 169, 81],
            patch * (0.68 + 0.31 * ripple + surf * 0.39) * np.maximum(0, 1 - t),
        )
    else:
        add(
            sea,
            [51, 47, 86],
            np.exp(-(((u - 0.61) / 0.12) ** 2)) * light * (1 + 0.55 * surf),
        )
        add(sea, [54, 73, 105], patch * light * np.maximum(0, ripple))
    a[coast:] = sea[coast:]
    return a


def shore(im, day):
    d = ImageDraw.Draw(im)

    # The asymmetric volcanic profile of Hachijo-kojima seen from the coast.
    def shape(nodes, jitter, fill):
        xs, ys = zip(*nodes)
        xx = np.arange(xs[0], xs[-1] + 1)
        yy = np.interp(xx, xs, ys)
        for step, m in [(61, 1.1), (14, 1), (5, 0.6), (2, 0.38)]:
            base = np.arange(xs[0], xs[-1] + step + 1, step)
            yy += np.interp(xx, base, rng.normal(0, m * jitter, len(base)))
        d.polygon(
            [(int(i), int(j)) for i, j in zip(xx, yy)]
            + [(int(xx[-1]), H), (int(xx[0]), H)],
            fill=fill,
        )

    # Island and far shore
    base = coast + 4
    verts = [
        (1782, base),
        (1817, base - 10),
        (1843, base - 17),
        (1873, base - 43),
        (1901, base - 59),
        (1948, base - 112),
        (1962, base - 115),
        (1975, base - 126),
        (2002, base - 119),
        (2078, base - 63),
        (2120, base - 50),
        (2164, base - 24),
        (2216, base - 11),
        (2228, base - 4),
        (2249, base),
    ]
    water = im.crop((0, base + 1, W, H))
    shape(verts, 2, (39, 39, 67) if day else (17, 34, 66))
    shape(
        [
            (1877, base),
            (1920, base - 31),
            (1960, base - 68),
            (2025, base - 88),
            (2075, base - 45),
            (2100, base - 46),
            (2188, base - 11),
            (2249, base),
        ],
        2,
        (30, 32, 56) if day else (11, 26, 52),
    )
    im.paste(water, (0, base + 1))
    for i in range(1120):
        px = random.randint(0, W)
        py = random.randint(base + 2, H)
        m = (py - base) / (H - base)
        color = (
            random.choice([(30, 34, 62), (57, 44, 67), (94, 75, 90)])
            if day
            else random.choice([(5, 21, 46), (14, 32, 53), (39, 63, 100)])
        )
        d.line(
            [px, py, px + int(random.uniform(1, 16) * (1 + m)), py],
            fill=color,
            width=1 + int(2 * m),
        )
    shape(
        [
            (1808, 800),
            (1916, 757),
            (2099, 696),
            (2171, 660),
            (2256, 640),
            (2321, 614),
            (2495, 557),
            (W, 541),
        ],
        4,
        (17, 25, 43) if day else (7, 21, 38),
    )
    shape(
        [
            (1514, 800),
            (1654, 751),
            (1750, 765),
            (1920, 718),
            (2008, 726),
            (2112, 681),
            (2208, 699),
            (2429, 616),
            (W, 613),
        ],
        7,
        (8, 15, 31) if day else (4, 13, 26),
    )
    shape(
        [(0, 490), (460, 521), (694, 616), (850, 631), (1232, 742), (1415, 800)],
        7,
        (7, 15, 31),
    )
    return np.asarray(im, dtype="f").copy()


for day, sky in [(False, night), (True, sunset)]:
    a = shore(image(ocean(sky(), day)), day)
    for px in (988, 1298, 1304, 1436, 1526, 1557, 1765, 2291, 2300, 2365):
        if not day:
            spot(a, px, coast, 2, [245, 188, 116])
            spot(a, px, coast, 8, [54, 27, 10])
    a += rng.normal(0, 1.6, (H, W, 1))
    path = Path("web") / ("sunset.webp" if day else "stars.webp")
    image(a).save(path, quality=91, method=5)
    print(path)
