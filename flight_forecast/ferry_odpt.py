"""Resolve Tokai Kisen alerts by service date, direction and port."""

import csv
import io
import logging
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zipfile import ZipFile

from google.protobuf.unknown_fields import UnknownFieldSet
from google.transit import gtfs_realtime_pb2 as gt

from flight_forecast.app_config import JST
from flight_forecast.ferry_odpt_client import fetch_alerts, fetch_timetable

LOG = logging.getLogger(__name__)
CANCELLED = "欠航発表済み"
REVIEW = "天候調査中"
# Reject old feeds at build time. Expire a page after an hourly slot plus
# deployment allowance, or sooner if the operator specified an end time.
MAX_FEED_AGE = 30 * 60
DISPLAY_LIMIT = 75 * 60
_WEEK = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


@dataclass(frozen=True)
class Notice:
    status: str
    issued: datetime
    until: int
    port: str = ""
    event: str = ""
    odpt_review_at: datetime | None = None


@dataclass(frozen=True)
class Report:
    notices: dict[str, Notice] = field(default_factory=dict)
    issued: datetime | None = None
    partial: bool = False
    calls: dict[tuple[str, str, str], Notice] = field(default_factory=dict)
    times: dict[tuple[str, str, str], str] = field(default_factory=dict)


@dataclass(frozen=True)
class Sailing:
    trip_id: str
    destination: str
    route: dict
    direction: str
    start: str = "22:30:00"
    local_time: str = ""

    def matches(self, selector):
        # A selector's fields are conjunctive. Never take the date from one
        # selector and the destination or direction from a different one.
        trip = selector.trip
        if trip.trip_id != self.trip_id:
            return False
        if trip.schedule_relationship not in (
            gt.TripDescriptor.SCHEDULED,
            gt.TripDescriptor.CANCELED,
        ):
            return False
        checks = (
            (selector, "stop_id", self.destination),
            (selector, "agency_id", self.route.get("agency_id")),
            (selector, "route_type", self.route["route_type"]),
            (trip, "start_time", self.start),
        )
        for obj, key, value in checks:
            if obj.HasField(key) and str(getattr(obj, key)) != value:
                return False
        for obj in (selector, trip):
            if obj.HasField("direction_id") and str(obj.direction_id) != self.direction:
                return False
            if obj.HasField("route_id") and obj.route_id != self.route["route_id"]:
                return False
        return True


def _services(day, calendar, exceptions):
    value = day.strftime("%Y%m%d")
    active = {
        row["service_id"]
        for row in calendar
        if row["start_date"] <= value <= row["end_date"]
        and row[_WEEK[day.weekday()]] == "1"
    }
    for row in exceptions:
        if row["date"] != value:
            continue
        if row["exception_type"] == "1":
            active.add(row["service_id"])
        elif row["exception_type"] == "2":
            active.discard(row["service_id"])
        else:
            raise ValueError("Invalid service exception")
    return active


PORTS = {
    "miyake": r"三宅|三池|錆[ヶケが]?浜|伊[ヶケが]?谷|阿古",
    "mikura": r"御蔵|御藏",
    "hachijo": r"八丈|底土|八重根",
    "tokyo": r"東京|竹芝",
}


def _calls(times, stops, trips, routes):
    by_trip = defaultdict(list)
    for row in times:
        by_trip[row["trip_id"]].append(row)
    for trip in trips:
        tid = trip["trip_id"]
        path = sorted(by_trip[tid], key=lambda r: int(r["stop_sequence"]))
        if len(path) < 3:
            continue
        names = [
            next(
                (k for k, pat in PORTS.items() if re.search(pat, stops[r["stop_id"]])),
                "",
            )
            for r in path
        ]
        if (names[0], names[-1]) == ("tokyo", "hachijo"):
            leg, field, hours = "am", "arrival_time", range(28, 33)
        elif (names[0], names[-1]) == ("hachijo", "tokyo"):
            leg, field, hours = "pm", "departure_time", range(11, 16)
        else:
            continue
        for name, row in zip(names, path, strict=True):
            if name not in ("miyake", "mikura"):
                continue
            clock = row.get(field, "")
            if (
                not re.fullmatch(r"\d{1,2}:[0-5]\d:[0-5]\d", clock)
                or int(clock.split(":")[0]) not in hours
            ):
                continue
            yield (
                (name, leg),
                trip["service_id"],
                Sailing(
                    tid,
                    row["stop_id"],
                    routes[trip["route_id"]],
                    trip.get("direction_id", ""),
                    path[0]["departure_time"],
                    f"{int(clock.split(':')[0]) % 24:02d}:{clock.split(':')[1]}",
                ),
            )


