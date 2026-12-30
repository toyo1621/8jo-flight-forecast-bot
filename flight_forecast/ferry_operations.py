"""Read dated call outcomes from Tokai Kisen's public operating-status board."""

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

import requests

from flight_forecast.app_config import JST

URL = "https://www.tokaikisen.co.jp/schedule/"
_MAX_BYTES = 1_000_000
_MAX_AGE = timedelta(minutes=75)
_ISLANDS = {
    "Miyakejima": (
        "miyake",
        "三宅島",
        "05:00",
        ("三池港", "伊ヶ谷港", "錆ヶ浜港", "錆ヶ浜(阿古)港", "阿古港"),
    ),
    "Mikurashima": ("mikura", "御蔵島", "06:00", ("御蔵島港",)),
    "Hachijojima": ("hachijo", "八丈島", "08:55", ("底土港", "八重根港")),
}
ARRIVAL_CLOCKS = {slug: clock for slug, _, clock, _ in _ISLANDS.values()}
_CLOCK = r"([01]?\d|2[0-3]):([0-5]\d)"
_DEPARTURE = re.compile(r"(\d{1,2})/(\d{1,2})(?:\(.\))?発便")


@dataclass(frozen=True)
class Operation:
    status: str
    issued: datetime
    port: str = ""
    event: str = ""
    verified_at: datetime | None = None
    decision_at: datetime | None = None


class _Board(HTMLParser):
    """Collect only the six fields in a named island's status table."""

    def __init__(self):
        super().__init__()
        self.island = self.title = self.caption = self.field = ""
        self.table = False
        self.rows = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        classes = (attr.get("class") or "").split()
        if tag == "div" and "scheduleIsland__section" in classes:
            self.island = attr.get("id")
            self.title = self.caption = ""
        if self.island not in _ISLANDS:
            return
        if tag == "h3":
            self.title = self.caption = ""
            self.field = tag
        elif tag == "div" and "caption" in classes:
            self.field = tag
        elif tag == "table":
            self.table = "stable" in classes
        elif self.table:
            if tag == "tr":
                self.cells, self.icon = [], ""
            elif tag == "td":
                self.field = tag
                if len(self.cells) == 4 and "status" not in classes:
                    self.table = False
            elif tag == "i" and len(self.cells) == 4:
                self.icon = next((s for s in classes if s.startswith("icon--")), "")
        if self.field == tag:
            self.text = ""

    def handle_data(self, data):
        if self.field:
            self.text += data

    def handle_endtag(self, tag):
        if tag == self.field:
            value = unicodedata.normalize("NFKC", self.text).strip()
            if tag == "h3":
                self.title = value
            elif tag == "div":
                self.caption = value
            else:
                self.cells.append(value)
            self.field = ""
        if self.table and tag == "tr" and len(self.cells) == 6:
            self.rows.append(
                (self.island, self.title, self.caption, self.cells, self.icon)
            )
        if tag == "table":
            self.table = False
            self.title = self.caption = ""


def _hachijo_return_elapsed(clock, note, now):
    """Use the local departure, including a revised time in the remarks."""
    note = _DEPARTURE.sub("", note).strip()
    if note and note not in ("---", "定刻", "定刻出港"):
        revised = re.fullmatch(
            _CLOCK + r"\s*(?:繰[上下]げ?|変更|に)?\s*出[港航](?:予定|済み?)?[。]?",
            note,
        )
        if not revised:
            # Unknown delay, multiple times or another port's arrival.
            return False
        clock = ":".join(revised.groups())
    match = re.fullmatch(_CLOCK, clock)
    if not match:
        return False
    hour, minute = map(int, match.groups())
    departure = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return now >= departure + timedelta(minutes=30)


def _conditional_return(note):
    """Extract a stated morning turnaround, never infer a result for the 2400."""
    match = re.fullmatch(
        r"(?:出航いたしますが、海上・港内状況等により接岸できない場合があります。)?"
        r"就航できた場合、\s*" + _CLOCK + r"頃到着予定、"
        r"(?:お客様の乗降作業完了次第、)?\s*" + _CLOCK + r"頃\s*東京に向けて出[航港]予定。?",
        _DEPARTURE.sub("", note).strip(),
    )
    if not match:
        return ""
    ah, am, dh, dm = map(int, match.groups())
    if (3, 0) <= (ah, am) < (dh, dm) < (12, 0):
        return f"接岸できれば{dh:02d}:{dm:02d}頃に東京へ折り返し予定"
    return ""


