#!/usr/bin/env python3
"""Cairn serve: the bit that lives on a box at home.

Runs on a machine you own. Polls the closure feeds on your own wifi, keeps
its copies of the fuel registers fresh on disk, and answers your phone over
your own VPN.
No cloud, no subscription, nobody in the middle.

Standard library only. No pip install. Python 3.9 or later.

    python3 cairn-serve.py                  # localhost only
    python3 cairn-serve.py --bind 0.0.0.0   # reachable over your VPN

Endpoints:
    /                  status page, readable on a phone
    /live?roads=A9,A82&near=56.8,-3.9
                       the car endpoint. Plain text, a few hundred bytes.
                       near= is where you are, and without it an Austrian
                       A9 answers a Scottish one.
    /plan?from=..&to=..&fuel=60     full plan as JSON
    /plan.html?from=..&to=..        the offline handout
    /health            JSON, for checking it's alive
"""
#
#  Cairn. Copyright (C) 2026 Erika Burnett.
#
#  This program is free software: you can redistribute it and/or modify it
#  under the terms of the GNU Affero General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or (at your
#  option) any later version.
#
#  This program is distributed in the hope that it will be useful, but
#  WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY
#  or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public
#  License for more details: https://www.gnu.org/licenses/
#

import argparse, json, sys, threading, time, traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import cairn as fr

REGISTERS = None          # set by --registers
STALE_AFTER_SECONDS = 30 * 60     # closures older than this are marked stale

STATE = {
    "closures": [],
    # name -> {"items": [...], "at": when they were fetched, "error": str or None}
    "by_source": {},
    "closures_at": None,
    "closures_error": None,
    "fuel_count": 0,
    "fuel_by_register": {},
    "fuel_at": None,
    "started": datetime.now(),
    "polls": 0,
    "serves": 0,
}
LOCK = threading.Lock()
# build_plan keeps module-level records (what left the machine, which copies
# were stale), so two plans at once would mix them up. One at a time.
PLAN_LOCK = threading.Lock()
GH_URL = None


# ----------------------------------------------------------------- poller

def poll_closures():
    """Ask every closure source once. Each keeps its own last good answer:
    a source that fails, or comes back empty when it normally has plenty,
    keeps what it said before, with the time it said it, and is marked as
    down. Replacing everything with whatever answered would turn one
    failed feed into "clear" on every road it covers."""
    now = datetime.now()
    problems, fresh = [], {}
    for pr in fr.PROVIDERS:
        if pr.get("per_road"):
            continue          # asks per road number, so it needs a route first
        got, issues = fr.run_provider(pr)
        problems += issues
        down = got is None or (not got and bool(issues))
        fresh[pr["name"]] = (None if down else list(got), "; ".join(issues) or None)
    with LOCK:
        by = STATE["by_source"]
        for name, (items, err) in fresh.items():
            old = by.get(name)
            if items is None:
                by[name] = {"items": old["items"] if old else [],
                            "at": old["at"] if old else None,
                            "error": err or "did not answer"}
            elif err:
                # An answer that came with a problem, a page cut short or far
                # fewer closures than usual, is not trusted to mean the rest
                # have reopened. What it did say is added to the last good
                # copy, and the source is shown as incomplete.
                seen = {_key(c) for c in items}
                kept = [c for c in (old["items"] if old else []) if _key(c) not in seen]
                by[name] = {"items": items + kept, "at": now, "error": err,
                            "partial": True, "since": old["at"] if old else None}
            else:
                by[name] = {"items": items, "at": now, "error": None}
        STATE["closures"] = [c for v in by.values() for c in v["items"]]
        STATE["closures_at"] = now
        STATE["closures_error"] = "; ".join(problems) or None
        STATE["polls"] += 1


def _key(c):
    """The same closure from two polls."""
    return (c.get("title"), c.get("type"), tuple(sorted(c.get("roads") or ())))


def poll_fuel(registers=None):
    """Refresh the copy on disk of each statutory fuel register.

    One register being down says nothing about the others, so each is
    counted on its own and a failure names the country.
    """
    counts, total = {}, 0
    for reg in fr.FUEL_REGISTERS:
        if registers and reg["key"] not in registers:
            continue
        try:
            rows = reg["load"]()
            counts[reg["key"]] = len(rows)
            total += len(rows)
        except Exception as e:
            counts[reg["key"]] = 0
            print(f"  {reg['name']} refresh failed: {e}", file=sys.stderr)
    with LOCK:
        STATE["fuel_count"] = total
        STATE["fuel_by_register"] = counts
        STATE["fuel_at"] = datetime.now()


