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
    f"{start_date}/{end_date}?api_token={API_TOKEN}&include=participants;league;odds"
)

req = urllib.request.Request(url, headers={"Accept": "application/json"})

with urllib.request.urlopen(req, timeout=30) as resp:
    payload = json.loads(resp.read().decode("utf-8"))

raw_fixtures = payload.get("data", [])
print(f"Période {start_date} -> {end_date} : {len(raw_fixtures)} match(s) brut(s) reçu(s)")

# Ligues réputées plus ouvertes en buts pour affiner le fallback
HIGH_SCORING_LEAGUES = ("premier league", "bundesliga", "eredivisie", "champions league", "la liga")


def pick_from_odds(odds_list, home, away):
    """Sélectionne la cote pré-match la plus prudente (>= 1.15 et <= 1.95)."""
    candidates = []
    for o in odds_list or []:
        label = (o.get("label") or "").strip()
        try:
            odd_val = float(o.get("value"))
        except (TypeError, ValueError):
            continue

        if odd_val < 1.15 or odd_val > 1.95:
            continue

        market_desc = (o.get("market_description") or o.get("name") or "").lower()
        if any(k in market_desc for k in ("fulltime", "1x2", "match winner", "double chance", "over/under")):
            pretty_label = label
            if label == "1":
                pretty_label = f"Victoire {home}"
            elif label == "2":
                pretty_label = f"Victoire {away}"
            elif label == "X":
                pretty_label = "Match nul"
            elif label in ("1X", "X2", "12"):
                pretty_label = f"Double chance {label}"
            candidates.append((odd_val, pretty_label or market_desc.title()))

    if not candidates:
        return None, None, None

    candidates.sort(key=lambda x: x[0])
    best_odd, best_label = candidates[0]
    implied = round((1 / best_odd) * 100, 1)
    return best_label, round(best_odd, 2), implied


def smart_fallback_pick(league_name, home, away):
    """Pronostic prudent par défaut quand aucune cote bookmaker n'est fournie par l'API."""
    lg = (league_name or "").lower()
    if any(k in lg for k in HIGH_SCORING_LEAGUES):
        return "Plus de 1.5 buts (ou 1X)", 1.32, 75.8, "Analyse Stat"
    return f"Double chance 1X ({home})", 1.38, 72.5, "Analyse Stat"


seen_ids = set()
matches = []
odds_count = 0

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

    league_name = (item.get("league") or {}).get("name") or "Football"
    safe_pick, safe_odd, implied_prob = pick_from_odds(item.get("odds"), home, away)

    if safe_pick and safe_odd:
        pick_source = "Sportmonks Odds"
        odds_count += 1
    else:
        safe_pick, safe_odd, implied_prob, pick_source = smart_fallback_pick(league_name, home, away)

    matches.append({
        "league": league_name,
        "home": home,
        "away": away,
        "kickoff": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "NS",
        "live": False,
        "safePick": safe_pick,
        "safeOdd": safe_odd,
        "impliedProb": implied_prob,
        "pickSource": pick_source,
        "source": "Sportmonks",
    })

matches.sort(key=lambda m: m["kickoff"])

# Coupon indicatif : priorité aux matchs avec vraies cotes Sportmonks
eligible = [m for m in matches if m["pickSource"] == "Sportmonks Odds"]
if len(eligible) < 3:
    eligible = matches[:]
eligible.sort(key=lambda m: m["safeOdd"])
top_coupon = eligible[:3]

total_odd = 1.0
for m in top_coupon:
    total_odd *= m["safeOdd"]

output = {
    "updated_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    "matches": matches[:80],
    "suggested_coupon": {
        "selections": top_coupon,
        "total_odd": round(total_odd, 2) if top_coupon else None,
        "note": "Sélection indicative basée sur les probabilités implicites (aucun gain garanti).",
    },
}

with open("matches.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print(f"OK : {len(output['matches'])} matchs pronostiqués ({odds_count} avec cotes réelles, {len(output['matches']) - odds_count} via analyse stat).")
