# Cairn

Will I make it, will it be open when I get there, and which way do I go if
the road is shut?

A cairn is a pile of stones on a hill path, left by somebody who walked it
before you. No power, no signal, no account. It is simply there when the
weather closes in and you cannot see the way.

Glasgow to Thurso, three-fifths of a tank:

```
====================================================================
  G1 1AB  to  KW14 8AA
====================================================================
  Distance        277 miles
  Driving time    5.7 hours
  Departing       Mon 21 Sep, 07:00  (London time)
  Arriving        Mon 21 Sep, 12:44

  In the tank     60% of 55 L
  Usable          27.5 L down to your 10% reserve
  That's          272 miles at 45 mpg (UK)

  VERDICT: you reach your reserve 5 miles before the end.
  You need fuel by mile 272.

  LIVE ON YOUR ROUTE  (1 on A8, A803, A9, B9154, M8, M80, M9)
--------------------------------------------------------------------
  [CLOSURE  ] A78 Dunlop Street to A8 Ratho Street
              on A8  |  Both Directions  |  since 3rd of August 2026, 5:51am
              The A78 Dunlop Street to A8 Ratho Street is currently closed in both...

  REACHABLE STOPS, furthest first (89 in reach)
--------------------------------------------------------------------
  [OPEN   ] mile   224  ETA 11:38  Brora Fuel Express Automat      £1.79/L E10    24 hours
  [OPEN   ] mile   223  ETA 11:38  Sutherland Arms Garage Ltd      £1.79/L E10    shuts 20:00
            toilets
  [OPEN   ] mile   208  ETA 11:18  Evelix Service Station          £1.80/L E10    shuts 20:00
  ...

  PLAN: fill at Brora Fuel Express Automat, mile 224, around 11:38.
        Ring ahead: +44 345 602 9528
        Cheaper: Mfg Morrisons Glasgow Auchinlea at mile 5, 8.8p/L less.
```

## The gap

The Motor Fuel Price (Open Data) Regulations 2025. Every forecourt in Great
Britain has been required since 2 February 2026 to register and publish:

```
forecourts.location.latitude            forecourts.fuel_price.E10
forecourts.location.longitude           forecourts.fuel_price.B7S
forecourts.opening_times.usual_days.monday.open_time
forecourts.opening_times.usual_days.monday.close_time
forecourts.opening_times.usual_days.monday.is_24_hours
forecourts.opening_times.bank_holiday.standard.open_time
forecourts.temporary_closure            forecourts.permanent_closure
forecourts.public_phone_number          forecourts.amenities.customer_toilets
```

8,138 forecourts when counted, Open Government Licence v3.0, free to anybody
who asks for them. Most apps built on this dataset read the prices and leave the opening
hours alone. Cairn reads the hours, offline, on hardware you own, alongside
live closures from 19 national sources.

Measured on one 110-mile stretch of the A9:

| Source | Stations found | With opening hours |
|---|---|---|
| OpenStreetMap | 13 | 3 |
| Fuel Finder | 14 | 14 |

## What it does

| | |
|---|---|
| Range | works out where the tank hits your reserve |
| Stops | every forecourt the tank can reach, open at your arrival time, with a stop before your reserve picked first. One that shuts within 20 minutes of your arrival is not counted as open |
| On the reserve | already below it, the plan is the nearest open stop the fuel left in the tank can reach |
| Closures | live, from 19 national sources, matched to the roads you use |
| Fuel data | five national registers: Britain, France, Spain, Portugal, Italy. 53,964 forecourts. OpenStreetMap fills any stretch of 12 miles or more that no register covers, such as Ireland |
| Bank holidays | UK bank holidays per nation, and the national holidays of Ireland, France, Spain, Italy and Portugal. A forecourt with no holiday hours of its own is not trusted to keep its usual closing time that day |
| Rerouting | locates a closure, blocks it, routes around it |
| Diversion | the extra miles feed back into the fuel plan |
| Offline | writes a page for your phone that needs no signal |
| Time | every clock is the clock where the driving happens, not this machine's |
| Privacy | reports what left the machine, and can refuse to leak |

## Install

Python 3.9 or later, for `zoneinfo`, and `curl`, which macOS and most Linux
systems already have. The postcode download also needs `unzip`. Cairn downloads through `curl` because some Python
builds fail a TLS handshake that curl completes. No Python packages to install.

