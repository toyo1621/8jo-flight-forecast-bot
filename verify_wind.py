"""Paired wind trials. Read existing snapshots, emit aggregate results only.

Fixed specification for ANA1891/1893/1895. No production changes, row exports,
training on the recent period, private airport-wind inputs or score clipping at 75.
"""

import json
from collections import defaultdict
from math import radians, sin
from random import Random
from statistics import fmean
from unittest.mock import patch

import verify_gust_ratio as prior
from flight_forecast import app_config as cfg
from flight_forecast import forecast_evaluation as fe
from flight_forecast import risk_evaluation as risk

# OurAirports runways.csv RJTH le_heading_degT. Absolute crosswind is identical
# for the reciprocal runway. The true forecast bearing is a proxy for gust direction.
AXIS = 69.6
PRIMARY = ("gap", "cross", "other", "small")
# Additional prespecified, implementable candidates. Choose using early data only.
POOL = (
    *PRIMARY,
    "mid",
    "graded",
    "clear",
    "combo",
    "both_low",
    "south_soft",
    "south_more",
)
CHECKS = (
    "half",
    "gap_more",
    "cross_more",
    "cross_v",
    "axis_minus5",
    "axis_plus5",
    "ne_soft",
    "ne_more",
    "severe_more",
)
MODELS = ("current", *POOL, *CHECKS)
MATCH = ("gap", "cross", "other", "combo", "both_low", "clear")
NBOOT = 10000


def xwind(speed, direction, axis=AXIS):
    return speed * abs(sin(radians(direction - axis)))


def replay(row):
    result = prior.replay(row)
    if result is None:
        return None
    payload = risk._object(row["weather_json"])
    weather = risk._object(payload.get("weather", payload))
    factors, groups = risk._terms(weather)
    v, g, d = (weather[k] for k in ("wind_speed", "wind_gusts", "wind_direction"))
    eligible = result["zone"] != "guard"
    gap = g - v
    cross = xwind(g, d)
    other = not (120 <= d <= 240 or 30 <= d <= 60)
    light = g < 15
    dry = not set(risk.WET).intersection(groups)
    # k = fraction of the original gust penalty, before coexisting penalties.
    k = {
        "gap": 0.5 if gap < 7.5 else 1,
        "cross": 0.5 if cross < 10 else 1,
        "other": 0.5 if other else 1,
        "small": 0.5 if light else 1,
        "mid": 1 if light else 0.5,
        "graded": 0.5 if light else 2 / 3,
        "clear": 0.5 if dry and other and light else 1,
        # Combined rule: ease light gusts if either check passes, moderate
        # gusts only if both pass. Keep southern and NE sectors unchanged.
        "combo": 0.5
        if other
        and ((gap < 7.5 and cross < 10) or (light and (gap < 7.5 or cross < 10)))
        else 1,
        "both_low": 0.5 if other and gap < 7.5 and cross < 10 else 1,
        "half": 0.5,
        "gap_more": 1.25 if gap >= 10 else 1,
        "cross_more": 1.25 if cross >= 15 else 1,
        "cross_v": 0.5 if xwind(v, d) < 5 else 1,
        "axis_minus5": 0.5 if xwind(g, d, AXIS - 5) < 10 else 1,
        "axis_plus5": 0.5 if xwind(g, d, AXIS + 5) < 10 else 1,
    }
    current = result["scores"]["current"]
    scores = {"current": current}
    for name, weight in k.items():
        scores[name] = result["unit"](weight) if eligible else current
    assert scores["half"] == result["scores"]["half"]

    # Direction-only checks change the direction term itself; keep visibility
    # and the ordinary wind term fixed, including the minimum/half overlap rule.
    detail = risk._object(row["factor_breakdown_json"])
    base = detail["base_probability"]
    storm = (
        detail["typhoon_factor"]
        if detail.get("typhoon_adjustment_status") == "applied"
        else 1
    )
    for field, prefix in [("southerly", "south"), ("northeast_gust", "ne")]:
        for label, weight in [("soft", 0.75), ("more", 1.25)]:
            value = current
            if field in factors:
                adjusted = round(1 - (1 - factors[field]) * weight, 6)
                mult = round(risk._multiplier({**factors, field: adjusted}), 6)
                value = round(min(cfg.MAX_PROBABILITY, base * mult * storm), 1)
            scores[prefix + "_" + label] = value
    scores["severe_more"] = result["unit"](1.25) if g >= 20 else current
    assert scores.keys() == set(MODELS)
    assert all(0 <= val <= 97 for val in scores.values())
    result.update(scores=scores, eligible=eligible, gap=gap, cross=cross, other=other)
    return result


