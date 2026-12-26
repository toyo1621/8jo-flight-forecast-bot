"""Single read-only, paired backtest. All printed values are aggregates.
History labels apply only to earlier confirmed non-operations, never to the
flight being scored. Label quality is limited by announcement coverage.
"""

import json
import random
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from flight_forecast import (
    app_config as cfg,
)
from flight_forecast import (
    forecast_evaluation as fe,
)
from flight_forecast import (
    risk_evaluation as risk,
)
from flight_forecast.flight_metadata import (
    OPERATED_STATUSES,
    VALID_STORED_STATUSES,
    normalize_status,
)
from flight_forecast.forecast_engine import predict_flight_probability
from flight_forecast.history_selection import (
    history_wind_distance,
    select_history_with_metadata,
    valid_number,
    valid_wind,
)
from flight_forecast.score_limits import bounded_score

START, END = date(2026, 6, 26), date(2026, 12, 25)
NUMBERS = {name: str(i + 1) for i, name in enumerate(r["number"] for r in cfg.FLIGHTS)}
T, P, UNION = 1, 2, 3
# Reports: https://shinbun.hachijojima.jp/features/hachijojima-airport/
# and https://shinbun.hachijojima.jp/2026/ followed by
# 06/03/808290/, 06/27/9a173d/, 09/19/f73869/, 09/20/a47c59/,
# 10/25/b10bca/, 10/09/02ced7/. Use conservative availability by
# end of report day for the later reports and test strict timing separately.
STORM = {
    "2025-10-09": "123",
    "2026-06-03": "123",
    "2026-06-27": "123",
    "2026-09-20": "123",
    "2026-09-21": "123",
    "2026-10-01": "1",
    "2026-10-06": "23",
}
# 04/01/7ebc4d/, 04/04/29e993/, 04/08/ba3fa6/, 05/01/e38869/,
# 09/19/f73869/, 09/20/a47c59/. A risk advisory alone is not a cancellation.
PRE = {
    "2026-03-31": "123",
    "2026-04-04": "123",
    "2026-04-07": "12",
    "2026-05-01": "1",
    "2026-09-20": "123",
    "2026-09-21": "123",
}
# Only for an evaluation sensitivity check. Cutoffs indicate known
# announcements, not exact airline decision times. See service_announcements.py.
KNOWN = {
    "2026-10-06": ("23", "09:00"),
    "2026-12-17": ("2", "11:14"),
    "2026-12-20": ("3", "07:23"),
    "2026-12-25": ("23", "08:11"),
}
FIELDS = (
    "wind_direction",
    "wind_speed",
    "wind_gusts",
    "visibility",
    "cloud_cover_low",
    "precipitation",
)
SCENARIOS = (
    "now",
    "posted",
    "north",
    "earlier",
    "either",
    "gfs",
    "north98",
    "north90",
    "early98",
    "early90",
    "early20",
    "north_early",
    "u75",
    "u50",
    "u25",
    "u0",
    "t75",
    "t50",
    "t25",
    "t0",
    "p75",
    "p50",
    "p25",
    "p0",
    "fixed0",
    "mix75",
    "mix50",
    "mix25",
    "mix0",
    "guard50",
    "guard0",
    "ponly50",
    "ponly0",
    "tonly50",
    "tonly0",
    "n50",
    "n0",
    "gust_all",
)
MAIN = (
    "now",
    "north",
    "earlier",
    "either",
    "u75",
    "u50",
    "u25",
    "u0",
    "t50",
    "t0",
    "p50",
    "p0",
    "mix50",
    "mix0",
)
HOURS = json.loads(Path("north_gusts.json").read_text())["forecasts"]


def emit(*record):
    print(
        "NORTH " + json.dumps(record, allow_nan=False, separators=(",", ":")),
        flush=True,
    )


def north(row):
    return row["wind_direction"] >= 337.5 or row["wind_direction"] < 22.5


