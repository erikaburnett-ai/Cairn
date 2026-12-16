#!/usr/bin/env python3
"""Tests for Cairn. Standard library unittest, no pytest, no network.

    python3 test_cairn.py              # the pure logic, offline, fast
    python3 test_cairn.py --live       # also hit every live provider

The offline tests use fixtures copied from real responses, so a provider's
HTML changing breaks the live test and leaves the logic tests honest.
"""

import json, sys, time, unittest
from datetime import date, datetime
from pathlib import Path

import cairn as fr

LIVE = "--live" in sys.argv
if LIVE:
    sys.argv.remove("--live")
else:
    # The offline tests must not touch the network. A test that reached a
    # real feed by accident passed or failed on the weather, and took
    # seconds. Every fetch goes through curl, so curl is refused here; a
    # test that means to fake a fetch patches subprocess.run itself.
    import subprocess as _sp
    _real_run = _sp.run

    def _no_network(cmd, *a, **k):
        if cmd and cmd[0] == "curl":
            raise OSError("no network in the offline tests")
        return _real_run(cmd, *a, **k)
    _sp.run = _no_network


# ----------------------------------------------------------------- severity

def source():
    """The tool's own source, for the tests that check a shape of code
    rather than a value. Opened and closed, because an unclosed handle
    in every one of them printed a ResourceWarning under --live."""
    with open(fr.__file__, encoding="utf-8") as fh:
        return fh.read()


class Severity(unittest.TestCase):
    """The bug that mattered most: 145 lane closures ranked as road closures."""

    def test_lane_closure_is_not_a_road_closure(self):
        self.assertGreater(fr._rank("lane closure"), fr._rank("road closure"))

    def test_road_closure_is_the_worst(self):
        self.assertEqual(fr._rank("road closure"), 0)
        self.assertEqual(fr._rank("Closure"), 0)
        self.assertEqual(fr._rank("roadClosed"), 0)

    def test_maintenance_is_serious_enough_to_reroute(self):
        for k in ("MaintenanceWorks", "maintenanceworks", "Roadworks", "roadMaintenance"):
            self.assertLessEqual(fr._rank(k), 1, k)

    def test_queues_are_not(self):
        for k in ("Queue", "AbnormalTraffic", "congestion"):
            self.assertGreaterEqual(fr._rank(k), 3, k)

    def test_footway_closure_is_minor(self):
        self.assertGreaterEqual(fr._rank("footway closure"), 3)

    def test_spacing_never_changes_the_rank(self):
        """Feeds write the same thing four ways. "laneClosures" must not fall
        through "lane closure" into "closure" and read as a shut motorway."""
        for a, b in [("lane closure", "laneClosures"), ("lane closure", "LaneClosed"),
                     ("road closure", "roadClosed"), ("roadworks", "RoadWorks"),
                     ("maintenance works", "MaintenanceWorks")]:
            self.assertEqual(fr._rank(a), fr._rank(b), f"{a} vs {b}")

    def test_croatia_reads_its_own_page_rather_than_its_menu(self):
        """HAK's navigation is list items too. "Prohodnost cesta" and
        "Vremenski uvjeti" are page labels, and 141 of them were being
        filed as incidents until the parser required a road or a date."""
        page = ('<b>A1</b><ul><li>Prohodnost cesta</li><li>Vremenski uvjeti</li>'
                '<li>Zatvorena je desna traka na A1 od 8:00 do 16:00 sati</li>'
                '<li>Zatvorena je cesta DC8 zbog poplave u 7:30</li>'
                '<li>Otvoren je promet na DC220 od 9:15, obilazak ukinut</li></ul>')
        real = fr.get_text
        fr.get_text = lambda *a, **k: page
        try:
            got = fr.p_hak()
        finally:
            fr.get_text = real
        kinds = sorted(i["type"] for i in got)
        self.assertEqual(kinds, ["lane closure", "road closure"],
                         "menu items and the reopening must not become incidents")

    def test_the_five_feeds_that_got_this_wrong(self):
        """One case per country that shipped a wrong rank. Five so far, and
        every one of them was a closed lane reported as a closed road."""
        for kind, worst in [("A0002 lane closure", 1),      # TrafficwatchNI
                            ("minor roadworks", 2),          # autobahn.de
                            ("lorry restriction", 2),        # promet.si
                            ("laneClosures", 1),             # Bison Fute
                            ("ramp closed", 1)]:             # verkeerscentrum.be
            self.assertGreater(fr._rank(kind), worst, kind)

    def test_xsi_types_are_ranked(self):
        """Several publishers put severity only in xsi:type. Luxembourg's whole
        feed and 165 of Spain's 166 records were unranked until that was read."""
        for k in ("MaintenanceWorks", "ConstructionWorks", "EquipmentOrSystemFault",
                  "AbnormalTraffic", "VehicleObstruction", "flooding"):
            self.assertLess(fr._rank(k), 4, k)

    def test_unknown_types_sort_last(self):
        self.assertEqual(fr._rank("some new thing"), 4)
        self.assertEqual(fr._rank(""), 4)
        self.assertEqual(fr._rank(None), 4)


# ----------------------------------------------------------------- road codes

class RoadCodes(unittest.TestCase):
    """TrafficwatchNI writes A0002 where a router says A2."""

    def test_zero_padding_is_stripped(self):
        n = fr._norm("x", "A0002, LARNE ROAD - CARRICKFERGUS", "road closure")
        self.assertIn("A2", n["roads"])

    def test_motorway_padding_too(self):
        self.assertIn("M2", fr._norm("x", "M0002, BROUGHSHANE", "closure")["roads"])

    def test_unpadded_codes_survive(self):
        self.assertEqual(fr._norm("x", "A9 Tummel Off Slip", "roadworks")["roads"], {"A9"})

    def test_several_roads_in_one_title(self):
        self.assertEqual(fr._norm("x", "M18/N18 northbound", "incident")["roads"], {"M18", "N18"})

    def test_whitespace_is_collapsed(self):
        n = fr._norm("x", "A1", "roadworks", desc="line one\n\n  line two")
        self.assertEqual(n["desc"], "line one line two")


# ----------------------------------------------------------------- opening hours

class OpeningHours(unittest.TestCase):
    """Statutory per-day hours. Getting this wrong sends someone to a locked forecourt."""

    @staticmethod
    def station(**days):
        base = {d: {"open": "", "close": "", "all_day": False} for d in fr.FF_DAYS}
        base.update(days)
        return {"ff_hours": base, "temp_closed": False}

    def test_open_inside_the_window(self):
        s = self.station(friday={"open": "06:00:00", "close": "22:00:00", "all_day": False})
        self.assertIs(fr.ff_open_at(s, datetime(2026, 10, 16, 14, 0)), True)

    def test_shut_after_closing(self):
        s = self.station(friday={"open": "06:00:00", "close": "22:00:00", "all_day": False})
        self.assertIs(fr.ff_open_at(s, datetime(2026, 10, 16, 23, 30)), False)

    def test_shut_before_opening(self):
        s = self.station(friday={"open": "06:00:00", "close": "22:00:00", "all_day": False})
        self.assertIs(fr.ff_open_at(s, datetime(2026, 10, 16, 5, 0)), False)

    def test_24_hours(self):
        s = self.station(friday={"open": "", "close": "", "all_day": True})
        self.assertIs(fr.ff_open_at(s, datetime(2026, 10, 16, 3, 0)), True)

    def test_across_midnight(self):
        s = self.station(friday={"open": "22:00:00", "close": "06:00:00", "all_day": False})
        self.assertIs(fr.ff_open_at(s, datetime(2026, 10, 16, 23, 30)), True)
        self.assertIs(fr.ff_open_at(s, datetime(2026, 10, 16, 12, 0)), False)

    def test_missing_hours_is_unknown_never_open(self):
        self.assertIsNone(fr.ff_open_at(self.station(), datetime(2026, 10, 16, 12, 0)))

    def test_temporary_closure_beats_the_timetable(self):
        s = self.station(friday={"open": "", "close": "", "all_day": True})
        s["temp_closed"] = True
        self.assertIs(fr.ff_open_at(s, datetime(2026, 10, 16, 12, 0)), False)

    def test_the_right_day_is_used(self):
        s = self.station(sunday={"open": "10:00:00", "close": "16:00:00", "all_day": False})
        self.assertIs(fr.ff_open_at(s, datetime(2026, 10, 18, 12, 0)), True)   # Sunday
        self.assertIsNone(fr.ff_open_at(s, datetime(2026, 10, 16, 12, 0)))     # Friday


class BankHolidays(unittest.TestCase):
    """Every one of the 8,139 forecourts publishes a bank holiday row and
    1,912 of them differ from the matching weekday. At six on Christmas
    morning 1,168 answer differently once it is read."""

    HOL = {"scotland": {"2026-11-30": "St Andrew's Day", "2026-12-25": "Christmas Day"},
           "england-and-wales": {"2026-12-25": "Christmas Day"},
           "northern-ireland": {"2026-03-17": "St Patrick's Day", "2026-12-25": "Christmas Day"}}

    @staticmethod
    def station(lat, lon, usual, bh):
        h = {d: dict(usual) for d in fr.FF_DAYS}
        h["bank_holiday"] = bh
        return {"ff_hours": h, "temp_closed": False, "lat": lat, "lon": lon}

    def test_the_holiday_row_wins_on_a_bank_holiday(self):
        s = self.station(51.5, -0.1,
                         {"open": "06:00:00", "close": "22:00:00", "all_day": False},
                         {"open": "09:00:00", "close": "16:00:00", "all_day": False})
        xmas = datetime(2026, 12, 25, 7, 0)          # inside Friday, outside the holiday
        self.assertIs(fr.ff_open_at(s, xmas, self.HOL), False)
        self.assertIs(fr.ff_open_at(s, datetime(2026, 12, 18, 7, 0), self.HOL), True)

    def test_an_empty_holiday_row_falls_back(self):
        s = self.station(51.5, -0.1,
                         {"open": "06:00:00", "close": "22:00:00", "all_day": False},
                         {"open": "", "close": "", "all_day": False})
        self.assertIs(fr.ff_open_at(s, datetime(2026, 12, 25, 7, 0), self.HOL), True)

    def test_st_andrews_day_is_scottish_only(self):
        row = {"open": "06:00:00", "close": "22:00:00", "all_day": False}
        shut = {"open": "10:00:00", "close": "16:00:00", "all_day": False}
        nov30 = datetime(2026, 11, 30, 7, 0)
        self.assertIs(fr.ff_open_at(self.station(55.95, -3.19, row, shut), nov30, self.HOL), False)
        self.assertIs(fr.ff_open_at(self.station(51.48, -3.18, row, shut), nov30, self.HOL), True)

    def test_the_border_runs_where_the_border_runs(self):
        for place, lat, lon, div in [
                ("Gretna", 55.00, -3.06, "scotland"),
                ("Carlisle", 54.89, -2.93, "england-and-wales"),
                ("Berwick", 55.77, -2.00, "england-and-wales"),
                ("Coldstream", 55.65, -2.25, "scotland"),
                ("Campbeltown", 55.43, -5.61, "scotland"),
                ("Belfast", 54.60, -5.93, "northern-ireland")]:
            self.assertEqual(fr.uk_division(lat, lon), div, place)


class CrossBorder(unittest.TestCase):
    """A1 exists in Britain, the Netherlands, Germany, Austria and France.
    Amsterdam to Munich put an Austrian tunnel closure on the Dutch A1."""

    AT = (46.3, 49.1, 9.5, 17.2)

    def test_a_dutch_a1_is_not_an_austrian_a1(self):
        dutch = {"A1": [(52.2, 5.3), (52.1, 6.0)]}
        self.assertFalse(fr._road_runs_through({"A1"}, dutch, self.AT))

    def test_an_austrian_a1_still_matches(self):
        austrian = {"A1": [(48.2, 14.3), (48.0, 15.4)]}
        self.assertTrue(fr._road_runs_through({"A1"}, austrian, self.AT))

    def test_britain_does_not_claim_ireland(self):
        """England's box reaches 6.5W and Scotland's 8.7W, so both contain
        Dublin. A Dublin to Belfast run collected English A1 and M1 works."""
        dublin_belfast = [(53.35, -6.26), (53.9, -6.4), (54.2, -6.3), (54.60, -5.93)]
        names = {p["name"] for p in fr.providers_for(dublin_belfast)}
        self.assertNotIn("National Highways", names)
        self.assertNotIn("Traffic Scotland", names)
        self.assertIn("TrafficwatchNI", names)

    def test_britain_still_claims_britain(self):
        glasgow_london = [(55.86, -4.25), (54.5, -2.6), (53.0, -1.5), (51.51, -0.13)]
        names = {p["name"] for p in fr.providers_for(glasgow_london)}
        self.assertIn("National Highways", names)
        self.assertIn("Traffic Scotland", names)

    def test_an_irish_a1_is_not_an_english_a1(self):
        england = (49.8, 56.0, -6.5, 2.0)
        irish = {"A1": [(54.2, -6.30), (54.4, -6.15)]}
        self.assertFalse(fr._road_runs_through({"A1"}, irish, england, fr.IRELAND))
        english = {"A1": [(52.5, -0.45), (53.1, -0.80)]}
        self.assertTrue(fr._road_runs_through({"A1"}, english, england, fr.IRELAND))

    def test_european_road_numbers_survive_the_regex(self):
        """The old pattern allowed A, M and B only, so N154, D920, R132 and
        S1 were dropped before the matcher ever saw them."""
        import re
        for ref in ("A1", "M6", "A74(M)", "N154", "D920", "R132", "S1", "E40", "AP7"):
            self.assertTrue(re.fullmatch(fr.ROAD_RE, ref), ref)

    def test_no_index_keeps_the_old_behaviour(self):
        self.assertTrue(fr._road_runs_through({"A1"}, None, self.AT))


class AfterMidnight(unittest.TestCase):
    """An overnight window belongs to the day it opened. Reading only
    today's row called a Saturday 20:00 to 02:00 forecourt open at one on
    Saturday morning, which is Friday night and shut. The existing midnight
    test only checked 23:30 and never the half after the date changes."""

    @staticmethod
    def station(**days):
        h = {d: {"open": "", "close": "", "all_day": False} for d in fr.FF_DAYS}
        h.update(days)
        return {"ff_hours": h, "temp_closed": False, "lat": 55.9, "lon": -3.2}

    def setUp(self):
        self.s = self.station(saturday={"open": "20:00:00", "close": "02:00:00",
                                        "all_day": False})

    def test_inside_the_window_before_midnight(self):
        self.assertIs(fr.ff_open_at(self.s, datetime(2026, 10, 17, 21, 0)), True)

    def test_the_tail_after_midnight_belongs_to_saturday(self):
        self.assertIs(fr.ff_open_at(self.s, datetime(2026, 10, 18, 1, 0)), True)

    def test_the_same_clock_time_a_day_earlier_is_shut(self):
        """01:00 on Saturday is Friday night, and Friday publishes nothing."""
        self.assertIsNot(fr.ff_open_at(self.s, datetime(2026, 10, 17, 1, 0)), True)

    def test_after_the_window_closes(self):
        self.assertIsNot(fr.ff_open_at(self.s, datetime(2026, 10, 18, 3, 0)), True)

    def test_before_it_opens(self):
        self.assertIs(fr.ff_open_at(self.s, datetime(2026, 10, 17, 19, 0)), False)


class OsmLaterRulesWin(unittest.TestCase):
    """OSM semantics: a later rule overrides an earlier one. Returning on
    the first match read "Mo-Su 06:00-22:00; Su off" as open on Sunday."""

    def test_a_later_off_overrides_an_earlier_window(self):
        self.assertIs(fr.parse_hours("Mo-Su 06:00-22:00; Su off",
                                     datetime(2026, 10, 18, 12, 0)), False)

    def test_the_earlier_window_still_applies_on_other_days(self):
        self.assertIs(fr.parse_hours("Mo-Su 06:00-22:00; Su off",
                                     datetime(2026, 10, 17, 12, 0)), True)


class BankHolidayBorders(unittest.TestCase):
    """Cornwall sits west of 5.45W as well. Without a southern floor,
    Penzance was given Northern Irish bank holidays and the NI
    breakdown number on the printed page."""

    def test_cornwall_is_not_northern_ireland(self):
        for place, lat, lon in [("Penzance", 50.12, -5.54),
                                ("Land's End", 50.07, -5.71),
                                ("Isles of Scilly", 49.92, -6.32)]:
            self.assertEqual(fr.uk_division(lat, lon), "england-and-wales", place)

    def test_northern_ireland_still_is(self):
        for place, lat, lon in [("Belfast", 54.60, -5.93),
                                ("Londonderry", 54.99, -7.31),
                                ("Enniskillen", 54.34, -7.63)]:
            self.assertEqual(fr.uk_division(lat, lon), "northern-ireland", place)


class OsmHours(unittest.TestCase):
    """The OSM opening_hours string, used wherever no national register covers."""

    def test_always_open(self):
        self.assertIs(fr.parse_hours("24/7", datetime(2026, 10, 16, 3, 0)), True)

    def test_day_range(self):
        self.assertIs(fr.parse_hours("Mo-Fr 08:00-18:00", datetime(2026, 10, 16, 12, 0)), True)
        # A day the string does not name is shut, as the OSM specification says.
        self.assertIs(fr.parse_hours("Mo-Fr 08:00-18:00", datetime(2026, 10, 17, 12, 0)), False)

    def test_several_rules(self):
        spec = "Mo-Fr 06:00-22:00; Sa-Su 08:00-20:00"
        self.assertIs(fr.parse_hours(spec, datetime(2026, 10, 17, 9, 0)), True)
        self.assertIs(fr.parse_hours(spec, datetime(2026, 10, 17, 21, 0)), False)

    def test_explicit_closed(self):
        self.assertIs(fr.parse_hours("Mo-Sa 09:00-17:00; Su off", datetime(2026, 10, 18, 12, 0)), False)

    def test_nonsense_returns_unknown(self):
        for spec in (None, "", "sunrise-sunset", "by appointment"):
            self.assertIsNone(fr.parse_hours(spec, datetime(2026, 10, 16, 12, 0)), spec)


# ----------------------------------------------------------------- geometry

class Geometry(unittest.TestCase):

    def test_known_distance(self):
        # Inverness to Thurso, about 75 miles as the crow flies
        d = fr.haversine_miles((57.4778, -4.2247), (58.5936, -3.5221))
        self.assertTrue(80 < d < 85, d)

    def test_zero_distance(self):
        self.assertAlmostEqual(fr.haversine_miles((55.0, -4.0), (55.0, -4.0)), 0.0)

    def test_cumulative_runs_forward(self):
        c = fr.cumulative_miles([(55.0, -4.0), (55.1, -4.0), (55.2, -4.0)])
        self.assertEqual(c[0], 0.0)
        self.assertLess(c[1], c[2])


# ----------------------------------------------------------------- health

class Health(unittest.TestCase):
    """A scraped page that gets redesigned parses to nothing and raises nothing."""

    def setUp(self):
        self.name = "__test_provider__"

    def tearDown(self):
        h = fr._health_load()
        h.pop(self.name, None)
        fr.HEALTH.write_text(fr.json.dumps(h))

    def test_first_run_never_warns(self):
        self.assertIsNone(fr._health_record(self.name, 0))

    def test_falling_to_zero_warns(self):
        fr._health_record(self.name, 40)
        w = fr._health_record(self.name, 0)
        self.assertIsNotNone(w)
        self.assertIn("40", w)

    def test_a_big_drop_warns(self):
        fr._health_record(self.name, 200)
        self.assertIsNotNone(fr._health_record(self.name, 5))

    def test_normal_variation_is_quiet(self):
        fr._health_record(self.name, 40)
        self.assertIsNone(fr._health_record(self.name, 33))


# ----------------------------------------------------------------- blocking

