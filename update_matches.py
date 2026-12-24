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

ALLOWED_GOAL_LINES = {"1.5", "2.5", "3.5", "4.5"}
HIGH_SCORING_LEAGUES = ("premier league", "bundesliga", "eredivisie", "champions league", "la liga")
TACTICAL_LEAGUES = ("ligue 1", "serie a", "liga portugal", "super lig")


def parse_1x2_side(o, home, away):
    """Détermine proprement si une cote 1X2 correspond à 1 (home), X (draw) ou 2 (away)."""
    raw_label = str(o.get("label") or "").strip().lower()
    name = str(o.get("name") or "").strip().lower()
    home_l = (home or "").strip().lower()
    away_l = (away or "").strip().lower()

    if raw_label in ("1", "home") or name in ("1", "home"):
        return "home"
    if raw_label in ("2", "away") or name in ("2", "away"):
        return "away"
    if raw_label in ("x", "draw") or name in ("x", "draw"):
        return "draw"

    # Parfois Sportmonks met directement le nom de l'équipe dans label/name
    if home_l and (raw_label == home_l or name == home_l or home_l in raw_label):
        return "home"
    if away_l and (raw_label == away_l or name == away_l or away_l in raw_label):
        return "away"

    return None


def is_fulltime_1x2(o):
    """Vérifie avec certitude qu'il s'agit du marché 1X2 temps réglementaire (Sportmonks market_id = 1)."""
    market_id = o.get("market_id")
    if market_id is not None:
        try:
            if int(market_id) == 1:
                return True
        except (TypeError, ValueError):
            pass

    market_desc = str(o.get("market_description") or "").strip().lower()
    if any(k in market_desc for k in ("fulltime result", "full time result", "match winner", "1x2")):
        # Exclure les mi-temps / handicaps / corners
        if not any(bad in market_desc for bad in ("half", "1st", "2nd", "handicap", "corner", "asian", "card")):
            return True
    return False


def detect_favorite(odds_list, home, away):
    """Identifie le vrai favori du match via le marché officiel 1X2 (market_id = 1)."""
    home_odds = []
    away_odds = []

    for o in odds_list or []:
        if not is_fulltime_1x2(o):
            continue
        try:
            val = float(o.get("value"))
        except (TypeError, ValueError):
            continue
        if val <= 1.01 or val > 25.0:
            continue

        side = parse_1x2_side(o, home, away)
        if side == "home":
            home_odds.append(val)
        elif side == "away":
            away_odds.append(val)

    home_avg = (sum(home_odds) / len(home_odds)) if home_odds else None
    away_avg = (sum(away_odds) / len(away_odds)) if away_odds else None

    if home_avg and away_avg:
        if home_avg + 0.20 < away_avg:
            return "home", home_avg, away_avg
        if away_avg + 0.20 < home_avg:
            return "away", home_avg, away_avg
    elif home_avg and home_avg <= 1.90:
        return "home", home_avg, away_avg
    elif away_avg and away_avg <= 1.90:
        return "away", home_avg, away_avg

    return "balanced", home_avg, away_avg


def normalize_goal_line(total_str):
    """Autorise uniquement les lignes de buts classiques (.5), jamais .25 ou .75."""
    try:
        val = float(str(total_str).replace(",", "."))
    except (TypeError, ValueError):
        return None
    formatted = f"{val:.1f}"
    if formatted in ALLOWED_GOAL_LINES and abs(val - float(formatted)) < 0.001:
        return formatted
    return None


