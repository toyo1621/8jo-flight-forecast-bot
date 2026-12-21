"""Resolve Tokai Kisen service alerts against the dated Tokyo → Hachijo trip."""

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


@dataclass(frozen=True)
class Report:
    notices: dict[str, Notice] = field(default_factory=dict)
    issued: datetime | None = None
    partial: bool = False


@dataclass(frozen=True)
class Sailing:
    trip_id: str
    destination: str
    route: dict
    direction: str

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
            (trip, "start_time", "22:30:00"),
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
    for day in days:
        active = _services(day, calendar, exceptions)
        matches = [s for service, s in candidates if service in active]
        if len(matches) == 1:
            result[day.strftime("%Y%m%d")] = matches[0]
    return result


def _status(alert):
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
    if re.search("御蔵|三宅", text):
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
            sailing = schedule.get(service_day)
            if not sailing or not sailing.matches(selector):
                continue
            arrival = (date.fromisoformat(service_day) + timedelta(days=1)).isoformat()
            status = _status(alert)
            by_status = found[arrival]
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
        for offset in range(-1, 11):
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
        notices = _resolve(feed, schedule, now)
        partial = len(schedule) < sum(map(len, quarters.values()))
        LOG.info(
            "東海汽船の運航情報を照合しました。対象日数 %d、表示件数 %d。",
            len(schedule),
            len(notices),
        )
        return Report(notices, issued, partial)
    except Exception:  # noqa: BLE001 - optional data must never halt publication
        # Do not include URLs, credentials or the response body in public logs.
        LOG.warning("東海汽船の運航情報を取得・照合できませんでした。")
        return Report()