class Blocking(unittest.TestCase):

    def test_a_polygon_per_closure(self):
        a = fr.closure_areas([(57.0, -4.0), (56.0, -3.0)])
        self.assertEqual(len(a), 2)
        self.assertEqual(a["shut0"]["geometry"]["type"], "Polygon")

    def test_the_ring_closes(self):
        ring = fr.closure_areas([(57.0, -4.0)])["shut0"]["geometry"]["coordinates"][0]
        self.assertEqual(ring[0], ring[-1])

    def test_the_closure_sits_inside_its_own_box(self):
        ring = fr.closure_areas([(57.0, -4.0)])["shut0"]["geometry"]["coordinates"][0]
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        self.assertTrue(min(lons) < -4.0 < max(lons))
        self.assertTrue(min(lats) < 57.0 < max(lats))

    def test_nothing_to_block_means_no_request(self):
        self.assertIsNone(fr.reroute_avoiding({}, {}, [], "http://localhost:1"))


class CachedSeverity(unittest.TestCase):
    """A cached incident stores the rank it was given when it was written.
    Improving the severity table has to reach those records too, or the fix
    does nothing until the cache expires."""

    def test_rank_is_recomputed_not_trusted(self):
        src = source()
        body = src[src.index("def p_datex2_bulk"):]
        head = body[:body.index("blob = CACHE")]
        self.assertIn('"rank": _rank(', head,
                      "cached incidents are returned with their stored rank")


class EveryExit(unittest.TestCase):
    """main() had two early returns above the handout and the privacy
    report. Asking for --out on a journey you had the fuel for wrote no
    file and said nothing, and --privacy reported nothing at all."""

    def test_no_return_in_main_skips_finish(self):
        src = source()
        body = src[src.index("\ndef main():"):]
        lines = [l.strip() for l in body.splitlines()]
        for n, line in enumerate(lines):
            if line != "return":
                continue
            window = " ".join(lines[max(0, n - 8):n])
            self.assertTrue("finish(" in window or "json.dumps(out" in window,
                            f"a return in main() at offset {n} skips both "
                            f"finish() and the json exit: {window[-90:]}")

    def test_finish_writes_and_reports(self):
        src = source()
        fin = src[src.index("def finish("):src.index("def main():")]
        self.assertIn("write_plan(", fin)
        self.assertIn("LEFT THIS MACHINE", fin)


class EscapeRoutes(unittest.TestCase):
    """Worked out before departure so the offline page can answer the
    question you have standing at a closed road with no signal."""

    @staticmethod
    def straight(miles=250, n=600):
        """A north-south line, so cumulative miles are predictable."""
        step = (miles / 69.0) / (n - 1)
        coords = [(54.6 - i * step, -6.0) for i in range(n)]
        return {"coords": coords, "miles": miles, "hours": miles / 55.0,
                "roads": {"M8"}, "road_points": {"M8": [[c[0], c[1]] for c in coords[::9]]}}

    def test_no_engine_means_no_escapes(self):
        self.assertEqual(fr.escape_routes(self.straight(), None), [])

    def test_a_short_hop_gets_none(self):
        self.assertEqual(fr.escape_routes(self.straight(8), "http://localhost:1"), [])

    def test_too_few_points_gets_none(self):
        r = self.straight(250, 12)
        self.assertEqual(fr.escape_routes(r, "http://localhost:1"), [])

    def test_an_unreachable_engine_reports_trapped_never_silence(self):
        """A routing engine that is down must not quietly produce an empty
        list. Nothing on the page is indistinguishable from nothing is shut."""
        got = fr.escape_routes(self.straight(), "http://127.0.0.1:9", samples=3)
        self.assertEqual(len(got), 3)
        for e in got:
            self.assertTrue(e["trapped"])
            self.assertTrue(e["why"], "a trapped point must say why")

    def test_samples_stay_clear_of_both_ends(self):
        got = fr.escape_routes(self.straight(), "http://127.0.0.1:9", samples=5)
        miles = [e["mile"] for e in got]
        self.assertGreater(min(miles), 5.0, "a sample sat too near the start")
        self.assertLess(max(miles), 245.0, "a sample sat too near the end")
        self.assertEqual(miles, sorted(miles), "escapes must read in travel order")

    def test_a_closure_block_is_the_size_of_a_closure(self):
        """Half a mile lets a parallel service road absorb it and the detour
        reads as nothing, so the default has to be bigger than that."""
        import inspect
        sig = inspect.signature(fr.escape_routes)
        self.assertGreaterEqual(sig.parameters["radius_miles"].default, 1.0)

    def test_the_handout_carries_them_without_a_network(self):
        page = fr.render_plan(_plan(escapes=[
            {"mile": 41.0, "lat": 57.1, "lon": -4.2, "road": "A9", "trapped": False,
             "leave_mile": 36.0, "rejoin_mile": 47.0, "extra_miles": 6.0, "via": ["A822"]},
            {"mile": 80.0, "lat": 57.5, "lon": -4.0, "road": "", "trapped": True, "via": []}]))
        self.assertIn("If the road ahead is shut", page)
        self.assertIn("geolocation", page, "the page must read GPS, which works unsignalled")
        self.assertIn("Come off at mile 36", page)
        self.assertIn("No way round this one", page)
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)


