"""Fetch fixtures, convert to UK time, pick must-watch games, write the site's data and calendars.
Run: python3 scripts/build.py   (standard library only, no API keys)"""
import gzip, json, sys, urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs"
UK = ZoneInfo("Europe/London")
FIRST, LAST = date(2026, 12, 22), date(2027, 1, 5)
LATE_UNTIL = 6  # games starting before 06:00 UK belong to the evening before

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (fixtures)", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read()
    return json.loads(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)

def when(iso):
    """UTC string from a feed -> (UK datetime, evening it is listed under, after-midnight flag)."""
    local = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(UK)
    late = local.hour < LATE_UNTIL
    return local, local.date() - timedelta(days=1) if late else local.date(), late

def game(sport, uid, iso, home, away, team=None, why=None, time_ok=True):
    local, evening, late = when(iso)
    if not (FIRST <= evening <= LAST) or not (team or why):
        return None
    return {"id": f"{sport}-{uid}", "sport": sport, "day": evening.isoformat(),
            "time": local.strftime("%H:%M") if time_ok else None,
            "start": local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "late": late and time_ok, "home": home, "away": away, "team": team, "why": why}

# ---------- Premier League (official Fantasy Premier League feed) ----------
BIG = {"Arsenal", "Chelsea", "Liverpool", "Man City", "Man Utd", "Spurs"}
DERBIES = [{"Arsenal", "Spurs"}, {"Liverpool", "Everton"}, {"Man City", "Man Utd"}, {"Newcastle", "Sunderland"}]

def premier_league():
    base = "https://fantasy.premierleague.com/api/"
    names = {t["id"]: t["name"] for t in get(base + "bootstrap-static/")["teams"]}
    fixtures = get(base + "fixtures/")
    table = {n: [0, 0, 0] for n in names.values()}  # points, goal difference, goals
    for f in fixtures:
        if f["finished"] or f["finished_provisional"]:
            h, a = f["team_h_score"], f["team_a_score"]
            for t, us, them in ((f["team_h"], h, a), (f["team_a"], a, h)):
                row = table[names[t]]
                row[0] += 3 if us > them else 1 if us == them else 0
                row[1] += us - them
                row[2] += us
    top6 = set(sorted(table, key=lambda n: table[n], reverse=True)[:6])
    for f in fixtures:
        if not f["kickoff_time"]:
            continue
        h, a = names[f["team_h"]], names[f["team_a"]]
        why = ("Derby" if {h, a} in DERBIES else "Big-six meeting" if {h, a} <= BIG
               else "Both in the top six" if {h, a} <= top6 else None)
        team = "villa" if "Aston Villa" in (h, a) else None
        yield game("pl", f["code"], f["kickoff_time"], h, a, team, why, not f.get("provisional_start_time"))

# ---------- NFL (ESPN) ----------
def win_rate(side):
    parts = [int(x) for x in (side.get("records") or [{"summary": "0-0"}])[0]["summary"].split("-")]
    wins, losses, ties = (parts + [0])[:3]
    return (wins + ties / 2) / max(1, wins + losses + ties)

def nfl():
    seen = set()
    day = FIRST - timedelta(days=1)
    while day <= LAST + timedelta(days=1):
        url = f"https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates={day:%Y%m%d}"
        for e in get(url).get("events", []):
            if e["id"] in seen:
                continue
            seen.add(e["id"])
            comp = e["competitions"][0]
            sides = {c["homeAway"]: c for c in comp["competitors"]}
            h, a = sides["home"]["team"], sides["away"]["team"]
            uk_day = when(e["date"])[1]
            why = ("Christmas Day game" if (uk_day.month, uk_day.day) == (12, 25)
                   else "Two winning teams" if min(win_rate(sides["home"]), win_rate(sides["away"])) >= 0.6 else None)
            team = "bills" if "BUF" in (h["abbreviation"], a["abbreviation"]) else None
            yield game("nfl", e["id"], e["date"], h["displayName"], a["displayName"], team, why,
                       comp.get("timeValid", True))
        day += timedelta(days=1)

# ---------- NHL (the NHL's own feed) ----------
RIVALS = [{"TOR", "MTL"}, {"TOR", "OTT"}, {"BOS", "MTL"}, {"PIT", "PHI"}, {"EDM", "CGY"}, {"NYR", "NYI"}]