```bash
git clone https://github.com/erikaburnett-ai/Cairn
cd Cairn
python3 cairn.py --from "Inverness" --to "Thurso" --tank 55 --mpg 42 --fuel 30
```

UK postcodes, offline forever, one download:

```bash
./get-postcodes.sh
```

## Usage

```bash
# departure time matters: hours are checked against your real arrival
python3 cairn.py --from "G1 1AB" --to "KW14 8AA" \
    --tank 55 --mpg 45 --fuel 60 --depart 2026-10-18T07:00

# Ireland has no fuel register, so the stops come from OpenStreetMap
python3 cairn.py --from "Dublin" --to "Letterkenny" \
    --tank 50 --mpg 48 --fuel 35

# route around live closures, on your own engine
# (Glasgow to Snowdonia needs the great-britain map, see Rerouting below)
python3 cairn.py --from "G1 1AB" --to "LL55 4NY" --fuel 85 \
    --gh http://localhost:8990

# a page for your phone
python3 cairn.py --from "G1 1AB" --to "KW14 8AA" --fuel 60 --out plan.html

# leak nothing
python3 cairn.py --from "G1 1AB" --to "KW14 8AA" --fuel 60 --offline --privacy
```

| Flag | |
|---|---|
| `--from` `--to` | place name, UK postcode, or `lat,lon` |
| `--tank` `--mpg` `--fuel` | tank size (litres, or US gallons with `--units us`), miles per gallon, percent remaining |
| `--reserve` | percent of the tank you want left on arrival, default 10 |
| `--depart` | when you leave, such as `2026-10-18T07:00`, in local time at the start |
| `--detour` | extra miles, when rerouting is unavailable. Counted before every stop, since where the diversion falls is not known |
| `--units` | `uk` (litres, UK gallons for mpg) or `us` (US gallons) |
| `--gh` | GraphHopper URL for live rerouting |
| `--escapes N` | work out the way round a closure at N points, before you leave |
| `--osrm` | your own OSRM server, such as `http://localhost:5000` |
| `--offline` | send nothing that would reveal the journey: no place names, coordinates or route. Whole national closure feeds, and a fuel register with no copy on this machine, are still fetched when there is a signal, as they say nothing about the journey |
| `--privacy` | report what left the machine |
| `--verify` | second-source every stop against OpenStreetMap |
| `--out` | write the offline page |
| `--json` | machine-readable |

## Before you go somewhere with no signal

`--offline` uses only what is already on this machine, so the work is done
at home, with a connection, before you leave.

1. Run `./get-postcodes.sh` once, so UK postcodes resolve on disk.
2. Run `./setup-local-routing.sh` for the region you are driving in, so
   routes and escapes are worked out on this machine.
3. Run the journey once with a signal, with the same `--from` and `--to`
   and with `--escapes` if you want them. That keeps the route, any place
   names, the fuel registers and the OpenStreetMap forecourts on disk. The
   forecourts are looked up even when the tank reaches without a stop, and
   the page lists them, in case plans change on the road.
4. Write the phone page with `--out plan.html` and put it on your phone.

After that, `--offline` plans the same journey with nothing about it sent
anywhere, and says when a copy it used is old. Live closures cannot be cached: with
no signal they are reported as not checked, never as clear.

## If the road ahead is shut

The plan answers "will this journey work". It does not answer the question
you have at eleven at night, on an unlit road, with a POLICE ROAD CLOSED sign
across it and no signal. Which way now.

`--escapes N` walks the route before you leave, pretends each of N points is
shut, works out the way round each one, and bakes the answers into the
offline page.

```bash
python3 cairn.py --from "Belfast" --to "Cork" --fuel 60 \
    --gh http://localhost:8991 --escapes 8 --out plan.html
```

```
If the road ahead is shut
  mile 174 on M8
  Come off at mile 159, rejoin at mile 189
  M7 -> R433 -> L5559
  +4 miles

  mile 206 on M8
  Come off at mile 191, rejoin at mile 221
  N24 -> R670 -> R665
  +9 miles
```

The page reads your phone's GPS, which works with no signal, and says which
marked point you are nearest to. No part of the page touches a network, so it
opens the same in Caithness as it does at home.

