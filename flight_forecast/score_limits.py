"""Published scores use calendar days to the flight or island call in Japan."""


def score_floor(days):
    return 2.0 if days <= 3 else 7.0 if days <= 6 else 10.0


def score_cap(days):
    if days == 3:
        return 93.5
    return 97.0 if days <= 2 else 90.0 if days <= 6 else 87.0


def bounded_score(value, days):
    if value is None:
        return None
    return max(score_floor(days), min(value, score_cap(days)))
