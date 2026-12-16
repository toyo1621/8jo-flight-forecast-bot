from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from ops.forecast_screenshot.capture import JST
from ops.x_post.prepare import (
    AUTO_POST_TIME,
    PREVIEW_SLOTS,
    caption,
    check_window,
    due_slot,
)
from ops.x_post.publish import send

MORNING = datetime(2026, 12, 17, 6, 55, tzinfo=JST)
PNG = b"\x89PNG\r\n\x1a\nexample"


def forecast(now, night=False):
    expires = (now + timedelta(hours=2)).isoformat()
    return {
        "version": 1, "route": "HND-HAC", "reference_date": now.date().isoformat(),
        "artifact_id": "board", "updated_at": (now - timedelta(minutes=25)).isoformat(),
        "generated_at": (now - timedelta(minutes=23)).isoformat(), "expires_at": expires,
        "flights": [{"date": (now.date() + timedelta(days=int(night))).isoformat(),
                     "flight": "ANA1891", "score": 90.0, "status": "available", "display_until": expires}],
    }


def test_only_morning_slot_in_japan_and_never_before_launch():
    assert due_slot(MORNING - timedelta(days=1)) is None
    midnight = MORNING.replace(hour=0, minute=0)
    targets = set()
    for minute in range(1440):
        now = midnight + timedelta(minutes=minute)
        target = due_slot(now.astimezone(timezone.utc))
        if target:
            targets.add(target.strftime("%H:%M"))
            assert -timedelta(minutes=30) <= now - target < timedelta(minutes=5)
    assert targets == {"06:55"}
    assert PREVIEW_SLOTS[AUTO_POST_TIME] == "ANA1891"
    assert due_slot(MORNING - timedelta(minutes=30)) == MORNING
    assert due_slot(MORNING + timedelta(days=1)) == MORNING + timedelta(days=1)
    check_window(MORNING, MORNING)
    for delta in (-1, 300, 86400):
        with pytest.raises(ValueError):
            check_window(MORNING, MORNING + timedelta(seconds=delta))


@pytest.mark.parametrize("hour, minute", [(12, 0), (15, 25), (22, 0)])
def test_non_morning_previews_cannot_be_sent(hour, minute):
    target = MORNING.replace(hour=hour, minute=minute)
    assert target.strftime("%H:%M") in PREVIEW_SLOTS
    with pytest.raises(ValueError):
        check_window(target, target)


def test_caption_contains_date_flight_source_time_and_disclaimer_without_url():
    text = caption(forecast(MORNING), "board", MORNING, "ANA1891")
    for part in ("12/17（木）", "ANA1891（1便）", "12/17 06:30", "運航確率ではありません", "ANA公式"):
        assert part in text
    assert "http" not in text and len(text) * 2 <= 280
    evening = datetime(2026, 12, 31, 22, tzinfo=JST)
    text = caption(forecast(evening, night=True), "board", evening, None)
    assert "1/1（金）" in text and "明日の3便" in text and "12/31 21:35" in text


@pytest.mark.parametrize("changes", [
    {"artifact_id": "different"}, {"route": "other"}, {"reference_date": "2026-12-16"},
    {"updated_at": "2026-12-17T06:35:00"}, {"expires_at": MORNING.isoformat()},
    {"updated_at": "2026-12-17T07:00:00+09:00"}, {"flights": []},
])
def test_refuse_wrong_publication_or_old_data(changes):
    with pytest.raises(ValueError):
        caption({**forecast(MORNING), **changes}, "board", MORNING, "ANA1891")


def test_does_not_substitute_another_flight_or_expired_score():
    feed = forecast(MORNING)
    with pytest.raises(ValueError):
        caption(feed, "board", MORNING, "ANA1893")
    feed["flights"][0]["display_until"] = MORNING.isoformat()
    with pytest.raises(ValueError):
        caption(feed, "board", MORNING, "ANA1891")


def response(data, code=200):
    res = Mock(status_code=code)
    res.json.return_value = {"data": data}
    return res


def test_post_checks_identity_and_attaches_one_png():
    session, validate = Mock(), Mock()
    session.request.side_effect = [
        response({"username": "Kabutsu8jo"}), response({"id": "987"}), response({"id": "123"}, 201),
    ]
    send(session, "test", PNG, validate)
    assert validate.call_count == 2
    calls = session.request.call_args_list
    assert [c.args[1] for c in calls] == ["https://api.x.com/2/" + endpoint
                                        for endpoint in ("users/me", "media/upload", "tweets")]
    assert calls[1].kwargs["json"]["media_category"] == "tweet_image"
    assert calls[2].kwargs["json"] == {"text": "test", "media": {"media_ids": ["987"]}}
    assert all(c.kwargs["allow_redirects"] is False for c in calls)


def test_wrong_account_never_uploads():
    session = Mock()
    session.request.return_value = response({"username": "not_the_user"})
    with pytest.raises(ValueError):
        send(session, "test", PNG, Mock())
    assert session.request.call_count == 1


def test_failed_upload_or_ambiguous_post_never_retries():
    for fail_at in (2, 3):
        session = Mock()
        ok = [response({"username": "kabutsu8jo"}), response({"id": "987"})]
        session.request.side_effect = [*ok[:fail_at - 1], response({}, 503)]
        with pytest.raises(RuntimeError):
            send(session, "test", PNG, Mock())
        assert session.request.call_count == fail_at


def test_workflow_serializes_and_reserves_posts_but_never_sends_manual_previews():
    workflow = (Path(__file__).parents[1] / ".github/workflows/x_post.yml").read_text()
    assert [line.strip() for line in workflow.splitlines() if "- cron:" in line] == ['- cron: "42 21 * * *"']
    assert "cancel-in-progress: false" in workflow
    assert 'actions/artifacts?name=$name' in workflow
    assert workflow.index("actions/upload-artifact@") < workflow.index("secrets.X_API_KEY")
    assert "github.event_name == 'schedule') &&" in workflow
    assert "steps.slot.outputs.target != ''" in workflow
    assert "github.ref == 'refs/heads/main'" in workflow
    assert "gh workflow run" not in workflow