Two things took getting right. Blocking half a mile around a point lets a
parallel service road absorb it and the detour reads as nothing, so the block
is the length of a real closed section. And the diversion is routed from a
few miles before the closure to a few miles after, because routing origin to
destination around the point hands back a whole different journey when what
the driver wants is where to come off and where to rejoin. Irish and Highland
junctions can be fifteen miles apart, so the window widens until it finds one.

A point with no way round at any width is reported as exactly that. Being
told before you leave that a closure there leaves you nowhere to go is worth
more than any diversion.

Needs a GraphHopper on your own machine, because it is one routing query per
sample and nobody should aim that at a public server.

## Rerouting

Feeds say `M6 northbound between J37 and J38` and expect a human to know where
that is. Located in this order:

1. coordinates, when the feed gives them
2. junction numbers, against OSM `highway=motorway_junction` nodes near the route
3. other road numbers, triangulated against the route's own geometry
4. a place name, geocoded and snapped to the road

On one 450-mile run the length of Britain, 34 of 37 located.

Blocking uses a GraphHopper custom model. Priority zero inside a polygon
removes that ground from the graph:

```json
"priority": [{"if": "in_shut0", "multiply_by": "0"}],
"areas": {"type": "FeatureCollection", "features": [...]}
```

Needs a GraphHopper on your own machine. See `setup-local-routing.sh`.

```bash
./setup-local-routing.sh                  # Scotland, port 8989
./setup-local-routing.sh great-britain    # port 8990
./setup-local-routing.sh ireland          # port 8991, Ireland and NI
./setup-local-routing.sh england          # port 8992 (wales is 8993)
IMPORT_ONLY=1 ./setup-local-routing.sh ireland   # build the graph, do not serve
ENGINE=graphhopper ./setup-local-routing.sh ireland   # GraphHopper even where Docker is installed
```

The script picks OSRM where Docker is installed and GraphHopper otherwise.
OSRM always serves on port 5000, so give it to Cairn as `--osrm
http://localhost:5000`. Only GraphHopper can route around a closure. The maps
cover Great Britain and Ireland; a journey that leaves them needs a bigger map
from Geofabrik.

Each region gets its own port, config and graph folder, so two can be built
once and either served later. Great Britain is 2.2 GB of map and wants an 8 GB
heap. Ireland and Northern Ireland together are 400 MB and want 5 GB.

```
Dublin to Belfast, routed entirely on this machine
  102 miles, 1.7 h
  roads: A1, A12, B38, M1, M50, N1, R132
```

## Verifying a stop

```
PLAN: fill at Brora Fuel Express Automat, mile 57, around 13:02.
      Confirmed by two independent datasets.

CROSS-CHECK: 10 of 14 confirmed by OpenStreetMap as well. 10 place(s) OSM lists
are absent from the statutory register and may have closed: Bannerman, Edgemoor
Filling Station, Gleaner, Morrisons
```

Registration is a legal requirement. A forecourt OpenStreetMap lists that the
register does not has very likely shut.

## Privacy

```
LEFT THIS MACHINE THIS RUN:
  OSRM          <- 55.861,-4.244 to 58.595,-3.520
```

Run it again and the route comes from cache. With `--offline`:

```
NOTHING ABOUT THIS JOURNEY LEFT THIS MACHINE.
```

Fuel and closure data are plain downloads. These calls can reveal the
journey, and `--offline` refuses every one of them:

| Leak | Fix |
|---|---|
| Nominatim gets a place name | type a postcode or `lat,lon` |
| postcodes.io gets a postcode | `./get-postcodes.sh` |
| OSRM or a remote GraphHopper gets two coordinates | `./setup-local-routing.sh` |
| Overpass gets the route, for junction numbers and for stretches no fuel register covers | `--offline` uses what an earlier run kept, and goes without where nothing was kept |
| Portugal's DGEG gets the stations beside the route, for their hours | `--offline` uses only the hours already kept from earlier runs |

With a local GraphHopper the base route is computed there too, so `--offline`
works without Docker and without an admin password:

```
  Phone handout written to plan.html
--------------------------------------------------------------------
  NOTHING ABOUT THIS JOURNEY LEFT THIS MACHINE.
--------------------------------------------------------------------
```


### Your contact for the User-Agent

Nominatim and other public services ask automated clients to say who is behind
them. Cairn reads that from your machine and never from the repository. Either:

- set the `CAIRN_CONTACT` environment variable, for example
  `export CAIRN_CONTACT="you@example.com"`, or