def nhl():
    standings = get("https://api-web.nhle.com/v1/standings/now")["standings"]
    top = {s["teamAbbrev"]["default"] for s in sorted(standings, key=lambda s: s["pointPctg"], reverse=True)[:8]}
    start = FIRST - timedelta(days=1)
    while start <= LAST + timedelta(days=1):
        for d in get(f"https://api-web.nhle.com/v1/schedule/{start}")["gameWeek"]:
            for g in d["games"]:
                h, a = g["homeTeam"], g["awayTeam"]
                pair = {h["abbrev"], a["abbrev"]}
                special = (g.get("specialEvent") or {}).get("name", {}).get("default")
                why = special or ("Rivalry" if pair in RIVALS else "Two top-eight teams" if pair <= top else None)
                name = lambda t: f'{t["placeName"]["default"]} {t["commonName"]["default"]}'
                team = "leafs" if "TOR" in pair else None
                yield game("nhl", g["id"], g["startTimeUTC"], name(h), name(a), team, why,
                           g.get("gameScheduleState", "OK") == "OK")
        start += timedelta(days=7)

# ---------- TV channels: only what is listed, with a source, in data/tv.json ----------
def add_tv(g, tv):
    hit = tv["games"].get(f'{g["sport"]}|{g["day"]}|{g["home"]}|{g["away"]}')
    g["tv"], g["tvSource"] = (hit["tv"], hit["source"]) if hit else (None, None)
    stream = None if g["tv"] == "Netflix" else tv["streams"].get(g["sport"])
    g["stream"], g["streamSource"] = (stream["name"], stream["source"]) if stream else (None, None)

# ---------- calendar files ----------
HOURS = {"pl": 2, "nfl": 3.5, "nhl": 2.75, "darts": 3}

def ics(games, title):
    esc = lambda s: s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//sport-fixtures//EN", f"X-WR-CALNAME:{title}",
           "REFRESH-INTERVAL;VALUE=DURATION:PT6H", "X-PUBLISHED-TTL:PT6H"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for g in games:
        name = g["home"] if not g["away"] else f'{g["home"]} v {g["away"]}'
        channel = g["tv"] or "TV channel unconfirmed"
        if g["stream"]:
            channel += f' / {g["stream"]}'
        out += ["BEGIN:VEVENT", f'UID:{g["id"]}@sport-fixtures', f"DTSTAMP:{stamp}"]
        if g["time"]:
            s = datetime.fromisoformat(g["start"].replace("Z", "+00:00"))
            e = s + timedelta(hours=HOURS[g["sport"]])
            out += [f"DTSTART:{s:%Y%m%dT%H%M%SZ}", f"DTEND:{e:%Y%m%dT%H%M%SZ}"]
        else:  # no confirmed time: an all-day entry rather than a made-up one
            d = date.fromisoformat(g["day"])
            out += [f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}"]
            name += " (time TBC)"
        out += [f"SUMMARY:{esc(name)}", f"DESCRIPTION:{esc(channel)}", "END:VEVENT"]
    out.append("END:VCALENDAR")
    return "\r\n".join(fold(l) for l in out) + "\r\n"

def fold(line):
    """Calendar format limits lines to 75 bytes."""
    parts, cur = [], ""
    for ch in line:
        if len((cur + ch).encode()) > 74:
            parts.append(cur)
            cur = ""
        cur += ch
    return "\r\n ".join(parts + [cur])

def main():
    tv = json.loads((ROOT / "data/tv.json").read_text())
    path = OUT / "fixtures.json"
    old = json.loads(path.read_text()) if path.exists() else {"games": [], "sources": {}}
    now = datetime.now(UK).strftime("%a %d %b, %H:%M")
    games, sources = [], {}
    for sport, fetch in (("pl", premier_league), ("nfl", nfl), ("nhl", nhl)):
        try:
            games += [g for g in fetch() if g]
            sources[sport] = {"ok": True, "updated": now}
        except Exception as err:  # keep the last good data for this sport
            print(f"{sport} failed: {err}", file=sys.stderr)
            games += [g for g in old["games"] if g["sport"] == sport]
            sources[sport] = {"ok": False, "updated": old["sources"].get(sport, {}).get("updated")}
    games += json.loads((ROOT / "data/manual.json").read_text())
    for g in games:
        add_tv(g, tv)
    games.sort(key=lambda g: (g["day"], g["start"]))
    OUT.mkdir(exist_ok=True)
    path.write_text(json.dumps({"built": now, "sources": sources, "games": games}, indent=1))
    (OUT / "my-teams.ics").write_text(ics([g for g in games if g["team"]], "My teams"), newline="")
    (OUT / "must-watch.ics").write_text(ics([g for g in games if g["why"]], "Must watch"), newline="")
    print(f"{len(games)} games written")
    if not all(s["ok"] for s in sources.values()):
        print("::warning::at least one source failed; showing its last good data")

if __name__ == "__main__":
    main()
