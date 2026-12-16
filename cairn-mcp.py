#!/usr/bin/env python3
"""Cairn as an MCP server, so an agent can ask it a question directly.

JSON-RPC 2.0 over stdio, hand-rolled on the standard library, because Cairn
has no dependencies and this should not be the thing that gives it one.

    python3 cairn-mcp.py

Point a client at it:

    {"mcpServers": {"cairn": {
       "command": "python3", "args": ["/path/to/cairn/cairn-mcp.py"]}}}

Pass --gh and --osrm through to route on your own machine:

    {"command": "python3",
     "args": ["/path/to/cairn-mcp.py", "--gh", "http://localhost:8989"]}

stdout carries the protocol and nothing else. Everything human goes to
stderr. A stray print to stdout corrupts the stream and the client sees a
parse error with no explanation, so Cairn's own logging already writes to
stderr and must keep doing so.

Standing alone like this means Cairn works as a CLI, as an MCP server, and
as an upstream attached to a gateway, without requiring any of the three.
"""
#
#  Cairn. Copyright (C) 2026 Erika Burnett.
#
#  This program is free software: you can redistribute it and/or modify it
#  under the terms of the GNU Affero General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or (at
#  your option) any later version. See https://www.gnu.org/licenses/
#

import argparse, json, re, sys, traceback
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import cairn as c

PROTOCOL = "2025-06-18"
NAME, VERSION = "cairn", c.__version__

JOURNEY = {
    "type": "object",
    "properties": {
        "origin": {"type": "string", "description":
                   "Where the journey starts. A place name, a UK postcode, "
                   "or 'lat,lon'. Coordinates reveal nothing to a geocoder."},
        "destination": {"type": "string", "description": "Same forms as origin."},
        "tank_litres": {"type": "number", "default": 55, "description":
                        "Tank size in litres, whatever units is set to. With "
                        "units 'us' it is converted to US gallons for you."},
        "mpg": {"type": "number", "default": 42, "description":
                "Fuel consumption. UK gallons unless units is 'us'."},
        "fuel_percent": {"type": "number", "default": 50, "description":
                         "How full the tank is now, 0 to 100."},
        "reserve_percent": {"type": "number", "default": 10, "description":
                            "Percent of the tank the driver wants left on arrival."},
        "depart": {"type": "string", "description":
                   "ISO 8601 departure time. Defaults to now, in the time "
                   "zone where the journey starts. Opening hours are checked "
                   "against predicted arrival, so this changes the answer."},
        "units": {"type": "string", "enum": ["uk", "us"], "default": "uk"},
        "escapes": {"type": "integer", "default": 0, "description":
                    "Work out the way round a closure at this many points "
                    "along the route, before departure. Needs a local "
                    "routing engine. 0 disables it."},
        "offline": {"type": "boolean", "default": False, "description":
                    "Refuse any call that would reveal the journey to a third "
                    "party. Needs cached or local geocoding and routing. "
                    "Whole national closure feeds, and a fuel register with "
                    "no copy on this machine, are still fetched, as they say "
                    "nothing about the journey."},
    },
    "required": ["origin", "destination"],
}

TOOLS = [
    {"name": "plan_journey",
     "description":
        "Answer three questions about a drive: will the tank reach the "
        "destination, will a filling station be open at the predicted "
        "arrival time, and which way round if a road is shut. Returns "
        "distance, time, range, every reachable forecourt with its opening "
        "state and prices, live closures on the roads used, and any "
        "diversion. Covers the UK, Norway and 14 EU member states for "
        "closures. Forecourts come from five national fuel registers, and "
        "from OpenStreetMap wherever no register covers the road, Ireland "
        "included.",
     "inputSchema": JOURNEY},

    {"name": "road_closures",
     "description":
        "Live closures and incidents on specific numbered roads, from 19 "
        "national road authorities. Cheap and fast; use this when the "
        "question is only about the roads and not about fuel. Give a "
        "position too, because road numbers repeat across countries and an "
        "Austrian A9 is not a Scottish one.",
     "inputSchema": {
        "type": "object",
        "properties": {
            "roads": {"type": "array", "items": {"type": "string"},
                      "description": "Road numbers, for example ['A9','M80']."},
            "near": {"type": "string", "description":
                     "'lat,lon' to limit the answer to the countries covering "
                     "that point. Without it, results are tagged by country "
                     "and may include the same number elsewhere."},
        },
        "required": ["roads"]}},

    {"name": "forecourts_near",
     "description":
        "Filling stations near a point, with statutory opening hours, "
        "whether each is open at a given time, prices per grade, and "
        "amenities. Opening hours come from a national register where one "
        "exists and from OpenStreetMap otherwise, and the source is stated "
        "per station.",
     "inputSchema": {
        "type": "object",
        "properties": {
            "at": {"type": "string", "description": "'lat,lon'."},
            "when": {"type": "string", "description":
                     "ISO 8601. Defaults to now in that location's time zone."},
            "radius_miles": {"type": "number", "default": 5},
            "limit": {"type": "integer", "default": 12},
            "offline": {"type": "boolean", "default": False, "description":
                        "Nothing that gives the point away is sent anywhere. "
                        "A national fuel register with no copy on this "
                        "machine is still downloaded whole."},
        },
        "required": ["at"]}},
]