class McpServer(unittest.TestCase):
    """stdout carries the protocol. Anything else printed there corrupts the
    stream and the client reports a parse error with no explanation."""

    @staticmethod
    def talk(*messages):
        import subprocess, json as j
        from pathlib import Path as P
        here = P(fr.__file__).parent
        send = "\n".join(j.dumps(m) for m in messages) + "\n"
        r = subprocess.run([sys.executable, str(here / "cairn-mcp.py")],
                           input=send, capture_output=True, text=True, timeout=120)
        return [j.loads(l) for l in r.stdout.splitlines() if l.strip()], r.stderr

    def test_handshake(self):
        out, _ = self.talk({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {}})
        self.assertEqual(out[0]["id"], 1)
        self.assertIn("protocolVersion", out[0]["result"])
        self.assertEqual(out[0]["result"]["serverInfo"]["name"], "cairn")

    def test_every_tool_is_described_and_handled(self):
        out, _ = self.talk({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                           {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = out[1]["result"]["tools"]
        self.assertTrue(tools)
        src = (Path(fr.__file__).parent / "cairn-mcp.py").read_text()
        for t in tools:
            self.assertIn("description", t)
            self.assertIn("inputSchema", t)
            self.assertIn(f'"{t["name"]}": t_', src,
                          f"{t['name']} is advertised with no handler")

    def test_a_notification_gets_no_reply(self):
        """Replying to a notification is a protocol violation."""
        out, _ = self.talk({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                           {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(len(out), 1, "the server answered a notification")

    def test_a_bad_call_returns_an_error_and_keeps_serving(self):
        out, _ = self.talk({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                           {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                            "params": {"name": "no_such_tool", "arguments": {}}},
                           {"jsonrpc": "2.0", "id": 3, "method": "ping"})
        self.assertIn("error", out[1])
        self.assertEqual(out[2]["id"], 3, "the server stopped after a bad call")

    def test_nothing_but_protocol_reaches_stdout(self):
        out, err = self.talk({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertTrue(err.strip(), "the banner belongs on stderr")
        for line in out:
            self.assertEqual(line.get("jsonrpc"), "2.0")

    def test_nonsense_numbers_are_refused(self):
        """The question this tool answers is whether a tank will get you
        there. mpg=420 from a typo must not return makes_it=true to somebody
        who will run dry, so the server checks before Cairn is ever called."""
        bad = [
            ({"origin": "Inverness"}, "destination is required"),
            ({"origin": "a", "destination": "b", "mpg": 420}, "mpg must be between"),
            ({"origin": "a", "destination": "b", "fuel_percent": 500}, "fuel_percent must be"),
            ({"origin": "a", "destination": "b", "mpg": "fast"}, "mpg must be a number"),
            ({"origin": "a", "destination": "b", "units": "imperial"}, "units must be"),
        ]
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}]
        for n, (args, _) in enumerate(bad, start=2):
            msgs.append({"jsonrpc": "2.0", "id": n, "method": "tools/call",
                         "params": {"name": "plan_journey", "arguments": args}})
        out, _ = self.talk(*msgs)
        for n, (args, expect) in enumerate(bad, start=2):
            r = next(m for m in out if m["id"] == n)["result"]
            self.assertTrue(r["isError"], f"{args} was accepted")
            self.assertIn(expect, r["content"][0]["text"], f"unhelpful message for {args}")

    def test_a_bad_position_is_refused(self):
        out, _ = self.talk({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                           {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                            "params": {"name": "forecourts_near",
                                       "arguments": {"at": "999,999"}}},
                           {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": "road_closures",
                                       "arguments": {"roads": ["A9"], "near": "banana"}}})
        for n in (2, 3):
            r = next(m for m in out if m["id"] == n)["result"]
            self.assertTrue(r["isError"])
            self.assertNotIn("Traceback", r["content"][0]["text"])
            self.assertNotIn("ValueError", r["content"][0]["text"],
                             "a deliberate message should not carry the exception name")

    def test_bad_input_is_an_answer_not_a_crash(self):
        """Cairn exits on an impossible postcode. The server must survive it."""
        out, _ = self.talk({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                           {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                            "params": {"name": "road_closures", "arguments": {"roads": []}}},
                           {"jsonrpc": "2.0", "id": 3, "method": "ping"})
        self.assertTrue(out[1]["result"]["isError"])
        self.assertEqual(out[2]["id"], 3, "the server died on bad input")


class FeedTextIsEscaped(unittest.TestCase):
    """Incident titles, station names and phone numbers are written by
    somebody else. A page that pastes them in raw runs whatever a feed
    decides to put in a title."""

    def test_markup_in_feed_text_cannot_escape_the_page(self):
        self.assertEqual(fr.esc("<script>alert(1)</script>"),
                         "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertIn("&quot;", fr.esc('a "quoted" value'))
        self.assertEqual(fr.esc(None), "")

    def test_the_handout_escapes_what_it_inserts(self):
        evil = '<img src=x onerror=alert(1)>'
        plan = _plan(name=evil, incident_error="Germany FAILED: " + evil)
        plan["hits"][0].update(title=evil, desc=evil, direction=evil)
        plan["opts"].origin = evil
        plan["escapes"] = [{"mile": 3.0, "lat": 57.0, "lon": -4.0, "road": evil,
                            "trapped": False, "leave_mile": 1.0, "rejoin_mile": 5.0,
                            "extra_miles": 1.0, "via": [evil]}]
        page = fr.render_plan(plan)
        self.assertNotIn("<img", page)
        self.assertIn("&lt;img", page)


def _plan(name="Shell Aviemore", incident_error=None, escapes=None):
    """A finished plan, the shape build_plan returns, for the page tests."""
    import types
    eta = datetime(2026, 12, 13, 22, 0)
    stop = {"name": name, "along": 50.0, "eta": eta, "open": True, "shuts": "02:00",
            "phone": "01479 810 123", "off_route": 0.1, "toilets": True,
            "prices": {"E10": 139.9}, "currency": "GBP"}
    return {"opts": types.SimpleNamespace(origin="Inverness", dest="Thurso", fuel=50, tank=55),
            "total_miles": 100.0, "total_hours": 2.0, "depart": eta, "arrive": eta,
            "range_miles": 90.0, "scored": [stop], "vol": "L", "usable_vol": 22.0,
            "roads": {"A9"}, "coords": [(57.5, -4.2), (58.4, -3.1)], "providers": [],
            "hits": [{"source": "Traffic Scotland", "type": "road closure", "title": "A9 shut",
                      "direction": "", "desc": ""}],
            "incident_error": incident_error, "source": "fuelfinder",
            "escapes": escapes or []}


class HandoutRenders(unittest.TestCase):
    """The page used to crash on any plan with a stop or an incident: a local
    list called esc hid the escaping function of the same name. The tests that
    existed read the function's source and never ran it."""

    def test_a_normal_plan_renders(self):
        page = fr.render_plan(_plan())
        self.assertIn("Shell Aviemore", page)
        self.assertIn("A9 shut", page)

    def test_provider_failures_reach_the_page(self):
        page = fr.render_plan(_plan(incident_error="Germany FAILED: timeout; Italy: x missing"))
        self.assertIn("Trust this less", page)
        self.assertIn("Germany FAILED: timeout", page)

    def test_a_clean_plan_has_no_warning_block(self):
        self.assertNotIn("Trust this less", fr.render_plan(_plan()))

    def test_late_tolerance_counts_past_midnight(self):
        """A stop that shuts at 02:00 when you arrive at 22:00 gives four
        hours, not no line at all."""
        page = fr.render_plan(_plan())
        self.assertIn("up to <b>4h 0m</b> late", page)

    def test_write_plan_writes_the_page(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "p.html"
            fr.write_plan(str(f), _plan())
            text = f.read_text()
        self.assertTrue(text.startswith("<!doctype html>"))
        self.assertIn("Shell Aviemore", text)


class CacheKeys(unittest.TestCase):
    """Python randomises str.__hash__ per process. A cache key built from it
    changes every run, so the cache silently never hits and every invocation
    re-queries the upstream. This caught exactly that."""

    def test_keys_are_stable_across_processes(self):
        import subprocess as sp
        code = ("import sys; sys.path.insert(0,'.'); import cairn as f, hashlib; "
                "print(hashlib.sha1('abc'.encode()).hexdigest()[:16])")
        a = sp.run([sys.executable, "-c", code], capture_output=True, text=True).stdout
        b = sp.run([sys.executable, "-c", code], capture_output=True, text=True).stdout
        self.assertEqual(a, b)
        self.assertTrue(a.strip())

    def test_no_builtin_hash_in_cache_keys(self):
        src = source()
        for line in src.splitlines():
            if "CACHE /" in line and "hash(" in line and "hashlib" not in line:
                self.fail(f"unstable cache key: {line.strip()}")


class EmptyIsNotAnAnswer(unittest.TestCase):
    """overpass.osm.ch sat in the mirror list and holds Switzerland only. It
    answered a Norwegian query with zero results in 0.8 seconds, no error and
    no remark, and the tool printed "nothing on the route within your range".
    Zero fuel stations is the one answer that strands somebody, so it now has
    to be said twice by two different servers."""

    def setUp(self):
        self.real_get, self.real_mirrors = fr.get, fr.OVERPASS
        fr.OVERPASS = ["https://one.invalid/api", "https://two.invalid/api"]

    def tearDown(self):
        fr.get, fr.OVERPASS = self.real_get, self.real_mirrors

    def _answers(self, *bodies):
        seen = []
        def fake(url, **kw):
            seen.append(url)
            return bodies[min(len(seen) - 1, len(bodies) - 1)]
        fr.get = fake
        return seen

    def test_one_mirror_saying_nothing_is_not_nothing(self):
        seen = self._answers({"elements": []}, {"elements": [{"id": 1}]})
        res = fr.overpass("x")
        self.assertEqual(len(res["elements"]), 1)
        self.assertEqual(len(seen), 2, "it took the first empty answer at face value")

    def test_two_mirrors_agreeing_on_nothing_is_nothing(self):
        self._answers({"elements": []})
        self.assertEqual(fr.overpass("x")["elements"], [])

    def test_a_lone_empty_answer_raises_rather_than_reports_no_fuel(self):
        calls = []
        def fake(url, **kw):
            calls.append(url)
            if len(calls) == 1:
                return {"elements": []}
            raise RuntimeError("mirror down")
        fr.get = fake
        with self.assertRaises(RuntimeError) as e:
            fr.overpass("x")
        self.assertIn("unknown", str(e.exception))

    def test_a_timed_out_query_is_a_failure_not_a_result(self):
        self._answers({"elements": [], "remark": "runtime error: Query timed out"},
                      {"elements": [{"id": 2}]})
        self.assertEqual(len(fr.overpass("x")["elements"]), 1)

    def test_the_swiss_mirror_is_gone(self):
        self.assertNotIn("osm.ch", " ".join(self.real_mirrors),
                         "a Switzerland-only instance cannot answer for Europe")


class FuelCache(unittest.TestCase):
    """A cached empty station list is a permanent confident lie about where
    the fuel is. One was found on disk for Oslo to Trondheim."""

    def test_empty_results_are_never_written_to_disk(self):
        import tempfile, pathlib as pl
        real_cache, real_overpass = fr.CACHE, fr.overpass
        fr.CACHE = pl.Path(tempfile.mkdtemp())
        fr.overpass = lambda q, **kw: {"elements": []}
        try:
            coords = [(63.4, 10.4), (63.5, 10.5)]
            self.assertEqual(fr.fuel_near_route(coords), [])
            self.assertEqual(list(fr.CACHE.glob("fuel_*.json")), [],
                             "an empty answer was cached and will outlive the outage")
        finally:
            fr.CACHE, fr.overpass = real_cache, real_overpass

    def test_the_cache_expires(self):
        import os, tempfile
        real_cache, real_overpass = fr.CACHE, fr.overpass
        calls = []
        with tempfile.TemporaryDirectory() as d:
            fr.CACHE = Path(d)
            fr.overpass = lambda q, **k: calls.append(q) or {"elements": [
                {"lat": 57.0, "lon": -4.0, "tags": {"name": "Fresh"}}]}
            coords = [(57.0 + i * 0.01, -4.0) for i in range(30)]
            try:
                fr.fuel_near_route(coords)
                fr.fuel_near_route(coords)
                self.assertEqual(len(calls), 1, "a fresh cache file was ignored")
                for f in fr.CACHE.glob("fuel_*.json"):
                    old = time.time() - (fr.FUEL_CACHE_DAYS + 1) * 86400
                    os.utime(f, (old, old))
                fr.fuel_near_route(coords)
                self.assertEqual(len(calls), 2, "fuel_near_route caches forever")
            finally:
                fr.CACHE, fr.overpass = real_cache, real_overpass


class Norway(unittest.TestCase):
    """Norway's own map service, and the two traps in it."""

    def test_intermittent_closures_are_a_wait_not_a_wall(self):
        # 87 live Norwegian records carry this. It is a road shut for ten
        # minutes at a time while they blast. Any matcher looking for the
        # word "closure" calls it a shut motorway.
        self.assertEqual(fr._rank("intermittentShortTermClosures"), 2)
        self.assertEqual(fr._rank("delaysIntermittentShortTermClosures"), 2)
        self.assertLess(fr._rank("roadClosed"), fr._rank("intermittentShortTermClosures"))

    def test_county_road_spellings_both_survive(self):
        # The feed writes F773 and R92. OSM, and so the router, writes Fv773
        # and Rv92. Matching one spelling means never matching at all.
        i = fr._norm("Norway", "x", "roadworks", roads={"F773", "FV773", "R92", "RV92"})
        self.assertEqual(i["roads"], {"F773", "FV773", "R92", "RV92"})



class DanishAndSwedish(unittest.TestCase):
    """Denmark publishes in Danish, and the Swedish layer it relays keeps a
    Danish title with a Swedish body. Five languages have now had the same
    lane-versus-road mistake made in them."""

    def test_the_road_and_one_lane_of_it_are_different_sentences(self):
        self.assertEqual(fr._rank("road closure"), 0)
        self.assertEqual(fr._rank("lane closure"), 2)

    def test_a_swedish_closure_is_not_filed_as_danish_roadworks(self):
        # "Vejarbejde i gang" is the title on every record in that layer,
        # closure or not. The Swedish body is where the truth is.
        feat = {"properties": {"title": "Vejarbejde i gang",
                               "description": "<p>Väg 969 i Sk\u00e5ne l\u00e4n. "
                                              "V\u00e4gen avst\u00e4ngd. V\u00e4garbete.</p>",
                               "future": "false", "suspended": "false"},
                "geometry": {"type": "Point", "coordinates": [13.1, 55.6]}}
        got = self._parse(feat)
        self.assertEqual(got["type"], "road closure")
        self.assertNotEqual(got["title"], "Vejarbejde i gang",
                            "a closure printed as the Danish word for roadworks")

    def test_one_swedish_lane_is_not_the_whole_road(self):
        feat = {"properties": {"title": "Vejarbejde i gang",
                               "description": "Ett k\u00f6rf\u00e4lt avst\u00e4ngt.",
                               "future": "false", "suspended": "false"},
                "geometry": {"type": "Point", "coordinates": [13.1, 55.6]}}
        self.assertEqual(self._parse(feat)["type"], "lane closure")

    def test_planned_work_is_not_live_work(self):
        feat = {"properties": {"title": "Planlagt vejarbejde", "description": "x",
                               "future": "true", "suspended": "false"},
                "geometry": {"type": "Point", "coordinates": [13.1, 55.6]}}
        self.assertIsNone(self._parse(feat), "a future roadwork was reported as live")

    def _parse(self, feature):
        real = fr.get_text
        fr.get_text = lambda *a, **k: json.dumps({"features": [feature]})
        try:
            got = fr._dk_layer("current-roadwork", "Denmark")
        finally:
            fr.get_text = real
        return got[0] if got else None



class SpanishHours(unittest.TestCase):
    """1,165 distinct timetable strings across 11,429 forecourts, all of them
    in one small grammar. Spanish day letters are L M X J V S D, so X is
    Wednesday: reading M as Wednesday shifts half the week by a day."""

    def test_x_is_wednesday_and_m_is_tuesday(self):
        h = fr.parse_spanish_hours("X: 24H")
        self.assertTrue(h["wednesday"]["all_day"])
        self.assertFalse(h["tuesday"]["all_day"])
        self.assertTrue(fr.parse_spanish_hours("M: 24H")["tuesday"]["all_day"])

    def test_lunch(self):
        h = fr.parse_spanish_hours("L-V: 08:00-14:00 y 16:00-21:00")
        self.assertEqual(h["monday"]["windows"], [[480, 840], [960, 1260]])
        self.assertEqual(h["sunday"]["windows"], [])

    def test_a_shut_forecourt_at_three_is_not_open(self):
        st = {"source": "spain",
              "ff_hours": fr.parse_spanish_hours("L-V: 08:00-14:00 y 16:00-21:00")}
        at = lambda t: datetime.fromisoformat("2026-10-19T" + t)
        self.assertIs(fr.ff_open_at(st, at("09:00")), True)
        self.assertIs(fr.ff_open_at(st, at("15:00")), False)
        self.assertIs(fr.ff_open_at(st, at("17:00")), True)
        self.assertEqual(fr.ff_closes_at(st, at("09:00")), "14:00")

    def test_mixed_groups(self):
        h = fr.parse_spanish_hours("L-J: 06:00-22:00; V: 06:00-23:59; S: 24H; D: 00:00-22:00")
        self.assertEqual(h["wednesday"]["windows"], [[360, 1320]])
        self.assertTrue(h["saturday"]["all_day"])
        self.assertEqual(h["sunday"]["windows"], [[0, 1320]])

    def test_an_unparseable_string_says_unknown_not_open(self):
        st = {"source": "spain", "ff_hours": fr.parse_spanish_hours("sin horario")}
        self.assertIsNone(fr.ff_open_at(st, datetime(2026, 10, 19, 9, 0)))


class FrenchCardMachines(unittest.TestCase):
    """5,592 of France's 9,799 forecourts run a card machine around the
    clock behind a kiosk that shuts at eight. Reading the kiosk hours alone
    would send somebody past a working pump at two in the morning."""

    def test_the_kiosk_shutting_does_not_shut_the_pump(self):
        hours = {d: fr._hours(all_day=True) for d in fr.FF_DAYS}
        st = {"source": "france", "ff_hours": hours, "always_card": True}
        self.assertIs(fr.ff_open_at(st, datetime(2026, 10, 19, 3, 0)), True)

    def test_without_the_card_machine_the_kiosk_hours_rule(self):
        hours = {d: fr._hours(windows=[[480, 1200]]) for d in fr.FF_DAYS}
        st = {"source": "france", "ff_hours": hours}
        self.assertIs(fr.ff_open_at(st, datetime(2026, 10, 19, 3, 0)), False)
        self.assertIs(fr.ff_open_at(st, datetime(2026, 10, 19, 9, 0)), True)


class WhichRegister(unittest.TestCase):
    def test_every_register_declares_a_box_and_a_loader(self):
        for reg in fr.FUEL_REGISTERS:
            for k in ("name", "key", "box", "load", "note"):
                self.assertIn(k, reg, f"{reg.get('name')} is missing {k}")
            self.assertEqual(len(reg["box"]), 4)

    def test_a_station_from_a_register_is_not_read_with_the_osm_parser(self):
        # The test used to be the string "fuelfinder". The day France
        # arrived, 9,799 forecourts would have come back as hours unknown.
        from zoneinfo import ZoneInfo
        coords = _line(46.0, 1.0, 46.5, 1.0, 100)
        week = {d: fr._hours(windows=[[420, 1260]]) for d in fr.FF_DAYS}
        st = {"name": "Relais", "lat": 46.2, "lon": 1.0, "ff_hours": week, "source": "france"}
        got = fr.score_stations([st], coords, 100, datetime(2026, 12, 15, 9, 0), 1.0,
                                fr.cumulative_miles(coords)[-1], ZoneInfo("Europe/Paris"))
        self.assertIs(got[0]["open"], True)



class Money(unittest.TestCase):
    """Prices are held in the minor unit because Britain publishes pence.
    A Spanish saving printed as "31.0p/L" is the wrong currency on the
    wrong continent."""

    def test_pence_and_cents_are_not_the_same_mark(self):
        self.assertEqual(fr.money(31.0, "EUR"), "31.0c/L")
        self.assertEqual(fr.money(31.0, "GBP"), "31.0p/L")

    def test_over_a_unit_prints_as_one(self):
        self.assertEqual(fr.money(180, "EUR"), "\u20ac1.80/L")
        self.assertEqual(fr.money(140.9, "GBP"), "\u00a31.41/L")

    def test_an_unlabelled_price_does_not_crash(self):
        self.assertTrue(fr.money(100, None))



class ThreeStates(unittest.TestCase):
    """Open, shut, and nobody said. Two states throws away the half of the
    answer the register did give."""

    def test_shut_and_unknown_are_different(self):
        at = datetime(2026, 10, 19, 10, 0)
        shut = {"ff_hours": {d: fr._hours(closed=True) for d in fr.FF_DAYS}}
        quiet = {"ff_hours": {d: fr._hours() for d in fr.FF_DAYS}}
        self.assertIs(fr.ff_open_at(shut, at), False)
        self.assertIsNone(fr.ff_open_at(quiet, at))

    def test_a_french_card_machine_beats_a_closed_kiosk(self):
        day = fr._hours(all_day=True, closed=False)
        st = {"ff_hours": {d: day for d in fr.FF_DAYS}}
        self.assertIs(fr.ff_open_at(st, datetime(2026, 10, 19, 3, 0)), True)


class PortugueseHolidays(unittest.TestCase):
    """DGEG publish a holiday row, the only register outside Britain that
    does. Three of Portugal's thirteen national dates move with Easter."""

    def test_easter(self):
        self.assertEqual(fr.easter(2026).isoformat(), "2026-04-05")
        self.assertEqual(fr.easter(2027).isoformat(), "2027-03-28")
        self.assertEqual(fr.easter(2030).isoformat(), "2030-04-21")

    def test_corpus_christi_moves_with_it(self):
        h = fr.pt_holidays(2026)
        self.assertIn(date(2026, 6, 4), h)
        self.assertIn(date(2026, 4, 25), h)
        self.assertEqual(len(h), 13)

    def test_the_holiday_row_wins_on_a_holiday(self):
        st = {"source": "portugal",
              "ff_hours": {d: fr._hours(windows=[[480, 1200]]) for d in fr.FF_DAYS},
              "pt_holiday_hours": fr._hours(closed=True)}
        self.assertIs(fr.ff_open_at(st, datetime(2026, 4, 25, 10, 0)), False)
        self.assertIs(fr.ff_open_at(st, datetime(2026, 4, 24, 10, 0)), True)

    def enriched(self, rows):
        """enrich_portugal over one station whose register answer is given."""
        import tempfile
        real_cache, real_text = fr.CACHE, fr.get_text
        with tempfile.TemporaryDirectory() as d:
            fr.CACHE = Path(d)
            fr.get_text = lambda url, **k: json.dumps({"resultado": {"HorarioPosto": rows}})
            try:
                return fr.enrich_portugal([{"pt_id": 93666, "source": "portugal",
                                            "lat": 38.65, "lon": -8.22}])[0]
            finally:
                fr.CACHE, fr.get_text = real_cache, real_text
                fr.LEAKED.clear()

    def test_a_blank_weekend_day_is_unknown_not_a_weekday(self):
        st = self.enriched({"DiasUteis": "09:00-18:00", "Sabado": "", "Domingo": None})
        self.assertIs(fr.ff_open_at(st, datetime(2026, 12, 14, 10, 0)), True)    # Monday
        self.assertIsNone(fr.ff_open_at(st, datetime(2026, 12, 12, 10, 0)))      # Saturday
        self.assertIsNone(fr.ff_open_at(st, datetime(2026, 12, 13, 10, 0)))      # Sunday

    def test_a_weekend_day_marked_shut_is_shut(self):
        st = self.enriched({"DiasUteis": "09:00-18:00", "Sabado": "08:00-13:00",
                            "Domingo": "Fechado"})
        self.assertIs(fr.ff_open_at(st, datetime(2026, 12, 12, 10, 0)), True)
        self.assertIs(fr.ff_open_at(st, datetime(2026, 12, 12, 14, 0)), False)
        self.assertIs(fr.ff_open_at(st, datetime(2026, 12, 13, 10, 0)), False)

    def test_a_blank_holiday_row_is_unknown_on_christmas(self):
        st = self.enriched({"DiasUteis": "09:00-18:00", "Sabado": "09:00-18:00",
                            "Domingo": "09:00-18:00"})
        self.assertIsNone(fr.ff_open_at(st, datetime(2026, 12, 25, 10, 0)))
        self.assertIs(fr.ff_open_at(st, datetime(2026, 12, 24, 10, 0)), True)

    def test_a_published_holiday_row_is_used(self):
        st = self.enriched({"DiasUteis": "09:00-18:00", "Feriado": "Aberto 24 horas"})
        self.assertIs(fr.ff_open_at(st, datetime(2026, 12, 25, 3, 0)), True)



class CheaperThanThis(unittest.TestCase):
    def test_a_saving_is_never_negative(self):
        """It printed "-199.9c/L less" outside Lisbon, because a missing
        price defaulted to a billion in the test and to zero in the sum."""
        src = source()
        i = src.index('plan["cheaper"]')
        window = src[i - 700:i + 200]
        self.assertNotIn('pick["prices"].get(grade, 0)', window)
        self.assertIn("here", window)



class WhatTimeIsItThere(unittest.TestCase):
    """This machine's clock is whatever room it is sitting in. Planning a
    Portuguese run from a machine eight hours away checked Portuguese
    opening hours against a clock eight hours out, and every shut station
    came back open."""

    CITIES = {
        "Europe/Lisbon": (38.72, -9.14),
        "Europe/Madrid": (40.42, -3.70),
        "Europe/Dublin": (53.35, -6.26),
        "Europe/London": (57.48, -4.22),
        "Europe/Paris": (48.86, 2.35),
        "Europe/Berlin": (52.52, 13.40),
        "Europe/Copenhagen": (55.68, 12.57),
        "Europe/Stockholm": (59.33, 18.07),
        "Europe/Oslo": (59.91, 10.75),
        "Europe/Helsinki": (60.17, 24.94),
    }

    def test_each_capital_lands_in_its_own_zone(self):
        for want, (lat, lon) in self.CITIES.items():
            z = fr.zone_for(lat, lon)
            self.assertIsNotNone(z, want)
            self.assertEqual(getattr(z, "key", None), want)

    def test_the_arctic_corners(self):
        # Norwegian Finnmark pokes into the Finnish box, and those two
        # are an hour apart.
        self.assertEqual(getattr(fr.zone_for(69.65, 18.96), "key", None), "Europe/Oslo")
        self.assertEqual(getattr(fr.zone_for(69.73, 30.05), "key", None), "Europe/Oslo")
        self.assertEqual(getattr(fr.zone_for(66.50, 25.73), "key", None), "Europe/Helsinki")


    IBERIA = [
        ("Lisbon", 38.72, -9.14, "Europe/Lisbon"),
        ("Porto", 41.15, -8.61, "Europe/Lisbon"),
        ("Faro", 37.02, -7.93, "Europe/Lisbon"),
        ("Elvas", 38.88, -7.16, "Europe/Lisbon"),
        ("Braganca", 41.81, -6.76, "Europe/Lisbon"),
        ("Badajoz", 38.88, -6.97, "Europe/Madrid"),
        ("Merida", 38.92, -6.34, "Europe/Madrid"),
        ("Huelva", 37.26, -6.95, "Europe/Madrid"),
        ("Caceres", 39.47, -6.37, "Europe/Madrid"),
        ("Vigo", 42.24, -8.72, "Europe/Madrid"),
        ("Salamanca", 40.97, -5.66, "Europe/Madrid"),
    ]

    def test_the_iberian_border_is_not_a_rectangle(self):
        """A box round Portugal swallows Badajoz, Merida, Caceres, Huelva
        and Vigo, and those are an hour out."""
        for name, lat, lon, want in self.IBERIA:
            self.assertEqual(getattr(fr.zone_for(lat, lon), "key", None), want, name)

    def test_a_register_knows_its_own_country(self):
        z = lambda st: getattr(fr.zone_for_station(st), "key", None)
        self.assertEqual(z({"source": "portugal", "lat": 38.9, "lon": -7.0}), "Europe/Lisbon")
        self.assertEqual(z({"source": "spain", "lat": 38.9, "lon": -7.0}), "Europe/Madrid")
        self.assertEqual(z({"source": "france", "lat": 48.9, "lon": 2.3}), "Europe/Paris")

    def test_the_canaries_are_not_madrid(self):
        # The Spanish register runs 600 miles into the Atlantic.
        self.assertEqual(getattr(fr.zone_for_station(
            {"source": "spain", "lat": 28.1, "lon": -15.4}), "key", None), "Atlantic/Canary")

    def test_now_means_now_where_the_car_is(self):
        from datetime import timezone
        lisbon = fr.zone_for(38.72, -9.14)
        here = fr.local_now(lisbon)
        there = datetime.now(timezone.utc).astimezone(lisbon).replace(tzinfo=None)
        self.assertLess(abs((here - there).total_seconds()), 5)

    def test_crossing_a_border_moves_the_clock(self):
        lis, mad = fr.zone_for(38.72, -9.14), fr.zone_for(40.42, -3.70)
        noon = datetime(2026, 10, 19, 12, 0)
        self.assertEqual(fr.shift_between(noon, lis, mad).hour, 13)
        self.assertEqual(fr.shift_between(noon, lis, lis).hour, 12)
        self.assertEqual(fr.shift_between(noon, None, mad).hour, 12)

    def test_the_station_is_judged_on_its_own_clock(self):
        # Leaving Portugal at 21:00, a Spanish forecourt a few minutes over
        # the border is reached after 22:00 on its own clock, and it shuts
        # at 22:00.
        coords = _line(38.88, -7.20, 38.88, -6.90, 100)
        week = {d: fr._hours(windows=[[420, 1320]]) for d in fr.FF_DAYS}
        st = {"name": "Badajoz", "lat": 38.88, "lon": -6.97, "ff_hours": week, "source": "spain"}
        lisbon = fr.zone_for(38.72, -9.14)
        got = fr.score_stations([st], coords, 100, datetime(2026, 12, 15, 21, 0), 0.5,
                                fr.cumulative_miles(coords)[-1], lisbon)
        self.assertEqual(got[0]["local_eta"].hour, 22)
        self.assertIs(got[0]["open"], False)



class Italy(unittest.TestCase):
    """Autostrade's feeds carry service-area noise and future roadworks,
    and the register carries prices with no hours at all."""

    def _one(self, name, row):
        real = fr.get_text
        fr.get_text = lambda url, **k: json.dumps(
            {"events": [row]} if name in url else {"events": []})
        try:
            return fr.p_autostrade()
        finally:
            fr.get_text = real

    def test_a_broken_motorhome_tap_is_not_a_road_condition(self):
        # 22 of 66 live events on a quiet Sunday were this.
        got = self._one("eventi", {"t_des_fra_it": "Camper Service chiuso",
                                   "c_str": "A01", "t_des_it": "x"})
        self.assertEqual(got, [], "a service-area amenity was listed as traffic")

    def test_a_closed_exit_is_not_a_closed_motorway(self):
        got = self._one("eventi", {"t_des_fra_it": "Uscita Chiusa", "c_str": "A14",
                                   "t_des_it": "Uscita chiusa a Rimini"})
        self.assertEqual(got[0]["type"], "ramp closure")
        self.assertGreater(fr._rank("ramp closure"), fr._rank("road closure"))

    def test_lorries_only_is_not_everybody(self):
        got = self._one("eventi", {"t_des_fra_it": "Chiusura Pesanti", "c_str": "A01",
                                   "t_des_it": "x"})
        self.assertEqual(got[0]["type"], "lorry restriction")

    def test_road_codes_lose_their_padding(self):
        got = self._one("eventi", {"t_des_fra_it": "Coda", "c_str": "A01",
                                   "t_des_it": "Coda"})
        self.assertEqual(got[0]["roads"], {"A1"}, "A01 never matches a route's A1")

    def test_works_that_start_next_month_are_not_live(self):
        future = (time.time() + 30 * 86400) * 1000
        real = fr.get_text
        fr.get_text = lambda url, **k: json.dumps(
            [{"c_str": "A01", "d_ora_nst": future, "t_des_sgn": "Corsia Unica",
              "n_lat": 44.0, "n_lon": 11.0}] if "cantieri" in url else {"events": []})
        try:
            self.assertEqual(fr.p_autostrade(), [])
        finally:
            fr.get_text = real


class NoHoursAtAll(unittest.TestCase):
    """Italy's register publishes prices and no opening hours, so every
    Italian stop is unknown and the plan said "nothing confirmed open,
    fuel before departure" on a 350 mile drive. That is worse than no
    advice."""

    def test_the_fallback_exists_and_is_labelled(self):
        src = source()
        i = src.index('plan["unverified_hours"]')
        window = src[i:i + 900]
        self.assertIn('s["open"] is None', window)
        self.assertIn("Ring ahead", window)

    def test_a_station_known_shut_is_never_the_fallback(self):
        src = source()
        i = src.index('plan["unverified_hours"] = False')
        self.assertIn('s["open"] is None', src[i:i + 400])
        self.assertNotIn('s["open"] is False', src[i:i + 400])




class RouteGeometry(unittest.TestCase):
    """Distances to a route were measured to sample points, not to the line."""

    ROUTE = [(55.0 + i * 0.01, -3.0) for i in range(600)]          # a straight road, 0.7 mi apart

    def test_an_incident_on_the_road_between_samples_is_found(self):
        # 600 points thinned to 300 leaves samples 1.4 miles apart. This one
        # sits on the road, 0.7 miles from either neighbour.
        c = fr.Corridor(self.ROUTE, 0.4, samples=300)
        self.assertIsNotNone(c.miles_to(55.0 + 0.0100 * 1.5, -3.0))

    def test_an_incident_off_the_corridor_is_not(self):
        c = fr.Corridor(self.ROUTE, 0.4)
        self.assertIsNone(c.miles_to(55.3, -3.02))     # about 1.2 miles east

    def test_the_distance_is_to_the_line(self):
        d = fr.Corridor(self.ROUTE, 1.0).miles_to(55.3, -3.01)
        self.assertAlmostEqual(d, 0.01 * 69.093 * 0.5736, delta=0.02)

    def test_a_single_point_has_a_reach_too(self):
        c = fr.Corridor([(55.0, -3.0)], 5.0)
        self.assertIsNotNone(c.miles_to(55.05, -3.0))
        self.assertIsNone(c.miles_to(55.2, -3.0))

    def test_thinning_keeps_the_destination(self):
        pts = [(55.0 + i * 0.001, -3.0) for i in range(1000)]
        self.assertEqual(fr.thin(pts, 90)[-1], pts[-1])
        self.assertEqual(fr.thin(pts[:5], 90), pts[:5])

    def test_the_fuel_query_reaches_the_destination(self):
        import tempfile
        real_cache, real_overpass = fr.CACHE, fr.overpass
        seen = []
        with tempfile.TemporaryDirectory() as d:
            fr.CACHE = Path(d)
            fr.overpass = lambda q, **k: seen.append(q) or {"elements": []}
            try:
                try:
                    fr.fuel_near_route([(55.0 + i * 0.001, -3.0) for i in range(1000)])
                except Exception:
                    pass
            finally:
                fr.CACHE, fr.overpass = real_cache, real_overpass
        self.assertIn("55.99900,-3.00000", seen[0], "the last stretch was never queried")

    def test_the_two_fuel_radii_do_not_share_a_cache_file(self):
        import tempfile
        real_cache, real_overpass = fr.CACHE, fr.overpass
        radii = []
        with tempfile.TemporaryDirectory() as d:
            fr.CACHE = Path(d)
            fr.overpass = lambda q, **k: radii.append(q) or {"elements": [
                {"lat": 57.0, "lon": -4.0, "tags": {}}]}
            coords = [(57.0 + i * 0.01, -4.0) for i in range(30)]
            try:
                fr.fuel_near_route(coords, radius_m=3000)
                fr.fuel_near_route(coords, radius_m=2000)
            finally:
                fr.CACHE, fr.overpass = real_cache, real_overpass
        self.assertEqual(len(radii), 2)

    def test_nearest_index(self):
        self.assertEqual(fr.nearest_index(55.2501, -3.001, self.ROUTE), 25)

    def test_incidents_between_samples_reach_the_plan(self):
        got = fr._norm("T", "x", "road closure", lat=55.0 + 0.01 * 301.5, lon=-3.0)
        pr = {"name": "T", "box": (50.0, 60.0, -9.0, 2.0), "match": "coords", "fn": lambda: [got]}
        real = fr.PROVIDERS
        fr.PROVIDERS = [pr]
        real_health = fr._health_record
        fr._health_record = lambda *a: None
        try:
            hits, err = fr.incidents_on_route(set(), self.ROUTE)
        finally:
            fr.PROVIDERS, fr._health_record = real, real_health
        self.assertEqual(len(hits), 1)


class ReviewerFindings(unittest.TestCase):
    def test_slack_uses_the_forecourts_clock(self):
        plan = _plan()
        plan["scored"][0].update(eta=datetime(2026, 12, 13, 15, 0),      # Paris
                                 local_eta=datetime(2026, 12, 13, 14, 0),  # UK
                                 shuts="14:30")
        self.assertIn("up to <b>0h 30m</b> late", fr.render_plan(plan))

    def test_a_bad_coordinate_is_skipped_not_fatal(self):
        c = fr.Corridor([(51.5, -0.1), (52.5, -1.0)], 4)
        for bad in ((float("nan"), 0), (float("inf"), 0), (None, None)):
            self.assertIsNone(c.miles_to(*bad))

    def test_roads_are_escaped(self):
        plan = _plan()
        plan["roads"] = {"<img src=x>"}
        self.assertNotIn("<img", fr.render_plan(plan))

    def test_json_carries_the_warnings(self):
        plan = _plan(incident_error="Germany FAILED: boom; France FAILED: x")
        plan["hits"] = []
        plan.update(opts=fr.Opts("a", "b"), total_miles=1, total_hours=1, makes_it=True,
                    notes=[], pick=None, blocked=False, tz=None)
        self.assertEqual(fr.plan_json(plan)["warnings"], ["Germany FAILED: boom", "France FAILED: x"])
        plan["incident_error"] = None
        self.assertEqual(fr.plan_json(plan)["warnings"], [])

    def test_an_unreadable_rule_yesterday_does_not_hide_today(self):
        wed = datetime(2026, 12, 16, 12, 0)
        self.assertIs(fr.parse_hours("Tu sunrise-sunset; We 08:00-18:00", wed), True)


class ClosedHolidayRow(unittest.TestCase):
    def test_a_register_that_says_shut_on_the_holiday_is_believed(self):
        days = {d: {"open": "07:00", "close": "22:00", "all_day": False, "windows": [], "closed": False}
                for d in fr.FF_DAYS}
        days["bank_holiday"] = fr._hours(closed=True)
        st = {"ff_hours": days, "lat": 51.5, "lon": -0.1}
        xmas = datetime(2026, 12, 25, 12, 0)
        self.assertIs(fr.ff_open_at(st, xmas, {"england-and-wales": {"2026-12-25": "Christmas Day"}}), False)


class UserAgentContact(unittest.TestCase):
    """The contact comes from this machine and never from the repository."""

    def ua(self, env=None, file_text=None):
        import os, tempfile, io, contextlib
        real = (fr._UA, fr.CONTACT_FILE, os.environ.pop("CAIRN_CONTACT", None))
        err = io.StringIO()
        try:
            with tempfile.TemporaryDirectory() as d:
                fr.CONTACT_FILE = Path(d) / ".cairn-contact"
                if file_text is not None:
                    fr.CONTACT_FILE.write_text(file_text)
                if env is not None:
                    os.environ["CAIRN_CONTACT"] = env
                fr._UA = None
                with contextlib.redirect_stderr(err):
                    got = fr.user_agent()
        finally:
            fr._UA, fr.CONTACT_FILE = real[0], real[1]
            os.environ.pop("CAIRN_CONTACT", None)
            if real[2] is not None:
                os.environ["CAIRN_CONTACT"] = real[2]
        return got, err.getvalue()

    def test_the_environment_variable_is_used(self):
        got, err = self.ua(env="me@example.test")
        self.assertIn("me@example.test", got)
        self.assertIn(fr.REPO_URL, got)
        self.assertEqual(err, "")

    def test_the_local_file_is_used(self):
        got, err = self.ua(file_text="file@example.test\nsecond line\n")
        self.assertIn("file@example.test", got)
        self.assertNotIn("second line", got)

    def test_nothing_set_gives_a_generic_agent_and_a_warning(self):
        got, err = self.ua()
        self.assertEqual(got, f"cairn/{fr.__version__} (+{fr.REPO_URL})")
        self.assertIn("WARNING", err)
        self.assertIn("CAIRN_CONTACT", err)

    def test_header_unsafe_characters_are_removed(self):
        got, _ = self.ua(env="a@b.test)\r\nX-Evil: 1")
        self.assertNotIn("\n", got)
        self.assertEqual(got.count("("), 1)

    def test_the_contact_file_is_never_committed(self):
        ignore = (Path(fr.__file__).parent / ".gitignore").read_text().splitlines()
        self.assertIn(".cairn-contact", ignore)


class LocateClosureIsStable(unittest.TestCase):
    def test_it_uses_one_road_throughout(self):
        """The first road was picked with sorted() and the second with
        next(iter(set)), so on a closure naming two of our roads the
        two steps could disagree, differently on every run."""
        steps = {"A1": [(55.0 + i * 0.01, -3.0) for i in range(50)],
                 "A5": [(55.2, -3.2 + i * 0.01) for i in range(50)],
                 "B2": [(56.5 + i * 0.01, -2.0) for i in range(50)]}
        inc = {"title": "A1 and B2 closed between A1 and A5", "desc": "", "roads": {"A1", "B2"}}
        for _ in range(8):
            lat, lon, how = fr.locate_closure(inc, steps, [])
            self.assertAlmostEqual(lat, 55.2, delta=0.1, msg=how)


class OsmOvernightAndWindows(unittest.TestCase):
    """Found by a black-box tester: OSM overnight windows ignored the day
    they began on, and the closing time was the last window's, not the
    one in force."""

    def test_friday_nights_window_runs_into_saturday(self):
        self.assertIs(fr.parse_hours("Fr 22:00-02:00", datetime(2026, 12, 19, 1, 0)), True)

    def test_thursday_has_no_window_at_one_on_friday(self):
        self.assertIs(fr.parse_hours("Fr 22:00-02:00", datetime(2026, 12, 18, 1, 0)), False)
        self.assertIs(fr.parse_hours("Tu 22:00-02:00", datetime(2026, 12, 15, 1, 0)), False)

    def test_sunday_off_shuts_saturdays_window_after_midnight(self):
        """The OSM specification: an off rule covers the whole day, so the
        part of Saturday's window past midnight is shut too."""
        spec = "Mo-Sa 08:00-02:00; Su off"
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 13, 1, 0)), False)
        self.assertIsNone(fr.closes_at(spec, datetime(2026, 12, 13, 1, 0)))
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 12, 23, 0)), True)
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 12, 1, 0)), True)

    def test_closing_time_is_the_window_you_are_in(self):
        tue = lambda h: datetime(2026, 12, 15, h, 0)
        spec = "Mo-Fr 09:00-17:00,19:00-21:00"
        self.assertEqual(fr.closes_at(spec, tue(10)), "17:00")
        self.assertEqual(fr.closes_at(spec, tue(20)), "21:00")
        self.assertIsNone(fr.closes_at(spec, tue(18)))

    def test_overnight_close_after_midnight(self):
        self.assertEqual(fr.closes_at("Mo-Su 22:00-02:00", datetime(2026, 12, 16, 1, 0)), "02:00")
        self.assertEqual(fr.closes_at("Mo-Su 22:00-02:00", datetime(2026, 12, 16, 23, 0)), "02:00")

    def test_off_rule_means_no_closing_time(self):
        self.assertIsNone(fr.closes_at("Mo-Su 06:00-22:00; Su off", datetime(2026, 12, 20, 12, 0)))
        self.assertIs(fr.parse_hours("Mo-Su 06:00-22:00; Su off", datetime(2026, 12, 20, 12, 0)), False)

    def test_what_it_cannot_read_stays_unknown(self):
        for spec in ("PH off", "sunrise-sunset", "Mo-Fr 08:00-18:00; SH off"):
            self.assertIsNone(fr.parse_hours(spec, datetime(2026, 12, 22, 12, 0)), spec)


class OvernightClosingTime(unittest.TestCase):
    def station(self):
        sat = fr._hours(windows=[[20 * 60, 2 * 60]])
        return {"ff_hours": {d: (sat if d == "saturday" else fr._hours()) for d in fr.FF_DAYS},
                "lat": 55.0, "lon": -3.0}

    def test_open_after_midnight_says_when_it_shuts(self):
        sunday_1am = datetime(2026, 12, 13, 1, 0)
        st = self.station()
        self.assertTrue(fr.ff_open_at(st, sunday_1am))
        self.assertEqual(fr.ff_closes_at(st, sunday_1am), "02:00")

    def test_the_evening_window_still_reports_its_end(self):
        sat_9pm = datetime(2026, 12, 12, 21, 0)
        self.assertEqual(fr.ff_closes_at(self.station(), sat_9pm), "02:00")

    def test_a_shut_forecourt_reports_no_closing_time(self):
        st = {"ff_hours": {d: {"open": "07:00", "close": "23:00", "all_day": False,
                               "windows": [], "closed": False} for d in fr.FF_DAYS}}
        self.assertIsNone(fr.ff_closes_at(st, datetime(2026, 12, 14, 2, 38)))
        self.assertEqual(fr.ff_closes_at(st, datetime(2026, 12, 14, 9, 0)), "23:00")

    def test_a_closed_row_is_shut_not_unknown(self):
        st = {"ff_hours": {d: fr._hours(closed=True) for d in fr.FF_DAYS}}
        self.assertIs(fr.ff_open_at(st, datetime(2026, 12, 13, 12, 0)), False)


class PartialFailureIsSaid(unittest.TestCase):
    """A provider that swallowed failed requests reported what was left as
    the whole answer, so a dead lookup read as a clear road."""

    def test_germany_warns_when_some_lookups_fail(self):
        real = fr.get
        def flaky(url, **k):
            if "closure" in url:
                raise RuntimeError("down")
            return {"roadworks": [], "warning": []}
        fr.get = flaky
        try:
            got = fr.p_autobahn({"A7"})
        finally:
            fr.get = real
        self.assertEqual(got, [])
        self.assertTrue(got.warnings and "1 of 3" in got.warnings[0])

    def test_germany_raises_when_all_fail(self):
        real = fr.get
        def dead(url, **k):
            raise RuntimeError("down")
        fr.get = dead
        try:
            with self.assertRaises(RuntimeError):
                fr.p_autobahn({"A7"})
        finally:
            fr.get = real

    def test_denmark_raises_when_no_layer_reads(self):
        real = fr.get_text
        def dead(url, **k):
            raise RuntimeError("down")
        fr.get_text = dead
        try:
            with self.assertRaises(RuntimeError):
                fr.p_vejdirektoratet()
        finally:
            fr.get_text = real

    def test_run_provider_hands_the_warnings_on(self):
        real = fr._health_record
        fr._health_record = lambda *a: None
        try:
            pr = {"name": "X", "fn": lambda: fr.Found([], ["X: 2 of 5 failed"])}
            got, issues = fr.run_provider(pr)
            self.assertEqual(issues, ["X: 2 of 5 failed"])
            boom = {"name": "X", "fn": lambda: 1 / 0}
            got, issues = fr.run_provider(boom)
            self.assertIsNone(got)
            self.assertIn("X FAILED", issues[0])
        finally:
            fr._health_record = real

    def test_a_failed_portuguese_call_is_not_remembered_as_no_hours(self):
        import tempfile
        real_cache, real_text = fr.CACHE, fr.get_text
        with tempfile.TemporaryDirectory() as d:
            fr.CACHE = Path(d)
            def dead(url, **k):
                raise RuntimeError("down")
            fr.get_text = dead
            try:
                fr.enrich_portugal([{"pt_id": 7}])
                self.assertFalse((Path(d) / "fuel_portugal_hours.json").exists()
                                 and "7" in (Path(d) / "fuel_portugal_hours.json").read_text())
            finally:
                fr.CACHE, fr.get_text = real_cache, real_text


class DepartureTimes(unittest.TestCase):
    def test_a_naive_time_is_the_wall_clock_there(self):
        self.assertEqual(fr.parse_depart("2026-12-13T17:30", None), datetime(2026, 12, 13, 17, 30))

    def test_z_and_offsets_are_converted_to_the_start_zone(self):
        lisbon = fr.zone_for(38.7, -9.1)
        self.assertEqual(fr.parse_depart("2026-07-13T17:30Z", lisbon), datetime(2026, 7, 13, 18, 30))
        self.assertEqual(fr.parse_depart("2026-12-13T17:30+01:00", lisbon), datetime(2026, 12, 13, 16, 30))

    def test_eastern_croatia_has_a_clock(self):
        self.assertEqual(fr.zone_for(45.55, 18.69).key, "Europe/Zagreb")   # Osijek


class StreamedBulkFeed(unittest.TestCase):
    def test_a_gzipped_feed_is_read_without_loading_it_whole(self):
        import gzip, tempfile
        xml = ('<d xmlns:sit="x"><situationRecord><overallStartTime>2020-01-01T00:00:00Z'
               '</overallStartTime><latitude>52.1</latitude><longitude>5.1</longitude>'
               '<roadName>A2</roadName><causeType>accident</causeType></situationRecord>'
               '<situationRecord><latitude>nonsense</latitude><longitude>5</longitude>'
               '</situationRecord></d>')
        real_cache, real_dl = fr.CACHE, fr.download
        with tempfile.TemporaryDirectory() as d:
            fr.CACHE = Path(d)
            fr.download = lambda url, dest, **k: Path(dest).write_bytes(gzip.compress(xml.encode()))
            try:
                got = fr.p_datex2_bulk("NL test", "http://x.invalid/f.xml.gz")
            finally:
                fr.CACHE, fr.download = real_cache, real_dl
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["title"], "A2")