def prepare(history):
    count = Counter((r["date"], r["flight_number"]) for r in history)
    prepared = []
    for r in history:
        day, f = r["date"], r["flight_number"]
        st = normalize_status(r["status"])
        if (
            count[day, f] != 1
            or f not in NUMBERS
            or st not in VALID_STORED_STATUSES
            or not valid_wind(r)
        ):
            continue
        ds = day.isoformat()
        storm = pre = early = None
        known = fe._parse_timestamp(r.get("outcome_observed_at"))
        recorded = fe._parse_timestamp(r.get("created_at"))
        available = max((d for d in [known, recorded] if d), default=None)
        if st not in OPERATED_STATUSES:
            if NUMBERS[f] in STORM.get(ds, ""):
                # Public sources, plus sources reporting later than the event.
                storm = date.fromisoformat(
                    {"2026-10-01": "2026-10-25", "2026-10-06": "2026-10-09"}.get(ds, ds)
                )
            why = r.get("status_reason") or ""
            source = fe._parse_timestamp(r.get("status_reason_observed_at"))
            why_day = (
                (source or available).astimezone(cfg.JST).date()
                if source or available
                else day
            )
            if "台風" in why:
                storm = min(why_day, storm or why_day)
            if NUMBERS[f] in PRE.get(ds, "") or (
                st == "欠航" and known and known.astimezone(cfg.JST).date() < day
            ):
                pre = day
            if (
                "前日" in why
                and "欠航" in why
                and any(k in why for k in ("決定", "確定", "発表"))
            ):
                pre = min(why_day, pre or why_day)
            if ds in KNOWN and NUMBERS[f] in KNOWN[ds][0]:
                early = datetime.fromisoformat(ds + "T" + KNOWN[ds][1]).replace(
                    tzinfo=cfg.JST
                )
        prepared.append(
            dict(r, status=st, storm=storm, pre=pre, at=available, early=early)
        )
    return prepared


def classify(r, cut):
    return (T if r["storm"] and r["storm"] < cut else 0) | (
        P if r["pre"] and r["pre"] < cut else 0
    )


def get_hourly(day, number, generated):
    # 8 h release allowance. These are archived model forecasts, not observations.
    selected = [None, None]
    for issue, ready in [("12", 5), ("06", -1)]:
        if generated < datetime.combine(day, datetime.min.time(), cfg.JST) + timedelta(
            hours=ready
        ):
            continue
        pair = HOURS.get(str(day), {}).get(issue)
        if pair:
            values = pair[int(NUMBERS[number]) - 1]
            for i, val in enumerate(values):
                if selected[i] is None and valid_number(val):
                    selected[i] = val
    return selected