def controls(rows):
    # Outcome-free comparison at the same aggregate score lift in each gust
    # band. This control is diagnostic, not eligible for model selection.
    for r in rows:
        for name in MATCH:
            r["scores"]["ref_" + name] = r["scores"]["current"]
    for band in ("10to15", "15to20"):
        sub = [r for r in rows if r["eligible"] and r["band"] == band]
        if not sub:
            continue
        for name in MATCH:
            desired = sum(r["scores"][name] for r in sub)
            lo, hi = 0.5, 1.0
            for _ in range(15):
                k = (lo + hi) / 2
                if sum(r["unit"](k) for r in sub) > desired:
                    lo = k
                else:
                    hi = k
            chosen = min(
                (lo, hi, 0.5, 1),
                key=lambda k: abs(sum(r["unit"](k) for r in sub) - desired),
            )
            for r in sub:
                r["scores"]["ref_" + name] = r["unit"](chosen)


def intervals(rows):
    # Week blocks keep flights on the same day together. Same draws per pair.
    weeks = defaultdict(list)
    for r in rows:
        weeks[r["date"].isocalendar()[:2]].append(r)
    if len(weeks) < 3:
        return {}
    blocks = [weeks[w] for w in sorted(weeks)]
    count = list(map(len, blocks))
    rng = Random(20261221)
    draws = [rng.choices(range(len(blocks)), k=len(blocks)) for _ in range(NBOOT)]
    ns = [sum(count[i] for i in draw) for draw in draws]

    def loss(r, key):
        return (r["scores"][key] / 100 - r["outcome"]) ** 2

    out = {}
    for variant, ref in [
        *((k, "current") for k in MODELS[1:]),
        *((k, "ref_" + k) for k in MATCH),
    ]:
        sums = [sum(loss(r, variant) - loss(r, ref) for r in block) for block in blocks]
        deltas = sorted(
            sum(sums[i] for i in draw) / n for draw, n in zip(draws, ns, strict=True)
        )
        out[variant + "-" + ref] = [round(deltas[i], 7) for i in (249, 9749)]
    return out


def stats(rows, full=False):
    out = risk._counts(rows)
    if not rows:
        return out
    if full:
        controls(rows)
        out.update(
            first=min(r["date"] for r in rows).isoformat(),
            last=max(r["date"] for r in rows).isoformat(),
            ci=intervals(rows),
            controls={k: risk._metrics(rows, "ref_" + k)["brier"] for k in MATCH},
        )
    scores = {}
    for name in MODELS:
        m = risk._metrics(rows, name)
        compact = {
            k: m[k]
            for k in (
                "brier",
                "non_operated_brier",
                "non_operated_ge75",
                "new_non_operated_ge75",
                "operated_lt60",
                "changed",
            )
        }
        if full:
            compact.update(
                week=m["leave_one_week_out_delta"],
                operated_brier=m["operated_brier"],
                changed_cancel=sum(
                    not r["outcome"] and r["scores"][name] != r["scores"]["current"]
                    for r in rows
                ),
                extra70=sum(
                    not r["outcome"]
                    and r["scores"]["current"] < 70 <= r["scores"][name]
                    for r in rows
                ),
                extra80=sum(
                    not r["outcome"]
                    and r["scores"]["current"] < 80 <= r["scores"][name]
                    for r in rows
                ),
            )
        scores[name] = compact
    out["scores"] = scores
    return out