- put it alone on the first line of a file called `.cairn-contact`, next to
  `cairn.py`. Git ignores that file.

Cairn sends `cairn/0.1.0 (+<repository link>; <your contact>)`. With nothing set
it sends the version and the repository link only, and prints a warning. Some
road authorities' sites turn away anything that does not look like a web
browser, so those few are sent a browser's identifier instead, with no contact
in it.

## As an MCP server

So an agent can ask Cairn a question directly, without being handed a shell.

```json
{"mcpServers": {"cairn": {
   "command": "python3",
   "args": ["/path/to/cairn/cairn-mcp.py", "--gh", "http://localhost:8989"]}}}
```

| Tool | |
|---|---|
| `plan_journey` | the full answer: range, stops with opening state, closures, diversions |
| `road_closures` | live closures on named roads. Takes `near` so an Austrian A9 is not a Scottish one |
| `forecourts_near` | stations at a point, with hours, prices and amenities |

`forecourts_near` takes `offline`, to use only copies already on this
machine. The tank is always given in litres; with `units` set to `us` Cairn
converts it.

JSON-RPC 2.0 over stdio, standard library, no Node and no SDK. Every answer
from every tool carries `left_this_machine`, listing what that one call sent
off the machine, so an agent acting for somebody can report what the answer
cost them in privacy. An error lists it too, since a call can fail after it
has asked a geocoder. With `near` inside Germany, `road_closures` asks the
German feed too, which is sent the road numbers; without `near` it says the
German feed was not asked. It also says so when no source covers `near`.

