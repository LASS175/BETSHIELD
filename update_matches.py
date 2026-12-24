import hashlib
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

HIGH_SCORING_LEAGUES = ("premier league", "bundesliga", "eredivisie", "champions league", "la liga")
TACTICAL_LEAGUES = ("ligue 1", "serie a", "liga portugal", "super lig")


def format_market_pick(o, home, away):
    """Traduit un marché Sportmonks en vraie proposition de parieur."""
    raw_label = str(o.get("label") or "").strip().lower()
    total = str(o.get("total") or "").strip()
    name = str(o.get("name") or "").strip().lower()
    market_desc = str(o.get("market_description") or "").strip().lower()
    combined = f"{market_desc} {name}"

    # 1. CORNERS (uniquement lignes réalistes)
    if "corner" in combined and total:
        if "over" in raw_label:
            return f"+{total} corners", "corners"
        if "under" in raw_label:
            return f"-{total} corners", "corners"

    # 2. NOMBRE DE BUTS (uniquement avec ligne précise)
    if any(k in combined for k in ("over/under", "goals", "buts", "total")) and total:
        if raw_label in ("over", "plus"):
            return f"+{total} buts", "goals"
        if raw_label in ("under", "moins"):
            return f"-{total} buts", "goals"

    # 3. DOUBLE CHANCE
    if "double chance" in combined or raw_label in ("1x", "x2", "12", "home/draw", "draw/away", "home/away"):
        if raw_label in ("1x", "home/draw"):
            return "Double Chance 1X", "dc"
        if raw_label in ("x2", "draw/away"):
            return "Double Chance X2", "dc"
        if raw_label in ("12", "home/away"):
            return "Double Chance 12", "dc"

    # 4. V1 / X / V2 (Fulltime Result / 1X2)
    if any(k in combined for k in ("fulltime", "1x2", "match winner", "result")) or raw_label in ("1", "x", "2", "home", "draw", "away"):
        if raw_label in ("1", "home"):
            return f"V1 ({home})", "1x2"
        if raw_label in ("x", "draw"):
            return "X (Match nul)", "1x2"
        if raw_label in ("2", "away"):
            return f"V2 ({away})", "1x2"

    return None, None


def pick_from_odds(odds_list, home, away):
    """Sélectionne la cote réelle la plus équilibrée et réaliste (1.20 à 2.35)."""
    candidates = []
    for o in odds_list or []:
        try:
            odd_val = float(o.get("value"))
        except (TypeError, ValueError):
            continue

        # Zone réaliste de paris sportifs
        if odd_val < 1.20 or odd_val > 2.35:
            continue

        pretty, cat = format_market_pick(o, home, away)
        if not pretty:
            continue

        # Score de réalisme : on privilégie les cotes autour de 1.35 - 1.65
        distance_to_sweet_spot = abs(odd_val - 1.45)
        cat_bonus = {"dc": 0.0, "goals": 0.05, "1x2": 0.12, "corners": 0.18}.get(cat, 0.25)
        score = distance_to_sweet_spot + cat_bonus

        candidates.append((score, odd_val, pretty))

    if not candidates:
        return None, None, None

    candidates.sort(key=lambda x: x[0])
    _, best_odd, best_label = candidates[0]
    implied = round((1 / best_odd) * 100, 1)
    return best_label, round(best_odd, 2), implied


def realistic_fallback_pick(league_name, home, away, fixture_id):
    """Fallback varié et cohérent si l'API n'a pas encore publié de cotes exploitables."""
    lg = (league_name or "").lower()
    seed = int(hashlib.md5(f"{fixture_id}-{home}-{away}".encode("utf-8")).hexdigest()[:6], 16)

    if any(k in lg for k in HIGH_SCORING_LEAGUES):
        pool = [
            ("+1.5 buts", 1.26),
            ("Double Chance 1X", 1.34),
            ("+2.5 buts", 1.72),
            ("+8.5 corners", 1.55),
            (f"V1 ({home})", 1.85),
            ("Double Chance 12", 1.30),
        ]
    elif any(k in lg for k in TACTICAL_LEAGUES):
        pool = [
            ("-3.5 buts", 1.28),
            ("Double Chance 1X", 1.32),
            ("Double Chance X2", 1.48),
            ("X (Match nul)", 3.10),
            ("+7.5 corners", 1.42),
            ("-2.5 buts", 1.75),
        ]
    else:
        pool = [
            ("Double Chance 1X", 1.35),
            ("+1.5 buts", 1.30),
            ("-3.5 buts", 1.29),
            ("Double Chance X2", 1.52),
            ("+8.5 corners", 1.60),
            (f"V1 ({home})", 1.90),
        ]

    pick, odd = pool[seed % len(pool)]
    implied = round((1 / odd) * 100, 1)
    return pick, odd, implied, "Estimation stat"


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
        safe_pick, safe_odd, implied_prob, pick_source = realistic_fallback_pick(
            league_name, home, away, fixture_id or 0
        )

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

eligible = [m for m in matches if m["pickSource"] == "Sportmonks Odds" and 1.25 <= m["safeOdd"] <= 1.85]
if len(eligible) < 3:
    eligible = [m for m in matches if 1.25 <= m["safeOdd"] <= 1.85] or matches[:]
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

print(f"OK : {len(output['matches'])} matchs ({odds_count} cotes réelles, {len(output['matches']) - odds_count} estimations stat).")