ARGS = None


# ----------------------------------------------------------------- input checks

# A client is supposed to validate arguments against the advertised schema.
# Trusting that on this tool is the wrong call: the question it answers is
# "will I make it", and mpg=420 from a typo returns makes_it=true to somebody
# who will run dry. Nonsense is refused with a sentence saying what is wrong.
# The journey limits are the planner's own, so the two cannot drift apart.
RANGES = {
    "tank_litres": c.Opts.LIMITS["tank"], "mpg": c.Opts.LIMITS["mpg"],
    "fuel_percent": c.Opts.LIMITS["fuel"], "reserve_percent": c.Opts.LIMITS["reserve"],
    "escapes": c.Opts.LIMITS["escapes"], "radius_miles": (0.1, 200),
    "limit": (1, 200),
}


def need(args, *names):
    missing = [n for n in names if args.get(n) in (None, "")]
    if missing:
        raise ValueError(f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} required")


def number(args, name, default):
    v = args.get(name, default)
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number, got {v!r}")
    lo, hi = RANGES[name]
    if not (lo <= v <= hi):
        raise ValueError(f"{name} must be between {lo} and {hi}, got {v:g}")
    return v


def point(s, name="at"):
    try:
        lat, lon = [float(x) for x in str(s).split(",")]
    except ValueError:
        raise ValueError(f"{name} must be 'lat,lon', got {s!r}")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"{name} is not a real position: {lat}, {lon}")
    return lat, lon


def when_from(args, name="when"):
    raw = args.get(name)
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"{name} must be an ISO 8601 time such as "
                         f"2026-10-19T07:00, got {raw!r}")


# ----------------------------------------------------------------- tools

def t_plan_journey(a):
    need(a, "origin", "destination")
    if a.get("units") not in (None, "uk", "us"):
        raise ValueError("units must be 'uk' or 'us'")
    when_from(a, "depart")                       # validated here, parsed by Cairn
    # The planner takes the tank in whatever unit `units` names, and this
    # field is always litres, so with units 'us' it is converted here.
    tank = number(a, "tank_litres", 55)
    if (a.get("units") or "uk") == "us":
        tank = tank / c.LITRES_PER_GALLON["us"]
    o = c.Opts(str(a["origin"]), str(a["destination"]),
               tank=tank, mpg=number(a, "mpg", 42),
               fuel=number(a, "fuel_percent", 50),
               reserve=number(a, "reserve_percent", 10),
               depart=a.get("depart"), units=a.get("units") or "uk",
               offline=bool(a.get("offline")), gh=ARGS.gh,
               escapes=int(number(a, "escapes", 0)))
    return c.plan_json(c.build_plan(o))


