# Weather-Aware Truck Routing — Spotter Labs Assessment

React (Vite) + Django REST app that helps a truck driver pick the safest of **3 routes**
based on weather at their **estimated arrival time** at checkpoints along each route,
load weight, and travel time. **No API keys required.**

| Concern | Service |
|---|---|
| Geocoding | Nominatim (OpenStreetMap) |
| Routing | OSRM public API (`alternatives=3`) |
| Weather | Open-Meteo hourly forecast (wind mph, rain + showers in/hr, snowfall in/hr) |
| Map | Leaflet + OpenStreetMap tiles, `leaflet.heat` corridor heatmap |

## Run locally

Backend (terminal 1):
```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python manage.py runserver        # http://localhost:8000
python manage.py test             # 11 unit tests: risk bands, load rules, ranking, sampling
```

Frontend (terminal 2):
```bash
cd frontend
npm install
npm run dev                       # http://localhost:5173
```
Optional env: copy `backend/.env.example` / `frontend/.env.example`
(`VITE_API_URL` points the frontend at the backend; defaults to `http://localhost:8000`).

## How it works

1. **Routes** — OSRM alternatives between the geocoded origin/destination. If OSRM returns
   fewer than 3 distinct routes, extra variants are generated via an offset waypoint
   perpendicular to the trip line and are **labelled "via-point variant"** in the UI
   (`source: "fallback_generated"` in the API) rather than passed off as OSRM alternatives.
2. **Checkpoints** — interpolated along each route polyline every **10 / 25 / 50 miles**
   (user-selectable, origin + destination included). ETA assumes constant average speed
   (OSRM duration spread over distance). Weather is fetched in **one batched Open-Meteo
   request** for all checkpoints on all routes and read at the forecast hour nearest each ETA.
   Snowfall units are taken from the response `hourly_units` (cm converted to inches if needed).
3. **Risk** (`backend/routing/risk.py`, pure + unit-tested) — exactly the spec tables:
   wind <25 / 25–34 / 35–44 / 45–54 / ≥55 mph; rain <0.10 / 0.10–0.25 / 0.25–0.50 / 0.50–1.00 / >1.00 in/hr;
   snow <0.5 / 0.5–1.0 / 1.0–2.0 / 2.0–3.0 / >3.0 in/hr (rain/snow Severe includes its top value).
   Overall = worst condition, then load rules: ≥55 mph No Travel any load;
   45–54 mph + >30,000 lb No Travel; 35–44 mph + >40,000 lb Severe.
4. **Recommendation** — fewest **severe miles** (Severe + No-Travel segment miles) →
   fewest **high miles** (High-only, no double counting) → lowest **mile-weighted average risk**
   → shortest travel time. Each checkpoint represents the segment to the next checkpoint.
5. **Heatmap** — corridor grid sampled along all routes with ±25/±50-mile perpendicular
   offsets, deduped to a 0.25° grid (capped ~140 points), risk score per point for each of
   **49 hours** from departure. The 0–48h slider (with play) re-renders a blurred
   `leaflet.heat` layer client-side — no refetch while scrubbing.

## API

- `GET /api/health/`
- `POST /api/routes/` `{origin, destination, departure (ISO), load_lb, sample_miles: 10|25|50}`
  → resolved places, 3 routes (geometry, distance, duration, arrival, checkpoints with
  ETA/weather/risk/reasons, summary), `recommended_route_id`, `warnings`.
- `POST /api/heatmap/` `{departure, load_lb, geometries: [[[lat,lon],…],…]}`
  → `{times: [49 ISO hours], points: [{lat, lon, scores: [49 risk scores 0–4]}]}`

## Deploy (free tiers, no keys)

- **Backend:** Render/Railway/Fly — build `pip install -r backend/requirements.txt`,
  start `gunicorn config.wsgi --chdir backend` (or `cd backend && gunicorn config.wsgi`).
  Set `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY`, `CORS_ALLOWED_ORIGINS=<frontend origin>`.
- **Frontend:** Vercel/Netlify — root `frontend`, build `npm run build`, output `dist`,
  env `VITE_API_URL=<backend origin>`.

## Limitations / assumptions

- Public OSRM/Nominatim/Open-Meteo are rate-limited demo services; the backend retries
  429/5xx with backoff and caches weather per request set, but a production version would
  self-host OSRM/Nominatim or use a keyed provider. (During development the shared egress IP
  had exhausted Open-Meteo's daily free limit, so the end-to-end check used live
  geocoding/routing with mocked weather; risk logic is covered by unit tests.)
- ETA uses constant average speed, not per-segment OSRM step durations or traffic.
- Weather is hourly; checkpoint weather is the nearest forecast hour to ETA.
- Departures far outside the forecast window clamp to the nearest forecast hour, with a warning.
- Truck restrictions (height/weight/hazmat routing) are out of scope — OSRM car profile.