def scores(snapshot, history):
    day, f = snapshot["target_date"], snapshot["flight_number"]
    generated = snapshot["prediction_generated_at"]
    cut = generated.astimezone(cfg.JST).date()
    lead = (day - cut).days
    data = risk._object(snapshot["weather_json"])
    w = risk._object(data.get("weather", data))
    if not valid_wind(w):
        return None
    factors = risk._object(snapshot["factor_breakdown_json"])
    storm = (
        factors.get("typhoon_factor")
        if factors.get("typhoon_adjustment_status") == "applied"
        else 1
    )
    if not valid_number(storm, 1):
        return None
    # Require earlier calendar days, recording before the run when dated,
    # and no outcomes for the target date. The strict variant drops undated history.
    available = [
        r
        for r in history
        if r["date"] < cut and (r["at"] is None or r["at"] < generated)
    ]
    matched, meta = select_history_with_metadata(available, f, w)
    if len(matched) < meta["minimum"]:
        return None
    ref = predict_flight_probability(
        **{k: w.get(k) for k in FIELDS}, flight_number=f, history=matched
    )
    if ref["probability"] is None:
        return None

    def weight(row):
        z = meta.get("gust_distance_weight")
        return (
            1 / (1 + history_wind_distance(row, gust_weight=z)) if z is not None else 1
        )

    def raw(group, mask=0, scale=1, exact=False):
        total = 0
        op = 0
        for r in group:
            wt = weight(r)
            tag = classify(r, cut)
            if tag == mask if exact else tag & mask:
                wt *= scale
            total += wt
            if r["status"] in OPERATED_STATUSES:
                op += wt
        return op / total * 100 if total > 0 else None

    def finish(base):
        if base is None:
            return None
        if storm < 1:
            prob = round(base, 1) * ref["weather_factor"] * storm
        else:
            prob = base
            for factor in ref["weather_factors"].values():
                prob *= factor
            prob = min(prob, cfg.MAX_PROBABILITY)
        return bounded_score(round(prob, 1), lead)

    base = raw(matched)
    current = finish(base)
    check = (
        ref["probability"]
        if storm == 1
        else round(ref["base_probability"] * ref["weather_factor"] * storm, 1)
    )
    if current != bounded_score(check, lead):
        raise ValueError("parity")
    ec, gfs = get_hourly(day, f, generated)
    gust = w["wind_gusts"]
    n = north(w)
    north_hit = n and gust >= 18
    earlier = ec is not None and ec >= 18 and gust < 18
    gfs_hit = gfs is not None and gfs >= 18 and gust < 18

    def reduce(s, applies, mul=0.95):
        return bounded_score(round(s * mul, 1), lead) if applies else s

    both = north_hit or earlier
    out = {
        "now": current,
        "posted": snapshot["probability"],
        "north": reduce(current, north_hit),
        "earlier": reduce(current, earlier),
        "either": reduce(current, both),
        "gfs": reduce(current, gfs_hit),
        "north98": reduce(current, north_hit, 0.98),
        "north90": reduce(current, north_hit, 0.90),
        "early98": reduce(current, earlier, 0.98),
        "early90": reduce(current, earlier, 0.90),
        "early20": reduce(current, earlier and ec >= 20),
        "north_early": reduce(current, earlier and n),
        "gust_all": reduce(current, ec is not None and ec >= 18),
    }
    tags = {classify(r, cut) for r in matched}
    flags = set()
    for label, state in [
        ("N", n),
        ("N10", n and w["wind_speed"] <= 10),
        ("Ng", north_hit),
        ("prior", earlier),
        ("Gprior", gfs_hit),
        ("meteo", ec is not None),
        ("gfs_valid", gfs is not None),
        ("north_prior", n and earlier),
        ("N10g", north_hit and w["wind_speed"] <= 10),
        ("extra", ec is not None and ec >= 18),
        ("N10D", n and w["wind_speed"] <= 10 and any(tags)),
        ("storm", storm < 1),
        ("D", any(tags)),
        ("undated", any(not r["at"] for r in matched)),
        ("base_match", ref["base_probability"] == factors.get("base_probability")),
    ]:
        if state:
            flags.add(label)
    for prefix, mask in [("u", UNION), ("p", P), ("t", T), ("ponly", P), ("tonly", T)]:
        exact = prefix.endswith("only")
        hit = mask in tags if exact else any(tag & mask for tag in tags)
        if hit:
            flags.add(prefix)
        for k in [50, 0] if exact else [75, 50, 25, 0]:
            v = current
            if hit and k:
                v = finish(raw(matched, mask, k / 100, exact))
            elif hit:
                remain = [
                    r
                    for r in available
                    if (
                        classify(r, cut) != mask
                        if exact
                        else not classify(r, cut) & mask
                    )
                ]
                revised, sel = select_history_with_metadata(remain, f, w)
                if len(revised) >= sel["minimum"]:
                    v = finish(raw(revised))
                    if sel["step"] != meta["step"]:
                        flags.add(prefix + "_expand")
                else:
                    # Do not silently eliminate hard-to-score targets.
                    flags.add(prefix + "_fallback")
            out[prefix + str(k)] = v
    fixed = finish(raw(matched, UNION, 0))
    out["fixed0"] = current if fixed is None else fixed
    for k in ["75", "50", "25", "0"]:
        out["mix" + k] = reduce(out["u" + k], both)
    for k in ["50", "0"]:
        out["guard" + k] = current if storm < 1 else out["u" + k]
        out["n" + k] = out["u" + k] if n and w["wind_speed"] <= 10 else current
    # Strictly documented history only (drop records without time metadata).
    strict, sm = (
        select_history_with_metadata([r for r in available if r["at"]], f, w)
        if any(not r["at"] for r in available)
        else (matched, meta)
    )
    if len(strict) >= sm["minimum"]:
        flags.add("strict")
        out["strict_now"] = finish(raw(strict))
        out["strict50"] = finish(raw(strict, UNION, 0.5))
        removed, rm = select_history_with_metadata(
            [r for r in available if r["at"] and not classify(r, cut)], f, w
        )
        out["strict0"] = (
            finish(raw(removed)) if len(removed) >= rm["minimum"] else out["strict_now"]
        )
    else:
        out["strict_now"] = out["strict50"] = out["strict0"] = current
    return {"day": day, "out": out, "y": snapshot["outcome"], "flags": flags}


