from datetime import date
from unittest.mock import Mock

import pytest

from flight_forecast import ferry_odpt_client as client

KEY = "sample/odpt+key"
DEPARTURE = date(2026, 12, 21)
DOWNLOAD = "https://bucket.s3.amazonaws.com/AllLines.zip?signature=private"


@pytest.fixture
def https(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(client, "HTTPSConnection", factory)
    return factory


def connection(status=200, body=b"GTFS", **headers):
    conn = Mock()
    res = conn.getresponse.return_value
    res.status = status
    res.getheader.side_effect = headers.get
    res.read.return_value = body
    return conn


def test_key_goes_only_to_api_and_redirect_is_a_fresh_request(https):
    api, storage = connection(302, Location=DOWNLOAD), connection()
    https.side_effect = [api, storage]
    assert client.fetch_timetable(KEY, DEPARTURE) == b"GTFS"
    assert [c.args[0] for c in https.call_args_list] == [
        "api.odpt.org",
        "bucket.s3.amazonaws.com",
    ]
    assert api.request.call_args.args == (
        "GET",
        "/api/v4/files/odpt/TokaiKisen/AllLines.zip?date=20261001&acl:consumerKey=sample%2Fodpt%2Bkey",
    )
    storage.request.assert_called_once_with(
        "GET",
        "/AllLines.zip?signature=private",
        headers={"Accept-Encoding": "identity"},
    )
    api.close.assert_called_once()
    storage.close.assert_called_once()


@pytest.mark.parametrize(
    "departure,quarter",
    [
        (date(2026, 12, 31), "20261001"),
        (date(2027, 1, 1), "20270101"),
        (date(2027, 6, 30), "20270401"),
        (date(2027, 7, 1), "20270701"),
    ],
)
def test_timetable_version_uses_departure_quarter(https, departure, quarter):
    https.return_value = connection()
    client.fetch_timetable(KEY, departure)
    assert f"?date={quarter}&" in https.return_value.request.call_args.args[1]


def test_realtime_feed_is_direct_only(https):
    api = connection()
    https.return_value = api
    assert client.fetch_alerts(KEY) == b"GTFS"
    assert api.request.call_args.args[1].startswith(
        "/api/v4/gtfs/realtime/odpt_TokaiKisen_AllLines_alert?acl:consumerKey="
    )
    https.return_value = connection(302, Location=DOWNLOAD)
    with pytest.raises(client.OdptError):
        client.fetch_alerts(KEY)
    assert https.call_count == 2


@pytest.mark.parametrize("key", [None, "", "  "])
def test_missing_key_never_connects(https, key):
    with pytest.raises(client.OdptError):
        client.fetch_timetable(key, DEPARTURE)
    https.assert_not_called()


@pytest.mark.parametrize(
    "location",
    [
        "http://storage.googleapis.com/file",
        "https://user@api.odpt.org/file",
        "https://api.odpt.org:444/file",
        "https://fakeodpt.org/file",
        "https://api.odpt.org.example.com/file",
        DOWNLOAD + "&acl%3Aconsumer%4Bey=another",
        DOWNLOAD + "&key=sample%252Fodpt%252Bkey",
    ],
)
def test_untrusted_redirects_are_rejected(https, location):
    https.return_value = connection(302, Location=location)
    with pytest.raises(client.OdptError):
        client.fetch_timetable(KEY, DEPARTURE)
    assert https.call_count == 1


def test_no_redirect_chain(https):
    https.return_value = connection(307, Location=DOWNLOAD)
    with pytest.raises(client.OdptError):
        client.fetch_timetable(KEY, DEPARTURE)
    assert https.call_count == 2


@pytest.mark.parametrize(
    "status,body,length",
    [(403, b"denied", None), (200, b"", None), (200, b"12345", None), (200, b"x", "3")],
)
def test_reject_invalid_or_oversized_feed(https, monkeypatch, status, body, length):
    monkeypatch.setattr(client, "_MAX_BYTES", 4)
    https.return_value = connection(status, body, **{"Content-Length": length})
    with pytest.raises(client.OdptError):
        client.fetch_alerts(KEY)
    https.return_value.close.assert_called_once()


def test_transport_errors_do_not_expose_url_or_key(https):
    failed = connection()
    failed.request.side_effect = TimeoutError(f"{DOWNLOAD}&secret={KEY}")
    https.side_effect = [connection(302, Location=DOWNLOAD), failed]
    with pytest.raises(client.OdptError) as exc:
        client.fetch_timetable(KEY, DEPARTURE)
    assert KEY not in str(exc.value)
    assert DOWNLOAD not in str(exc.value)
    assert exc.value.__context__ is None
    failed.close.assert_called_once()