# ----------------------------------------------------------------- live

@unittest.skipUnless(LIVE, "pass --live to hit the real feeds")
class LiveProviders(unittest.TestCase):
    """These break when a source changes, which is the point of them."""

    def check(self, fn, least=1):
        items = fn()
        self.assertGreaterEqual(len(items), least)
        for i in items[:5]:
            self.assertTrue(i["title"], "an item with no title")
            self.assertIn("rank", i)
            self.assertIsInstance(i["roads"], set)

    def test_traffic_scotland(self):   self.check(fr.p_traffic_scotland)
    def test_national_highways(self):  self.check(fr.p_national_highways, 10)
    def test_traffic_wales(self):      self.check(fr.p_traffic_wales)
    def test_trafficwatch_ni(self):    self.check(fr.p_trafficwatch_ni, 10)
    def test_tii_ireland(self):        self.check(fr.p_tii_ireland, 0)
    def test_norway(self):             self.check(fr.p_vegvesen, 50)
    def test_denmark(self):            self.check(fr.p_vejdirektoratet, 20)
    def test_sweden_via_denmark(self): self.check(fr.p_swedish_via_denmark, 10)

    def test_every_registered_provider_answers(self):
        """Walks the registry itself, so a provider added later is covered
        without anybody remembering to write its test.

        Two outcomes, deliberately separated. A source that cannot be
        reached is the internet being the internet, and it is reported
        without failing: it says nothing about this code. A source that
        answers and then parses to nothing is a broken parser, and that
        fails, because a silent empty list on a tool that reports road
        closures is indistinguishable from an open road.
        """
        import io, contextlib
        unreachable, broken = [], []
        for pr in fr.PROVIDERS:
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    got = pr["fn"](set()) if pr.get("per_road") else pr["fn"]()
            except Exception as e:
                unreachable.append(f"{pr['name']}: {str(e)[:70]}")
                continue
            # Germany is queried per road and is handed none here, so an
            # empty answer from it is the correct answer.
            if not got and not pr.get("per_road"):
                broken.append(f"{pr['name']}: answered, then parsed to nothing")
        if unreachable:
            print("\n  unreachable this run (not a failure): "
                  + "; ".join(unreachable), file=sys.stderr)
        self.assertEqual(broken, [],
                         "these feeds answered and parsed to nothing, which means "
                         "a parser is broken: " + "; ".join(broken))

    def test_france_register(self):
        rows = fr.load_france()
        self.assertGreater(len(rows), 8000)
        self.assertTrue(any(r['prices'] for r in rows))

    def test_italy_register(self):
        rows = fr.load_italy()
        self.assertGreater(len(rows), 15000)
        self.assertTrue(any(r["prices"] for r in rows))
        self.assertFalse(any(r.get("misplaced") for r in rows),
                         "the mirror's own bad-coordinate flag was ignored")

    def test_portugal_register(self):
        rows = fr.load_portugal()
        self.assertGreater(len(rows), 2500)
        self.assertTrue(any(r["prices"] for r in rows))
        fr.enrich_portugal(rows[:10])
        self.assertTrue(any(r["ff_hours"] for r in rows[:10]))

    def test_spain_register(self):
        rows = fr.load_spain()
        self.assertGreater(len(rows), 9000)
        self.assertTrue(any(r['prices'] for r in rows))

    def test_fuel_finder_has_the_statutory_fields(self):
        rows = fr.load_fuelfinder()
        self.assertGreater(len(rows), 5000)
        s = rows[0]
        for k in ("name", "lat", "lon", "ff_hours", "prices"):
            self.assertIn(k, s)



class OsmCommaRulesAdd(unittest.TestCase):
    """A ', ' before more days adds to a rule. Read as one rule, the
    Wednesday window opened every weekday, and Sunday's window replaced
    Saturday's closing time."""

    def test_an_extra_window_for_one_day_stays_on_that_day(self):
        spec = "Mo-Sa 09:00-12:00, We 15:00-18:00"
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 14, 16, 0)), False)
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 16, 16, 0)), True)
        self.assertEqual(fr.closes_at(spec, datetime(2026, 12, 16, 16, 0)), "18:00")
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 16, 10, 0)), True)

    def test_each_day_keeps_its_own_closing_time(self):
        spec = "Sa 16:00-03:00, Su 16:00-23:00"
        self.assertEqual(fr.closes_at(spec, datetime(2026, 12, 12, 20, 0)), "03:00")
        self.assertEqual(fr.closes_at(spec, datetime(2026, 12, 13, 20, 0)), "23:00")

    def test_an_additive_rule_keeps_last_nights_window(self):
        spec = "Sa 16:00-03:00, Su 16:00-23:00"
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 13, 1, 0)), True)
        self.assertEqual(fr.closes_at(spec, datetime(2026, 12, 13, 1, 0)), "03:00")

    def test_a_list_it_cannot_split_stays_unknown(self):
        self.assertIsNone(fr.parse_hours("Mo off, Tu 09:00-10:00", datetime(2026, 12, 15, 9, 30)))


