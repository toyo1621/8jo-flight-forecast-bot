"""Check the public ferry deployment independently of the flight deployment."""

import json
import time
from pathlib import Path
from urllib.request import urlopen

from flight_forecast.domains import FERRY


def verify(artifact_id):
    for path in ("build-manifest.json", ""):
        url = f"{FERRY}{path}?check={time.time_ns()}"
        with urlopen(url, timeout=10) as response:
            body = response.read().decode()
            if response.url != url:
                raise ValueError("Unexpected ferry redirect")
        if path:
            if json.loads(body)["artifact_id"] != artifact_id:
                raise ValueError("Ferry manifest out of date")
        elif f'name="forecast-artifact-id" content="{artifact_id}"' not in body:
            raise ValueError("Ferry HTML out of date")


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