def _resolve(row, now, revalidated):
    section, title, caption, cells, icon = row
    island, name, scheduled, ports = _ISLANDS[section]
    match = re.fullmatch(
        r"(\d{4})年(\d{1,2})月(\d{1,2})日\([月火水木金土日]\)\s*"
        + _CLOCK
        + r"\s*現在\s*運航状況",
        caption,
    )
    if not match:
        return None
    issued = datetime(*map(int, match.groups()), tzinfo=JST)
    if issued > now or issued.date() != now.date():
        return None
    clock, origin, vessel, port, status, note = cells
    arrival = issued.date()
    if title == name + "行き" and re.fullmatch(r"大型客船\s*3400便.*", vessel):
        leg = "am"
        if clock != "22:30" or origin not in ("東京発(昨晩)発", "東京発(今晩)発"):
            return None
        if "今晩" in origin:
            arrival += timedelta(days=1)
        departure = arrival - timedelta(days=1)
    elif (
        title == name + "発"
        and origin == "東京行"
        and re.fullmatch(r"大型客船\s*2400便.*", vessel)
        and (island == "hachijo" or re.fullmatch(r"1[1-5]:[0-5]\d", clock))
    ):
        leg, scheduled, departure = "pm", clock, arrival
    else:
        return None
    for m, d in _DEPARTURE.findall(note):
        if (int(m), int(d)) != (departure.month, departure.day):
            return None
    key = (arrival.isoformat(), island, leg)
    if island == "hachijo" and leg == "pm":
        # Internal evidence only. Never publish the return as an island arrival.
        if (
            status == "就航"
            and icon == "icon--ok"
            and port in ports
            and (now - issued <= _MAX_AGE or revalidated)
            and _hachijo_return_elapsed(clock, note, now)
        ):
            return key, Operation("就航予定", issued, port)
        return key, None
    if status == "---" and icon == "icon-----" and now - issued <= _MAX_AGE:
        message = note or port
        update = re.fullmatch(
            r"([01]?\d|2[0-3])(?::([0-5]\d)|時)頃(更新|決定)", message
        )
        if update:
            hour, minute, action = update.groups()
            target = issued.replace(hour=int(hour), minute=int(minute or 0))
            if target > now:
                return key, Operation(
                    "発表待ち", issued, event=f"{target:%H:%M}頃{action}"
                )
        return key, None
    port = port if port in ports else ""
    past = arrival == now.date() and now.strftime("%H:%M") >= scheduled
    # The operator may keep the same announcement on the board for hours.
    # Only revalidate explicit inbound decisions before the scheduled call.
    verified_at = now if revalidated and leg == "am" and not past else None
    if status == "欠航" and icon == "icon--ng":
        # Only publish a short, recognized reason from this sailing's own row.
        reason = re.fullmatch(
            r"((?:低気圧(?:の)?(?:通過|接近)(?:に伴う海上不良)?|(?:現地)?海上不良|荒天|強風|高波)のため)[。]?",
            _DEPARTURE.sub("", note).strip(),
        )
        return key, Operation(
            "欠航済み" if past else "欠航発表済み", issued, port,
            reason[1] if reason and arrival > issued.date() else "",
            verified_at=verified_at,
        )
    # A departure from Takeshiba is not evidence of an island call.
    if (
        leg == "am"
        and arrival > issued.date()
        and status == "就航"
        and icon == "icon--ok"
        and now - issued <= _MAX_AGE
    ):
        sailing = re.fullmatch(
            r"(?:竹芝|東京)(?:港)?(?:を)?\s*" + _CLOCK + r"\s*出(?:港|航)済み?[。]?",
            _DEPARTURE.sub("", note).strip(),
        )
        if sailing:
            hour, minute = sailing.groups()
            stamp = f"{int(hour):02d}:{minute}"
            if "20:00" <= stamp <= issued.strftime("%H:%M"):
                return key, Operation("出港済み", issued, event="竹芝 " + stamp)
    # Tonight's "就航" icon can still be provisional. Only use the deadline
    # on this island's row, and never promote an expired plan to 就航予定.
    if leg == "am" and arrival > issued.date() and "最終決定" in note:
        planned = status == "就航" and icon == "icon--ok"
        if planned or status == "天候調査中":
            decision = re.fullmatch(
                (r"出航予定\s*" if planned else "")
                + r"※?\s*最終決定\s*"
                + _CLOCK
                + r"(?:の運航状況をご確認ください)?[。.]?",
                _DEPARTURE.sub("", note).strip(),
            )
            if decision and (verified_at or now - issued <= _MAX_AGE):
                hour, minute = map(int, decision.groups())
                target = issued.replace(hour=hour, minute=minute)
                if now < target < issued.replace(hour=22, minute=30):
                    return key, Operation(
                        "出航予定" if planned else status,
                        issued,
                        port,
                        f"※最終決定{target:%H}：{target:%M}"
                        if planned
                        else f"最終決定 {target:%H:%M}",
                        verified_at=verified_at,
                        decision_at=target,
                    )
            if planned:
                return key, None
    # A plain affirmative decision on tonight's 3400 may stay unchanged
    # after the operator's normal 17:00 decision. Renew the plan only,
    # never an arrival record or an early / qualified announcement.
    if (
        verified_at
        and arrival > issued.date()
        and issued.hour >= 17
        and status == "就航"
        and icon == "icon--ok"
        and _DEPARTURE.sub("", note).strip() in ("", "---")
    ):
        return key, Operation("就航予定", issued, port, verified_at=verified_at)
    event = ""
    # 就航 also appears before docking. Never use a planned time as an actual.
    # Require a leading local event. Later times may refer to Tokyo or
    # another stop, particularly for vessels turning back early.
    m = re.match(
        _CLOCK
        + r"\s*(入港|出港|出航)\s*(予定|済み?|(?=$|[、。]|(?:東京行\s*)?\d{1,2}:))",
        _DEPARTURE.sub("", note).strip(),
    )
    if m:
        hour, minute, action, suffix = m.groups()
        stamp = f"{int(hour):02d}:{minute}"
        if suffix == "予定" and action == "入港":
            event = stamp + " 入港予定"
        elif (
            suffix != "予定"
            and port
            and status == "就航"
            and icon == "icon--ok"
            and arrival == issued.date()
            and (
                leg == "am"
                and 3 <= int(hour) < 12
                or leg == "pm"
                and 10 <= int(hour) <= 16
            )
            and stamp <= issued.strftime("%H:%M")
            and (action == "入港" or leg == "pm" and suffix)
        ):
            return key, Operation("運航済み", issued, port, stamp + " " + action)
    conditional = not status and icon == "icon--attention"
    if now - issued > _MAX_AGE and not (conditional and verified_at):
        # An unchanged, rechecked board can still establish a completed call.
        # Keep this row only for pairing below, never as a stand-alone plan.
        if (
            revalidated
            and island == "hachijo"
            and leg == "am"
            and past
            and port
            and status == "就航"
            and icon == "icon--ok"
            and _DEPARTURE.sub("", note).strip() in ("", "---", "定刻")
        ):
            return key, Operation("就航予定", issued, port)
        return key, None
    if status == "就航" and icon == "icon--ok":
        label = "就航予定"
        if leg == "pm":
            revised = re.match(_CLOCK + r"\s*繰上げ?出[航港]予定", note)
            if revised and 10 <= int(revised[1]) <= 16:
                event = f"{int(revised[1]):02d}:{revised[2]} 繰上予定"
    elif status == "天候調査中":
        label = status
        decision = re.search(r"最終決定\s*" + _CLOCK + r"(?!\d)", note)
        if decision:
            hour, minute = map(int, decision.groups())
            if issued.replace(hour=hour, minute=minute) > now:
                event = f"最終決定 {hour:02d}:{minute:02d}"
    elif conditional:
        if leg == "am" and not past and island in ("miyake", "mikura"):
            event = _conditional_return(note) or event
        return key, Operation("条件付き運航", issued, port, event, verified_at)
    else:
        return key, None
    return key, Operation(label, issued, port, event)


