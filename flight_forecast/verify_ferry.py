"""Check the public ferry deployment independently of the flight deployment."""

import json
import time
from pathlib import Path
from urllib.request import Request, urlopen

from flight_forecast.domains import FERRY, LEGACY


def read_public(url, *, expected_url=None):
    query = f"?check={time.time_ns()}"
    # Cloudflare rejects the default Python-urllib agent with error 1010.
    request = Request(url + query, headers={"User-Agent": "8jo-flight-forecast-verifier/1"})
    with urlopen(request, timeout=15) as response:
        if response.status != 200 or response.url != (expected_url or url) + query:
            raise ValueError(f"Unexpected response or redirect at {url}")
        return response.read().decode()


def verify(artifact_id, *, preview=False):
    canonical = LEGACY + "38/" if preview else FERRY
    robots = "noindex,follow" if preview else "index,follow"
    if (
        json.loads(read_public(FERRY + "build-manifest.json"))["artifact_id"]
        != artifact_id
    ):
        raise ValueError("Ferry manifest out of date")
    for path in ("", "trends/"):
        body = read_public(FERRY + path)
        for tag in (
            f'name="forecast-artifact-id" content="{artifact_id}"',
            f'rel="canonical" href="{canonical}{path}"',
            f'name="robots" content="{robots}"',
        ):
            if tag not in body:
                raise ValueError(f"Invalid {FERRY}{path} metadata: {tag}")


if __name__ == "__main__":
    identity = json.loads(Path("dist-ferry/build-manifest.json").read_text())[
        "artifact_id"
    ]
    for attempt in range(6):
        try:
            verify(identity)
            break
        except (OSError, ValueError, KeyError):
            if attempt == 5:
                raise
            time.sleep(10)
