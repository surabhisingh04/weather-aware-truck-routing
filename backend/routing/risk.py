"""Pure weather-risk logic from the assessment spec. No I/O, fully unit-tested."""
from dataclasses import dataclass

LEVELS = ["Low", "Moderate", "High", "Severe", "No Travel"]
SCORE = {name: i for i, name in enumerate(LEVELS)}


def _band(value, thresholds):
    """thresholds: upper bounds (exclusive) for Low..Severe; above last = No Travel.
    Spec bands e.g. wind <25 Low, 25-34 Moderate, 35-44 High, 45-54 Severe, >=55 No Travel.
    Continuous values: 34.5 is Moderate (25 <= v < 35), matching the intent of the bands."""
    for i, bound in enumerate(thresholds):
        if value < bound:
            return LEVELS[i]
    return "No Travel"


def wind_level(mph):
    return _band(mph, [25, 35, 45, 55])


def _band_inclusive_top(value, thresholds):
    """Rain/snow Severe band includes its top (1.00 / 3.0 in/hr); No Travel is strictly above."""
    for i, bound in enumerate(thresholds):
        if value < bound or (i == len(thresholds) - 1 and value == bound):
            return LEVELS[i]
    return "No Travel"


def rain_level(in_hr):
    return _band_inclusive_top(in_hr, [0.10, 0.25, 0.50, 1.00])


def snow_level(in_hr):
    return _band_inclusive_top(in_hr, [0.5, 1.0, 2.0, 3.0])


@dataclass
class Risk:
    level: str
    score: int
    reasons: list


def assess(wind_mph, rain_in_hr, snow_in_hr, load_lb):
    """Overall risk = worst of wind/rain/snow, then load rules applied exactly as spec:
    >=55 mph No Travel any load (already wind band); 45-54 mph + >30,000 lb No Travel;
    35-44 mph + >40,000 lb Severe."""
    wind_mph = wind_mph or 0.0
    rain_in_hr = rain_in_hr or 0.0
    snow_in_hr = snow_in_hr or 0.0
    parts = {"wind": wind_level(wind_mph), "rain": rain_level(rain_in_hr), "snow": snow_level(snow_in_hr)}
    level = max(parts.values(), key=lambda l: SCORE[l])
    reasons = [f"{k} {v}" for k, v in parts.items() if SCORE[v] >= 2]
    if wind_mph >= 55:
        level = "No Travel"; reasons.append("wind >=55 mph: no travel for any load")
    elif 45 <= wind_mph < 55 and load_lb > 30000:
        level = "No Travel"; reasons.append("wind 45-54 mph + load >30,000 lb: no travel")
    elif 35 <= wind_mph < 45 and load_lb > 40000 and SCORE[level] < SCORE["Severe"]:
        level = "Severe"; reasons.append("wind 35-44 mph + load >40,000 lb: severe")
    return Risk(level=level, score=SCORE[level], reasons=reasons)


def summarize(checkpoints):
    """checkpoints: dicts with segment_miles (miles this checkpoint represents, i.e. to next
    checkpoint) and risk level/score. severe_miles includes Severe + No Travel miles;
    high_miles is High-only miles (avoids double counting in the ranking tuple)."""
    total = sum(c["segment_miles"] for c in checkpoints) or 1.0
    by = {l: 0.0 for l in LEVELS}
    weighted = 0.0
    for c in checkpoints:
        by[c["risk"]] += c["segment_miles"]
        weighted += c["score"] * c["segment_miles"]
    return {
        "severe_miles": round(by["Severe"] + by["No Travel"], 1),
        "no_travel_miles": round(by["No Travel"], 1),
        "high_miles": round(by["High"], 1),
        "moderate_miles": round(by["Moderate"], 1),
        "low_miles": round(by["Low"], 1),
        "avg_risk": round(weighted / total, 3),
        "max_risk": max((c["risk"] for c in checkpoints), key=lambda l: SCORE[l], default="Low"),
    }


def recommendation_key(route):
    s = route["summary"]
    return (s["severe_miles"], s["high_miles"], s["avg_risk"], route["duration_min"])