def parse_operations(html, now, *, revalidated=False):
    now = now.astimezone(JST)
    parser = _Board()
    parser.feed(html)
    parser.close()
    found = {}
    for row in parser.rows:
        outcome = _resolve(row, now, revalidated)
        if outcome is not None:
            key, value = outcome
            # Avoid choosing a result from ambiguous duplicate sailings.
            found[key] = None if key in found else value
    today = now.date().isoformat()
    outbound = (today, "hachijo", "am")
    arrival = found.get(outbound)
    returning = found.pop((today, "hachijo", "pm"), None)
    if arrival and arrival.status == "就航予定":
        if (
            returning
            and returning.port == arrival.port
            and (
                arrival.issued == returning.issued
                or now - min(arrival.issued, returning.issued) <= _MAX_AGE
            )
        ):
            # Do not promote the inbound ETA to a recorded arrival time.
            found[outbound] = Operation(
                "運航済み", max(arrival.issued, returning.issued), arrival.port
            )
        elif now - arrival.issued > _MAX_AGE:
            found.pop(outbound)
    return {k: v for k, v in found.items() if v}


def _fresh_response(headers, now):
    """Keep the original announcement expiry for cached or undated responses."""
    try:
        sent = parsedate_to_datetime(headers.get("Date", ""))
        age = int(headers.get("Age", 0))
        return 0 <= age <= 120 and abs(now - sent) <= timedelta(minutes=2)
    except (ValueError, TypeError, OverflowError):
        return False


def load_operations(now) -> dict[tuple[str, str, str], Operation]:
    """One bounded, optional request per publication. No credentials or retries."""
    try:
        with requests.get(
            URL,
            timeout=(3, 5),
            stream=True,
            allow_redirects=False,
            headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"},
        ) as response:
            if (
                response.status_code != 200
                or int(response.headers.get("Content-Length", 0)) > _MAX_BYTES
            ):
                return {}
            body = bytearray()
            for chunk in response.iter_content(32_768):
                if len(body) + len(chunk) > _MAX_BYTES:
                    return {}
                body.extend(chunk)
            revalidated = _fresh_response(response.headers, now)
        return parse_operations(body.decode("utf-8"), now, revalidated=revalidated)
    except Exception:  # noqa: BLE001 - upstream changes must not block forecast updates.
        logging.getLogger(__name__).warning(
            "東海汽船の寄港実績を確認できませんでした。"
        )
        return {}
