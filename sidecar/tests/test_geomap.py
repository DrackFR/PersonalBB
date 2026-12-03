import _isolation  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import json
import re
import time
import unittest
from unittest.mock import patch

from personalbb_worker import config, geomap, store


class GeomapDatasetAndCatalogTests(unittest.TestCase):
    def test_isolation_active(self):
        self.assertFalse(config.inside_real_root(config.STATE_DIR))

    def test_catalog_structure_and_counts(self):
        cat = geomap.h_catalog({})
        self.assertIn("categories", cat)
        self.assertIn("regions", cat)
        self.assertGreaterEqual(len(cat["regions"]), 6)

        layers_by_id = {}
        for group in cat["categories"]:
            self.assertTrue(group["id"] and group["pt"] and group["en"])
            for layer in group["layers"]:
                layers_by_id[layer["id"]] = layer
                self.assertIn("legend", layer)
                self.assertTrue(layer["legend"])

        self.assertEqual(set(layers_by_id.keys()), set(geomap.ALL_LAYERS))
        self.assertEqual(layers_by_id["pipelines"]["count"], len(geomap.PIPELINES))
        self.assertEqual(layers_by_id["trade_flows"]["count"], len(geomap.TRADE_FLOWS))
        self.assertEqual(layers_by_id["chokepoints"]["count"], len(geomap.CHOKEPOINTS))
        self.assertEqual(layers_by_id["facilities"]["count"], len(geomap.FACILITIES))
        self.assertEqual(layers_by_id["climate_risk"]["count"], len(geomap.CLIMATE_RISK))
        self.assertEqual(layers_by_id["geopolitics"]["count"], len(geomap.GEOPOLITICS))

        pipe_keys = {x["key"] for x in layers_by_id["pipelines"]["legend"]}
        self.assertEqual(pipe_keys, set(geomap.DIAMETER_CLASSES))
        clim_keys = {x["key"] for x in layers_by_id["climate_risk"]["legend"]}
        self.assertEqual(clim_keys, set(geomap.HAZARD_TYPES))

    def test_dataset_minimums_and_coordinate_validity(self):
        self.assertGreaterEqual(len(geomap.PIPELINES), 28)
        self.assertGreaterEqual(len(geomap.TRADE_FLOWS), 20)
        self.assertEqual(len(geomap.CHOKEPOINTS), 12)
        self.assertGreaterEqual(len(geomap.FACILITIES), 65)
        self.assertGreaterEqual(len(geomap.CLIMATE_RISK), 18)
        self.assertGreaterEqual(len(geomap.GEOPOLITICS), 10)

        seen_diam = set()
        for p in geomap.PIPELINES:
            self.assertIn(p["diameter_class"], geomap.DIAMETER_CLASSES)
            seen_diam.add(p["diameter_class"])
            self.assertGreaterEqual(len(p["coords"]), 3, p["id"])
            for lat, lon in p["coords"]:
                self.assertTrue(-90 <= lat <= 90 and -180 <= lon <= 180, p["id"])
        self.assertEqual(seen_diam, set(geomap.DIAMETER_CLASSES))

        for tf in geomap.TRADE_FLOWS:
            self.assertGreaterEqual(len(tf["coords"]), 5, tf["id"])
            for lat, lon in tf["coords"]:
                self.assertTrue(-90 <= lat <= 90 and -180 <= lon <= 180, tf["id"])

        fac_tickers = {f["ticker"] for f in geomap.FACILITIES}
        for must_have in ("TSM", "NVDA", "INTC", "ASML", "TSLA", "PETR4", "VALE3", "BHP", "XOM", "SHEL", "AAPL", "MSFT", "AMZN"):
            self.assertIn(must_have, fac_tickers)

        seen_haz = set()
        for cz in geomap.CLIMATE_RISK:
            self.assertIn(cz["hazard"], geomap.HAZARD_TYPES)
            seen_haz.add(cz["hazard"])
            self.assertTrue(1 <= cz["severity"] <= 100)
            self.assertGreaterEqual(len(cz["coords"]), 3)
        self.assertEqual(seen_haz, set(geomap.HAZARD_TYPES))