def compare(rows, name, baseline="now", bootstrap=False):
    loss = alarms = miss = miss60 = new = new60 = affected = better = 0
    cancelled = ops = 0
    blocks = defaultdict(list)
    for r in rows:
        y = r["y"]
        pred, ref = r["out"][name], r["out"][baseline]
        b = (pred / 100 - y) ** 2
        diff = b - (ref / 100 - y) ** 2
        blocks[r["day"].isocalendar()[:2]].append(diff)
        loss += b
        miss += int(not y and pred >= 75)
        miss60 += int(not y and pred >= 60)
        new += int(not y and pred >= 75 > ref)
        new60 += int(not y and pred >= 60 > ref)
        alarms += int(y and pred < 60)
        affected += int(pred != ref)
        better += int(diff < 0)
        if y:
            ops += diff
        else:
            cancelled += diff
    values = [
        round(loss / len(rows), 8),
        miss,
        alarms,
        miss60,
        new,
        new60,
        affected,
        better,
    ]
    if bootstrap:
        # Paired, nonoverlapping ISO week cluster bootstrap. Keep whole weather episodes together.
        rng = random.Random(3325)
        pairs = [(len(block), sum(block)) for block in blocks.values()]
        samples = []
        for _ in range(5000):
            draw = rng.choices(pairs, k=len(pairs))
            samples.append(sum(s for n, s in draw) / sum(n for n, s in draw))
        samples.sort()
        values.extend(
            [
                round(q, 8)
                for q in [
                    samples[125],
                    samples[4874],
                    ops / len(rows),
                    cancelled / len(rows),
                ]
            ]
        )
    return values


def report(window, title, rows, names, interval=False, baseline="now"):
    # row count, non-operations, dates, non-operation dates;
    # per model: BS, miss75, false60, miss60, newly missed75 & 60, changed, improved,
    # optional lower/upper weekly delta CI and operated/cancelled contributions.
    frame = [
        len(rows),
        sum(1 - r["y"] for r in rows),
        len({r["day"] for r in rows}),
        len({r["day"] for r in rows if not r["y"]}),
    ]
    result = (
        {
            name: compare(rows, name, baseline, interval and name != baseline)
            for name in names
        }
        if rows
        else {}
    )
    emit(window, title, frame, result)


def run_window(window, candidates, history, look):
    items = []
    for r in sorted(
        candidates, key=lambda row: (row["target_date"], row["flight_number"])
    ):
        row = scores(r, history)
        if row is None:
            continue
        key = r["target_date"], r["flight_number"]
        target = look.get(key)
        # These flags only stratify the scored rows. They never affect prediction.
        if target:
            if target["pre"] or (
                target["early"] and r["published_at"] >= target["early"]
            ):
                row["flags"].add("announced")
            if target["pre"] or target["storm"]:
                row["flags"].add("event")
        elif NUMBERS[key[1]] in PRE.get(str(key[0]), "") and not row["y"]:
            row["flags"].update(("announced", "event"))
        items.append(row)
    flags = Counter(flag for r in items for flag in r["flags"])
    emit(
        window,
        "coverage",
        [
            len(candidates),
            sum(1 - r["outcome"] for r in candidates),
            str(items[0]["day"]) if items else None,
            str(items[-1]["day"]) if items else None,
        ],
        dict(flags),
    )
    principal = window == "before_flight"
    names = SCENARIOS if principal else MAIN + ("posted", "mix75", "mix25", "gfs")
    report(window, "all", items, names, principal or window == "before_known")
    if window == "before_known":
        report(
            window,
            "trigger",
            [r for r in items if "Ng" in r["flags"]],
            ("now", "north"),
        )
        report(
            window,
            "prior",
            [r for r in items if "prior" in r["flags"]],
            ("now", "earlier"),
        )
        report(window, "weak_north", [r for r in items if "N10" in r["flags"]], MAIN)
        return len(items)
    for group in ("unannounced", "dec", "older", "N10", "meteo", "not_event", "strict"):
        if group == "strict":
            part = [r for r in items if group in r["flags"]]
            report(
                window,
                group,
                part,
                ("strict_now", "strict50", "strict0"),
                baseline="strict_now",
            )
            continue
        mode = {
            "unannounced": lambda r: "announced" not in r["flags"],
            "dec": lambda r: r["day"].month == 12,
            "older": lambda r: r["day"].month != 12,
            "not_event": lambda r: "event" not in r["flags"],
        }.get(group, lambda r, g=group: g in r["flags"])
        report(
            window,
            group,
            [r for r in items if mode(r)],
            MAIN + ("gfs",) if group == "meteo" else MAIN,
            principal and group == "unannounced",
        )
    if principal:
        for flag in [
            "N",
            "Ng",
            "prior",
            "D",
            "Gprior",
            "storm",
            "event",
            "base_match",
            "announced",
            "t",
            "p",
            "north_prior",
            "N10g",
            "N10D",
            "extra",
        ]:
            select = [r for r in items if flag in r["flags"]]
            keys = {
                "prior": ("now", "earlier", "gfs", "early20", "early98", "early90"),
                "Ng": ("now", "north", "north98", "north90"),
                "Gprior": ("now", "gfs", "earlier"),
                "extra": ("now", "earlier", "gust_all"),
            }.get(flag, MAIN)
            report(window, flag, select, keys)
        for month in sorted({r["day"].month for r in items}):
            report(
                window,
                "m" + str(month),
                [r for r in items if r["day"].month == month],
                MAIN,
            )
    return len(items)