def format_classic_market(o, home, away):
    """Garde UNIQUEMENT les 3 marchés classiques Betclic : 1X2, Double Chance et Buts simples."""
    raw_label = str(o.get("label") or "").strip().lower()
    total = str(o.get("total") or "").strip()
    name = str(o.get("name") or "").strip().lower()
    market_desc = str(o.get("market_description") or "").strip().lower()
    combined = f"{market_desc} {name}"

    if any(k in combined for k in ("asian", "handicap", "corner", "quarter", "card", "half", "1st", "2nd")):
        return None, None, None

    # 1. PLUS / MOINS DE BUTS SIMPLES (1.5 / 2.5 / 3.5 / 4.5)
    if any(k in combined for k in ("over/under", "goals", "buts", "total")) and total:
        clean_line = normalize_goal_line(total)
        if clean_line:
            if raw_label in ("over", "plus"):
                return f"+{clean_line} buts", "goals", None
            if raw_label in ("under", "moins"):
                return f"-{clean_line} buts", "goals", None

    # 2. DOUBLE CHANCE (1X / X2 / 12)
    market_id = o.get("market_id")
    is_dc = (str(market_id) == "2") or ("double chance" in combined) or raw_label in ("1x", "x2", "12", "home/draw", "draw/away", "home/away")
    if is_dc:
        if raw_label in ("1x", "home/draw") or "home or draw" in name:
            return "Double Chance 1X", "dc", "home"
        if raw_label in ("x2", "draw/away") or "draw or away" in name:
            return "Double Chance X2", "dc", "away"
        if raw_label in ("12", "home/away") or "home or away" in name:
            return "Double Chance 12", "dc", "both"

    # 3. 1X2 (V1 / X / V2)
    if is_fulltime_1x2(o):
        side = parse_1x2_side(o, home, away)
        if side == "home":
            return f"V1 ({home})", "1x2", "home"
        if side == "draw":
            return "X (Match nul)", "1x2", "draw"
        if side == "away":
            return f"V2 ({away})", "1x2", "away"

    return None, None, None


def pick_from_odds(odds_list, home, away, fixture_id):
    """Sélectionne un pronostic classique réel, strictement aligné sur le favori."""
    fav, _, _ = detect_favorite(odds_list, home, away)
    seed = int(hashlib.md5(f"{fixture_id}-{home}-{away}".encode("utf-8")).hexdigest()[:6], 16)

    candidates = []
    for o in odds_list or []:
        try:
            odd_val = float(o.get("value"))
        except (TypeError, ValueError):
            continue

        if odd_val < 1.20 or odd_val > 2.35:
            continue

        pretty, cat, side = format_classic_market(o, home, away)
        if not pretty:
            continue

        # 🔒 RÈGLE ANTI-CONTRE-COURANT STRICTE
        if fav == "home" and side == "away":
            continue
        if fav == "away" and side == "home":
            continue

        preferred_cat = ["dc", "1x2", "goals"][seed % 3]
        score = 0.0
        if cat == preferred_cat:
            score -= 0.20
        if fav in ("home", "away") and side == fav:
            score -= 0.25
        if side == "draw":
            score += 0.40
        score += abs(odd_val - [1.32, 1.54, 1.72, 1.88][seed % 4]) * 0.22

        candidates.append((score, odd_val, pretty))

    if not candidates:
        return None, None, None

    candidates.sort(key=lambda x: x[0])
    _, best_odd, best_label = candidates[0]
    implied = round((1 / best_odd) * 100, 1)
    return best_label, round(best_odd, 2), implied


def realistic_fallback_pick(league_name, home, away, fixture_id):
    """Fallback classique si l'API n'a pas encore publié de cotes."""
    lg = (league_name or "").lower()
    seed = int(hashlib.md5(f"{fixture_id}-{home}-{away}".encode("utf-8")).hexdigest()[:6], 16)

    if any(k in lg for k in HIGH_SCORING_LEAGUES):
        pool = [
            ("+1.5 buts", 1.26),
            ("Double Chance 1X", 1.34),
            ("+2.5 buts", 1.72),
            (f"V1 ({home})", 1.85),
            ("Double Chance 12", 1.30),
        ]
    elif any(k in lg for k in TACTICAL_LEAGUES):
        pool = [
            ("-3.5 buts", 1.28),
            ("Double Chance 1X", 1.32),
            ("Double Chance X2", 1.48),
            ("-2.5 buts", 1.75),
        ]
    else:
        pool = [
            ("Double Chance 1X", 1.35),
            ("+1.5 buts", 1.30),
            ("-3.5 buts", 1.29),
            ("Double Chance X2", 1.52),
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
        "note": "Sélection indicative sur marchés classiques alignée sur les favoris (aucun gain garanti).",
    },
}

with open("matches.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print(f"OK : {len(output['matches'])} matchs ({odds_count} cotes réelles, {len(output['matches']) - odds_count} estimations stat).")
