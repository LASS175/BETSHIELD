import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone

API_TOKEN = os.environ.get("API_FOOTBALL_KEY", "").strip()
if not API_TOKEN:
    raise RuntimeError("Le jeton API Sportmonks est manquant dans GitHub Secrets (API_FOOTBALL_KEY).")

now_utc = datetime.now(timezone.utc)
now_ts = now_utc.timestamp()

start_date = now_utc.strftime("%Y-%m-%d")
end_date = (now_utc + timedelta(days=7)).strftime("%Y-%m-%d")

url = (
    f"https://api.sportmonks.com/v3/football/fixtures/between/"
    f"{start_date}/{end_date}?api_token={API_TOKEN}&include=participants;league"
)

req = urllib.request.Request(url, headers={"Accept": "application/json"})

with urllib.request.urlopen(req, timeout=30) as resp:
    payload = json.loads(resp.read().decode("utf-8"))

raw_fixtures = payload.get("data", [])
print(f"Période {start_date} -> {end_date} : {len(raw_fixtures)} match(s) brut(s) reçu(s)")

if not raw_fixtures:
    print("INFO API :", payload.get("message", "Aucune donnée retournée pour cette période."))

seen_ids = set()
matches = []

for item in raw_fixtures:
    fixture_id = item.get("id")
    if fixture_id is not None:
        if fixture_id in seen_ids:
            continue
        seen_ids.add(fixture_id)

    starting_at = item.get("starting_at")
    if not starting_at:
        continue

    try:
        dt = datetime.strptime(starting_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        continue

    if dt.timestamp() <= now_ts:
        continue

    participants = item.get("participants") or []
    home = None
    away = None
    for p in participants:
        loc = (p.get("meta") or {}).get("location")
        if loc == "home":
            home = p.get("name")
        elif loc == "away":
            away = p.get("name")

    if not home or not away:
        continue

    league_obj = item.get("league") or {}

    matches.append({
        "league": league_obj.get("name") or "Football",
        "home": home,
        "away": away,
        "kickoff": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "NS",
        "live": False,
        "safePick": None,
        "safeOdd": None,
        "source": "Sportmonks",
    })

matches.sort(key=lambda m: m["kickoff"])

output = {
    "updated_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    "matches": matches[:80],
}

with open("matches.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print(f"OK : {len(output['matches'])} matchs à venir enregistrés dans matches.json")
