"""X API v2, restricted to the configured account and a single scheduled post."""

import base64
import json
import os
from datetime import datetime

from ops.forecast_screenshot.capture import JST
from ops.x_post.prepare import OUTPUT, check_window, checked_time

ACCOUNT = "kabutsu8jo"
KEYS = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")


def api(session, method, endpoint, payload=None):
    response = session.request(method, "https://api.x.com/2/" + endpoint,
                               json=payload, timeout=20, allow_redirects=False)
    if not 200 <= response.status_code < 300:
        raise RuntimeError(f"X {endpoint}: HTTP {response.status_code}")
    result = response.json()
    if result.get("errors") or not result.get("data"):
        raise RuntimeError(f"X {endpoint}: 応答を確認できません。自動再送しません。")
    return result["data"]


def send(session, text, image, validate):
    if not image.startswith(b"\x89PNG\r\n\x1a\n") or len(image) > 5_000_000 or not text.strip():
        raise ValueError("画像または投稿文が不正です。")
    validate()
    user = api(session, "GET", "users/me")
    if user["username"].lower() != ACCOUNT:
        raise ValueError("投稿先が異なるため停止しました。")
    media = api(session, "POST", "media/upload", {
        "media": base64.b64encode(image).decode("ascii"), "media_category": "tweet_image",
    })
    if not str(media["id"]).isdigit() or media.get("processing_info", {}).get("state", "succeeded") != "succeeded":
        raise RuntimeError("画像の準備が完了していません。")
    validate()
    post = api(session, "POST", "tweets", {"text": text, "media": {"media_ids": [str(media["id"])]}})
    print(f"https://x.com/{ACCOUNT}/status/{post['id']}")


def main():
    import requests
    from requests_oauthlib import OAuth1

    missing = [key for key in KEYS if not os.getenv(key)]
    if missing:
        raise SystemExit("GitHub Actions Secrets 未設定: " + ", ".join(missing))
    meta = json.loads((OUTPUT / "metadata.json").read_text(encoding="utf-8"))
    if not meta["target"]:
        raise SystemExit("プレビューは送信できません。")
    target = checked_time(meta["target"])

    def validate():
        now = datetime.now(JST)
        check_window(target, now)
        if now >= checked_time(meta["expires_at"]):
            raise ValueError("予報の有効期限が切れました。")

    image, = OUTPUT.glob("*.png")
    with requests.Session() as session:
        session.auth = OAuth1(*(os.environ[key] for key in KEYS))
        send(session, (OUTPUT / "caption.txt").read_text(encoding="utf-8"), image.read_bytes(), validate)


if __name__ == "__main__":
    main()