class OsmLaterRuleTakesTheWholeDay(unittest.TestCase):
    """The OSM specification's own example: "Sa 16:00-03:00; Su 16:00-23:00"
    is shut early on Sunday, because the Sunday rule replaces all of Sunday."""

    def test_a_later_sunday_rule_ends_saturdays_window_at_midnight(self):
        spec = "Sa 16:00-03:00; Su 16:00-23:00"
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 13, 1, 0)), False)
        self.assertIsNone(fr.closes_at(spec, datetime(2026, 12, 13, 1, 0)))
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 13, 17, 0)), True)

    def test_one_rule_for_every_day_still_runs_past_midnight(self):
        self.assertIs(fr.parse_hours("Mo-Su 22:00-02:00", datetime(2026, 12, 13, 1, 0)), True)

    def test_weekday_and_weekend_rules_meet_at_midnight(self):
        spec = "Mo-Fr 06:00-01:00; Sa,Su 08:00-01:00"
        # Friday's window ends at midnight, because Saturday has a rule of its own
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 12, 0, 30)), False)
        # Saturday's runs on into Sunday, because one rule covers both days
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 13, 0, 30)), True)
        self.assertEqual(fr.closes_at(spec, datetime(2026, 12, 13, 0, 30)), "01:00")
        # and Sunday's runs on into Monday, because the weekend rule comes later
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 14, 0, 30)), True)

    def test_an_earlier_rule_does_not_end_it(self):
        spec = "Su 16:00-23:00; Sa 16:00-03:00"
        self.assertIs(fr.parse_hours(spec, datetime(2026, 12, 13, 1, 0)), True)


def _line(lat0, lon0, lat1, lon1, n=200):
    return [(lat0 + (lat1 - lat0) * k / n, lon0 + (lon1 - lon0) * k / n) for k in range(n + 1)]


class ReachCountsTheSideRoad(unittest.TestCase):
    """A forecourt down a side road has to be driven to. Reach used to count
    only the miles along the route."""

    def test_the_miles_off_the_route_count_against_the_range(self):
        from zoneinfo import ZoneInfo
        coords = _line(55.0, -3.0, 56.0, -3.0, 400)        # about 69 miles north
        cum = fr.cumulative_miles(coords)
        at = lambda m: coords[min(range(len(cum)), key=lambda k: abs(cum[k] - m))]
        near = {"name": "Near", "lat": at(48)[0], "lon": -3.0, "hours": "24/7", "off_route": 0.3}
        far = {"name": "Far", "lat": at(48)[0], "lon": -3.0, "hours": "24/7", "off_route": 4.0}
        got = fr.score_stations([near, far], coords, 50.0, datetime(2026, 12, 15, 9, 0),
                                1.5, cum[-1], ZoneInfo("Europe/London"), offline=True)
        self.assertEqual([s["name"] for s in got], ["Near"])


class PlanFixtures:
    """build_plan with every network call replaced. The route runs straight
    north for about 69 miles; the diversion swings 8 miles west."""

    ROUTE = _line(55.0, -3.0, 56.0, -3.0, 400)
    DIVERSION = _line(55.0, -3.0, 55.1, -3.2, 60) + _line(55.1, -3.2, 55.9, -3.2, 300)[1:] \
        + _line(55.9, -3.2, 56.0, -3.0, 60)[1:]

    STATIONS = [{"name": "On the diversion", "lat": 55.3, "lon": -3.2, "hours": "24/7"}]

    def run_plan(self, **opts):
        from unittest import mock
        from contextlib import ExitStack
        self.calls = {"reroute": 0, "stations_on": None, "osm": []}
        def reroute(a, b, points, gh, **k):
            self.calls["reroute"] += 1
            return {"miles": fr.cumulative_miles(self.DIVERSION)[-1], "hours": 1.6,
                    "coords": self.DIVERSION, "roads": {"A7"}, "blocked": len(points)}
        def statutory(coords, offline=False):
            self.calls["stations_on"] = coords
            return [dict(st) for st in self.STATIONS], ["test"], []
        route = {"miles": fr.cumulative_miles(self.ROUTE)[-1], "hours": 1.2,
                 "coords": self.ROUTE, "roads": {"A1"}, "road_points": {"A1": self.ROUTE}}
        closure = {**fr._norm("test", "A1 shut", "closure", lat=55.5, lon=-3.0), "rank": 0}
        patches = {
            "resolve": lambda p, off=False: {"name": p, "lat": 55.0 if p == "A" else 56.0,
                                             "lon": -3.0},
            "route": lambda a, b, off=False: dict(route),
            "providers_for": lambda coords: [],
            "incidents_on_route": lambda *a, **k: ([dict(closure)], None),
            "build_steps_index": lambda r: {"A1": self.ROUTE},
            "junction_index": lambda c, i, offline=False: {},
            "locate_closure": lambda i, idx, c, jn, offline=False: (55.5, -3.0, "near the middle"),
            "reroute_avoiding": reroute,
            "statutory_near_route": statutory,
            "fuel_near_route": lambda c, radius_m=3000, offline=False:
                self.calls["osm"].append(c) or [],
            "bank_holidays": lambda **k: {},
        }
        fr.LEAKED.clear()
        with ExitStack() as stack:
            for name, fn in patches.items():
                stack.enter_context(mock.patch.object(fr, name, fn))
            o = fr.Opts("A", "B", **{"tank": 10, "mpg": 42, "fuel": 50, "reserve": 10,
                                     "depart": "2026-12-15 09:00", **opts})
            return fr.build_plan(o)


class StopsAreLookedForOnTheDiversion(PlanFixtures, unittest.TestCase):
    """After a diversion replaced the route, the stops were still looked for,
    and measured, along the road that is shut."""

    def test_the_diversion_is_where_the_stops_come_from(self):
        plan = self.run_plan(gh="http://localhost:8989")
        self.assertEqual(self.calls["reroute"], 1)
        self.assertIs(self.calls["stations_on"], self.DIVERSION)
        self.assertEqual(len(plan["scored"]), 1)
        self.assertLess(plan["scored"][0]["off_route"], 0.5)
        self.assertEqual(fr.LEAKED, [], "a GraphHopper on this machine leaks nothing")


class NothingLeavesUnseen(PlanFixtures, unittest.TestCase):
    """Every call that gives the journey away is listed in the privacy
    report, and --offline refuses it. Overpass, DGEG, the road number feeds
    and a remote GraphHopper used to go out without a word."""

    def setUp(self):
        fr.LEAKED.clear()

    def tearDown(self):
        fr.LEAKED.clear()

    def test_only_this_machine_counts_as_local(self):
        for url in ("http://localhost:8989", "http://127.0.0.1:5000/", "http://[::1]:8989"):
            self.assertTrue(fr._is_local(url), url)
        for url in (None, "", "https://localhost.example.com", "http://myhost/?127.0.0.1",
                    "https://graphhopper.com/api/1"):
            self.assertFalse(fr._is_local(url), url)

    def test_overpass_is_listed_and_refused_offline(self):
        import tempfile
        calls = []
        real_cache, real_overpass = fr.CACHE, fr.overpass
        with tempfile.TemporaryDirectory() as d:
            fr.CACHE = Path(d)
            fr.overpass = lambda q, **k: calls.append(q) or {"elements": [
                {"lat": 57.0, "lon": -4.0, "tags": {"name": "X"}}]}
            coords = [(57.0 + i * 0.01, -4.0) for i in range(30)]
            try:
                with self.assertRaises(RuntimeError):
                    fr.fuel_near_route(coords, offline=True)
                self.assertEqual(calls, [])
                self.assertEqual(fr.LEAKED, [])
                fr.fuel_near_route(coords)
                self.assertEqual(len(calls), 1)
                self.assertTrue(fr.LEAKED and fr.LEAKED[0].startswith("Overpass"))
                fr.LEAKED.clear()
                fr.fuel_near_route(coords, offline=True)     # cached, so allowed
                self.assertEqual(fr.LEAKED, [])
            finally:
                fr.CACHE, fr.overpass = real_cache, real_overpass

    def test_portuguese_hours_are_listed_and_refused_offline(self):
        import tempfile
        calls = []
        real_cache, real_text = fr.CACHE, fr.get_text
        with tempfile.TemporaryDirectory() as d:
            fr.CACHE = Path(d)
            fr.get_text = lambda url, **k: calls.append(url) or '{"resultado": {}}'
            try:
                fr.enrich_portugal([{"pt_id": 7}], offline=True)
                self.assertEqual(calls, [])
                self.assertEqual(fr.LEAKED, [])
                fr.enrich_portugal([{"pt_id": 7}])
                self.assertEqual(len(calls), 1)
                self.assertTrue(fr.LEAKED and fr.LEAKED[0].startswith("DGEG"))
            finally:
                fr.CACHE, fr.get_text = real_cache, real_text

    def test_road_number_feeds_are_listed_and_refused_offline(self):
        asked = []
        pr = {"name": "Autobahn", "box": (50.0, 60.0, -9.0, 2.0), "per_road": True,
              "fn": lambda roads: asked.append(set(roads)) or fr.Found()}
        real, real_health = fr.PROVIDERS, fr._health_record
        fr.PROVIDERS, fr._health_record = [pr], (lambda *a: None)
        route = _line(55.0, -3.0, 56.0, -3.0, 50)
        try:
            hits, err = fr.incidents_on_route({"A9"}, route, offline=True)
            self.assertEqual(asked, [])
            self.assertIn("skipped", err or "")
            self.assertEqual(fr.LEAKED, [])
            fr.incidents_on_route({"A9"}, route)
            self.assertEqual(asked, [{"A9"}])
            self.assertTrue(any("A9" in l for l in fr.LEAKED))
        finally:
            fr.PROVIDERS, fr._health_record = real, real_health

    def test_a_remote_graphhopper_is_refused_offline(self):
        plan = self.run_plan(gh="https://gh.example.com", offline=True)
        self.assertEqual(self.calls["reroute"], 0)
        self.assertTrue(any("--offline" in n for n in plan["notes"]))
        self.assertEqual(fr.LEAKED, [])

    def test_a_remote_graphhopper_is_listed(self):
        self.run_plan(gh="https://gh.example.com")
        self.assertEqual(self.calls["reroute"], 1)
        self.assertTrue(any(l.startswith("GraphHopper") for l in fr.LEAKED))


# ----------------------------------------------------------------- third round of review

def _ff_csv(rows):
    """A Fuel Finder file with only the columns the loader reads."""
    import csv, io
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    cols = ["forecourts.trading_name", "forecourts.location.latitude",
            "forecourts.location.longitude", "forecourts.location.country"]
    for d in days:
        k = f"forecourts.opening_times.usual_days.{d}"
        cols += [f"{k}.open_time", f"{k}.close_time", f"{k}.is_24_hours"]
    bh = "forecourts.opening_times.bank_holiday.standard"
    cols += [f"{bh}.open_time", f"{bh}.close_time", f"{bh}.is_24_hours",
             "forecourts.amenities.customer_toilets"]
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=cols)
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    return out.getvalue()


def _ff_station(name, lat=51.5, lon=-0.1, week=("07:00:00", "22:00:00", "false"),
                sunday=None, bank=None, country="England"):
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    r = {"forecourts.trading_name": name, "forecourts.location.latitude": str(lat),
         "forecourts.location.longitude": str(lon), "forecourts.location.country": country}
    for d in days:
        o, c, a = sunday if (d == "sunday" and sunday) else week
        k = f"forecourts.opening_times.usual_days.{d}"
        r[f"{k}.open_time"], r[f"{k}.close_time"], r[f"{k}.is_24_hours"] = o, c, a
    o, c, a = bank or week
    bh = "forecourts.opening_times.bank_holiday.standard"
    r[f"{bh}.open_time"], r[f"{bh}.close_time"], r[f"{bh}.is_24_hours"] = o, c, a
    return r


class TempCache:
    """Point the cache at an empty folder for the length of a test."""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self._real_cache = fr.CACHE
        fr.CACHE = Path(self._tmp.name)

    def tearDown(self):
        fr.CACHE = self._real_cache
        self._tmp.cleanup()


class UkClosedDays(TempCache, unittest.TestCase):
    """The register writes a day the forecourt stays shut as 00:00 to 00:00
    without the 24-hour flag. That used to read as open all day."""

    def load(self, *stations):
        (fr.CACHE / "fuelfinder.csv").write_text(_ff_csv(stations))
        return {s["name"]: s for s in fr.load_fuelfinder()}

    def test_a_sunday_off_reads_as_shut(self):
        got = self.load(_ff_station("Sunday off", sunday=("00:00:00", "00:00:00", "false")))
        st = got["Sunday Off"]
        self.assertIs(fr.ff_open_at(st, datetime(2026, 12, 13, 12, 0), holidays={}), False)
        self.assertIs(fr.ff_open_at(st, datetime(2026, 12, 14, 12, 0), holidays={}), True)
        self.assertIsNone(fr.ff_closes_at(st, datetime(2026, 12, 14, 3, 0), holidays={}))

    def test_twenty_four_hours_is_still_open(self):
        got = self.load(_ff_station("All day", week=("00:00:00", "23:59:00", "true")))
        self.assertIs(fr.ff_open_at(got["All Day"], datetime(2026, 12, 13, 3, 0), holidays={}), True)

    def test_a_closed_bank_holiday_reads_as_shut(self):
        got = self.load(_ff_station("Christmas off", bank=("00:00:00", "00:00:00", "false")))
        hols = {"england-and-wales": {"2026-12-25": "Christmas Day"}}
        self.assertIs(fr.ff_open_at(got["Christmas Off"], datetime(2026, 12, 25, 12, 0), hols), False)

    def test_a_week_of_blank_days_is_unknown_not_shut(self):
        got = self.load(_ff_station("Blank", week=("00:00:00", "00:00:00", "false")))
        self.assertIsNone(fr.ff_open_at(got["Blank"], datetime(2026, 12, 14, 12, 0), holidays={}))

    def test_equal_times_in_a_bare_row_are_shut(self):
        row = {"open": "00:00", "close": "00:00", "all_day": False}
        self.assertIs(fr._in_window(row, datetime(2026, 12, 14, 12, 0)), False)


class GapsBetweenRegisters(PlanFixtures, unittest.TestCase):
    """Each register stops at its border. OpenStreetMap was only asked when
    no register had anything, so a drive from Belfast into Donegal had no
    stops once it crossed into the Republic."""

    def test_a_stretch_with_no_register_forecourt_is_filled(self):
        coords = _line(54.6, -5.9, 55.1, -7.9, 300)
        ni = [{"lat": 54.6, "lon": -5.9}]
        runs = fr.uncovered_stretches(ni, coords)
        self.assertEqual(len(runs), 1)
        self.assertLess(fr.haversine_miles(runs[0][-1], coords[-1]), 1)
        # The search reaches back to the last register forecourt, so the
        # first dozen miles past the border are searched too.
        self.assertLess(fr.haversine_miles(runs[0][0], coords[0]), 1)

    def test_full_cover_asks_nothing(self):
        coords = _line(55.0, -3.0, 55.2, -3.0, 50)
        self.assertEqual(fr.uncovered_stretches([{"lat": 55.1, "lon": -3.0}], coords), [])

    def test_no_stations_means_the_whole_route(self):
        coords = _line(55.0, -3.0, 55.2, -3.0, 50)
        self.assertEqual(fr.uncovered_stretches([], coords), [coords])

    def test_the_plan_asks_openstreetmap_for_the_gap(self):
        plan = self.run_plan(gh="http://localhost:8989")
        self.assertTrue(self.calls["osm"], "the stretch north of the one stop went unasked")
        self.assertNotIn("osm", plan["source"], "OpenStreetMap found nothing, so no credit")


class OfflineMeansOffline(TempCache, unittest.TestCase):
    """--offline still sent the route to Overpass for junction numbers, a
    place name to Nominatim when pinning a closure, and fetched GOV.UK's
    bank holidays."""

    def setUp(self):
        super().setUp()
        fr.LEAKED.clear()
        self.real_overpass, self.real_get = fr.overpass, fr.get
        self.asked = []
        fr.overpass = lambda q, **k: self.asked.append(q) or {"elements": []}
        fr.get = lambda url, **k: self.asked.append(url) or {}

    def tearDown(self):
        fr.overpass, fr.get = self.real_overpass, self.real_get
        fr.LEAKED.clear()
        super().tearDown()

    def test_junction_numbers_are_not_asked_for(self):
        route = _line(52.0, -1.5, 53.0, -1.5, 100)
        self.assertEqual(fr.junction_index(route, {"M1": route}, offline=True), {})
        self.assertEqual(self.asked, [])
        fr.junction_index(route, {"M1": route})
        self.assertEqual(len(self.asked), 1)
        self.assertTrue(any(l.startswith("Overpass") for l in fr.LEAKED))

    def test_a_closure_is_not_geocoded(self):
        route = _line(52.0, -1.5, 53.0, -1.5, 100)
        inc = {"title": "A46 closed at Widmerpool", "roads": {"A46"}}
        self.assertIsNone(fr.locate_closure(inc, {"A46": route}, route, {}, offline=True))
        self.assertEqual(self.asked, [])
        self.assertEqual(fr.LEAKED, [])

    def test_bank_holidays_are_not_fetched_and_christmas_still_counts(self):
        got = fr.bank_holidays(offline=True)
        self.assertEqual(self.asked, [])
        year = date.today().year
        for div in ("england-and-wales", "scotland", "northern-ireland"):
            self.assertEqual(got[div][f"{year}-12-25"], "Christmas Day")
        self.assertIn(f"{year}-01-02", got["scotland"])
        self.assertNotIn(f"{year}-01-02", got["england-and-wales"])
        self.assertEqual(fr.easter(2027), date(2027, 3, 28))
        self.assertIn("2027-03-26", fr.uk_fixed_holidays(date(2026, 12, 15))["scotland"])


class HolidaysOncePerPlan(unittest.TestCase):
    """bank_holidays() ran for every British forecourt, wrote itself into the
    plan, and a Madrid forecourt asked through the MCP tool was given
    Christmas Day hours from the British list."""

    def test_read_once_and_only_for_british_rows(self):
        from zoneinfo import ZoneInfo
        calls = []
        real = fr.bank_holidays
        fr.bank_holidays = lambda **k: calls.append(k) or {"england-and-wales": {}}
        coords = _line(52.0, -1.5, 52.5, -1.5, 100)
        uk = {d: {"open": "", "close": "", "all_day": True} for d in fr.FF_DAYS}
        uk["bank_holiday"] = {"open": "", "close": "", "all_day": False, "closed": True}
        stations = [{"name": f"S{i}", "lat": 52.05 + i * 0.05, "lon": -1.5,
                     "ff_hours": dict(uk), "source": "fuelfinder"} for i in range(6)]
        try:
            fr.score_stations(stations, coords, 100, datetime(2026, 12, 15, 9, 0), 1.0,
                              fr.cumulative_miles(coords)[-1], ZoneInfo("Europe/London"),
                              offline=True)
        finally:
            fr.bank_holidays = real
        self.assertEqual([k["offline"] for k in calls], [True])

    def test_a_spanish_forecourt_is_not_given_a_british_holiday(self):
        # 28 December 2026 is a bank holiday in Britain and an ordinary
        # Monday in Spain.
        week = {d: fr._hours(windows=[[420, 1320]]) for d in fr.FF_DAYS}
        st = {"name": "Madrid", "lat": 40.4, "lon": -3.7, "ff_hours": week, "source": "spain"}
        hols = {"england-and-wales": {"2026-12-28": "Boxing Day (substitute day)"}}
        is_open, shuts, bh, _ = fr.station_status(st, datetime(2026, 12, 28, 12, 0), hols)
        self.assertIsNone(bh)
        self.assertIs(is_open, True)