def per_window(candidates, end):
    rows = [s for r in candidates if (s := replay(r)) is not None]
    assert len({(r["date"], r["flight"]) for r in rows}) == len(rows)
    out = {
        "all": stats(rows, True),
        "earlier": stats([r for r in rows if r["date"] < prior.RECENT]),
        "recent": stats([r for r in rows if r["date"] >= prior.RECENT]),
    }
    sub = [r for r in rows if r["eligible"]]
    counts = {"eligible": risk._counts(sub), "unscorable": len(candidates) - len(rows)}
    for band in ("10to15", "15to20", "combined"):
        base = [r for r in sub if band == "combined" or r["band"] == band]
        for name, test in {
            "gap_low": lambda r: r["gap"] < 7.5,
            "gap_med": lambda r: 7.5 <= r["gap"] < 10,
            "gap_high": lambda r: r["gap"] >= 10,
            "x_low": lambda r: r["cross"] < 10,
            "x_med": lambda r: 10 <= r["cross"] < 15,
            "x_high": lambda r: r["cross"] >= 15,
            "other": lambda r: r["other"],
            "sector": lambda r: not r["other"],
        }.items():
            counts[band + "-" + name] = risk._counts([r for r in base if test(r)])
    counts["south"] = risk._counts([r for r in rows if "southerly" in r["groups"]])
    counts["ne"] = risk._counts([r for r in rows if "northeast_gust" in r["groups"]])
    counts["severe"] = risk._counts([r for r in rows if "gust_3" in r["groups"]])
    out["counts"] = counts
    return out


def select(windows):
    # Use no results from the last 30 days. Each lead receives equal weight.
    early = [v["earlier"]["scores"] for v in windows.values()]
    good = [
        name
        for name in POOL
        if all(
            m[name]["new_non_operated_ge75"] == 0
            and m[name]["brier"] < m["current"]["brier"]
            for m in early
        )
    ]
    strict = [
        name
        for name in good
        if all(
            m[name]["non_operated_brier"] <= m["current"]["non_operated_brier"]
            for m in early
        )
    ]

    def winner(keys):
        return min(
            keys, key=lambda k: fmean(m[k]["brier"] for m in early), default="current"
        )

    return {
        "first": winner(good),
        "conservative": winner(strict),
        "eligible": good,
        "strict": strict,
    }


def evaluate(data, history):
    with patch.object(prior, "per_window", per_window):
        return prior.evaluate(data, history)


def main():
    if cfg.FORECAST_CONFIG_VERSION != "2026-12-19-visibility-southerly":
        raise ValueError("Unexpected coefficient version")
    history = fe.fetch_risk_history(prior.TODAY)
    # The original SELECT uses a rolling lower bound; selection still fixed to
    # 21 Jun through 20 Dec 2026 JST. Do not use collected weather as input.
    windows = evaluate(fe.fetch_prediction_outcomes(190), history)
    if not all(
        v["earlier"].get("scores") and v["recent"].get("scores")
        for v in windows.values()
    ):
        raise ValueError("Insufficient coverage")
    print("WIND_SELECTION " + json.dumps(select(windows)))
    for window, sections in windows.items():
        for section, values in sections.items():
            # Keep log lines short and restricted to named aggregates.
            for key, entry in values.items():
                if key == "scores":
                    for name, m in entry.items():
                        print(
                            "WIND_STAT "
                            + json.dumps(
                                [window, section, key, name, m],
                                allow_nan=False,
                                separators=(",", ":"),
                            )
                        )
                else:
                    print(
                        "WIND_STAT "
                        + json.dumps(
                            [window, section, key, None, entry],
                            allow_nan=False,
                            separators=(",", ":"),
                        )
                    )


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - never print query text or inputs
        print("Evaluation unavailable:", type(error).__name__)
        raise SystemExit(1) from None