class GeospatialMathTests(unittest.TestCase):
    def test_haversine_km(self):
        self.assertAlmostEqual(geomap.haversine_km(0.0, 0.0, 0.0, 0.0), 0.0, places=6)
        # 1 degree along the equator ~ 111.195 km
        self.assertAlmostEqual(geomap.haversine_km(0.0, 0.0, 0.0, 1.0), 111.195, delta=0.2)
        # NYC (40.7128, -74.0060) -> London (51.5074, -0.1278) ~ 5570 km
        nyc_lon = geomap.haversine_km(40.7128, -74.0060, 51.5074, -0.1278)
        self.assertAlmostEqual(nyc_lon, 5570.0, delta=30.0)

    def test_point_in_polygon(self):
        square = [[0.0, 0.0], [0.0, 10.0], [10.0, 10.0], [10.0, 0.0]]
        self.assertTrue(geomap.point_in_polygon(5.0, 5.0, square))
        self.assertFalse(geomap.point_in_polygon(15.0, 5.0, square))
        self.assertFalse(geomap.point_in_polygon(-1.0, 5.0, square))
        # Concave L-shape polygon
        l_shape = [[0.0, 0.0], [0.0, 10.0], [4.0, 10.0], [4.0, 4.0], [10.0, 4.0], [10.0, 0.0]]
        self.assertTrue(geomap.point_in_polygon(2.0, 8.0, l_shape))
        self.assertTrue(geomap.point_in_polygon(8.0, 2.0, l_shape))
        self.assertFalse(geomap.point_in_polygon(8.0, 8.0, l_shape))

    def test_polygon_area_km2(self):
        eq_sq = [[0.0, 0.0], [0.0, 1.0], [1.0, 1.0], [1.0, 0.0]]
        area_eq = geomap.polygon_area_km2(eq_sq)
        self.assertAlmostEqual(area_eq, 12364.0, delta=120.0)
        # Closed ring gives identical area
        self.assertAlmostEqual(geomap.polygon_area_km2(eq_sq + [eq_sq[0]]), area_eq, places=2)
        # 60N square is roughly half the equatorial area
        hi_sq = [[60.0, 0.0], [60.0, 1.0], [61.0, 1.0], [61.0, 0.0]]
        area_hi = geomap.polygon_area_km2(hi_sq)
        self.assertAlmostEqual(area_hi, 6087.0, delta=120.0)
        self.assertEqual(geomap.polygon_area_km2([[0, 0], [1, 1]]), 0.0)

    def test_segment_hits_geometry(self):
        poly = {"type": "polygon", "coords": [[10.0, 10.0], [10.0, 20.0], [20.0, 20.0], [20.0, 10.0]]}
        # Segment passes right through polygon even though both endpoints are outside
        self.assertTrue(geomap.segment_hits_geometry([[15.0, 0.0], [15.0, 30.0]], poly))
        # Segment completely north of polygon
        self.assertFalse(geomap.segment_hits_geometry([[25.0, 0.0], [25.0, 30.0]], poly))
        # Circle intersection by chord (endpoints outside, chord passes near center)
        circle = {"type": "circle", "center": [0.0, 5.0], "radius_km": 150.0}
        self.assertTrue(geomap.segment_hits_geometry([[0.0, 0.0], [0.0, 10.0]], circle))
        self.assertFalse(geomap.segment_hits_geometry([[5.0, 0.0], [5.0, 10.0]], circle))
        # Bbox intersection
        bbox = {"type": "bbox", "bbox": [10.0, 10.0, 20.0, 20.0]}
        self.assertTrue(geomap.segment_hits_geometry([[5.0, 15.0], [25.0, 15.0]], bbox))