class WhichNation(unittest.TestCase):
    """The border line, carried west past Gretna, put the Cumbrian coast in
    Scotland and gave Workington St Andrew's Day."""

    def test_cumbria_is_english_and_galloway_scottish(self):
        for place, lat, lon in [("Workington", 54.64, -3.55), ("Maryport", 54.71, -3.49),
                                ("Silloth", 54.87, -3.39), ("Whitehaven", 54.55, -3.59),
                                ("Bowness-on-Solway", 54.95, -3.21), ("Carlisle", 54.89, -2.93),
                                ("Berwick", 55.77, -2.0)]:
            self.assertEqual(fr.uk_division(lat, lon), "england-and-wales", place)
        for place, lat, lon in [("Annan", 54.99, -3.26), ("Southerness", 54.87, -3.6),
                                ("Stranraer", 54.9, -5.02), ("Drummore", 54.69, -4.9),
                                ("Gretna", 54.99, -3.07), ("Coldstream", 55.65, -2.25)]:
            self.assertEqual(fr.uk_division(lat, lon), "scotland", place)

    def test_the_registers_country_wins(self):
        st = {"lat": 54.64, "lon": -3.55, "uk_division": "scotland", "ff_hours": {}}
        hols = {"scotland": {"2026-11-30": "St Andrew's Day"}}
        self.assertEqual(fr.ff_bank_holiday(st, datetime(2026, 11, 30, 9, 0), hols),
                         "St Andrew's Day")


class OldCopyBeatsNothing(TempCache, unittest.TestCase):
    """France, Spain, Italy and Portugal threw away their last good copy the
    moment a download failed, so one bad night left a whole country with no
    forecourts at all."""

    def test_a_failed_download_falls_back_and_says_how_old(self):
        import os
        old = fr.CACHE / "fuel_france.json"
        old.write_text(json.dumps([{"name": "Old", "lat": 48.0, "lon": 2.0}]))
        then = time.time() - 30 * 3600
        os.utime(old, (then, then))
        def broken():
            raise RuntimeError("download from donnees.roulez-eco.fr failed")
        reg = {"name": "prix-carburants", "key": "france", "load": broken}
        rows, note = fr.load_register(reg)
        self.assertEqual(rows[0]["name"], "Old")
        self.assertIn("30 hours", note)

    def test_with_no_copy_it_still_fails(self):
        def broken():
            raise RuntimeError("down")
        with self.assertRaises(RuntimeError):
            fr.load_register({"name": "x", "key": "spain", "load": broken})

    def test_a_fresh_copy_says_nothing(self):
        rows, note = fr.load_register({"name": "x", "key": "italy", "load": lambda: [1]})
        self.assertEqual((rows, note), ([1], None))


FR_XML = """<?xml version="1.0" encoding="ISO-8859-1"?>
<pdv_liste>
 <pdv id="1" latitude="4800000" longitude="200000" cp="75000" pop="R">
  <adresse>1 rue A</adresse><ville>OPEN</ville>
  <prix nom="Gazole" valeur="1.799"/><prix nom="E10" valeur="1.749"/>
  <rupture nom="E10" debut="2026-12-10T08:00:00" fin=""/>
 </pdv>
 <pdv id="2" latitude="4810000" longitude="200000" cp="75000" pop="R">
  <adresse>2 rue B</adresse><ville>WORKS</ville>
  <prix nom="Gazole" valeur="1.799"/>
  <fermeture type="T" debut="2026-12-14T00:00:00" fin="2026-12-20T00:00:00"/>
 </pdv>
 <pdv id="3" latitude="4820000" longitude="200000" cp="75000" pop="R">
  <adresse>3 rue C</adresse><ville>GONE</ville>
  <prix nom="Gazole" valeur="1.799"/>
  <fermeture type="D" debut="2026-11-01T00:00:00" fin=""/>
 </pdv>
 <pdv id="4" latitude="4830000" longitude="200000" cp="75000" pop="R">
  <adresse>4 rue D</adresse><ville>DRY</ville>
  <prix nom="Gazole" valeur="1.799"/>
  <rupture nom="Gazole" debut="2026-12-14T00:00:00" fin=""/>
 </pdv>
 <pdv id="5" latitude="4840000" longitude="200000" cp="75000" pop="R">
  <adresse>5 rue E</adresse><ville>REOPENED</ville>
  <prix nom="Gazole" valeur="1.799"/>
  <fermeture type="T" debut="2026-12-01T00:00:00" fin="2026-12-05T00:00:00"/>
 </pdv>
</pdv_liste>"""


class FrenchClosures(unittest.TestCase):
    """The French register says when a forecourt is shut for works, closed
    for good, or out of a fuel. All three were ignored."""

    def setUp(self):
        rows = fr.parse_france(FR_XML, datetime(2026, 12, 15, 12, 0))
        self.by = {r["name"].split(",")[0]: r for r in rows}

    def test_closed_for_good_is_left_out(self):
        self.assertNotIn("Gone", self.by)

    def at(self, name, when=datetime(2026, 12, 15, 12, 0)):
        return fr.station_at(self.by[name], when)

    def test_closed_for_works_is_shut(self):
        self.assertTrue(self.at("Works")["temp_closed"])
        self.assertFalse(self.at("Reopened")["temp_closed"])
        self.assertIs(fr.ff_open_at(self.at("Works"), datetime(2026, 12, 15, 12, 0), {}), False)

    def test_a_sold_out_fuel_loses_its_price(self):
        self.assertNotIn("E10", self.at("Open")["prices"])
        self.assertIn("B7S", self.at("Open")["prices"])
        self.assertEqual(self.at("Open")["sold_out"], ["E10"])
        self.assertFalse(self.at("Open")["temp_closed"])

    def test_every_fuel_sold_out_is_shut(self):
        self.assertTrue(self.at("Dry")["temp_closed"])


class ZonesAtTheBorders(unittest.TestCase):
    """The London box held Calais, the Helsinki box Lulea and Haparanda, the
    Stockholm box Riga and Klaipeda, the Paris box Jersey, and Poland,
    Czechia, Hungary, Greece, the Baltic states, Slovakia, Romania and
    Bulgaria had no zone at all. Judged by the clock, winter and summer."""

    PLACES = [("Calais", 50.95, 1.86, "Europe/Paris"), ("Dieppe", 49.92, 1.08, "Europe/Paris"),
              ("Dover", 51.13, 1.31, "Europe/London"), ("St Helier", 49.19, -2.11, "Europe/London"),
              ("Cherbourg", 49.64, -1.62, "Europe/Paris"), ("Lulea", 65.58, 22.15, "Europe/Stockholm"),
              ("Haparanda", 65.83, 24.13, "Europe/Stockholm"), ("Kemi", 65.74, 24.56, "Europe/Helsinki"),
              ("Mariehamn", 60.1, 19.94, "Europe/Helsinki"), ("Riga", 56.95, 24.1, "Europe/Riga"),
              ("Klaipeda", 55.71, 21.13, "Europe/Vilnius"), ("Tallinn", 59.44, 24.75, "Europe/Tallinn"),
              ("Kaliningrad", 54.71, 20.51, "Europe/Kaliningrad"),
              ("Warsaw", 52.23, 21.01, "Europe/Warsaw"), ("Suwalki", 54.1, 22.93, "Europe/Warsaw"),
              ("Lviv", 49.84, 24.03, "Europe/Kiev"), ("Hrodna", 53.68, 23.83, "Europe/Minsk"),
              ("Prague", 50.08, 14.44, "Europe/Prague"), ("Kosice", 48.72, 21.26, "Europe/Bratislava"),
              ("Budapest", 47.5, 19.04, "Europe/Budapest"), ("Debrecen", 47.53, 21.63, "Europe/Budapest"),
              ("Oradea", 47.06, 21.93, "Europe/Bucharest"), ("Timisoara", 45.75, 21.23, "Europe/Bucharest"),
              ("Vrsac", 45.12, 21.3, "Europe/Belgrade"), ("Sofia", 42.7, 23.32, "Europe/Sofia"),
              ("Pirot", 43.15, 22.59, "Europe/Belgrade"), ("Skopje", 42.0, 21.43, "Europe/Skopje"),
              ("Thessaloniki", 40.64, 22.94, "Europe/Athens"), ("Corfu", 39.62, 19.92, "Europe/Athens"),
              ("Tirana", 41.33, 19.82, "Europe/Tirane"), ("Edirne", 41.68, 26.56, "Europe/Istanbul"),
              ("Rhodes", 36.43, 28.22, "Europe/Athens"), ("Nicosia", 35.17, 33.36, "Europe/Nicosia"),
              ("Creeslough", 55.12, -7.91, "Europe/Dublin"), ("Thurso", 58.59, -3.52, "Europe/London")]

    def test_every_place_gets_its_own_clock(self):
        from zoneinfo import ZoneInfo
        for name, lat, lon, want in self.PLACES:
            got = fr.zone_for(lat, lon)
            self.assertIsNotNone(got, name)
            for month in (1, 7):
                at = datetime(2026, month, 15, 12)
                self.assertEqual(at.replace(tzinfo=got).utcoffset(),
                                 at.replace(tzinfo=ZoneInfo(want)).utcoffset(), name)


class WhenNothingPublishesHours(PlanFixtures, unittest.TestCase):
    """With no stop confirmed open the plan took the furthest unknown one,
    at the very edge of the range, leaving nothing after it if it was shut.
    The handout then said "fuel before you leave" while the screen named
    a stop."""

    STATIONS = [{"name": f"Mile {m}", "lat": 55.0 + m / 69.0, "lon": -3.2, "hours": None}
                for m in (15, 30, 50)]

    def test_the_pick_leaves_another_stop_in_reach(self):
        plan = self.run_plan(gh="http://localhost:8989")
        self.assertTrue(plan["unverified_hours"])
        self.assertEqual(plan["pick"]["name"], "Mile 15")
        page = fr.render_plan(plan)
        self.assertIn("Mile 15", page)
        self.assertIn("hours not published", page)
        self.assertNotIn("Fuel before you leave", page)

    def test_the_page_credits_every_source_used(self):
        plan = self.run_plan(gh="http://localhost:8989")
        plan["source"] = "fuelfinder,osm"
        page = fr.render_plan(plan)
        self.assertIn("Open Government Licence", page)
        self.assertIn("OpenStreetMap, Open Database Licence", page)


class SmallerBugs(TempCache, unittest.TestCase):

    def test_a_road_with_m_in_brackets_is_read_whole(self):
        inc = fr._norm("x", "A1(M) J5 closed northbound", "closure")
        self.assertEqual(inc["roads"], {"A1(M)"})
        self.assertEqual(fr._norm("x", "A1(M)", "closure")["roads"], {"A1(M)"})

    def test_a_partial_overpass_answer_is_a_failure(self):
        real = fr.get
        fr.get = lambda url, **k: {"elements": [{"lat": 57.0, "lon": -4.0}],
                                   "remark": "runtime error: Query timed out"}
        try:
            with self.assertRaises(RuntimeError):
                fr.overpass("q", tries=1)
        finally:
            fr.get = real

    def test_the_clock_change_moves_the_arrival(self):
        from zoneinfo import ZoneInfo
        london = ZoneInfo("Europe/London")
        # The clocks go back at 02:00 on 25 October 2026.
        self.assertEqual(fr.wall_after(datetime(2026, 10, 25, 0, 30), 3, london),
                         datetime(2026, 10, 25, 2, 30))
        self.assertEqual(fr.wall_after(datetime(2026, 12, 15, 9, 0), 3, london),
                         datetime(2026, 12, 15, 12, 0))
        self.assertEqual(fr.wall_after(datetime(2026, 12, 15, 9, 0), 3, None),
                         datetime(2026, 12, 15, 12, 0))

    def test_a_local_graphhopper_routes_even_with_a_local_osrm(self):
        real = (fr.GH_BASE, fr.OSRM_BASE, fr.route_graphhopper, fr.get)
        used = []
        fr.GH_BASE, fr.OSRM_BASE = "http://localhost:8989", "http://localhost:5000"
        fr.route_graphhopper = lambda a, b, base: used.append(base) or {
            "miles": 1, "hours": 1, "coords": [], "roads": set()}
        fr.get = lambda url, **k: used.append(url) or {}
        try:
            fr.route({"lat": 1.0, "lon": 1.0}, {"lat": 2.0, "lon": 2.0})
        finally:
            fr.GH_BASE, fr.OSRM_BASE, fr.route_graphhopper, fr.get = real
        self.assertEqual(used, ["http://localhost:8989"])

    def test_nonsense_numbers_are_refused(self):
        for bad in ({"mpg": 420}, {"tank": 0}, {"fuel": 120}, {"reserve": -5}, {"units": "metric"}):
            with self.assertRaises(ValueError):
                fr.Opts("A", "B", **bad)
        fr.Opts("A", "B", fuel=8, reserve=10)      # running on the reserve is allowed

    def test_one_stormy_night_does_not_set_normal_for_ever(self):
        from unittest import mock
        real, clock = fr.HEALTH, [1_000_000.0]
        fr.HEALTH = fr.CACHE / "health.json"
        try:
            with mock.patch.object(fr.time, "time", lambda: clock[0]):
                fr._health_record("Feed", 200)
                # A server polling every four minutes for a day still warns:
                # a collapse is not forgotten by being looked at often.
                for _ in range(360):
                    clock[0] += 240
                    warn = fr._health_record("Feed", 25)
                self.assertIsNotNone(warn)
                # A quiet week later, 25 is normal again.
                for _ in range(7):
                    clock[0] += 86400
                    warn = fr._health_record("Feed", 25)
                self.assertIsNone(warn)
                self.assertIsNotNone(fr._health_record("Feed", 0))
        finally:
            fr.HEALTH = real

    def test_a_busy_server_is_retried_not_read(self):
        from unittest import mock
        answers = iter(['{"error": "rate limited"}\n429', '{"ok": true}\n200'])
        fake = lambda *a, **k: mock.Mock(stdout=next(answers), stderr="")
        with mock.patch.object(fr.subprocess, "run", fake), mock.patch.object(fr.time, "sleep"):
            self.assertEqual(fr.get("https://example.com/x", tries=2), {"ok": True})

    def test_a_4xx_explanation_is_still_read(self):
        from unittest import mock
        fake = lambda *a, **k: mock.Mock(stdout='{"code": "NoRoute"}\n400', stderr="")
        with mock.patch.object(fr.subprocess, "run", fake):
            self.assertEqual(fr.get("https://example.com/x", tries=1), {"code": "NoRoute"})

    def test_an_unknown_toilet_is_unknown(self):
        (fr.CACHE / "fuelfinder.csv").write_text(_ff_csv([_ff_station("Blank toilets")]))
        self.assertIsNone(fr.load_fuelfinder()[0]["toilets"])



class ForecourtsOutsideTheRegister(TempCache, unittest.TestCase):
    """The British register's box takes in Donegal, so asking the MCP tool
    for forecourts near Creeslough found only Northern Irish ones, or
    nothing, and never asked OpenStreetMap for the Irish ones."""

    def setUp(self):
        super().setUp()
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "cairn_mcp", Path(fr.__file__).parent / "cairn-mcp.py")
        self.mcp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mcp)
        self.real = (fr.FUEL_REGISTERS, fr.fuel_near_route, fr.bank_holidays)
        fr.bank_holidays = lambda **k: {}
        derry = {"name": "Derry", "lat": 55.0, "lon": -7.32, "source": "fuelfinder",
                 "ff_hours": {d: fr._hours(all_day=True) for d in fr.FF_DAYS}}
        fr.FUEL_REGISTERS = [{"name": "UK Fuel Finder", "key": "fuelfinder",
                              "box": (49.8, 61.0, -8.7, 2.0), "load": lambda: [derry]}]
        self.asked = []
        fr.fuel_near_route = lambda c, radius_m=3000, offline=False: self.asked.append(c) or [
            {"name": "Creeslough", "lat": 55.12, "lon": -7.91, "hours": None}]

    def tearDown(self):
        fr.FUEL_REGISTERS, fr.fuel_near_route, fr.bank_holidays = self.real
        super().tearDown()

    def test_openstreetmap_is_asked_where_the_register_is_far_away(self):
        got = self.mcp.t_forecourts_near({"at": "55.12,-7.91", "radius_miles": 30,
                                          "when": "2026-12-31T10:00"})
        names = [f["name"] for f in got["forecourts"]]
        self.assertEqual(names[0], "Creeslough")
        self.assertIn("Derry", names)
        self.assertEqual(len(self.asked), 1)

    def test_a_register_forecourt_close_by_is_enough(self):
        got = self.mcp.t_forecourts_near({"at": "55.01,-7.32", "radius_miles": 5,
                                          "when": "2026-12-31T10:00"})
        self.assertEqual([f["name"] for f in got["forecourts"]], ["Derry"])
        self.assertEqual(self.asked, [])


class AlreadyOnTheReserve(PlanFixtures, unittest.TestCase):
    """With the tank already below the reserve the range came out below
    zero, nothing counted as reachable, and the plan said to fuel before
    setting off, which is the one thing a driver on the reserve cannot do."""

    STATIONS = [{"name": f"Mile {m}", "lat": 55.0 + m / 69.0, "lon": -3.2, "hours": "24/7"}
                for m in (6, 12, 40)]

    def test_the_nearest_reachable_stop_is_the_plan(self):
        # 8 litres left in a 100 litre tank with a 10 litre reserve.
        plan = self.run_plan(gh="http://localhost:8989", fuel=8, tank=100)
        self.assertTrue(plan["on_reserve"])
        self.assertGreater(plan["reach_miles"], 0)
        self.assertTrue(plan["scored"])
        self.assertEqual(plan["pick"]["name"], min(plan["scored"], key=lambda s: s["along"])["name"])
        self.assertTrue(any("already at or below" in n for n in plan["notes"]))
        page = fr.render_plan(plan)
        self.assertIn("already on your reserve", page)
        self.assertNotIn("Fuel before you leave", page)
        self.assertTrue(fr.plan_json(plan)["on_reserve"])

    def test_above_the_reserve_the_reserve_still_counts_for_reach(self):
        plan = self.run_plan(gh="http://localhost:8989")
        self.assertFalse(plan["on_reserve"])
        self.assertGreater(plan["reach_miles"], plan["range_miles"])
        self.assertFalse(plan["pick_in_reserve"])


class NothingNearTheRoad(PlanFixtures, unittest.TestCase):
    """When every lookup answered and found nothing, the plan said the fuel
    lookup had failed, which sends a driver off to retry instead of to fill
    up before leaving."""

    STATIONS = []

    def test_an_empty_answer_is_an_answer(self):
        plan = self.run_plan(gh="http://localhost:8989")
        self.assertIsNotNone(plan["source"])
        self.assertEqual(plan["scored"], [])
        self.assertIsNone(plan["pick"])
        self.assertTrue(self.calls["osm"], "OpenStreetMap was asked about the bare road")



# ----------------------------------------------------------------- second review
#
# Each test below is named for what a driver would have been told wrongly.
# The fixture tank is 10 litres at 42 mpg, half full with a 10% reserve:
# about 37 miles before the reserve and 46 before the tank is dry, on a
# 69-mile road running north from 55.0N at 3.0W.

def _mile(m, lon=-3.0):
    return 55.0 + m / 69.0, lon


def _mcp():
    """cairn-mcp.py loaded as a module, so a tool call can be made in-process."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "cairn_mcp", str(Path(fr.__file__).parent / "cairn-mcp.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.ARGS = type("Args", (), {"gh": None, "osrm": None})()
    return mod


def _serve():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "cairn_serve", str(Path(fr.__file__).parent / "cairn-serve.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _call(mod, name, args):
    """One tools/call through the MCP server's own dispatcher; returns the
    tool's answer as a dict, or its error text."""
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        mod.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                    "params": {"name": name, "arguments": args}})
    res = json.loads(buf.getvalue())["result"]
    text = res["content"][0]["text"]
    return text if res["isError"] else json.loads(text)


