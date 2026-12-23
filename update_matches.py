import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone

API_KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()
if not API_KEY:
    raise RuntimeError("La clé secrète API_FOOTBALL_KEY est manquante dans GitHub Secrets.")

now_utc = datetime.now(timezone.utc)
now_ts = now_utc.timestamp()

# On récupère aujourd'hui + demain en UTC pour éviter d'être vide le soir
dates = [
    now_utc.strftime("%Y-%m-%d"),
    (now_utc + timedelta(days=1)).strftime("%Y-%m-%d"),
]

raw_fixtures = []
for d in dates:
    url = f"https://v3.football.api-sports.io/fixtures?date={d}&status=NS"
    req = urllib.request.Request(
        url,
        headers={
            "x-apisports-key": API_KEY,
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
        errors = payload.get("errors")
        if errors:
            print(f"ERREUR API ({d}) : {errors}")
        items = payload.get("response", [])
        print(f"Date {d} : {len(items)} match(s) brut(s) reçu(s)")
        raw_fixtures.extend(items)

seen_ids = set()
matches = []

for item in raw_fixtures:
    fixture = item.get("fixture", {})
    fixture_id = fixture.get("id")
    if fixture_id is not None:
        if fixture_id in seen_ids:
            continue
        seen_ids.add(fixture_id)

    league = item.get("league", {})
    teams = item.get("teams", {})

    kickoff = fixture.get("date")
    status_short = (fixture.get("status") or {}).get("short", "")
    if not kickoff or status_short != "NS":
        continue

    try:
        dt = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
    except ValueError:
        continue

    # On garde strictement les matchs dont le coup d'envoi est dans le futur
    if dt.timestamp() <= now_ts:
        continue

    home = (teams.get("home") or {}).get("name")
    away = (teams.get("away") or {}).get("name")
    if not home or not away:
        continue

    matches.append({
        "league": league.get("name") or "Football",
        "home": home,
        "away": away,
        "kickoff": dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "NS",
        "live": False,
        "safePick": None,
        "safeOdd": None,
        "source": "API-Football",
    })

matches.sort(key=lambda m: m["kickoff"])

output = {
    "updated_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    "matches": matches[:80],
}

with open("matches.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print(f"OK : {len(output['matches'])} matchs à venir enregistrés dans matches.json")
