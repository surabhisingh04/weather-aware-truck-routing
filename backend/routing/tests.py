from datetime import datetime, timezone

from django.test import SimpleTestCase

from .risk import assess, rain_level, recommendation_key, snow_level, summarize, wind_level
from .services import checkpoints, weather_at


class ThresholdTests(SimpleTestCase):
    def test_wind_bands(self):
        cases = [(0, "Low"), (24.9, "Low"), (25, "Moderate"), (34.9, "Moderate"),
                 (35, "High"), (44.9, "High"), (45, "Severe"), (54.9, "Severe"), (55, "No Travel")]
        for v, expected in cases:
            self.assertEqual(wind_level(v), expected, v)

    def test_rain_bands_inclusive_severe_top(self):
        cases = [(0.09, "Low"), (0.10, "Moderate"), (0.25, "High"), (0.50, "Severe"),
                 (1.00, "Severe"), (1.01, "No Travel")]
        for v, expected in cases:
            self.assertEqual(rain_level(v), expected, v)

    def test_snow_bands_inclusive_severe_top(self):
        cases = [(0.4, "Low"), (0.5, "Moderate"), (1.0, "High"), (2.0, "Severe"),
                 (3.0, "Severe"), (3.1, "No Travel")]
        for v, expected in cases:
            self.assertEqual(snow_level(v), expected, v)


class LoadRuleTests(SimpleTestCase):
    def test_55_no_travel_any_load(self):
        self.assertEqual(assess(55, 0, 0, 0).level, "No Travel")

    def test_45_to_54_over_30000_no_travel(self):
        self.assertEqual(assess(45, 0, 0, 30001).level, "No Travel")
        self.assertEqual(assess(54, 0, 0, 30000).level, "Severe")  # strictly greater

    def test_35_to_44_over_40000_severe(self):
        self.assertEqual(assess(35, 0, 0, 40001).level, "Severe")
        self.assertEqual(assess(44, 0, 0, 40000).level, "High")

    def test_worst_condition_wins(self):
        self.assertEqual(assess(10, 0.6, 0, 1000).level, "Severe")
        self.assertEqual(assess(10, 0, 3.5, 1000).level, "No Travel")


class SummaryTests(SimpleTestCase):
    def test_miles_and_average(self):
        cps = [{"segment_miles": 25, "risk": "Low", "score": 0},
               {"segment_miles": 25, "risk": "High", "score": 2},
               {"segment_miles": 25, "risk": "No Travel", "score": 4},
               {"segment_miles": 0, "risk": "Severe", "score": 3}]
        s = summarize(cps)
        self.assertEqual(s["severe_miles"], 25)       # No Travel counted in severe miles
        self.assertEqual(s["no_travel_miles"], 25)
        self.assertEqual(s["high_miles"], 25)
        self.assertAlmostEqual(s["avg_risk"], 2.0)
        self.assertEqual(s["max_risk"], "No Travel")

    def test_recommendation_order(self):
        def route(sev, high, avg, dur):
            return {"duration_min": dur, "summary": {"severe_miles": sev, "high_miles": high, "avg_risk": avg}}
        routes = [route(0, 50, 1.0, 300), route(10, 0, 0.5, 200), route(0, 20, 2.0, 400),
                  route(0, 20, 1.0, 500), route(0, 20, 1.0, 450)]
        self.assertIs(min(routes, key=recommendation_key), routes[4])


class CheckpointTests(SimpleTestCase):
    def test_sampling_and_eta(self):
        geom = [[40.0, -75.0], [40.0, -74.0]]  # ~53 miles east
        dep = datetime(2026, 12, 30, 8, tzinfo=timezone.utc)
        pts = checkpoints(geom, 53, 60, dep, 25)
        self.assertEqual([p["mile"] for p in pts[:2]], [0.0, 25.0])
        self.assertEqual(pts[-1]["segment_miles"], 0)
        self.assertAlmostEqual(sum(p["segment_miles"] for p in pts), pts[-1]["mile"], places=1)
        self.assertEqual(pts[0]["eta"], dep)
        self.assertGreater(pts[-1]["eta"], dep)

    def test_weather_at_nearest_and_clamp(self):
        t0 = datetime(2026, 12, 30, 8, tzinfo=timezone.utc)
        from datetime import timedelta
        series = [(t0, 10, 0, 0), (t0 + timedelta(hours=1), 30, 0, 0)]
        self.assertEqual(weather_at(series, t0 + timedelta(minutes=40))[0], 30)
        self.assertTrue(weather_at(series, t0 + timedelta(days=3))[3])
