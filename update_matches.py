import json
import os
import urllib.request
from datetime import datetime, timezone

API_KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()
if not API_KEY:
    raise RuntimeError("La clé secrète API_FOOTBALL_KEY est manquante dans GitHub Secrets.")

today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
url = f"https://v3.football.api-sports.io/fixtures?date={today_utc}&status=NS"

req = urllib.request.Request(
    url,
    headers={
        "x-apisports-key": API_KEY,
        "Accept": "application/json",
    },
)

with urllib.request.urlopen(req, timeout=30) as resp:
    payload = json.loads(resp.read().decode("utf-8"))

raw_fixtures = payload.get("response", [])
now_ts = datetime.now(timezone.utc).timestamp()

matches = []
for item in raw_fixtures:
    fixture = item.get("fixture", {})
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
    "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "matches": matches[:80],
}

with open("matches.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print(f"OK : {len(output['matches'])} matchs à venir enregistrés dans matches.json")
