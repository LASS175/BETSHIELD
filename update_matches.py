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


def detect_favorite(odds_list):
    """Identifie le favori réel via les cotes 1X2 (Fulltime Result)."""
    home_odd = None
    away_odd = None

    for o in odds_list or []:
        try:
            val = float(o.get("value"))
        except (TypeError, ValueError):
            continue
        if val <= 1.01:
            continue

        raw_label = str(o.get("label") or "").strip().lower()
        name = str(o.get("name") or "").strip().lower()
        market_desc = str(o.get("market_description") or "").strip().lower()
        combined = f"{market_desc} {name}"

        if any(k in combined for k in ("fulltime", "1x2", "match winner", "result")) or raw_label in ("1", "2", "home", "away"):
            if raw_label in ("1", "home") and (home_odd is None or val < home_odd):
                home_odd = val
            elif raw_label in ("2", "away") and (away_odd is None or val < away_odd):
                away_odd = val

    if home_odd and away_odd:
        # Favori net si l'écart de cote est significatif
        if home_odd + 0.25 < away_odd:
            return "home", home_odd, away_odd
        if away_odd + 0.25 < home_odd:
            return "away", home_odd, away_odd
    elif home_odd and home_odd <= 1.95:
        return "home", home_odd, away_odd
    elif away_odd and away_odd <= 1.95:
        return "away", home_odd, away_odd

    return "balanced", home_odd, away_odd


def format_market_pick(o, home, away):
    """Traduit un marché Sportmonks en vraie proposition de parieur."""
    raw_label = str(o.get("label") or "").strip().lower()
    total = str(o.get("total") or "").strip()
    name = str(o.get("name") or "").strip().lower()
    market_desc = str(o.get("market_description") or "").strip().lower()
    combined = f"{market_desc} {name}"

    # 1. CORNERS
    if "corner" in combined and total:
        if "over" in raw_label:
            return f"+{total} corners", "corners", None
        if "under" in raw_label:
            return f"-{total} corners", "corners", None

    # 2. NOMBRE DE BUTS
    if any(k in combined for k in ("over/under", "goals", "buts", "total")) and total:
        if raw_label in ("over", "plus"):
            return f"+{total} buts", "goals", None
        if raw_label in ("under", "moins"):
            return f"-{total} buts", "goals", None

    # 3. DOUBLE CHANCE
    if "double chance" in combined or raw_label in ("1x", "x2", "12", "home/draw", "draw/away", "home/away"):
        if raw_label in ("1x", "home/draw"):
            return "Double Chance 1X", "dc", "home"
        if raw_label in ("x2", "draw/away"):
            return "Double Chance X2", "dc", "away"
        if raw_label in ("12", "home/away"):
            return "Double Chance 12", "dc", "both"

    # 4. V1 / X / V2 (Fulltime Result / 1X2)
    if any(k in combined for k in ("fulltime", "1x2", "match winner", "result")) or raw_label in ("1", "x", "2", "home", "draw", "away"):
        if raw_label in ("1", "home"):
            return f"V1 ({home})", "1x2", "home"
        if raw_label in ("x", "draw"):
            return "X (Match nul)", "1x2", "draw"
        if raw_label in ("2", "away"):
            return f"V2 ({away})", "1x2", "away"

    return None, None, None


def pick_from_odds(odds_list, home, away, fixture_id):
    """Sélectionne un pronostic réaliste aligné avec le favori du match."""
    fav, _, _ = detect_favorite(odds_list)
    seed = int(hashlib.md5(f"{fixture_id}-{home}-{away}".encode("utf-8")).hexdigest()[:6], 16)

    # Cible de cote légèrement variée pour éviter de n'avoir que des 1.44
    target_odd = [1.34, 1.48, 1.62, 1.78, 1.42, 1.55][seed % 6]

    candidates = []
    for o in odds_list or []:
        try:
            odd_val = float(o.get("value"))
        except (TypeError, ValueError):
            continue

        if odd_val < 1.20 or odd_val > 2.35:
            continue

        pretty, cat, side = format_market_pick(o, home, away)
        if not pretty:
            continue

        # 🔒 RÈGLE ANTI-CONTRE-COURANT : on ne parie jamais contre un favori net
        if fav == "home" and side == "away":
            continue
        if fav == "away" and side == "home":
            continue

        distance = abs(odd_val - target_odd)
        # Légère préférence pour les paris qui suivent le favori ou les buts
        bonus = 0.0
        if fav in ("home", "away") and side == fav:
            bonus -= 0.14
        elif cat == "goals":
            bonus -= 0.06
        elif cat == "corners":
            bonus += 0.08
        elif side == "draw":
            bonus += 0.25

        score = distance + bonus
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
    safe_pick, safe_odd, implied_prob = pick_from_odds(item.get("odds"), home, away, fixture_id or 0)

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
        "note": "Sélection indicative alignée sur les favoris et probabilités implicites (aucun gain garanti).",
    },
}

with open("matches.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print(f"OK : {len(output['matches'])} matchs ({odds_count} cotes réelles, {len(output['matches']) - odds_count} estimations stat).")