def poller(closure_mins, fuel_hours):
    """Poll on a timer. main() has just done the first round of both, so
    this waits before its first."""
    last_fuel = time.time()
    while True:
        time.sleep(closure_mins * 60)
        try:
            poll_closures()
            if time.time() - last_fuel > fuel_hours * 3600:
                poll_fuel(REGISTERS)
                last_fuel = time.time()
        except Exception:
            traceback.print_exc()


# ----------------------------------------------------------------- handler

class H(BaseHTTPRequestHandler):
    server_version = f"cairn/{fr.__version__}"

    def log_message(self, fmt, *a):
        pass  # the default logger is noisy and leaks query strings

    def send(self, code, body, ctype="text/plain; charset=utf-8"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        with LOCK:
            STATE["serves"] += 1
        try:
            if u.path == "/":
                self.send(200, self.status_page(), "text/html; charset=utf-8")
            elif u.path == "/health":
                self.send(200, json.dumps(self.health(), indent=2), "application/json")
            elif u.path == "/live":
                self.send(200, self.live(q))
            elif u.path in ("/plan", "/plan.html"):
                self.plan(u.path, q)
            else:
                self.send(404, "no such endpoint. try / for the list.\n")
        except SystemExit as e:
            self.send(400, f"{e}\n")
        except Exception:
            # The detail goes to the server's own log, not to whoever asked.
            traceback.print_exc()
            self.send(500, "something went wrong on the server. Its log has the detail.\n")

    # ---- /live : the one that matters in a moving car

    def live(self, q):
        """Deliberately tiny. Plain text, no JSON, no markup.

        On one bar in the Highlands every byte is a second of waiting,
        so this returns a few hundred bytes and nothing else.
        """
        with LOCK:
            closures, at = list(STATE["closures"]), STATE["closures_at"]
            sources = {n: dict(v) for n, v in STATE["by_source"].items()}
        wanted = {r.strip().upper() for r in q.get("roads", "").split(",") if r.strip()}
        hits = [c for c in closures if (c["roads"] & wanted)] if wanted else closures

        # A9 is a road in Scotland and a motorway in Austria, and asking
        # for A9 got both: a Pyhrn Autobahn ramp closure handed to somebody
        # driving past Blair Atholl. With no route to match against, the
        # only thing this endpoint knows is where the car says it is.
        near = q.get("near", "")
        keep = {pr["name"] for pr in fr.PROVIDERS}
        if near:
            try:
                la, lo = (float(x) for x in near.split(",")[:2])
                keep = {pr["name"] for pr in fr.PROVIDERS
                        if fr._inside(pr["box"], la, lo)
                        and not (pr.get("not_box") and fr._inside(pr["not_box"], la, lo))}
                hits = [c for c in hits if c["source"] in keep]
            except (ValueError, TypeError):
                pass
        hits.sort(key=lambda c: c["rank"])

        if at is None:
            return "not polled yet\n"
        stale = (datetime.now() - at).total_seconds() > STALE_AFTER_SECONDS
        lines = [f"{at:%H:%M} {'(stale)' if stale else ''}".strip()]
        if near and not keep:
            # Nothing here watches this spot, so nothing here can call it clear.
            return "\n".join(lines + ["no closure source covers this position"]) + "\n"
        # A source that did not answer this time is named, with the time of
        # the copy still in use, so a quiet feed never reads as a clear road.
        # So is one this server never asks, such as a feed that answers road
        # by road and so needs a route first: its silence is not a clear road.
        per_road = {pr["name"] for pr in fr.PROVIDERS if pr.get("per_road")}
        gaps = []
        for n in sorted(keep):
            v = sources.get(n)
            if n in per_road:
                gaps.append(f"! {n[:16]} not checked here")
            elif v is None:
                gaps.append(f"! {n[:16]} not checked yet")
            elif v.get("partial"):
                gaps.append(f"! {n[:16]} incomplete" +
                            (f", {v['since']:%H:%M} copy kept" if v.get("since") else ""))
            elif v.get("error"):
                gaps.append(f"! {n[:16]} down, " +
                            (f"using {v['at']:%H:%M} copy" if v["at"] else "not checked"))
        lines += gaps[:3]
        if len(gaps) > 3:
            lines.append(f"! and {len(gaps) - 3} more not fully checked")
        if not hits:
            roads = f" on {','.join(sorted(wanted))}" if wanted else ""
            lines.append(f"nothing known{roads}, but not every source answered"
                         if gaps else f"clear{roads}")
        if wanted and not near:
            # Say whose A9 each one is, since nothing here can tell.
            lines.append("no position given, so every country's roads match")
        for c in hits[:10]:
            road = ",".join(sorted(c["roads"])) or "?"
            who = "" if near else f" [{c['source'][:11]}]"
            lines.append(f"{c['type'][:9].upper():9} {road:9}{who} {c['title'][:34]}")
            if c["rank"] <= 1 and c["desc"]:
                lines.append(f"          {c['desc'][:60]}")
        return "\n".join(lines) + "\n"

    # ---- /plan and /plan.html

    def plan(self, path, q):
        if not q.get("from") or not q.get("to"):
            self.send(400, "need from= and to=\n")
            return
        try:
            o = fr.Opts(q["from"], q["to"],
                        tank=q.get("tank", 55), mpg=q.get("mpg", 42),
                        fuel=q.get("fuel", 50), reserve=q.get("reserve", 10),
                        depart=q.get("depart"), detour=q.get("detour", 0),
                        units=q.get("units", "uk"),
                        offline=str(q.get("offline", "")).lower() in ("1", "true", "yes", "on"),
                        # each escape point is a routing query on this box
                        escapes=max(0, min(int(q.get("escapes", 0)), 20)))
            if o.depart:
                fr.parse_depart(o.depart, None)
        except (ValueError, OverflowError) as e:
            said = str(e) if " must be " in str(e) else \
                "a number or the depart time could not be read"
            self.send(400, said + "\n")
            return
        # The routing engine is the operator's choice alone. Taking gh= from
        # the query string would let any caller point this box at any address
        # on the network and read part of the reply.
        o.gh = GH_URL
        with PLAN_LOCK:
            fr.LEAKED.clear()       # this plan's own record, and nobody else's
            try:
                plan = fr.build_plan(o)
                if path == "/plan":
                    out = fr.plan_json(plan)
                    # What this plan sent to other services, as the command
                    # line and the MCP tools say it.
                    out["left_this_machine"] = list(fr.LEAKED)
                    body = json.dumps(out, indent=1)
                else:
                    # Rendered in memory rather than through a temporary file.
                    body = fr.render_plan(plan)
            finally:
                # A long-running server would otherwise keep every destination
                # anybody asked about, in memory, for as long as it ran.
                fr.LEAKED.clear()
        self.send(200, body, "application/json" if path == "/plan"
                  else "text/html; charset=utf-8")

    # ---- status

    def health(self):
        with LOCK:
            s = dict(STATE)
        up = (datetime.now() - s["started"]).total_seconds()
        return {"ok": True, "uptime_seconds": int(up), "polls": s["polls"],
                "requests_served": s["serves"],
                "closures_known": len(s["closures"]),
                "closures_updated": s["closures_at"].isoformat(timespec="seconds") if s["closures_at"] else None,
                "closures_error": s["closures_error"],
                "fuel_stations": s["fuel_count"],
                "fuel_by_register": s["fuel_by_register"],
                "fuel_updated": s["fuel_at"].isoformat(timespec="seconds") if s["fuel_at"] else None,
                "rerouting": bool(GH_URL),
                "providers": [p["name"] for p in fr.PROVIDERS],
                "provider_health": fr.provider_health()}

    def status_page(self):
        h = self.health()
        with LOCK:
            closures = sorted(STATE["closures"], key=lambda c: c["rank"])[:25]
        rows = "".join(
            f"<tr><td class='t{int(c['rank'])}'>{fr.esc(c['type'][:14])}</td>"
            f"<td><b>{fr.esc(','.join(sorted(c['roads'])) or '?')}</b></td>"
            f"<td>{fr.esc(c['title'][:52])}</td></tr>" for c in closures) or \
            "<tr><td colspan=3>nothing reported</td></tr>"
        return f"""<!doctype html><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Cairn</title>
<style>body{{background:#101418;color:#eef2f5;font:16px/1.5 system-ui,sans-serif;margin:0;padding:18px}}
h1{{font-size:20px;margin:0 0 4px}} .m{{color:#9aa7b2;font-size:14px;margin-bottom:18px}}
table{{border-collapse:collapse;width:100%;font-size:14px}} td{{padding:7px 8px;border-bottom:1px solid #222b33;vertical-align:top}}
.t0{{color:#ff8080;font-weight:700}} .t1{{color:#ffc266}} .t2{{color:#ffe08a}} .t3,.t4{{color:#9aa7b2}}
code{{background:#192027;padding:2px 6px;border-radius:4px;font-size:13px}}
.e{{margin-top:20px;color:#9aa7b2;font-size:14px;line-height:2}}
.hw{{background:#3a1f1f;border-left:5px solid #ff8080;padding:10px 12px;border-radius:6px;
margin:8px 0;font-size:14px;color:#ffd0d0}}</style>
<h1>Cairn</h1>
<div class=m>up {h['uptime_seconds'] // 3600}h {(h['uptime_seconds'] % 3600) // 60}m &middot;
{h['closures_known']} closures known &middot; {h['fuel_stations']} forecourts loaded &middot;
{h['polls']} polls &middot; {h['requests_served']} requests<br>
closures updated {h['closures_updated'] or 'never'}
{'<br><b style=color:#ff8080>' + fr.esc(h['closures_error']) + '</b>' if h['closures_error'] else ''}</div>
{''.join(f"<div class=hw>{fr.esc(n)}: returning {int(v['last'])}, normally about {int(v['best'])}</div>" for n, v in (h.get('provider_health') or {}).items() if v.get('best', 0) >= 3 and (v.get('last') or 0) == 0)}
<table>{rows}</table>
<div class=e>
<code>/live?roads=A9,A82&amp;near=56.8,-3.9</code> plain text for the car<br>
<code>/plan?from=G1+1AB&amp;to=KW14+8AA&amp;fuel=60</code> JSON<br>
<code>/plan.html?from=...&amp;to=...&amp;escapes=8</code> the offline handout<br>
<code>/health</code> JSON
</div>"""


# ----------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="Cairn, served from a box you own")
    ap.add_argument("--port", type=int, default=8847)
    ap.add_argument("--bind", default="127.0.0.1",
                    help="127.0.0.1 is local only. Use 0.0.0.0 to reach it over your VPN.")
    ap.add_argument("--closure-mins", type=float, default=4, help="how often to poll closures")
    ap.add_argument("--fuel-hours", type=float, default=6, help="how often to refresh fuel data")
    ap.add_argument("--registers", default=None,
                    help="comma-separated fuel registers to refresh ("
                         + ",".join(r["key"] for r in fr.FUEL_REGISTERS)
                         + "). Default: all of them.")
    ap.add_argument("--osrm", default=None,
                    help="your local OSRM server, e.g. http://localhost:5000")
    ap.add_argument("--gh", default=None,
                    help="GraphHopper URL so served plans can reroute, e.g. http://localhost:8989")
    a = ap.parse_args()

    if a.osrm:
        fr.OSRM_BASE = a.osrm.rstrip("/")
    global GH_URL, REGISTERS
    GH_URL = a.gh
    REGISTERS = ({x.strip() for x in a.registers.split(",") if x.strip()}
                 if a.registers else None)
    # route() reads the module-level GH_BASE, so it is set here as well, or a
    # served plan would go to the public OSRM past a local GraphHopper.
    fr.GH_BASE = a.gh.rstrip("/") if a.gh else None

    print("Cairn serve")
    print(f"  listening   http://{a.bind}:{a.port}")
    print(f"  routing     {a.gh or fr.OSRM_BASE}")
    print(f"  providers   {', '.join(p['name'] for p in fr.PROVIDERS) or 'none registered'}")
    print(f"  polling     closures every {a.closure_mins:g} min, fuel every {a.fuel_hours:g} h")
    if a.bind == "0.0.0.0":
        print("\n  Bound to all interfaces. Put this behind a VPN such as Tailscale")
        print("  or WireGuard. Do not expose it to the open internet.")
    print("\n  Warming up...")

    poll_fuel(REGISTERS)
    poll_closures()
    with LOCK:
        print(f"  {STATE['fuel_count']} forecourts, {len(STATE['closures'])} live incidents")
        if STATE["closures_error"]:
            print(f"  note: {STATE['closures_error']}")

    threading.Thread(target=poller, args=(a.closure_mins, a.fuel_hours), daemon=True).start()
    srv = ThreadingHTTPServer((a.bind, a.port), H)
    print("\n  Ready. Ctrl-C to stop.\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  Stopped.")


if __name__ == "__main__":
    main()