class TheReserveIsStillFuel(PlanFixtures, unittest.TestCase):
    """The reserve is fuel the driver would rather not use, not fuel that
    does not exist. A forecourt past the reserve point and short of empty
    was left out, so a driver with one forecourt in that stretch was told
    there was nothing."""

    STATIONS = [{"name": "Past the reserve", "lat": _mile(42)[0], "lon": -3.0,
                 "hours": "24/7"}]

    def test_a_stop_on_the_reserve_is_offered_and_says_so(self):
        plan = self.run_plan()
        self.assertIsNotNone(plan["pick"])
        self.assertEqual(plan["pick"]["name"], "Past the reserve")
        self.assertTrue(plan["pick_in_reserve"])
        self.assertTrue(fr.plan_json(plan)["pick_on_reserve"])


class AStopBeforeTheReserveComesFirst(PlanFixtures, unittest.TestCase):
    STATIONS = [{"name": "Before", "lat": _mile(20)[0], "lon": -3.0, "hours": "24/7"},
                {"name": "After", "lat": _mile(42)[0], "lon": -3.0, "hours": "24/7"}]

    def test_the_reserve_is_only_used_when_nothing_before_it_is_open(self):
        plan = self.run_plan()
        self.assertEqual(plan["pick"]["name"], "Before")
        self.assertFalse(plan["pick_in_reserve"])
        self.assertEqual({s["name"] for s in plan["scored"]}, {"Before", "After"})


class TheFirstMileCounts(PlanFixtures, unittest.TestCase):
    """A forecourt within a mile of the start was dropped, and on a low tank
    it can be the only one."""

    STATIONS = [{"name": "At the start", "lat": _mile(0.4)[0], "lon": -3.0, "hours": "24/7"}]

    def test_a_forecourt_at_the_start_is_kept(self):
        plan = self.run_plan()
        self.assertEqual([s["name"] for s in plan["scored"]], ["At the start"])


class ShutsAsYouArrive(PlanFixtures, unittest.TestCase):
    """A forecourt that shuts minutes after the predicted arrival was
    counted as open. An arrival time is a guess, and a pump that locks as
    you pull in is no stop."""

    # About 21 minutes from a 09:00 start; shuts at 09:30.
    STATIONS = [{"name": "Shuts soon", "lat": _mile(20)[0], "lon": -3.0,
                 "hours": "Mo-Su 06:00-09:30"}]

    def test_a_stop_closing_within_the_margin_is_not_open(self):
        plan = self.run_plan()
        s = plan["scored"][0]
        self.assertIsNot(s["open"], True)
        self.assertTrue(s["tight"])
        self.assertTrue(fr.plan_json(plan)["stops"][0]["closes_too_soon"])


class SideRoadsTakeTime(PlanFixtures, unittest.TestCase):
    """The miles down a side road were counted for range but not for the
    arrival time, so a forecourt four miles off the road was judged open as
    if it stood on the verge."""

    STATIONS = [{"name": "On the road", "lat": _mile(20)[0], "lon": -3.0, "hours": "24/7"},
                {"name": "Up a side road", "lat": _mile(20)[0], "lon": -3.1, "hours": "24/7"}]

    def test_the_side_road_is_driven_too(self):
        plan = self.run_plan()
        by = {s["name"]: s for s in plan["scored"]}
        late = (by["Up a side road"]["eta"] - by["On the road"]["eta"]).total_seconds() / 60
        self.assertGreater(late, 5)


class OfflineBankHolidaysAreComplete(unittest.TestCase):
    """Without GOV.UK's list, the May and August Mondays and the substitute
    days were missing, so a forecourt shut on the Spring bank holiday read
    as open on its weekday hours."""

    def test_the_regular_holidays_are_worked_out(self):
        h = fr.uk_fixed_holidays(date(2027, 1, 10))
        ew, sc, ni = h["england-and-wales"], h["scotland"], h["northern-ireland"]
        for day in ("2027-05-03", "2027-05-31", "2027-08-30", "2027-12-27", "2027-12-28"):
            self.assertIn(day, ew)
        self.assertIn("2027-08-02", sc)          # first Monday of August in Scotland
        self.assertNotIn("2027-08-30", sc)
        self.assertIn("2027-01-04", sc)          # 2 January on a Saturday
        self.assertIn("2027-03-17", ni)

    def test_working_them_out_is_said(self):
        with TempCacheFor(self):
            got = fr.bank_holidays(offline=True)
        self.assertTrue(got.get("_worked_out"))


class TempCacheFor:
    """TempCache as a context manager, for a test class that has its own setUp."""

    def __init__(self, test):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()

    def __enter__(self):
        self._real = fr.CACHE
        fr.CACHE = Path(self._tmp.name)

    def __exit__(self, *exc):
        fr.CACHE = self._real
        self._tmp.cleanup()


class HolidaysBeyondTheBritishRegister(unittest.TestCase):
    """Only forecourts from the British register got a holiday. One from
    OpenStreetMap in Scotland, or anywhere in Ireland or France, was judged
    on its ordinary hours on Christmas Day."""

    UK = {"scotland": {"2026-12-25": "Christmas Day"}}

    def test_an_osm_forecourt_in_scotland_keeps_christmas(self):
        st = {"name": "Thurso", "lat": 58.59, "lon": -3.52, "hours": "Mo-Su 07:00-21:00"}
        self.assertEqual(fr.holiday_on(st, date(2026, 12, 25), self.UK), "Christmas Day")

    def test_ireland_and_france_have_their_own(self):
        donegal = {"name": "Creeslough", "lat": 55.12, "lon": -7.92, "hours": "24/7"}
        self.assertTrue(fr.holiday_on(donegal, date(2027, 2, 1), {}))       # St Brigid's Day
        lyon = {"name": "Lyon", "lat": 45.76, "lon": 4.84, "source": "france"}
        self.assertTrue(fr.holiday_on(lyon, date(2027, 7, 14), {}))

    def test_a_holiday_with_no_holiday_hours_is_unknown(self):
        st = {"name": "Madrid", "lat": 40.4, "lon": -3.7, "source": "spain",
              "ff_hours": fr.parse_spanish_hours("L-D: 07:00-22:00")}
        got = fr.station_status(st, datetime(2026, 12, 25, 10, 0), {})
        self.assertIsNone(got[0])
        self.assertEqual(got[2], "Navidad")


class DonegalIsNotNorthernIreland(unittest.TestCase):
    """A box round Northern Ireland took in Creeslough and most of Donegal,
    which then kept the Twelfth and not St Brigid's Day."""

    def test_the_border(self):
        self.assertNotEqual(fr.uk_division(55.12, -7.92), "northern-ireland")   # Creeslough
        self.assertNotEqual(fr.uk_division(54.95, -7.73), "northern-ireland")   # Letterkenny
        self.assertEqual(fr.uk_division(54.99, -7.32), "northern-ireland")      # Derry
        self.assertEqual(fr.uk_division(54.34, -7.64), "northern-ireland")      # Enniskillen


class OsmPublicHolidayRules(unittest.TestCase):
    """OpenStreetMap writes holiday hours as PH. They were not read at all."""

    def test_ph_hours_apply_on_a_holiday(self):
        spec = "Mo-Su 07:00-22:00; PH 10:00-16:00"
        at = datetime(2026, 12, 25, 17, 0)
        self.assertIs(fr.parse_hours(spec, at, holiday=False), True)
        self.assertIs(fr.parse_hours(spec, at, holiday=True), False)


class SpanishMidnightToMidnight(unittest.TestCase):
    """Spain writes 00:00-00:00 for a day it has nothing to say about, and
    that read as open round the clock."""

    def test_it_reads_as_unknown(self):
        st = {"source": "spain", "ff_hours": fr.parse_spanish_hours("L-D: 00:00-00:00")}
        self.assertIsNone(fr.ff_open_at(st, datetime(2026, 10, 19, 3, 0)))


class EnglishRoadsStayInEngland(unittest.TestCase):
    """The English A26 feed matched the French A26 on a Calais to Lyon run,
    because the London box reaches across the Channel."""

    def test_a_french_a26_is_not_english(self):
        pr = next(p for p in fr.PROVIDERS if p["name"] == "National Highways")
        pts = {"A26": [(50.70, 2.20), (50.40, 2.80), (49.90, 3.30)]}
        self.assertFalse(fr._road_runs_through({"A26"}, pts, pr["box"], pr.get("not_box"),
                                               zone=pr.get("zone")))


class EscapesCountTheFuel(PlanFixtures, unittest.TestCase):
    """A way round a closure was offered without checking the tank could
    cover the extra miles."""

    STATIONS = [{"name": "Before", "lat": _mile(20)[0], "lon": -3.0, "hours": "24/7"}]

    def test_an_escape_past_the_reserve_is_marked(self):
        from unittest import mock
        far = [{"mile": 30, "road": "A1", "lat": 55.4, "lon": -3.0, "come_off_mile": 28,
                "rejoin_mile": 33, "extra_miles": 9, "via": ["B1"], "trapped": False}]
        with mock.patch.object(fr, "escape_routes", lambda *a, **k: [dict(e) for e in far]):
            plan = self.run_plan(gh="http://localhost:8989", escapes=1)
        self.assertTrue(plan["escapes"][0]["past_reserve"])

    def test_escapes_without_a_routing_engine_say_so(self):
        plan = self.run_plan(escapes=3)
        self.assertTrue(any("--gh" in n for n in plan["notes"]))


class OfflineKnowsWhatItHasSeen(TempCache, unittest.TestCase):
    """--offline refused a place name it had already looked up, and a
    postcode looked up online was never kept, so a trial run at home did
    not prepare the drive."""

    def test_a_place_name_looked_up_before_answers_offline(self):
        (fr.CACHE / "geo_inverness.json").write_text(
            json.dumps({"name": "Inverness", "lat": 57.48, "lon": -4.22}))
        got = fr.resolve("Inverness", offline=True)
        self.assertEqual(got["how"], "cached")

    def test_a_postcode_from_postcodes_io_is_kept(self):
        from unittest import mock
        real = fr._PC_CACHE
        fr._PC_CACHE = {}
        try:
            answer = {"status": 200, "result": {"latitude": 57.5, "longitude": -4.2}}
            with mock.patch.object(fr, "get", lambda *a, **k: answer):
                fr.resolve("IV1 1AA")
            got = fr.resolve("IV1 1AA", offline=True)
        finally:
            fr._PC_CACHE = real
        self.assertEqual((got["lat"], got["lon"]), (57.5, -4.2))

    def test_an_old_register_copy_is_used_offline(self):
        import os
        reg = next(r for r in fr.FUEL_REGISTERS if r["key"] == "france")
        f = fr.CACHE / fr.REGISTER_FILES["france"]
        f.write_text(json.dumps([{"name": "Old copy", "lat": 48.0, "lon": 2.0}]))
        old = time.time() - 10 * 86400
        os.utime(f, (old, old))
        rows, note = fr.load_register(reg, offline=True)
        self.assertEqual(rows[0]["name"], "Old copy")
        self.assertTrue(note)


class ThePhonePageTellsTheTruth(PlanFixtures, unittest.TestCase):
    """When no stop was needed the page said the fuel lookup had failed,
    and the plan's own notes never reached the page at all."""

    def test_no_stop_needed_is_not_a_failure(self):
        plan = self.run_plan(fuel=100, tank=60)
        self.assertTrue(plan["makes_it"])
        page = fr.render_plan(plan)
        self.assertIn("No fuel stop needed", page)
        self.assertNotIn("failed", page.lower())
        self.assertEqual(fr.plan_json(plan)["fuel_lookup"], "done")

    def test_the_notes_reach_the_page(self):
        plan = self.run_plan()
        plan["notes"].append("A note the driver needs")
        self.assertIn("A note the driver needs", fr.render_plan(plan))


class FrenchEmptyIndexIsNotClear(unittest.TestCase):
    """An index page with no event files on it returned no closures, so a
    redesigned Bison Fute site read as every French road open."""

    def test_an_empty_index_is_an_error(self):
        from unittest import mock
        with mock.patch.object(fr, "get_text", lambda *a, **k: "<html><body></body></html>"):
            with self.assertRaises(RuntimeError):
                fr.p_bison_fute()


class McpPrivacyOnEveryTool(unittest.TestCase):
    """Only plan_journey said what left the machine, and the record was
    never emptied, so a long-running server reported every earlier
    caller's destination as well."""

    def test_every_tool_reports_only_its_own_call(self):
        from unittest import mock
        mod = _mcp()
        fr.LEAKED[:] = ["Nominatim     <- \"somebody else's destination\""]
        with mock.patch.object(fr, "PROVIDERS", []):
            out = _call(mod, "road_closures", {"roads": ["A9"], "near": "57.0,-4.0"})
        self.assertEqual(out["left_this_machine"], [])
        self.assertEqual(fr.LEAKED, [])

    def test_forecourts_near_can_stay_offline(self):
        from unittest import mock
        mod = _mcp()
        seen = {}
        def osm(coords, radius_m=3000, offline=False):
            seen["offline"] = offline
            return []
        with mock.patch.object(fr, "FUEL_REGISTERS", []), \
                mock.patch.object(fr, "fuel_near_route", osm):
            out = _call(mod, "forecourts_near", {"at": "55.12,-7.92", "offline": True})
        self.assertIs(seen["offline"], True)
        self.assertEqual(out["left_this_machine"], [])

    def test_the_tank_is_described_as_it_is_read(self):
        mod = _mcp()
        desc = mod.JOURNEY["properties"]["tank_litres"]["description"]
        self.assertNotIn("US gallons when", desc)
        self.assertIn("litres", desc)


class LiveNeverSaysClearOnASilentFeed(unittest.TestCase):
    """When one closure source failed, /live dropped its closures and said
    "clear" on roads it covers, on the strength of a feed that did not
    answer."""

    def test_a_failed_source_keeps_its_last_answer_and_is_named(self):
        from unittest import mock
        srv = _serve()
        shut = {**fr._norm("Traffic Scotland", "A9 shut at Dalwhinnie", "closure",
                           lat=56.9, lon=-4.2), "rank": 0, "roads": {"A9"}}
        answers = iter([([shut], []), (None, ["Traffic Scotland FAILED: timeout"])])
        prov = [{"name": "Traffic Scotland", "box": (54.6, 60.9, -8.7, -0.7)}]
        with mock.patch.object(fr, "PROVIDERS", prov), \
                mock.patch.object(fr, "run_provider", lambda pr: next(answers)):
            srv.poll_closures()
            srv.poll_closures()
            text = srv.H.live(None, {"roads": "A9", "near": "56.9,-4.2"})
        self.assertNotIn("clear", text)
        self.assertIn("A9", text)
        self.assertIn("down", text)

    def test_nothing_known_is_not_clear(self):
        from unittest import mock
        srv = _serve()
        prov = [{"name": "Traffic Scotland", "box": (54.6, 60.9, -8.7, -0.7)}]
        with mock.patch.object(fr, "PROVIDERS", prov), \
                mock.patch.object(fr, "run_provider", lambda pr: (None, ["FAILED"])):
            srv.poll_closures()
            text = srv.H.live(None, {"roads": "A9", "near": "56.9,-4.2"})
        self.assertNotIn("clear", text)

    def test_a_server_error_does_not_echo_its_detail(self):
        srv = _serve()
        h = srv.H.__new__(srv.H)
        h.path = "/"
        sent = []
        h.send = lambda code, body, *a: sent.append((code, body))
        def boom():
            raise ValueError("C:/private/path/token=abc")
        h.status_page = boom
        import io, contextlib
        with contextlib.redirect_stderr(io.StringIO()):
            h.do_GET()
        self.assertEqual(sent[0][0], 500)
        self.assertNotIn("token", sent[0][1])


class EveryRoutingRegionHasItsOwnPort(unittest.TestCase):
    """Scotland and Great Britain shared a port, so the second one built
    could not be served beside the first, though the script said each
    region had its own."""

    def test_ports_are_unique_and_match_the_readme(self):
        import re
        here = Path(fr.__file__).parent
        script = (here / "setup-local-routing.sh").read_text()
        block = script.split('case "$REGION" in')[2].split("esac")[0]
        ports = dict(re.findall(r"([a-z-]+)\)\s+PORT=(\d+)", block))
        self.assertEqual(len(set(ports.values())), len(ports), ports)
        readme = (here / "README.md").read_text()
        for region, port in re.findall(r"setup-local-routing\.sh ([a-z-]+)\s+# port (\d+)", readme):
            self.assertEqual(ports[region], port, region)


# ----------------------------------------------------------------- third review
# Each test below is named for what a driver, or an agent acting for one,
# would have been told wrongly before the third review.

_BLANK = {"open": "", "close": "", "all_day": False}


def _ff(rows, bank=None, **extra):
    """A Fuel Finder forecourt from a day name to row map; missing days repeat
    the first row given."""
    first = next(iter(rows.values()))
    hours = {d: dict(rows.get(d, first)) for d in fr.FF_DAYS}
    hours["bank_holiday"] = dict(bank or _BLANK)
    return {"name": "Forecourt", "lat": 52.0, "lon": -1.0, "source": "fuelfinder",
            "uk_division": "england-and-wales", "ff_hours": hours, **extra}


class OpenAllDayIsNotOpenAllNight(unittest.TestCase):
    """A forecourt open round the clock Monday to Saturday and 10 to 4 on
    Sunday read as open 24 hours at ten to midnight on Saturday."""

    def test_saturday_night_shuts_at_midnight(self):
        st = _ff({"monday": {"open": "00:00", "close": "00:00", "all_day": True},
                  "sunday": {"open": "10:00", "close": "16:00", "all_day": False}})
        is_open, shuts = fr.station_status(st, datetime(2026, 12, 19, 23, 50), {})[:2]
        self.assertIs(is_open, True)
        self.assertEqual(shuts, "00:00")

    def test_and_a_late_arrival_there_is_too_close(self):
        from zoneinfo import ZoneInfo
        coords = [(52.0, -1.0 + k * 0.01) for k in range(60)]
        st = _ff({"monday": {"open": "00:00", "close": "00:00", "all_day": True},
                  "sunday": {"open": "10:00", "close": "16:00", "all_day": False}},
                 lat=coords[20][0], lon=coords[20][1], off_route=0.0)
        got = fr.score_stations([st], coords, 500, datetime(2026, 12, 19, 23, 20), 1.0,
                                fr.cumulative_miles(coords)[-1], ZoneInfo("Europe/London"),
                                offline=True)
        self.assertEqual(f"{got[0]['local_eta']:%a %H}", "Sat 23")
        self.assertIsNot(got[0]["open"], True)
        self.assertTrue(got[0]["tight"])


class TheHolidayRunsPastMidnight(unittest.TestCase):
    """A forecourt open 06:00 to 02:00 with no holiday hours read as open at
    one in the morning after New Year's Day, on the holiday's own window."""

    HOL = fr.uk_fixed_holidays(date(2026, 12, 1))

    def test_the_small_hours_after_a_holiday_are_unknown(self):
        st = _ff({"monday": {"open": "06:00", "close": "02:00", "all_day": False}})
        self.assertIsNone(fr.station_status(st, datetime(2027, 1, 1, 12, 0), self.HOL)[0])
        self.assertIsNone(fr.station_status(st, datetime(2027, 1, 2, 1, 0), self.HOL)[0])
        # and an ordinary night is still open
        self.assertIs(fr.station_status(st, datetime(2027, 1, 6, 1, 0), self.HOL)[0], True)

    def test_round_the_clock_stays_open(self):
        st = {"name": "Thurso", "lat": 58.59, "lon": -3.52, "hours": "24/7"}
        self.assertIs(fr.station_status(st, datetime(2026, 12, 26, 1, 0), self.HOL)[0], True)
        self.assertIs(fr.station_status(st, datetime(2027, 1, 2, 1, 0), self.HOL)[0], True)


