import math
from datetime import datetime, timedelta, timezone

from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import services
from .risk import assess, recommendation_key, summarize


def _parse_dt(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@api_view(["GET"])
def health(request):
    return Response({"status": "ok"})


@api_view(["POST"])
def routes(request):
    d = request.data
    try:
        origin_q, dest_q = str(d["origin"]).strip(), str(d["destination"]).strip()
        departure = _parse_dt(d["departure"])
        load_lb = float(d["load_lb"])
        sample = int(d.get("sample_miles", 25))
        if sample not in (10, 25, 50):
            raise ValueError("sample_miles must be 10, 25 or 50")
        if not origin_q or not dest_q or load_lb < 0:
            raise ValueError("origin, destination and a non-negative load_lb are required")
    except (KeyError, TypeError, ValueError) as e:
        return Response({"error": str(e)}, status=400)
    try:
        origin, dest = services.geocode(origin_q), services.geocode(dest_q)
        raw, warnings = services.get_three_routes(origin, dest)
        if not raw:
            return Response({"error": "No driving route found between those places."}, status=422)

        per_route = [services.checkpoints(r["geometry"], r["distance_mi"], r["duration_min"],
                                          departure, sample) for r in raw]
        # One batched weather fetch for every checkpoint on every route.
        flat = [(p["lat"], p["lon"]) for pts in per_route for p in pts]
        end = departure + timedelta(minutes=max(r["duration_min"] for r in raw) + 120)
        series = services.fetch_weather(flat, departure - timedelta(hours=2), end)

        out, idx, clamped_any = [], 0, False
        for ri, (r, pts) in enumerate(zip(raw, per_route)):
            cps = []
            for p in pts:
                wind, rain, snow, clamped = services.weather_at(series[idx], p["eta"]); idx += 1
                clamped_any = clamped_any or clamped
                risk = assess(wind, rain, snow, load_lb)
                cps.append({**p, "eta": p["eta"].isoformat(),
                            "weather": {"wind_mph": round(wind, 1), "rain_in_hr": round(rain, 3),
                                        "snow_in_hr": round(snow, 3)},
                            "risk": risk.level, "score": risk.score, "reasons": risk.reasons})
            out.append({"id": ri, "name": f"Route {ri + 1}", "source": r["source"],
                        "distance_mi": round(r["distance_mi"], 1),
                        "duration_min": round(r["duration_min"]),
                        "arrival": (departure + timedelta(minutes=r["duration_min"])).isoformat(),
                        "geometry": r["geometry"], "checkpoints": cps,
                        "summary": summarize(cps)})
        if clamped_any:
            warnings.append("Some ETAs fall outside the forecast window; nearest forecast hour used.")
        best = min(out, key=recommendation_key)
        return Response({"origin": origin, "destination": dest,
                         "departure": departure.isoformat(), "load_lb": load_lb,
                         "sample_miles": sample, "routes": out,
                         "recommended_route_id": best["id"], "warnings": warnings})
    except ValueError as e:
        return Response({"error": str(e)}, status=422)
    except Exception as e:  # upstream API failure
        return Response({"error": f"Upstream routing/weather service failed: {e}"}, status=502)


@api_view(["POST"])
def heatmap(request):
    """Weather-risk corridor grid for the 0-48h slider. Samples points along all route
    geometries plus perpendicular offsets, dedupes onto a ~0.25-degree grid, caps count,
    and returns a risk score per point for each of 49 hours from departure."""
    d = request.data
    try:
        departure = _parse_dt(d["departure"]); load_lb = float(d["load_lb"])
        geometries = d["geometries"]
    except (KeyError, TypeError, ValueError) as e:
        return Response({"error": str(e)}, status=400)
    grid = {}
    for geom in geometries:
        # walk geometry accumulating ~20-mile steps
        acc, prev = 0.0, geom[0]
        samples = [geom[0]]
        for pt in geom[1:]:
            acc += services.haversine_mi(prev, pt); prev = pt
            if acc >= 20:
                samples.append(pt); acc = 0.0
        samples.append(geom[-1])
        for i, (lat, lon) in enumerate(samples):
            nxt = samples[min(i + 1, len(samples) - 1)]
            dlat, dlon = nxt[0] - lat, nxt[1] - lon
            length = math.hypot(dlat, dlon) or 1.0
            for off_mi in (-50, -25, 0, 25, 50):
                olat = lat + (-dlon / length) * off_mi / 69.0
                olon = lon + (dlat / length) * off_mi / (69.0 * max(math.cos(math.radians(lat)), 0.2))
                grid[(round(olat * 4) / 4, round(olon * 4) / 4)] = (round(olat, 4), round(olon, 4))
    points = list(grid.values())[:140]
    try:
        series = services.fetch_weather(points, departure - timedelta(hours=1),
                                        departure + timedelta(hours=50))
    except Exception as e:
        return Response({"error": f"Weather service failed: {e}"}, status=502)
    base = departure.replace(minute=0, second=0, microsecond=0)
    times = [(base + timedelta(hours=h)).isoformat() for h in range(49)]
    out = []
    for (lat, lon), s in zip(points, series):
        scores = []
        for h in range(49):
            wind, rain, snow, _ = services.weather_at(s, base + timedelta(hours=h))
            scores.append(assess(wind, rain, snow, load_lb).score)
        out.append({"lat": lat, "lon": lon, "scores": scores})
    return Response({"times": times, "points": out})