It also attaches as an upstream to an MCP gateway such as
[ToolFunnel](https://github.com/Rendeverance/toolfunnel), if you run many
tools behind one policy. Cairn does not need one.

## Serve mode

For a box at home. Polls on your own network, answers your phone over your own VPN.

```bash
python3 cairn-serve.py --bind 0.0.0.0 --gh http://localhost:8989
```

It listens on port 8847 unless you give `--port`. When a closure source
fails, `/live` keeps that source's last good answer, says how old it is,
and never reports a road as clear on the strength of a source that did not
answer. An answer that came back incomplete is added to the last good copy
rather than replacing it. A source the server cannot poll on its own, such as
the German feed, which is asked road by road, is named as not checked, and a
position no source covers gets "no closure source covers this position". The
JSON from `/plan` carries `left_this_machine`, as the command line and the MCP
tools do.

| Endpoint | |
|---|---|
| `/live?roads=A9,A82&near=56.8,-3.9` | 229 bytes of plain text. Loads on one bar. |
| `/plan?from=..&to=..&fuel=60` | JSON |
| `/plan.html?from=..&to=..` | the offline page |
| `/health` | uptime, poll times, per-provider health, rerouting state |

Put it behind Tailscale or WireGuard. Do not expose it to the open internet.

Every count in this file was read from the registers in a single pass on
18 October 2026. They change daily as forecourts join and leave, so the
figures drift. `python3 -c "import cairn; print(sum(len(r['load']()) for r
in cairn.FUEL_REGISTERS))"` gives today's.

## Bank holidays

Every registered forecourt publishes a separate bank holiday timetable. When
counted, 1,912 of 8,138 differed from the matching weekday, and at six on
Christmas morning 1,168 gave a different answer once it was read.

Three calendars, because the nations do not share one. Scotland keeps
2 January, the first Monday in August and St Andrew's Day. Northern Ireland
keeps St Patrick's Day and the Twelfth. The dates come from
`gov.uk/bank-holidays.json`, free and without a key. With `--offline`, or
when that download fails and nothing is cached, Cairn works the dates out
itself: the fixed days, Easter, the May and August Mondays, and the
substitute day when a holiday falls at a weekend. It says when it has done
that, because a one-off holiday, such as a coronation, cannot be worked out.
Which calendar a forecourt keeps comes from the country the register gives
for it, and from its coordinates where the register leaves that blank.
Northern Ireland is told from Donegal by an outline of the border, not a
box.

Forecourts outside the UK get their own country's national holidays:
Ireland, France, Spain, Italy and Portugal. Regional and local holidays are
not included.

The register writes `00:00` to `00:00` with no 24-hour flag for a day a
forecourt does not open, most often Sunday or the bank holiday. Cairn reads
that as shut. A forecourt that writes it for all seven days reads as hours
unknown, because a timetable like that says nothing about when it opens.

```
  St Andrew's Day. Holiday hours are used where a forecourt
  publishes them; where it does not, it reads as unknown.
  REACHABLE STOPS, furthest first (14 in reach)
--------------------------------------------------------------------
  [OPEN   ] mile    57  ETA 08:14  Brora Fuel Express Automat      £1.79/L E10    24 hours
            St Andrew's Day hours
  [SHUT   ] mile    35  ETA 07:45  Morangie Filling Station        £1.80/L E10    shut at 07:45
            St Andrew's Day hours
```

That second one reads OPEN on its weekday row.

## Sources

| Country | Source | Access |
|---|---|---|
| Scotland | Traffic Scotland | scraped |
| England | National Highways `trafficsearchapi` | their JSON, no key |
| Wales | Traffic Wales | scraped |
| Northern Ireland | TrafficwatchNI | scraped |
| Ireland | Transport Infrastructure Ireland | GraphQL behind their map |
| Germany | autobahn.de | per road, no key |
| France | Bison Futé | one file per event, no key. The 80 most recently changed are read, to keep a run quick |
| Belgium | Flemish traffic centre, textual page | Flanders only, no key |
| Austria | ASFINAG public RSS | no key |
| Luxembourg | CITA | DATEX II v3.6, CC0 |
| Slovenia | DARS | Atom feed, no key |
| Spain | DGT | DATEX II, no key |
| Croatia | HAK | their road status page, with their own diversions |
| Italy | Autostrade per l'Italia's own map files | no key, their network only |
| Netherlands | NDW | DATEX II, no key |
| Norway | the service behind vegvesen.no's own map | no key, undocumented |
| Denmark | Vejdirektoratet map layers | open bucket, no key |
| Sweden | the Skåne roadworks Denmark relays | roadworks only, southern tip only |
| Finland | Digitraffic | DATEX II, no key |

About 10,000 live incidents across 14 of the 27 EU member states, whose
people make up about 74% of the EU's, plus the four UK nations and Norway.
Cover inside some of the 14 is partial: Flanders only in Belgium, the
southern tip in Sweden and Autostrade's motorways in Italy. 4.2% carry a
type this tool cannot rank, and nearly all of those are the Dutch feed's
literal `other`.

### "Registration required" usually is not

Public directories list England, Scotland, Austria and Slovenia as needing an
account, and all four are wired up here without one, because the registration
attaches to the official DATEX II feed and not to the authority's own public
channels. Those are open. The same authority is often publishing the
same incidents on a web page, an RSS feed or the JSON behind their own map,
and those are open.

| Country | Official feed | What this uses instead |
|---|---|---|
| England | account | the JSON behind their traffic map |
| Scotland | account | the public incident page |
| Austria | `contentportal.asfinag.at`, account | `publiccontent.asfinag.at` RSS |
| Slovenia | account | the DARS B2B Atom feed |

Look for the public route before writing a country off.

This is not a preference. Several National Access Points will only register
a citizen or a company of their own member state, so a feed behind one of
those is treated as permanently unavailable, and a country is covered
through its public channels
or it is not covered. Every provider in the table above needs no account. That is a hard
requirement here.

Routing: OSRM or GraphHopper. Geocoding: Nominatim, postcodes.io, or the
postcode file from `get-postcodes.sh`.

### The fuel registers

Britain is not the only country that made publishing compulsory, and the
other four registers are just as open.

| Country | Register | Forecourts | Hours | Prices |
|---|---|---|---|---|
| United Kingdom | Fuel Finder (Motor Fuel Price (Open Data) Regulations 2025), read through [matthewgall's hourly archive](https://github.com/matthewgall/fuelfinder-archive) | 8,138 | per day, plus a bank holiday row | 6 grades |
| France | prix-carburants, Licence Ouverte | 9,805 | per day, plus a 24-hour card flag | 5 grades |
| Spain | MITECO, Real Decreto-ley 6/2000 | 11,422 | per day, lunch closings included | 11 grades |
| Portugal | DGEG | 3,118 | weekday, Saturday, Sunday and a holiday row | 3 grades |
| Italy | MIMIT, through a daily mirror | 21,481 | none published | 2 grades |

32,483 forecourts with hours published by law, and 21,481 more in Italy
with prices and no hours at all. Everywhere else still falls
back to OpenStreetMap. That knows where the stations are. Three times in
four it has no opening hours for them.

Two things the other registers teach that Britain's does not.

France publishes `automate-24-24`. The kiosk shuts at eight and the card
machine runs all night, so 5,592 of its 9,805 forecourts are usable at three
in the morning while their published staffed hours say closed. Reading the
staffed hours alone drives somebody past a working pump.

Spain publishes lunch. 1,165 distinct timetable strings, many of the form
`L-V: 08:00-14:00 y 16:00-21:00`, so a day can have two windows with a hole
in the middle, and Cairn reads both. Spanish day letters run L M X J V S D,
so X is Wednesday.

France also publishes closures and shortages: a forecourt shut for works
reads as shut until the date the register gives, one closed for good is
left out, and a fuel marked as run out loses its price. A forecourt with
every fuel run out reads as shut.

Portugal keeps its hours one call deeper than its prices. Asking for all
three thousand would be a lot of calls for one journey, so the hours are
fetched only for the stations that make the shortlist on your route, and
kept once they are.

France and Spain publish no public holiday row. Britain and Portugal do, and
this tool reads both, which for Portugal means working out Easter, since
three of its thirteen national days move with it. On a national holiday in
France, Spain, Italy or Ireland a forecourt's usual closing time is not
trusted, because nobody published whether it keeps it; a 24-hour forecourt
stays open. Municipal holidays are not
in the data: Lisbon shuts for St Anthony on 13 June and Porto for St John on
the 24th, and no register has a field for that. On 1 November in Spain you
are on your own.

Opening hours carry three states: open, shut, and nobody said. When counted,
602 French forecourts were marked closed on a Sunday by the register itself,
and Cairn reports those as shut, not as hours unknown.

When a register cannot be downloaded, Cairn uses its last good copy, however
old, and says how old it is. With no copy at all, that country's stops come
from OpenStreetMap, as for any stretch of 12 miles or more that no register
covers.

### Adding a country

Directive 2010/40/EU requires every EU member state to run a National Access
Point, and DATEX II is the reference format. One entry:

```python
{"name": "Somewhere", "box": (lat_min, lat_max, lon_min, lon_max),
 "match": "coords",
 "fn": lambda: p_datex2("Somewhere", "https://nap.example/datex2")},
```

`match` says how an incident ties to a route:

| value | meaning |
|---|---|
| `roads` | the feed gives road numbers |
| `coords` | the feed gives coordinates, matched within four miles |
| `all` | neither, so everything is shown and labelled unmatched |

DATEX II standardises the envelope and leaves location referencing open.
Finland publishes AlertC codes with no road number and no coordinates. Check a
feed's contents before assuming route matching will work.

Ireland's National Access Point carries journey times, traffic counts and
2014 collision data, with no incident publication at all, so the entry here
reads the GraphQL that sits behind Transport Infrastructure Ireland's own
public map. That is undocumented and can change without notice, and the
provider health check is what catches it when it does.

## What time is it there

A laptop in California planning a Lisbon run at 17:48 its own time would
check Portuguese opening hours against 17:48 and call every shut forecourt
open, when it is 01:48 in Portugal. So opening hours are judged where each
forecourt stands. The page's own "made at" stamp still comes from the
machine that wrote it.

- Departure, when you do not give one, is now where the car is.
- Arrival times count the clocks going back or forward on the way.
- Times printed stay on the driver's watch, the clock at the start of the run.
- Opening hours are checked where each forecourt stands. A Lisbon to Madrid
  journey puts an hour on somewhere round Badajoz, and the stations on the
  far side are judged in Spanish time.
- A forecourt that came out of a national register is in that nation,
  already established by the government that published it. Spain's register
  runs to the Canaries, which are an hour behind Madrid.
- Everything else falls to a table of boxes. Portugal and Spain are an hour
  apart across a 754 mile land border, so Portugal gets a rough outline
  instead: a box round it swallows Badajoz, Mérida, Cáceres, Huelva, Zamora
  and Vigo. It misses only towns within about two miles of the line, where
  the border is the middle of a river.
- Boxes that cross a border carry holes for the other side where the clocks
  differ: Norwegian Finnmark and Swedish Lapland in the Finnish box, Calais
  and Picardy in the London box, the Channel Islands out of the French one,
  Kaliningrad, the Baltic states and the borders of Romania, Bulgaria,
  Greece and Turkey. Checked against 203 towns away from the Portuguese
  border, every one gets the right clock in winter and summer.

### The three countries that are shut

Recorded so the next person does not have to find out.

| Country | What stops it |
|---|---|
| Czechia | `dopravniinfo.cz` does not answer a connection from here. Not a 403, no SYN-ACK at all, on every address tried. |
| Poland | `drogi.gddkia.gov.pl` sits behind Incapsula bot protection. Defeating that is out of scope. |
| Switzerland | The only incident feed is `api.opentransportdata.swiss`, token required. The EU access points want a member-state entity. A Swiss token looks obtainable with an email address. Not wired up. |

Italy's ministry host behaves like Czechia's, which is why the Italian fuel
data comes through a mirror and the closures come from the motorway operator.

## Known limits

| | |
|---|---|
| Scraping | 11 of 19 providers read a web page or an undocumented API and will break on redesign |
| Coverage | 14 EU member states of 27, plus the UK and Norway. Most of the rest put their feed behind an account |
| Sweden | only the Skåne roadworks Denmark relays. Trafikverket's own feed needs an account, and that door is shut for good |
| Borders | road numbers repeat across countries, and bounding boxes overlap at the border |
| Data errors | a register says what each forecourt told the government. Nobody checks it, so ring ahead when it matters |
| Snapshots | the offline page states when it was made |
| Consumption | one flat mpg figure, no hills, load, weather or speed |
| Border clocks | Vila Real de Santo António and Tui read as the wrong side, each about two miles from the line |
| Hours outside GB, France, Spain and Portugal | none. Italy's register has no hours field, and everywhere else, Ireland included, falls to OpenStreetMap, where most stations have no hours |
| Italy | Autostrade's network only, so no ANAS state roads and no other concessionaire. Fuel prices come through a volunteer's mirror |
| Zone labels | Munich prints as Vienna time and Nice as Rome time. Same clock to the minute, wrong city on the label |
| Holidays outside GB and Portugal | France, Spain and Italy publish no holiday timetable, so on their national holidays a forecourt's closing time reads as unknown. Regional holidays, such as Alsace-Moselle's or a Spanish region's, are not included |
| Offline holidays | without the GOV.UK list, one-off UK holidays are missed. The regular ones and substitute days are worked out |
| Northern Ireland border | told by an outline accurate to a mile or two; a forecourt right on the border may get the other side's holidays |
| Overpass | two mirrors left, both rate-limited. An empty answer from one is treated as a failure, not an answer |

## Tests

```bash
python3 test_cairn.py          # logic only, no network, instant
python3 test_cairn.py --live   # also hits every live feed
```

The live tests break when a source changes its format, which is what they
are for. Most of the others are named for the mistake they guard against,
such as a coned-off lane reported as a shut road.

GitHub runs the offline tests on every push, on Python 3.9, 3.12 and 3.13,
and the live ones every Monday morning.

## Provider health

A scraped page that gets redesigned does not raise an exception. It parses to
nothing, and the tool reports no incidents, which on a safety tool is worse
than crashing. Each provider's normal output is recorded and a collapse is
reported loudly:

```
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
! Traffic Wales returned nothing. It normally gives about 8.
! Treat 'no incidents' from it as unknown until checked.
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
```

## Contributing

Adding a country is the most useful thing anyone can do. `CONTRIBUTING.md` has
the four checks to run on a feed before writing a parser, and the severity
mistake that five countries have already caused.

Standard library only, in all four Python files. Read `CLA.md` and add your
line to `CONTRIBUTORS.md` before your first pull request.

## Credits

Written by Erika Burnett.

The MCP server is here because
[Rendeverance](https://github.com/Rendeverance), who builds
[ToolFunnel](https://github.com/Rendeverance/toolfunnel), asked why a tool
like this should need shell access.

Data keeps its own terms and its own credit. See the Sources table above.

## Licence

GNU Affero General Public License v3.0. See `LICENSE`.

Use it, change it, sell it. Distribute a modified version or run one as a
network service and you must offer your users the source under the same terms.

Data keeps its own terms. UK Fuel Finder and the postcode file are OGL v3.0,
OpenStreetMap is ODbL, each traffic authority sets its own. Credit them.