def t_road_closures(a):
    given = a.get("roads") or []
    # "A9,M80" typed as one string would otherwise be read letter by letter.
    if isinstance(given, str):
        given = re.split(r"[\s,;]+", given)
    if not isinstance(given, list):
        raise ValueError("roads must be a list of road numbers, for example ['A9','M80']")
    roads = {str(r).strip().upper() for r in given if str(r).strip()}
    if not roads:
        raise ValueError("give at least one road number")
    near = a.get("near")
    at = point(near, "near") if near else None

    found, problems, asked = [], [], 0
    for pr in c.PROVIDERS:
        if at and not c._inside(pr["box"], *at):
            continue
        nb = pr.get("not_box")
        if at and nb and c._inside(nb, *at):
            continue
        if pr.get("per_road") and not at:
            # Asked road by road, so it is sent the road numbers. Without a
            # position that would send them to every such feed in Europe.
            problems.append(f"{pr['name']} answers road by road and was not asked, "
                            f"as no position inside it was given.")
            continue
        asked += 1
        if pr.get("per_road"):
            c.LEAKED.append(f"{pr['name']:<13} <- roads {', '.join(sorted(roads))}")
            got, issues = c.run_provider(pr, roads)
        else:
            got, issues = c.run_provider(pr)
        problems += issues
        for i in got or []:
            if i["roads"] & roads:
                found.append({"country": pr["name"], "type": i["type"],
                              "title": i["title"], "roads": sorted(i["roads"]),
                              "direction": i["direction"], "since": i["start"],
                              "rank": i["rank"], "desc": i["desc"][:300]})
    found.sort(key=lambda i: i["rank"])
    if at and not asked:
        # Nothing watches this spot, so an empty list here means not known,
        # never clear.
        problems.append("No closure source covers this position, so nothing "
                        "here can say whether these roads are clear.")
    return {"asked": sorted(roads), "near": near,
            "scoped_to_point": bool(at),
            "count": len(found), "closures": found[:40],
            "warnings": problems or None,
            "note": None if at else
                    "No position given, so road numbers may match the same "
                    "number in another country. Each item is tagged.",
            "checked_at": datetime.now().astimezone().isoformat(timespec="seconds")}


def t_forecourts_near(a):
    need(a, "at")
    lat, lon = point(a["at"])
    # "Now" is now where the forecourts are, and a time typed without an offset
    # is read the same way. The laptop's own clock answers neither.
    when_from(a)                                  # a bad time is refused with a sentence
    tz = c.zone_for(lat, lon)
    when = c.parse_depart(a["when"], tz) if a.get("when") else c.local_now(tz)
    radius = number(a, "radius_miles", 5)
    limit = int(number(a, "limit", 12))
    offline = bool(a.get("offline"))

    # Same path build_plan uses: every national register whose box contains
    # the point, falling back to OpenStreetMap where none does. A point in
    # Spain gets the Spanish register, not a British one and not a guess.
    here = [(lat, lon)]
    stations, notes = [], []
    for reg in c.FUEL_REGISTERS:
        if not c._inside(reg["box"], lat, lon):
            continue
        try:
            rows, stale = c.load_register(reg, offline=offline)
            if stale:
                notes.append(stale)
            rows = c._near(rows, here, corridor_miles=radius)
            if rows and reg.get("enrich"):
                rows = reg["enrich"](rows, offline=offline)
            stations += rows
        except Exception as e:
            notes.append(f"{reg['name']} unavailable: {str(e)[:60]}")
    # A register's box is a rectangle, so the British one takes in Donegal
    # and the French one Jersey. When no register forecourt is within half
    # the radius, the point is taken as outside the register's real cover
    # and OpenStreetMap is asked as well.
    near = max(2.0, radius / 2)
    if not any(c.haversine_miles((lat, lon), (s["lat"], s["lon"])) <= near
               for s in stations):
        try:
            found = c.fuel_near_route(here, radius_m=int(radius * 1609),
                                      offline=offline)
            stations += [s for s in found if not any(
                c.haversine_miles((s["lat"], s["lon"]), (t["lat"], t["lon"])) < 0.1
                for t in stations)]
        except Exception as e:
            notes.append(f"OpenStreetMap unavailable: {str(e)[:80]}")
    hol = (c.bank_holidays(offline=offline, around=when.date())
           if any(c.country_of(s) == "uk" for s in stations) else {})
    out = []
    for s in stations:
        d = c.haversine_miles((lat, lon), (s["lat"], s["lon"]))
        if d > radius:
            continue
        local = c.shift_between(when, tz, c.zone_for_station(s, tz))
        s = c.station_at(s, local)
        is_open, shuts, bh, bh_known = c.station_status(s, local, hol)
        out.append({"name": s["name"], "lat": s["lat"], "lon": s["lon"],
                    "miles_away": round(d, 2), "open": is_open, "shuts": shuts,
                    "bank_holiday": bh, "holiday_hours_published": bh_known,
                    "temporarily_closed": bool(s.get("temp_closed")),
                    "sold_out": s.get("sold_out") or [],
                    "prices": s.get("prices") or {},
                    "phone": s.get("phone", ""), "toilets": s.get("toilets"),
                    "motorway_services": bool(s.get("motorway")),
                    "hours_source": s.get("source", "openstreetmap")})
    out.sort(key=lambda s: s["miles_away"])
    return {"at": [lat, lon], "when": when.isoformat(timespec="minutes"),
            "radius_miles": radius, "count": len(out), "forecourts": out[:limit],
            "warnings": notes or None,
            "note": "open is true, false, or null meaning nobody published hours."}


