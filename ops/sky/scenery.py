"""Render two original seascapes for the site's masthead. Run with numpy and Pillow."""

import json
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
# Cylindrical view from Nanbara, same degrees-to-pixels scale on both axes.
# Ground profile derived from GSI DEM1A. See README for provenance.
terrain = json.loads(Path(__file__).with_name("kojima.json").read_text())
pixels_per_degree = 26.0


def screen_x(az):
    return 1780.0 + (az - 280.0) * pixels_per_degree


# A fixed spring evening, independent of the date selected on the forecast.
sun_x = screen_x(276.52) / W
sun_y = (coast - 3.40 * pixels_per_degree) / H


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
    sx, sy = sun_x, sun_y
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
    add(a, [46, 38, 26], np.exp(-r * 9))
    # Soft golden glow, brightest at the solar disc.
    a = mix(a, [255, 217, 133], np.exp(-r * 14))
    add(a, [30, 23, 52], np.exp(-r * 49))
    a = mix(
        a, [255, 255, 247], np.clip((0.266 * pixels_per_degree + 0.5 - r * H), 0, 1)
    )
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
    patch = np.exp(-(((u - sun_x + 0.0035 * surf) / (0.014 + 0.055 * t)) ** 2))
    if day:
        add(sea, [160, 76, 5], np.exp(-(((u - sun_x) / 0.13) ** 2)) * light)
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

    # Jagged detail is restricted to foreground lava, never the island.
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

    # Project the island and low offshore rocks. Keep the sea between them.
    # The front slope is a stylized, clipped view of the first 6.1 km.
    base = coast
    for feature in ("rocks", "ridge"):
        angles, heights = np.asarray(terrain[feature]).T
        columns = screen_x(angles)
        left, right = int(np.floor(columns[0])), int(np.ceil(columns[-1]))
        xx = np.arange(left, right + 1)
        top = np.interp(xx, columns, heights, left=0, right=0) * pixels_per_degree
        front_az, front_h = np.asarray(terrain["near"]).T
        shoulder = np.interp(xx, screen_x(front_az), front_h, left=0, right=0)
        shoulder = np.minimum(shoulder * pixels_per_degree, top)
        # Different tones for distance. Only the interior colour varies.
        for i, px in enumerate(xx):
            high = base - int(np.round(top[i]))
            if high >= base:
                continue
            d.line((px, high, px, base - 1), fill=(46, 43, 69) if day else (17, 34, 64))
            if shoulder[i] > 0.5:
                d.line(
                    (px, base - int(np.round(shoulder[i])), px, base - 1),
                    fill=(34, 33, 57) if day else (11, 25, 49),
                )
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
    # Low ledges of the Nanbara lava shore, with water up to both capes.
    shape(
        [
            (0, 663),
            (423, 671),
            (681, 702),
            (786, 702),
            (812, 737),
            (943, 744),
            (1078, 800),
        ],
        3,
        (17, 25, 43) if day else (7, 21, 38),
    )
    shape(
        [
            (1644, 800),
            (1813, 773),
            (1910, 777),
            (1930, 755),
            (1988, 754),
            (2120, 708),
            (2186, 710),
            (2200, 690),
            (2268, 688),
            (2284, 648),
            (2349, 641),
            (2454, 647),
            (2513, 633),
            (W, 637),
        ],
        3,
        (21, 25, 44) if day else (7, 21, 38),
    )
    shape(
        [
            (1886, 800),
            (2020, 770),
            (2099, 748),
            (2190, 754),
            (2240, 721),
            (2307, 722),
            (2440, 690),
            (2467, 662),
            (W, 666),
        ],
        5,
        (9, 16, 32) if day else (4, 13, 26),
    )
    return np.asarray(im, dtype="f").copy()


for day, sky in [(False, night), (True, sunset)]:
    a = shore(image(ocean(sky(), day)), day)
    a += rng.normal(0, 1.6, (H, W, 1))
    path = Path("web") / ("sunset.webp" if day else "stars.webp")
    image(a).save(path, quality=91, method=5)
    print(path)