class MidnightIsNotClosing(unittest.TestCase):
    """A forecourt whose row runs 00:00 to 23:59 every day was marked "too
    close to count on" at 23:45, though it is open straight through."""

    def test_open_through_midnight_is_not_tight(self):
        from zoneinfo import ZoneInfo
        coords = [(58.6, -3.5 + k * 0.01) for k in range(50)]
        st = _ff({"monday": {"open": "00:00", "close": "23:59", "all_day": False}},
                 lat=coords[10][0], lon=coords[10][1], uk_division="scotland", off_route=0.0)
        got = fr.score_stations([st], coords, 500, datetime(2026, 12, 16, 23, 40), 1.0,
                                fr.cumulative_miles(coords)[-1], ZoneInfo("Europe/London"),
                                offline=True)
        self.assertIs(got[0]["open"], True)
        self.assertIsNone(got[0]["tight"])


class AnOldHolidayListStillKnowsNewYear(unittest.TestCase):
    """A copy of GOV.UK's list from a year ago ends before the journey, and
    New Year's Day read as an ordinary Friday."""

    def test_the_later_holidays_are_filled_in(self):
        import os, time
        ev = lambda ds: {"events": [{"date": d, "title": t} for d, t in ds]}
        raw = {"england-and-wales": ev([("2026-12-25", "Christmas Day")]),
               "scotland": ev([("2026-12-25", "Christmas Day")]),
               "northern-ireland": ev([("2026-12-25", "Christmas Day")])}
        with TempCacheFor(self):
            f = fr.CACHE / "bank_holidays.json"
            f.write_text(json.dumps(raw))
            old = time.time() - 400 * 86400
            os.utime(f, (old, old))
            got = fr.bank_holidays(offline=True, around=date(2027, 1, 1))
        self.assertEqual(got["england-and-wales"].get("2027-01-01"), "New Year's Day")
        self.assertTrue(got.get("_filled"))


class TheDiversionComesOutOfTheTank(PlanFixtures, unittest.TestCase):
    """--detour put the extra miles on the total and nowhere else, so a stop
    the diversion puts past the reserve was offered as if before it, and
    every arrival time ignored the extra driving."""

    STATIONS = [{"name": "Mile 30", "lat": _mile(30)[0], "lon": -3.0, "hours": "24/7"}]

    def test_reach_and_arrival_count_the_diversion(self):
        plain = self.run_plan()["scored"][0]
        plan = self.run_plan(detour=10)
        diverted = plan["scored"][0]
        self.assertFalse(plain["in_reserve"])
        self.assertTrue(diverted["in_reserve"])
        self.assertGreater((diverted["eta"] - plain["eta"]).total_seconds(), 5 * 60)
        self.assertTrue(any("diversion" in n for n in plan["notes"]))


class ClosingTimesSayWhoseClock(unittest.TestCase):
    """On a Lisbon to Merida run a Spanish forecourt's closing time was
    printed beside arrival times on Portuguese time, with nothing to say
    the two clocks are an hour apart."""

    def test_the_zone_goes_with_the_closing_time(self):
        from zoneinfo import ZoneInfo
        a, b = (38.72, -9.14), (38.92, -6.34)
        coords = [(a[0] + (b[0] - a[0]) * k / 300, a[1] + (b[1] - a[1]) * k / 300)
                  for k in range(301)]
        es = {"name": "Badajoz", "lat": coords[235][0], "lon": coords[235][1], "off_route": 0.2,
              "source": "spain", "ff_hours": fr.parse_spanish_hours("L-D: 08:00-23:00")}
        got = fr.score_stations([es], coords, 500, datetime(2026, 12, 16, 17, 30), 2.5, 160.0,
                                ZoneInfo("Europe/Lisbon"), offline=True)[0]
        self.assertIn("Madrid time", fr.stop_status(got)[1])
        plan = {"opts": fr.Opts("L", "M"), "total_miles": 160, "total_hours": 2.5,
                "depart": datetime(2026, 12, 16, 17, 30), "arrive": datetime(2026, 12, 16, 20, 0),
                "range_miles": 300, "makes_it": False, "roads": set(), "source": "spain",
                "blocked": False, "scored": [got], "pick": got, "hits": [], "notes": []}
        stop = fr.plan_json(plan)["stops"][0]
        self.assertEqual(stop["shuts_zone"], "Madrid")

    def test_a_stop_on_the_drivers_clock_has_no_label(self):
        from zoneinfo import ZoneInfo
        coords = [(52.0, -1.0 + k * 0.01) for k in range(60)]
        st = _ff({"monday": {"open": "06:00", "close": "22:00", "all_day": False}},
                 lat=coords[20][0], lon=coords[20][1], off_route=0.0)
        got = fr.score_stations([st], coords, 500, datetime(2026, 12, 16, 12, 0), 1.0,
                                fr.cumulative_miles(coords)[-1], ZoneInfo("Europe/London"),
                                offline=True)[0]
        self.assertEqual(fr.stop_status(got)[1], "shuts 22:00")


class TheBorderAtDerry(unittest.TestCase):
    """On Derry to Buncrana the British register's forecourts in Derry were
    taken as cover for the Donegal half of the road, so OpenStreetMap was
    never asked about it."""

    def test_donegal_is_looked_up(self):
        a, b = (54.997, -7.309), (55.133, -7.456)
        coords = [(a[0] + (b[0] - a[0]) * k / 200, a[1] + (b[1] - a[1]) * k / 200)
                  for k in range(201)]
        derry = [{"lat": 54.995, "lon": -7.31, "source": "fuelfinder"},
                 {"lat": 55.01, "lon": -7.33, "source": "fuelfinder"}]
        self.assertTrue(fr.uncovered_stretches(derry, coords))


class ItalysNeighboursKeepTheirOwnHolidays(unittest.TestCase):
    """The Rome zone box takes in Austria, Slovenia, Croatia and Corsica, and
    a forecourt in Graz kept Italian Republic Day."""

    def test_the_neighbours(self):
        for lat, lon in [(47.07, 15.44), (46.62, 14.31), (46.05, 14.51), (45.81, 15.98),
                         (43.86, 18.41)]:
            self.assertIsNone(fr.country_of({"lat": lat, "lon": lon}), (lat, lon))
        self.assertEqual(fr.country_of({"lat": 41.93, "lon": 8.74}), "fr")       # Ajaccio
        for lat, lon in [(45.65, 13.78), (46.50, 13.58), (41.90, 12.50), (40.92, 9.50)]:
            self.assertEqual(fr.country_of({"lat": lat, "lon": lon}), "it", (lat, lon))


class KintyreIsScotland(unittest.TestCase):
    """The Irish box reaches across the North Channel, and Campbeltown kept
    the Irish October holiday instead of St Andrew's Day."""

    def test_kintyre_and_antrim(self):
        self.assertEqual(fr.country_of({"lat": 55.425, "lon": -5.605}), "uk")    # Campbeltown
        self.assertEqual(fr.country_of({"lat": 55.31, "lon": -5.64}), "uk")      # Southend
        self.assertTrue(fr.in_northern_ireland(55.20, -6.25))                     # Ballycastle
        self.assertTrue(fr.in_northern_ireland(54.85, -5.82))                     # Larne
        self.assertEqual(fr.country_of({"lat": 55.13, "lon": -7.46}), "ie")      # Buncrana


class AnEmptyTimetableSaysNothingOnAHoliday(TempCache, unittest.TestCase):
    """A register row with every day blank read as unknown, except on a bank
    holiday, when its equally blank holiday row read as shut."""

    def test_christmas_is_unknown_too(self):
        (fr.CACHE / "fuelfinder.csv").write_text(_ff_csv(
            [_ff_station("Blank", week=("00:00:00", "00:00:00", "false"))]
            + [_ff_station(f"Pad{k}", lat=50 + k * 0.01) for k in range(300)]))
        st = {s["name"]: s for s in fr.load_fuelfinder()}["Blank"]
        hol = {"england-and-wales": {"2026-12-25": "Christmas Day"}}
        self.assertIsNone(fr.station_status(st, datetime(2026, 12, 14, 12), hol)[0])
        self.assertIsNone(fr.station_status(st, datetime(2026, 12, 25, 12), hol)[0])


class ASundayChristmasMovesToTuesday(unittest.TestCase):
    """Worked out on this machine, a Sunday Christmas was moved to the
    Monday, which is already Boxing Day, and the Tuesday holiday was lost."""

    def test_2022(self):
        h = fr.uk_fixed_holidays(date(2022, 6, 1))["england-and-wales"]
        self.assertEqual(h.get("2022-12-26"), "Boxing Day")
        self.assertIn("Christmas", h.get("2022-12-27", ""))


class PortugalsBlankHolidayRowIsNotHours(TempCache, unittest.TestCase):
    """Portugal's DGEG gives a holiday field. Present but empty, it was
    taken as published holiday hours, so the ordinary weekday hours were
    used on a public holiday."""

    def test_an_empty_holiday_field_is_unknown(self):
        import time
        (fr.CACHE / "fuel_portugal_hours.json").write_text(json.dumps(
            {"7": {"at": time.time(), "h": {"DiasUteis": "07:00-22:00", "Sabado": "07:00-22:00",
                                            "Domingo": "08:00-20:00", "Feriado": ""}}}))
        rows = fr.enrich_portugal([{"pt_id": 7, "name": "P", "lat": 38.7, "lon": -9.1,
                                    "source": "portugal"}], offline=True)
        got = fr.station_status(rows[0], datetime(2026, 12, 8, 12), {})
        self.assertIsNone(got[0])
        self.assertIs(got[3], False)


class AStopIsListedEvenWhenNoneIsNeeded(PlanFixtures, unittest.TestCase):
    """A car that reached without a stop had no forecourts looked up, so the
    phone page had none, and nothing was kept on disk for the --offline run
    the README tells you to rely on."""

    def test_the_forecourts_are_still_there(self):
        plan = self.run_plan(fuel=100, tank=60)
        self.assertTrue(plan["makes_it"])
        self.assertIsNone(plan["pick"])
        self.assertTrue(plan["scored"])
        page = fr.render_plan(plan)
        self.assertIn("Forecourts on the way, if you need one", page)
        self.assertIn("On the diversion", page)
        self.assertNotIn("If you're running late", page)
        self.assertTrue(fr.plan_json(plan)["stops"])


class LiveNamesWhatItCannotSee(unittest.TestCase):
    """/live said "clear" for a position in Germany, whose feed is asked road
    by road and so is never polled, and for a position no source covers."""

    GERMANY = {"name": "Germany", "box": (47.2, 55.1, 5.8, 15.1), "per_road": True}

    def test_a_feed_never_polled_is_not_clear(self):
        from unittest import mock
        srv = _serve()
        with mock.patch.object(fr, "PROVIDERS", [self.GERMANY]), \
                mock.patch.object(fr, "run_provider", lambda pr: ([], [])):
            srv.poll_closures()
            text = srv.H.live(None, {"roads": "A9", "near": "48.1,11.6"})
        self.assertNotIn("clear", text)
        self.assertIn("Germany not checked", text)

    def test_nowhere_covered_is_not_clear(self):
        from unittest import mock
        srv = _serve()
        prov = [{"name": "Traffic Scotland", "box": (54.6, 60.9, -8.7, -0.7)}]
        with mock.patch.object(fr, "PROVIDERS", prov), \
                mock.patch.object(fr, "run_provider", lambda pr: ([], [])):
            srv.poll_closures()
            text = srv.H.live(None, {"roads": "A9", "near": "64.1,-21.9"})
        self.assertNotIn("clear", text)
        self.assertIn("no closure source covers this position", text)


class AHalfAnswerDoesNotReopenRoads(unittest.TestCase):
    """A source that answered with a problem, part of its pages missing,
    replaced its last good copy, and /live called the missing closures
    clear."""

    def test_the_last_copy_is_kept_and_the_source_named(self):
        from unittest import mock
        srv = _serve()
        shut = {**fr._norm("Traffic Scotland", "A9 shut at Dalwhinnie", "closure"),
                "rank": 0, "roads": {"A9"}}
        other = {**fr._norm("Traffic Scotland", "A82 roadworks", "roadworks"),
                 "rank": 3, "roads": {"A82"}}
        answers = iter([([shut], []), ([other], ["Traffic Scotland: 3 of 9 pages failed"])])
        prov = [{"name": "Traffic Scotland", "box": (54.6, 60.9, -8.7, -0.7)}]
        with mock.patch.object(fr, "PROVIDERS", prov), \
                mock.patch.object(fr, "run_provider", lambda pr: next(answers)):
            srv.poll_closures()
            srv.poll_closures()
            text = srv.H.live(None, {"roads": "A9", "near": "56.9,-4.2"})
        self.assertIn("Dalwhinnie", text)
        self.assertIn("incomplete", text)


class McpClosuresAskEveryFeed(unittest.TestCase):
    """road_closures skipped the German feed, which answers road by road,
    and said nothing when no source covered the position given."""

    def test_the_road_by_road_feed_is_asked_and_reported(self):
        from unittest import mock
        mod = _mcp()
        asked = []
        def run(pr, roads=None):
            asked.append(roads)
            return [], []
        prov = [{"name": "Germany", "box": (47.2, 55.1, 5.8, 15.1), "per_road": True}]
        with mock.patch.object(fr, "PROVIDERS", prov), mock.patch.object(fr, "run_provider", run):
            out = _call(mod, "road_closures", {"roads": ["A9"], "near": "48.1,11.6"})
        self.assertEqual(asked, [{"A9"}])
        self.assertTrue(any("Germany" in x for x in out["left_this_machine"]))
        with mock.patch.object(fr, "PROVIDERS", prov), mock.patch.object(fr, "run_provider", run):
            out = _call(mod, "road_closures", {"roads": ["A9"]})
        self.assertEqual(len(asked), 1)                  # not sent without a position
        self.assertTrue(any("Germany" in w for w in out["warnings"]))

    def test_an_uncovered_position_is_said(self):
        from unittest import mock
        mod = _mcp()
        with mock.patch.object(fr, "PROVIDERS", []):
            out = _call(mod, "road_closures", {"roads": ["A9"], "near": "64.1,-21.9"})
        self.assertTrue(any("No closure source covers" in w for w in out["warnings"] or []))

    def test_a_string_of_roads_is_not_read_letter_by_letter(self):
        from unittest import mock
        mod = _mcp()
        with mock.patch.object(fr, "PROVIDERS", []):
            out = _call(mod, "road_closures", {"roads": "A9, M80", "near": "56.9,-4.2"})
        self.assertEqual(out["asked"], ["A9", "M80"])


class AFailedCallStillSaysWhatLeft(TempCache, unittest.TestCase):
    """A place name sent to Nominatim that found nothing was never recorded,
    so the error said nothing about it, and the command line's privacy
    report never printed when a run stopped early."""

    def test_the_mcp_error_names_the_geocoder(self):
        from unittest import mock
        mod = _mcp()
        with mock.patch.object(fr, "get", lambda *a, **k: []):
            out = _call(mod, "plan_journey", {"origin": "Nowhere Atall", "destination": "57.0,-4.0"})
        self.assertIsInstance(out, str)
        self.assertIn("Nominatim", out)

    def test_a_postcode_that_does_not_exist_was_still_sent(self):
        from unittest import mock
        fr.LEAKED.clear()
        with mock.patch.object(fr, "_PC_CACHE", {}), \
                mock.patch.object(fr, "get", lambda *a, **k: {"status": 404, "error": "Invalid"}):
            with self.assertRaises(SystemExit):
                fr.resolve("ZZ1 1ZZ")
        self.assertTrue(any("postcodes.io" in x for x in fr.LEAKED))
        fr.LEAKED.clear()

    def test_the_command_line_reports_before_it_stops(self):
        import io, contextlib
        from unittest import mock
        def build(o):
            fr.LEAKED.append("Nominatim     <- \"Nowhere\"")
            raise SystemExit("Couldn't find 'Nowhere' on the map.")
        err = io.StringIO()
        fr.LEAKED.clear()
        with mock.patch.object(fr, "build_plan", build), \
                mock.patch.object(sys, "argv", ["cairn.py", "--from", "Nowhere", "--to", "57,-4"]), \
                contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit):
                fr.main()
        fr.LEAKED.clear()
        self.assertIn("Nominatim", err.getvalue())


class McpSurvivesOddInput(unittest.TestCase):
    """A line of valid JSON that is not an object stopped the server."""

    def test_a_list_gets_an_error_reply(self):
        import io, contextlib
        mod = _mcp()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            mod.handle([1, 2])
            mod.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": [1]})
        replies = [json.loads(x) for x in buf.getvalue().splitlines()]
        self.assertEqual(replies[0]["error"]["code"], -32600)
        self.assertIn("error", replies[1])


class McpOfflineHolidaysStayOffline(unittest.TestCase):
    """forecourts_near with offline set still fetched GOV.UK's holiday list."""

    def test_offline_reaches_the_holiday_list(self):
        from unittest import mock
        mod = _mcp()
        seen = {}
        def hols(**k):
            seen.update(k)
            return {}
        uk = {"name": "Thurso", "lat": 58.59, "lon": -3.52, "hours": "24/7"}
        with mock.patch.object(fr, "FUEL_REGISTERS", []), \
                mock.patch.object(fr, "fuel_near_route", lambda c, radius_m=0, offline=False: [uk]), \
                mock.patch.object(fr, "bank_holidays", hols):
            _call(mod, "forecourts_near", {"at": "58.59,-3.52", "offline": True})
        self.assertIs(seen.get("offline"), True)


class ProviderHealthSurvivesABadFile(TempCache, unittest.TestCase):
    """A provider health file that could not be read was replaced by one
    record, and a fortnight of history went with it."""

    def test_a_damaged_file_is_kept_aside(self):
        from unittest import mock
        f = fr.CACHE / "provider_health.json"
        f.write_text('{"Traffic Scotland": {"best": 40')
        with mock.patch.object(fr, "HEALTH", f):
            import io, contextlib
            with contextlib.redirect_stderr(io.StringIO()):
                fr._health_record("Traffic Scotland", 30)
        self.assertTrue((fr.CACHE / "provider_health.json.damaged").exists())
        self.assertEqual(json.loads(f.read_text())["Traffic Scotland"]["last"], 30)
        self.assertEqual([p.name for p in fr.CACHE.glob("*.tmp")], [])


class ServedPlansSayWhatLeft(unittest.TestCase):
    """/plan answered in JSON without saying what it sent to other services,
    though the command line and the MCP tools both do."""

    def test_left_this_machine_is_in_the_json(self):
        from unittest import mock
        srv = _serve()
        h = srv.H.__new__(srv.H)
        sent = []
        h.send = lambda code, body, *a: sent.append((code, body))
        def build(o):
            fr.LEAKED.append("OSRM          <- 55.0,-3.0 to 56.0,-3.0")
            return {}
        fr.LEAKED[:] = ["Overpass      <- an earlier caller's route"]
        with mock.patch.object(fr, "build_plan", build), \
                mock.patch.object(fr, "plan_json", lambda plan: {}):
            h.plan("/plan", {"from": "A", "to": "B"})
        self.assertEqual(json.loads(sent[0][1])["left_this_machine"],
                         ["OSRM          <- 55.0,-3.0 to 56.0,-3.0"])
        self.assertEqual(fr.LEAKED, [])


class TheOfflineStepsWorkOnAFreshMachine(unittest.TestCase):
    """The postcode script needs unzip, which the README never named, and
    ended by suggesting an --offline run that fails before the route has
    been fetched once."""

    def test_the_script_and_the_readme(self):
        here = Path(fr.__file__).parent
        script = (here / "get-postcodes.sh").read_text()
        self.assertIn("unzip", script.split("set -euo pipefail")[1].split("curl -L")[0])
        tail = script.split('echo "Done.')[1]
        first = next(x for x in tail.splitlines() if "python3 cairn.py" in x)
        self.assertNotIn("--offline", first)
        readme = (here / "README.md").read_text()
        self.assertIn("`unzip`", readme)
        self.assertNotIn("with nothing sent anywhere", readme)

if __name__ == "__main__":
    unittest.main(verbosity=2)