HANDLERS = {"plan_journey": t_plan_journey,
            "road_closures": t_road_closures,
            "forecourts_near": t_forecourts_near}


# ----------------------------------------------------------------- protocol

def reply(msg_id, result=None, error=None):
    m = {"jsonrpc": "2.0", "id": msg_id}
    m["error" if error else "result"] = error or result
    sys.stdout.write(json.dumps(m) + "\n")
    sys.stdout.flush()


def failed(mid, text):
    """A tool's error, with what left the machine before it stopped: a call
    that fails halfway may already have sent the place to a geocoder."""
    if c.LEAKED:
        text += "\n\nLeft this machine before it stopped:\n" + "\n".join(c.LEAKED)
    return reply(mid, {"content": [{"type": "text", "text": text}], "isError": True})


def handle(msg):
    if not isinstance(msg, dict):
        return reply(None, error={"code": -32600, "message": "invalid request"})
    mid, method = msg.get("id"), msg.get("method")
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        return reply(mid, error={"code": -32602, "message": "params must be an object"})

    if method == "initialize":
        return reply(mid, {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": NAME, "version": VERSION},
            "instructions":
                "Cairn answers whether a drive is possible on the fuel in the "
                "tank, whether the filling station will be open on arrival, "
                "and the way round a closure. Prefer road_closures when the "
                "question is only about roads; plan_journey does far more "
                "work. Give coordinates as 'lat,lon' when you have them, "
                "because a place name is sent to a geocoder and a postcode "
                "to a postcode service, and both reveal where somebody is "
                "going. Every answer reports what left the machine."})

    if method in ("notifications/initialized", "notifications/cancelled"):
        return                                        # notifications get no reply

    if method == "ping":
        return reply(mid, {})

    if method == "tools/list":
        return reply(mid, {"tools": TOOLS})

    if method == "tools/call":
        name = params.get("name")
        fn = HANDLERS.get(name)
        if not fn:
            return reply(mid, error={"code": -32602, "message": f"no tool named {name}"})
        # Each answer reports what that one call sent off the machine, so
        # the record starts empty and is emptied again afterwards. Without
        # this the list grows for as long as the server runs.
        del c.LEAKED[:]
        try:
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                raise ValueError("arguments must be an object")
            result = fn(args)
            # An agent acting for somebody deserves to know what the answer
            # cost them in privacy, in the same payload as the answer.
            result["left_this_machine"] = list(c.LEAKED)
            text = json.dumps(result, indent=1, default=str)
            return reply(mid, {"content": [{"type": "text", "text": text}],
                               "isError": False})
        except SystemExit as e:
            # Cairn exits on a bad postcode or an offline refusal. That is an
            # answer, so it returns as one instead of killing the server.
            return failed(mid, str(e))
        except ValueError as e:
            # Raised deliberately by the input checks above. The message is
            # already written for a reader, so the exception name is noise.
            return failed(mid, str(e))
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return failed(mid, f"{type(e).__name__}: {e}")
        finally:
            del c.LEAKED[:]

    if mid is not None:
        reply(mid, error={"code": -32601, "message": f"unknown method {method}"})


def main():
    global ARGS
    p = argparse.ArgumentParser(description="Cairn as an MCP server")
    p.add_argument("--gh", default=None,
                   help="GraphHopper on this machine, for routing and escapes")
    p.add_argument("--osrm", default=None, help="OSRM on this machine")
    ARGS = p.parse_args()
    if ARGS.osrm:
        c.OSRM_BASE = ARGS.osrm.rstrip("/")
    if ARGS.gh:
        c.GH_BASE = ARGS.gh.rstrip("/")

    print(f"{NAME} {VERSION} on stdio. "
          f"{len(c.PROVIDERS)} closure sources, {len(c.FUEL_REGISTERS)} fuel registers. "
          f"routing: {ARGS.gh or c.OSRM_BASE}", file=sys.stderr)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply(None, error={"code": -32700, "message": "parse error"})
            continue
        try:
            handle(msg)
        except Exception:
            traceback.print_exc(file=sys.stderr)
            if isinstance(msg, dict) and msg.get("id") is not None:
                reply(msg["id"], error={"code": -32603, "message": "internal error"})


if __name__ == "__main__":
    main()