def _sailings(blob, days):
    """GTFS departure date is the service day. 32:55 is 08:55 the next day."""
    with ZipFile(io.BytesIO(blob)) as archive:
        if sum(x.file_size for x in archive.infolist()) > 50_000_000:
            raise ValueError("Oversize timetable")
        files = {}
        for name in archive.namelist():
            if name.startswith("__MACOSX/") or not name.endswith(".txt"):
                continue
            basename = name.rsplit("/", 1)[-1]
            if basename in files:
                raise ValueError("Duplicate timetable file")
            files[basename] = name

        def rows(name):
            data = archive.read(files[name + ".txt"]).decode("utf-8-sig")
            return list(csv.DictReader(io.StringIO(data)))

        stops = {r["stop_id"]: r["stop_name"] for r in rows("stops")}
        routes = {r["route_id"]: r for r in rows("routes")}
        trips = rows("trips")
        times = rows("stop_times")
        calendar = rows("calendar") if "calendar.txt" in files else []
        exceptions = rows("calendar_dates") if "calendar_dates.txt" in files else []

    origins = {}
    destinations = {}
    for item in times:
        port = stops[item["stop_id"]]
        if re.search("東京|竹芝", port) and item["departure_time"] == "22:30:00":
            origins[item["trip_id"]] = int(item["stop_sequence"])
        if re.search("八丈|底土|八重根", port) and item["arrival_time"] == "32:55:00":
            destinations[item["trip_id"]] = (
                int(item["stop_sequence"]),
                item["stop_id"],
            )

    # The actual feed does not put 3400 in trip_short_name. Require a unique
    # scheduled journey with the published ports, order and times instead.
    candidates = []
    for trip in trips:
        tid = trip["trip_id"]
        if tid not in origins or tid not in destinations:
            continue
        sequence, stop = destinations[tid]
        if origins[tid] >= sequence:
            continue
        sailing = Sailing(
            tid, stop, routes[trip["route_id"]], trip.get("direction_id", "")
        )
        candidates.append((trip["service_id"], sailing))
    result = {}
    calls = list(_calls(times, stops, trips, routes))
    for day in days:
        active = _services(day, calendar, exceptions)
        matches = [s for service, s in candidates if service in active]
        targets = defaultdict(list)
        for key, service, sailing in calls:
            if service in active:
                targets[key].append(sailing)
        targets["hachijo", "am"] = matches
        unique = {k: v[0] for k, v in targets.items() if len(v) == 1}
        if unique:
            result[day.strftime("%Y%m%d")] = unique
    return result


def _status(alert, island, local_stop):
    # Do not treat notices for an intermediate island as a report on Hachijo,
    # even if the operator has supplied only a whole-trip selector.
    text = unicodedata.normalize(
        "NFKC",
        " ".join(
            t.text
            for part in (alert.header_text, alert.description_text)
            for t in part.translation
        ),
    )
    text = re.sub(r"\s+", "", text)
    if re.search(
        "条件付|解除|取消|取り消|再開|通常運航|就航予定|欠航の可能性|欠航では|欠航しません|調査(?:を)?(?:終了|予定|の結果|完了)",
        text,
    ):
        return None
    if island != "hachijo":
        if re.search(
            "接岸できない|繰上|調査.{0,3}(?:終了|結果|予定|完了)|就航します|運航します|寄港します",
            text,
        ):
            return None
        names = {k for k, pat in PORTS.items() if k != "tokyo" and re.search(pat, text)}
        if names and names != {island}:
            return None
        if not local_stop:
            if alert.effect == gt.Alert.NO_SERVICE and re.fullmatch(
                r"(?:本便は|この便は)?(?:全便|全区間|全航路)(?:が|は)?欠航(?:します|いたします)?[。.]*",
                text,
            ):
                return CANCELLED
            if not re.search(
                f"(?:{PORTS[island]})島?港?(?:のみ|は|を|に限り)?(?:欠航|天候調査中|抜港|天気調査中)",
                text,
            ):
                return None
        if alert.effect == gt.Alert.NO_EFFECT or re.search(
            "欠航.{0,4}(見込|おそれ|検討)|調査を行う予定", text
        ):
            return None
    elif re.search(PORTS["mikura"], text) or re.search(PORTS["miyake"], text):
        # "八丈島行き" may only name the route. If intermediate ports are
        # mentioned, require Hachijo in the affected list, not just the title.
        target = r"(?:八丈島|八丈(?!島)|底土|八重根)(?:港)?(?!行|航路|方面|発)"
        if not re.search(target, text) or re.search(
            r"(?:御蔵|三宅)島?(?:港)?(?:のみ|だけ|に限り)|八丈島?(?:は|に)?(?:就航|運航|寄港|入港)",
            text,
        ):
            return None
    if alert.effect == gt.Alert.NO_SERVICE:
        return None if "調査" in text else CANCELLED
    if "欠航" not in text and re.search(
        "天候.{0,6}調査|天気調査|海上状況.{0,2}調査中", text
    ):
        return REVIEW
    return None


