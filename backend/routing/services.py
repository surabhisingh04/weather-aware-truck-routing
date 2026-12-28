"""External APIs (all keyless): Nominatim geocoding, OSRM routing, Open-Meteo weather."""
import json, math, os, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

UA = os.environ.get("HTTP_USER_AGENT", "spotter-weather-routing/1.0 (assessment)")
NOMINATIM = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org")
OSRM = os.environ.get("OSRM_URL", "https://router.project-osrm.org")
OPEN_METEO = os.environ.get("OPEN_METEO_URL", "https://api.open-meteo.com/v1/forecast")
MI = 1609.344


def _get_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503) or attempt == 2:
                raise
            time.sleep(2 ** attempt)  # brief backoff on rate-limit / transient errors


def geocode(query):
    q = urllib.parse.urlencode({"q": query, "format": "jsonv2", "limit": 1})
    data = _get_json(f"{NOMINATIM}/search?{q}")
    if not data:
        raise ValueError(f"Could not geocode '{query}'")
    d = data[0]
    return {"label": d.get("display_name", query), "lat": float(d["lat"]), "lon": float(d["lon"])}


def _osrm(coords):
    """coords: [(lon,lat),...] -> list of route dicts (alternatives only for 2-point routes)."""
    path = ";".join(f"{lon},{lat}" for lon, lat in coords)
    alt = "&alternatives=3" if len(coords) == 2 else ""
    url = f"{OSRM}/route/v1/driving/{path}?overview=full&geometries=geojson{alt}"
    data = _get_json(url)
    if data.get("code") != "Ok" or not data.get("routes"):
        return []
    out = []
    for r in data["routes"]:
        geom = [[lat, lon] for lon, lat in r["geometry"]["coordinates"]]
        out.append({"geometry": geom, "distance_mi": r["distance"] / MI,
                    "duration_min": r["duration"] / 60.0, "source": "osrm_alternative"})
    return out


def _signature(route):
    g = route["geometry"]; mid = g[len(g) // 2]
    return (round(route["distance_mi"] / 5), round(mid[0], 1), round(mid[1], 1))


def get_three_routes(origin, dest):
    """OSRM alternatives first. If <3 distinct, generate variants via an offset waypoint
    perpendicular to the origin-destination line; labelled fallback_generated so the UI
    is honest that these are via-point variants, not OSRM alternatives."""
    routes, seen = [], set()
    for r in _osrm([(origin["lon"], origin["lat"]), (dest["lon"], dest["lat"])]):
        if _signature(r) not in seen:
            seen.add(_signature(r)); routes.append(r)
    warnings = []
    if len(routes) < 3:
        warnings.append(f"OSRM returned {len(routes)} distinct alternative(s); "
                        "remaining route(s) generated via offset waypoints.")
        dlat, dlon = dest["lat"] - origin["lat"], dest["lon"] - origin["lon"]
        length = math.hypot(dlat, dlon) or 1.0
        plat, plon = -dlon / length, dlat / length  # perpendicular unit vector
        for scale in (0.35, -0.35, 0.7, -0.7, 1.1, -1.1):
            if len(routes) >= 3:
                break
            via = (origin["lon"] + dlon / 2 + plon * scale, origin["lat"] + dlat / 2 + plat * scale)
            try:
                cand = _osrm([(origin["lon"], origin["lat"]), via, (dest["lon"], dest["lat"])])
            except Exception:
                continue
            for r in cand:
                if _signature(r) not in seen and len(routes) < 3:
                    r["source"] = "fallback_generated"
                    seen.add(_signature(r)); routes.append(r)
    return routes[:3], warnings


def haversine_mi(a, b):
    R = 3958.8
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = math.radians(b[0] - a[0]), math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))


def checkpoints(geometry, distance_mi, duration_min, departure, sample_miles):
    """Interpolate points every sample_miles along the polyline (origin + destination included).
    ETA assumes constant average speed = OSRM duration spread over distance."""
    cum = [0.0]
    for i in range(1, len(geometry)):
        cum.append(cum[-1] + haversine_mi(geometry[i - 1], geometry[i]))
    total = cum[-1] or distance_mi or 1.0
    marks, m = [], 0.0
    while m < total:
        marks.append(m); m += sample_miles
    if not marks or marks[-1] < total:
        marks.append(total)
    pts, j = [], 0
    for mark in marks:
        while j < len(cum) - 2 and cum[j + 1] < mark:
            j += 1
        seg = (cum[j + 1] - cum[j]) or 1.0
        f = min(max((mark - cum[j]) / seg, 0.0), 1.0)
        lat = geometry[j][0] + f * (geometry[j + 1][0] - geometry[j][0])
        lon = geometry[j][1] + f * (geometry[j + 1][1] - geometry[j][1])
        eta = departure + timedelta(minutes=duration_min * mark / total)
        pts.append({"mile": round(mark, 1), "lat": round(lat, 5), "lon": round(lon, 5), "eta": eta})
    for i, p in enumerate(pts):
        p["segment_miles"] = round(pts[i + 1]["mile"] - p["mile"], 2) if i + 1 < len(pts) else 0.0
    return pts


_WEATHER_CACHE = {}


def fetch_weather(points, start, end):
    """points: [(lat,lon)]; returns list aligned with points, each a list of
    (utc_datetime, wind_mph, rain_in_hr, snow_in_hr) hourly. Units are read from the
    response (hourly_units) so snowfall cm vs inch is handled correctly."""
    key = (tuple(points), start.date().isoformat(), end.date().isoformat())
    if key in _WEATHER_CACHE:
        return _WEATHER_CACHE[key]
    results = []
    for i in range(0, len(points), 40):
        chunk = points[i:i + 40]
        params = {
            "latitude": ",".join(str(p[0]) for p in chunk),
            "longitude": ",".join(str(p[1]) for p in chunk),
            "hourly": "wind_speed_10m,rain,showers,snowfall",
            "wind_speed_unit": "mph", "precipitation_unit": "inch",
            "timezone": "UTC",
            "start_date": start.date().isoformat(), "end_date": end.date().isoformat(),
        }
        data = _get_json(f"{OPEN_METEO}?{urllib.parse.urlencode(params)}", timeout=30)
        if isinstance(data, dict):
            data = [data]
        for loc in data:
            units = loc.get("hourly_units", {})
            snow_factor = 1 / 2.54 if units.get("snowfall") == "cm" else 1.0
            h = loc["hourly"]
            series = []
            for k, t in enumerate(h["time"]):
                rain = (h.get("rain", [0] * len(h["time"]))[k] or 0) + \
                       (h.get("showers", [0] * len(h["time"]))[k] or 0)
                series.append((
                    datetime.fromisoformat(t).replace(tzinfo=timezone.utc),
                    h["wind_speed_10m"][k] or 0.0,
                    rain,
                    (h.get("snowfall", [0] * len(h["time"]))[k] or 0) * snow_factor,
                ))
            results.append(series)
    _WEATHER_CACHE[key] = results
    return results


def weather_at(series, when):
    """Nearest forecast hour to `when`; returns (wind, rain, snow, clamped_bool)."""
    if not series:
        return 0.0, 0.0, 0.0, True
    best = min(series, key=lambda s: abs((s[0] - when).total_seconds()))
    clamped = when < series[0][0] or when > series[-1][0]
    return best[1], best[2], best[3], clamped