class GeomapEndpointsTests(unittest.TestCase):
    def test_layers_fixtures_mode_and_filters(self):
        with patch.object(config, "MODE", "fixtures"):
            res = geomap.h_layers({})
            self.assertTrue(res["fixture"])
            self.assertEqual(res["source"], "FIXTURE")
            self.assertEqual(len(res["layers"]["pipelines"]), len(geomap.PIPELINES))
            self.assertEqual(len(res["layers"]["chokepoints"]), len(geomap.CHOKEPOINTS))
            self.assertEqual(res["layers"]["live_vessels"], [])
            self.assertEqual(res["layers"]["live_aircraft"], [])

            # Subset layers
            sub = geomap.h_layers({"layers": "pipelines,chokepoints"})
            self.assertEqual(len(sub["layers"]["pipelines"]), len(geomap.PIPELINES))
            self.assertEqual(len(sub["layers"]["chokepoints"]), len(geomap.CHOKEPOINTS))
            self.assertEqual(sub["layers"]["facilities"], [])

            # Bbox filter: Europe only
            eur = geomap.h_layers({"layers": "pipelines,facilities", "bbox": "35,-10,65,30"})
            pipe_ids = {p["id"] for p in eur["layers"]["pipelines"]}
            self.assertIn("europipe_ii", pipe_ids)
            self.assertNotIn("gasbol", pipe_ids)
            fac_ids = {f["id"] for f in eur["layers"]["facilities"]}
            self.assertIn("asml_veldhoven", fac_ids)
            self.assertNotIn("tsm_fab18", fac_ids)

            # Query filter (accent-insensitive)
            qres = geomap.h_layers({"q": "carajas"})
            self.assertTrue(any(f["id"] == "vale_carajas" for f in qres["layers"]["facilities"]))

            # include_live=1 in fixtures mode never raises
            live = geomap.h_layers({"layers": "live_vessels,live_aircraft", "include_live": "1"})
            self.assertEqual(live["layers"]["live_vessels"], [])
            self.assertEqual(live["layers"]["live_aircraft"], [])
            self.assertTrue(live["notes"])

        with self.assertRaises(ValueError):
            geomap.h_layers({"layers": "nonexistent_layer"})
        with self.assertRaises(ValueError):
            geomap.h_layers({"bbox": "50,10,40,20"})

    def test_cached_portwatch_enrichment_in_live_mode(self):
        fake_pw = {
            "epoch": time.time(),
            "ingested_at": "2026-11-28T00:00:00Z",
            "data": [{
                "id": "chokepoint6", "name": "Strait of Hormuz", "latest": "2026-11-25",
                "dates": ["2026-11-24", "2026-11-25"], "total": [115, 121],
                "summary": {"total": {"last7": 119.5, "chg_pct": -3.2, "trend": "down"}},
            }],
        }
        store.kv_set("krns:choke:v1", json.dumps(fake_pw))
        with patch.object(config, "MODE", "live"):
            res = geomap.h_layers({"layers": "chokepoints"})
            hormuz = next(c for c in res["layers"]["chokepoints"] if c["id"] == "hormuz")
            self.assertIsNotNone(hormuz["live_transits"])
            self.assertEqual(hormuz["live_transits"]["last7"], 119.5)
            self.assertEqual(hormuz["live_transits"]["source"], "IMF PortWatch")

    def test_spatial_impact_polygon_circle_and_empty_bbox(self):
        with patch.object(config, "MODE", "fixtures"):
            # Polygon over Taiwan & Taiwan Strait
            tw_poly = {
                "geometry": {
                    "type": "polygon",
                    "coords": [[21.5, 118.5], [21.5, 122.5], [26.0, 122.5], [26.0, 118.5]],
                }
            }
            out = geomap.h_spatial(tw_poly)
            self.assertGreater(out["area_km2"], 100_000.0)
            self.assertGreater(out["total_hits"], 5)
            self.assertGreaterEqual(out["risk_score"], 60)
            self.assertLessEqual(out["risk_score"], 100)
            exposed = {t["ticker"] for t in out["exposed_tickers"]}
            self.assertIn("TSM", exposed)
            self.assertTrue(any(c["id"] == "taiwan_strait" for c in out["by_layer"]["chokepoints"]))
            self.assertTrue(out["summary_pt"] and out["summary_en"])

            # Circle around Strait of Hormuz (400 km radius)
            hormuz_circle = {
                "geometry": {"type": "circle", "center": [26.56, 56.25], "radius_km": 400}
            }
            cout = geomap.h_spatial(hormuz_circle)
            self.assertGreater(cout["area_km2"], 480_000.0)
            self.assertTrue(any(c["id"] == "hormuz" for c in cout["by_layer"]["chokepoints"]))
            self.assertGreaterEqual(cout["risk_score"], 50)

            # Empty patch of South Pacific ocean
            empty_bbox = {"geometry": {"type": "bbox", "bbox": [-50.0, -145.0, -45.0, -140.0]}}
            eout = geomap.h_spatial(empty_bbox)
            self.assertEqual(eout["total_hits"], 0)
            self.assertEqual(eout["risk_score"], 0)
            self.assertEqual(eout["exposed_tickers"], [])

            # GeoJSON Polygon format from maps-core.ts zoneToGeoJson ([lon, lat])
            geo_poly = {
                "geometry": {
                    "type": "Polygon",
                    "shape": "polygon",
                    "coordinates": [[[118.5, 21.5], [122.5, 21.5], [122.5, 26.0], [118.5, 26.0], [118.5, 21.5]]],
                }
            }
            gout = geomap.h_spatial(geo_poly)
            self.assertEqual(gout["total_hits"], out["total_hits"])
            self.assertEqual(gout["risk_score"], out["risk_score"])

            geo_circle = {
                "geometry": {
                    "type": "Polygon",
                    "shape": "circle",
                    "center": [56.25, 26.56],
                    "radius_km": 400,
                    "coordinates": [[[55.0, 26.0], [57.0, 26.0], [57.0, 27.0], [55.0, 26.0]]],
                }
            }
            gcout = geomap.h_spatial(geo_circle)
            self.assertEqual(gcout["total_hits"], cout["total_hits"])
            self.assertEqual(gcout["risk_score"], cout["risk_score"])

        with self.assertRaises(ValueError):
            geomap.h_spatial({})
        with self.assertRaises(ValueError):
            geomap.h_spatial({"geometry": {"type": "triangle"}})

    def test_company_footprint_and_supply_chain(self):
        with patch.object(config, "MODE", "fixtures"):
            tsm = geomap.h_company({}, "TSM")
            self.assertEqual(tsm["ticker"], "TSM")
            self.assertIsNotNone(tsm["hq"])
            self.assertGreaterEqual(len(tsm["facilities"]), 5)
            self.assertGreaterEqual(len(tsm["supply_chain"]), 5)
            for node in tsm["supply_chain"]:
                self.assertIn("coords", node)
                self.assertGreaterEqual(len(node["coords"]), 2)
                self.assertIn("role", node)

            # Alias resolution (PBR -> PETR4)
            pbr = geomap.h_company({}, "PBR")
            self.assertGreaterEqual(len(pbr["facilities"]), 3)
            self.assertTrue(any(f["id"] == "petr_replan" for f in pbr["facilities"]))

    def test_series_endpoint(self):
        with patch.object(config, "MODE", "fixtures"):
            ch = geomap.h_series({"kind": "chokepoint", "id": "hormuz"})
            self.assertEqual(ch["id"], "hormuz")
            self.assertEqual(len(ch["dates"]), 90)
            self.assertEqual(len(ch["values"]), 90)
            self.assertGreater(ch["avg"], 80.0)

            pipe = geomap.h_series({"kind": "pipeline", "id": "europipe_ii"})
            self.assertEqual(pipe["unit"], "MCM/d")
            self.assertGreater(pipe["avg"], 30.0)

            ns = geomap.h_series({"kind": "pipeline", "id": "nord_stream"})
            self.assertEqual(ns["avg"], 0.0)

            tf = geomap.h_series({"kind": "trade_flow", "id": "iron_brazil_china"})
            self.assertEqual(len(tf["dates"]), 90)

            cz = geomap.h_series({"kind": "climate_risk", "id": "gulf_hurricane_corridor"})
            self.assertGreater(cz["avg"], 50.0)

            gz = geomap.h_series({"kind": "geopolitics", "id": "geo_red_sea"})
            self.assertGreater(gz["avg"], 50.0)

            fac = geomap.h_series({"kind": "facility", "id": "tsm_fab18"})
            self.assertGreater(fac["avg"], 50.0)

        with self.assertRaises(ValueError):
            geomap.h_series({"kind": "chokepoint"})
        with self.assertRaises(LookupError):
            geomap.h_series({"kind": "chokepoint", "id": "unknown_strait"})

    def test_news_endpoint_fixtures(self):
        with patch.object(config, "MODE", "fixtures"):
            all_news = geomap.h_news({})
            self.assertEqual(all_news["source"], "FIXTURE")
            self.assertGreaterEqual(len(all_news["items"]), 6)
            for it in all_news["items"]:
                self.assertIn("title", it)
                self.assertIn("url", it)
                self.assertIn("lat", it)
                self.assertIn("lon", it)

            latam = geomap.h_news({"region": "LATAM"})
            self.assertTrue(latam["items"])
            self.assertTrue(all(x["country"] in ("Brazil", "Panama") for x in latam["items"]))

            tsm = geomap.h_news({"ticker": "TSM"})
            self.assertEqual(len(tsm["items"]), 1)
            self.assertIn("TSMC", tsm["items"][0]["title"])

            eu = geomap.h_news({"region": "EUROPE"})
            self.assertTrue(eu["items"])
            ap = geomap.h_news({"region": "ASIA"})
            self.assertTrue(ap["items"])
            br = geomap.h_news({"region": "BRAZIL"})
            self.assertTrue(br["items"])
            self.assertTrue(all(x["country"] == "Brazil" for x in br["items"]))

    def test_saved_maps_crud(self):
        # Clear any prior saved list
        store.kv_set(geomap.SAVED_KV_KEY, "[]")
        self.assertEqual(geomap.h_saved({})["items"], [])

        # Create (verifying full desktop SavedMapRec round-trip fields)
        created = geomap.h_saved_post({
            "name": "Europe Gas Trunklines",
            "region": "EUR",
            "center": [50.0, 12.0],
            "zoom": 4,
            "view": "CHART",
            "layers": ["pipelines", "chokepoints", "invalid_ignored"],
            "opacity": {"pipelines": 0.65, "bogus": 0.5},
            "filters": {"commodity": "gas"},
            "zone": {"type": "circle", "center": [54.0, 7.0], "radiusKm": 200},
            "pins": [{"lat": 51.0, "lon": 10.0, "text": "Hub"}],
            "ticker": "eqnr",
            "geometries": [{"type": "circle", "center": [54.0, 7.0], "radius_km": 200}],
            "notes": "Winter watch",
            "saved_at": "2026-12-03T01:23:45Z",
        })
        self.assertTrue(created["ok"])
        mid = created["item"]["id"]
        self.assertEqual(created["item"]["layers"], ["pipelines", "chokepoints"])
        self.assertEqual(created["item"]["view"], "CHART")
        self.assertEqual(created["item"]["opacity"], {"pipelines": 0.65})
        self.assertEqual(created["item"]["filters"], {"commodity": "gas"})
        self.assertEqual(created["item"]["zone"]["type"], "circle")
        self.assertEqual(len(created["item"]["pins"]), 1)
        self.assertEqual(created["item"]["ticker"], "EQNR")
        self.assertEqual(created["item"]["saved_at"], "2026-12-03T01:23:45Z")
        self.assertEqual(len(geomap.h_saved({})["items"]), 1)

        # Update existing id
        updated = geomap.h_saved_post({
            "id": mid, "name": "Europe Gas & LNG", "region": "EUR",
            "layers": ["pipelines", "trade_flows"],
        })
        self.assertTrue(updated["ok"])
        self.assertEqual(len(updated["items"]), 1)
        self.assertEqual(updated["items"][0]["name"], "Europe Gas & LNG")
        self.assertEqual(updated["items"][0]["center"], [50.0, 12.0])

        # Delete
        deleted = geomap.h_saved_post({"action": "delete", "id": mid})
        self.assertTrue(deleted["ok"])
        self.assertEqual(deleted["items"], [])
        self.assertEqual(geomap.h_saved({})["items"], [])

        with self.assertRaises(ValueError):
            geomap.h_saved_post({"region": "EUR"})
        with self.assertRaises(ValueError):
            geomap.h_saved_post({"action": "delete"})

    def test_live_bbox_does_not_clip_static_and_empty_spatial_layers(self):
        with patch.object(config, "MODE", "fixtures"):
            full = geomap.h_layers({"layers": "pipelines,live_vessels"})
            live = geomap.h_layers({"layers": "pipelines,live_vessels", "include_live": "1", "live_bbox": "-30,-50,-10,-35"})
            self.assertEqual(len(live["layers"]["pipelines"]), len(full["layers"]["pipelines"]))
        zero = geomap.analyze_spatial({"type": "bbox", "bbox": [-80, -170, 80, 170]}, layers=[])
        self.assertEqual(zero["total_hits"], 0)
        self.assertEqual(zero["by_layer"], {})

    def test_route_patterns_exact_match(self):
        get_pats = [(re.compile(p), fn) for p, fn in geomap.ROUTES_GET]
        post_pats = [(re.compile(p), fn) for p, fn in geomap.ROUTES_POST]

        for path in ("/api/maps/catalog", "/api/maps/layers", "/api/maps/company/PETR4",
                     "/api/maps/company/005930.KS", "/api/maps/company/TTF=F", "/api/maps/company/^BVSP",
                     "/api/maps/series", "/api/maps/news", "/api/maps/saved"):
            self.assertTrue(any(rx.match(path) for rx, _ in get_pats), f"GET unmatched: {path}")

        for path in ("/api/maps/spatial", "/api/maps/saved"):
            self.assertTrue(any(rx.match(path) for rx, _ in post_pats), f"POST unmatched: {path}")


if __name__ == "__main__":
    unittest.main()