def _resolve(feed, schedule, now):
    timestamp = int(now.timestamp())
    issued = datetime.fromtimestamp(feed.header.timestamp, JST)
    expiry = feed.header.timestamp + DISPLAY_LIMIT
    found = defaultdict(dict)
    for item in feed.entity:
        if item.is_deleted or not item.HasField("alert"):
            continue
        alert = item.alert
        # In newer GTFS-RT versions fields 2/3 can narrow the communication
        # and impact periods. The pinned bindings don't decode them.
        if any(x.field_number in (2, 3) for x in UnknownFieldSet(alert)):
            continue
        until = expiry
        if alert.active_period:
            ends = [
                p.end if p.HasField("end") else expiry
                for p in alert.active_period
                if p.start <= timestamp and (not p.HasField("end") or timestamp < p.end)
            ]
            if not ends:
                continue
            until = min(expiry, max(ends))
        for selector in alert.informed_entity:
            service_day = selector.trip.start_date
            for (island, leg), sailing in schedule.get(service_day, {}).items():
                if not sailing.matches(selector):
                    continue
                day = date.fromisoformat(service_day) + timedelta(days=int(leg == "am"))
                if not 0 <= (day - now.date()).days <= 11:
                    continue
                status = _status(alert, island, selector.HasField("stop_id"))
                by_status = found[day.isoformat(), island, leg]
                by_status[status] = min(by_status.get(status, until), until)
    # Mixed, retracted or ambiguous information cannot confirm a cancellation.
    return {
        day: Notice(status, issued, end)
        for day, statuses in found.items()
        if len(statuses) == 1
        for status, end in statuses.items()
        if status
    }


def load_report(key: str, now: datetime) -> Report:
    """A missing or invalid feed must not interrupt flight or ferry forecasts."""
    if not key:
        return Report()
    try:
        feed = gt.FeedMessage.FromString(fetch_alerts(key))
        if (
            not feed.IsInitialized()
            or feed.header.gtfs_realtime_version not in ("1.0", "2.0")
            or UnknownFieldSet(feed)
            or len({e.id for e in feed.entity}) != len(feed.entity)
            or feed.header.incrementality != gt.FeedHeader.FULL_DATASET
            or not -60 <= now.timestamp() - feed.header.timestamp <= MAX_FEED_AGE
        ):
            raise ValueError("Invalid or stale service alerts")
        issued = datetime.fromtimestamp(feed.header.timestamp, JST)
        # Always verify yesterday and today. Include earlier-than-usual
        # announcements for subsequent departures within the forecast.
        announced = {
            s.trip.start_date
            for item in feed.entity
            for s in item.alert.informed_entity
        }
        quarters = defaultdict(list)
        for offset in range(-1, 12):
            day = now.date() + timedelta(days=offset)
            if offset <= 0 or day.strftime("%Y%m%d") in announced:
                quarters[day.year, (day.month - 1) // 3].append(day)
        schedule = {}
        for dates in quarters.values():
            try:
                schedule.update(_sailings(fetch_timetable(key, dates[0]), dates))
            except Exception:  # noqa: BLE001 - isolate each untrusted archive
                # The previous quarter can still be used for today's arrival.
                LOG.warning("東海汽船の時刻表を取得・照合できませんでした。")
        if not schedule:
            LOG.warning("東海汽船の対象便を時刻表から特定できませんでした。")
            return Report()
        resolved = _resolve(feed, schedule, now)
        notices = {k[0]: v for k, v in resolved.items() if k[1] == "hachijo"}
        calls = {k: v for k, v in resolved.items() if k[1] != "hachijo"}
        partial = any(
            (island, leg) not in schedule.get(day.strftime("%Y%m%d"), {})
            for dates in quarters.values()
            for day in dates
            for island, leg in (
                ("hachijo", "am"),
                ("miyake", "am"),
                ("mikura", "am"),
                ("miyake", "pm"),
                ("mikura", "pm"),
            )
            if 0 <= (day - now.date()).days + int(leg == "am") <= 11
        )
        LOG.info(
            "東海汽船の運航情報を照合しました。対象日数 %d、表示件数 %d。",
            len(schedule),
            len(resolved),
        )
        times = {
            ((date.fromisoformat(service) + timedelta(days=int(leg == "am"))).isoformat(), slug, leg):
                sailing.local_time
            for service, stops in schedule.items()
            for (slug, leg), sailing in stops.items()
            if sailing.local_time
        }
        return Report(notices, issued, partial, calls, times)
    except Exception:  # noqa: BLE001 - optional data must never halt publication
        # Do not include URLs, credentials or the response body in public logs.
        LOG.warning("東海汽船の運航情報を取得・照合できませんでした。")
        return Report()
