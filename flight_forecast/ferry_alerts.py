"""Supplementary offshore forecasts, separate from the 5 positions used to score arrivals."""

from math import isfinite

REFERENCE = {3: "大島", 4: "新島", 15: "新島", 16: "大島"}
ORIGINAL = {5: "三宅島", 6: "御蔵島", 9: "八丈島", 13: "御蔵島", 14: "三宅島"}
HOURS = tuple(sorted(ORIGINAL | REFERENCE))
PAIRS = ((3, 16), (4, 15), (5, 14), (6, 13))
CAUTION = 3.0
WARNING = 4.0
RISE = 1.5
LABELS = {"high": "高波注意", "severe": "高波警戒", "rise": "復路急変"}


def yaene_advisory(points):
    """Use only the 09:00 Hachijojima wave forecast, not the route maximum."""
    hachijo = next((p for p in points if p["hr"] == 9), None)
    if not hachijo or hachijo["ec_hs"] < 2.5:
        return None
    direction = hachijo.get("ec_d")
    if direction is None or not 0 <= direction <= 360:
        return None
    # The wave direction is measured from north. Both 0 and 360 mean north.
    direction %= 360
    if direction >= 90:
        return None
    return {"height": hachijo["ec_hs"], "direction": direction}


def analyze(points):
    """Compare millimetres as integers to include exact thresholds."""
    if tuple(p["hr"] for p in points) != HOURS:
        raise ValueError("Expected one forecast for each of the nine passages")
    if not all(isfinite(p["ec_hs"]) and 0 <= p["ec_hs"] <= 40 for p in points):
        raise ValueError("Missing or invalid wave height")
    mm = {p["hr"]: round(1000 * p["ec_hs"]) for p in points}

    def maximum(hours):
        return max(mm[h] for h in hours) / 1000

    north, south = maximum(REFERENCE), maximum(ORIGINAL)
    peak = max(north, south)
    high = (
        "severe"
        if north >= WARNING
        else "high"
        if min(north, south) >= CAUTION
        else None
    )
    diffs = {b: (mm[b] - mm[a]) / 1000 for a, b in PAIRS}
    changed = sorted(
        ((a, b) for a, b in PAIRS if diffs[b] >= RISE), key=lambda pair: -diffs[pair[1]]
    )
    change_hr = max(diffs, key=diffs.get)
    alerts = ([high] if high else []) + (["rise"] if changed else [])

    def describe(key, hours=HOURS):
        return "・".join(
            f"{p['island']}沖{p['hr']}時"
            for p in points
            if p["hr"] in hours and mm[p["hr"]] == round(key * 1000)
        )

    return {
        "north": north,
        "south": south,
        "max": peak,
        "peak_label": describe(peak),
        "north_label": describe(north, REFERENCE),
        "south_label": describe(south, ORIGINAL),
        "out": maximum(HOURS[:5]),
        "back": maximum(HOURS[5:]),
        "high": high,
        "alerts": alerts,
        "max_delta": diffs[change_hr],
        "rise_island": (ORIGINAL | REFERENCE)[change_hr],
        "rise_rows": [
            {
                "island": (ORIGINAL | REFERENCE)[b],
                "out": a,
                "back": b,
                "before": mm[a] / 1000,
                "after": mm[b] / 1000,
                "delta": diffs[b],
            }
            for a, b in changed
        ],
    }


def past_example():
    """2026-12-19 departure, lead 0 (oshima/features.csv and return-test/weather.csv)."""
    waves = (1.20, 1.44, 1.42, 1.44, 1.60, 2.84, 3.52, 4.20, 3.08)
    return analyze(
        [
            {"hr": h, "ec_hs": value, "island": (ORIGINAL | REFERENCE)[h]}
            for h, value in zip(HOURS, waves, strict=True)
        ]
    )