def count_history(history):
    now = END + timedelta(days=1)
    counts = Counter(
        classify(r, now) for r in history if r["status"] not in OPERATED_STATUSES
    )
    emit(
        "history",
        "coverage",
        [len(history), sum(r["at"] is None for r in history), sum(counts.values())],
        dict(counts),
    )
    if history:
        emit(
            "history",
            "span",
            str(min(r["date"] for r in history)),
            str(max(r["date"] for r in history)),
        )
    for label, data in [
        ("north10", [r for r in history if north(r) and r["wind_speed"] <= 10]),
        (
            "north10gust",
            [
                r
                for r in history
                if north(r) and r["wind_speed"] <= 10 and r["wind_gusts"] >= 18
            ],
        ),
        (
            "north10weak",
            [
                r
                for r in history
                if north(r) and r["wind_speed"] <= 10 and r["wind_gusts"] < 18
            ],
        ),
        ("north10exact", [r for r in history if north(r) and r["wind_speed"] < 10]),
    ]:
        failures = [r for r in data if r["status"] not in OPERATED_STATUSES]
        emit(
            "history",
            label,
            [len(data), len(failures), len({r["date"] for r in failures})],
            dict(Counter(classify(r, now) for r in failures)),
        )


def evaluate(data, full):
    valid, _ = fe.partition_evaluable_predictions(data)
    timestamps = (
        "prediction_generated_at",
        "published_at",
        "weather_valid_at",
        "weather_retrieved_at",
        "result_recorded_at",
    )
    typed = [
        {**r, **{k: fe._parse_timestamp(r.get(k)) for k in timestamps}}
        for r in valid
        if r["model"] == cfg.JMA_MODEL_NAME
    ]
    # Preserve the repository's timestamp and publication filters & duplicate exclusions.
    with patch.object(risk, "_window_summary", lambda candidates, end: candidates):
        review = risk.review(typed, full, START, END)
    history = prepare(full)
    count_history(history)
    emit(
        "history",
        "targets",
        review["history"]["flights"],
        review["history"]["non_operated"],
    )
    index = {(r["date"], r["flight_number"]): r for r in history}

    # Re-select the last snapshot in the same preflight window published before
    # known announcements. Never use announcement information to change a score.
    def eligible(r):
        flight = index.get((r["target_date"], r["flight_number"]))
        if not flight:
            return NUMBERS.get(r["flight_number"], "?") not in PRE.get(
                str(r["target_date"]), ""
            )
        return not flight["pre"] and (
            not flight["early"]
            or (r["published_at"] and r["published_at"] < flight["early"])
        )

    with patch.object(risk, "_window_summary", lambda candidates, end: candidates):
        filtered = risk.review((r for r in typed if eligible(r)), full, START, END)
    review["windows"]["before_known"] = filtered["windows"]["before_flight"]
    for key in ["morning", "evening_before", "before_known", "before_flight"]:
        run_window(key, review["windows"][key], history, index)


def main():
    config = fe.settings()
    client = fe.bigquery.Client(project=config["project"], location=config["location"])
    sql = f"""
    SELECT date, flight_number, status, status_reason, wind_direction, wind_speed,
           wind_gusts, outcome_state, created_at, outcome_observed_at, status_reason_observed_at,
           cloud_cover_low, visibility, precipitation
    FROM `{fe.table_path(config)}`
    WHERE date < DATE '2026-12-26'
      AND flight_number IN ('ANA1891','ANA1893','ANA1895')
      AND (outcome_state = 'confirmed' OR outcome_state IS NULL)
    """
    full = [dict(row.items()) for row in client.query(sql).result()]
    data = fe.fetch_prediction_outcomes(190)
    evaluate(data, full)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001
        # No row contents, query text, stack or authentication details in public logs.
        print("Evaluation unavailable", type(error).__name__, flush=True)
        sys.exit(1)
