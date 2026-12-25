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

    if home_l and (raw_label == home_l or name == home_l or home_l in raw_label):
        return "home"
    if away_l and (raw_label == away_l or name == away_l or away_l in raw_label):
        return "away"

    return None


def is_fulltime_1x2(o):
    """Vérifie qu'il s'agit du marché 1X2 temps réglementaire (Sportmonks market_id = 1)."""
    market_id = o.get("market_id")
    if market_id is not None:
        try:
            if int(market_id) == 1:
                return True
        except (TypeError, ValueError):
            pass

    market_desc = str(o.get("market_description") or "").strip().lower()
    if any(k in market_desc for k in ("fulltime result", "full time result", "match winner", "1x2")):
        if not any(bad in market_desc for bad in ("half", "1st", "2nd", "handicap", "corner", "asian", "card")):
            return True
    return False


def compute_true_1x2_probs(odds_list, home, away):
    """
    Calcule les vraies probabilités 1X2 APRES suppression de la marge du bookmaker (Vig removal).
    Retourne (probs_dict, fav_side, overround).
    """
    buckets = {"home": [], "draw": [], "away": []}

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
        if side in buckets:
            buckets[side].append(val)

    avg = {
        k: (sum(v) / len(v) if v else None)
        for k, v in buckets.items()
    }

    # Si on a les 3 issues, on retire la marge exactement (Overround normalization)
    if avg["home"] and avg["draw"] and avg["away"]:
        inv_sum = (1.0 / avg["home"]) + (1.0 / avg["draw"]) + (1.0 / avg["away"])
        probs = {
            "home": (1.0 / avg["home"]) / inv_sum,
            "draw": (1.0 / avg["draw"]) / inv_sum,
            "away": (1.0 / avg["away"]) / inv_sum,
        }
        overround = round((inv_sum - 1.0) * 100.0, 2)
    else:
        # Sinon approximation prudente avec retrait moyen de marge (~5%)
        probs = {}
        for k in ("home", "draw", "away"):
            if avg[k]:
                probs[k] = (1.0 / avg[k]) * 0.95
            else:
                probs[k] = None
        overround = None

    fav = "balanced"
    if probs.get("home") and probs.get("away"):
        if probs["home"] - probs["away"] >= 0.08:
            fav = "home"
        elif probs["away"] - probs["home"] >= 0.08:
            fav = "away"
    elif probs.get("home") and probs["home"] >= 0.50:
        fav = "home"
    elif probs.get("away") and probs["away"] >= 0.50:
        fav = "away"

    return probs, fav, overround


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
    """Garde uniquement les 3 marchés classiques : 1X2, Double Chance et Buts simples."""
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
            return "Double Chance 1X", "dc", "1x"
        if raw_label in ("x2", "draw/away") or "draw or away" in name:
            return "Double Chance X2", "dc", "x2"
        if raw_label in ("12", "home/away") or "home or away" in name:
            return "Double Chance 12", "dc", "12"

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


def estimate_true_prob(cat, side, odd_val, probs_1x2, overround):
    """Estime la vraie probabilité d'une option (sans la marge du bookmaker)."""
    if cat == "1x2" and side in probs_1x2 and probs_1x2[side]:
        return probs_1x2[side]

    if cat == "dc" and probs_1x2.get("home") and probs_1x2.get("draw") and probs_1x2.get("away"):
        if side == "1x":
            return probs_1x2["home"] + probs_1x2["draw"]
        if side == "x2":
            return probs_1x2["draw"] + probs_1x2["away"]
        if side == "12":
            return probs_1x2["home"] + probs_1x2["away"]

    # Pour les marchés de buts, retrait de marge estimé (overround réel ou 5% par défaut)
    margin_factor = 1.0 + ((overround or 5.0) / 100.0)
    return min(0.95, max(0.05, (1.0 / odd_val) / margin_factor))


def pick_mathematically_best(odds_list, home, away):
    """
    Sélectionne objectivement le MEILLEUR pronostic mathématique du match
    (zéro hasard, aligné sur le favori et maximisant la probabilité réelle).
    """
    probs_1x2, fav, overround = compute_true_1x2_probs(odds_list, home, away)

    candidates = []
    for o in odds_list or []:
        try:
            odd_val = float(o.get("value"))
        except (TypeError, ValueError):
            continue

        # Plage réaliste et jouable pour combinés prudents
        if odd_val < 1.22 or odd_val > 2.25:
            continue

        pretty, cat, side = format_classic_market(o, home, away)
        if not pretty:
            continue

        # 🔒 Règle anti-contre-courant stricte
        if fav == "home" and side in ("away", "x2"):
            continue
        if fav == "away" and side in ("home", "1x"):
            continue
        # On évite les nuls secs très volatils
        if side == "draw":
            continue

        true_prob = estimate_true_prob(cat, side, odd_val, probs_1x2, overround)
        ev = (true_prob * odd_val) - 1.0  # Espérance de gain (Value Bet si > 0)

        # Score mathématique composite :
        # Priorité à la probabilité réelle élevée, bonus léger si aligné sur le favori / Double Chance
        # et valorisation de l'EV (Expected Value)
        safety_bonus = 0.04 if cat == "dc" else 0.0
        fav_bonus = 0.03 if (fav == "home" and side in ("home", "1x")) or (fav == "away" and side in ("away", "x2")) else 0.0
        score = true_prob + (ev * 0.5) + safety_bonus + fav_bonus

        candidates.append((score, odd_val, pretty, true_prob, ev))

    if not candidates:
        return None, None, None, None

    candidates.sort(key=lambda x: x[0], reverse=True)
    _, best_odd, best_label, best_prob, best_ev = candidates[0]

    return (
        best_label,
        round(best_odd, 2),
        round(best_prob * 100.0, 1),
        round(best_ev * 100.0, 2),
    )


def realistic_fallback_pick(league_name):
    """Fallback statistique déterministe par profil de ligue si les cotes manquent."""
    lg = (league_name or "").lower()
    if any(k in lg for k in HIGH_SCORING_LEAGUES):
        pick, odd = "+1.5 buts", 1.26
    elif any(k in lg for k in TACTICAL_LEAGUES):
        pick, odd = "-3.5 buts", 1.28
    else:
        pick, odd = "Double Chance 1X", 1.32

    true_prob = round(((1.0 / odd) / 1.05) * 100.0, 1)
    return pick, odd, true_prob, -4.76, "Estimation stat"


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
    safe_pick, safe_odd, implied_prob, ev_pct = pick_mathematically_best(item.get("odds"), home, away)

    if safe_pick and safe_odd:
        pick_source = "Sportmonks Odds"
        odds_count += 1
    else:
        safe_pick, safe_odd, implied_prob, ev_pct, pick_source = realistic_fallback_pick(league_name)

    matches.append({
        "league": league_name,
        "home": home,
        "away": away,
        "kickoff": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "NS",
        "live": False,
        "safePick": safe_pick,
        "safeOdd": safe_odd,
        "impliedProb": implied_prob,  # Désormais la vraie probabilité sans marge bookmaker !
        "evPct": ev_pct,              # Valeur espérée (Value Bet) en %
        "pickSource": pick_source,
        "source": "Sportmonks",
    })

# Tri par date de coup d'envoi pour l'affichage
matches.sort(key=lambda m: m["kickoff"])

# Sélection intelligente du coupon suggéré :
# On classe les matchs avec cotes réelles par vraie probabilité décroissante
eligible = [
    m for m in matches
    if m["pickSource"] == "Sportmonks Odds" and 1.22 <= m["safeOdd"] <= 1.85
]
eligible.sort(key=lambda m: (m["impliedProb"], m["evPct"]), reverse=True)

if len(eligible) < 3:
    eligible = sorted(
        [m for m in matches if 1.22 <= m["safeOdd"] <= 1.85] or matches[:],
        key=lambda m: m["impliedProb"],
        reverse=True,
    )

# On choisit les 3 meilleurs en diversifiant si possible les matchs
top_coupon = eligible[:3]
total_odd = 1.0
combined_prob = 1.0
for m in top_coupon:
    total_odd *= m["safeOdd"]
    combined_prob *= (m["impliedProb"] / 100.0)

output = {
    "updated_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    "matches": matches[:80],
    "suggested_coupon": {
        "selections": top_coupon,
        "total_odd": round(total_odd, 2) if top_coupon else None,
        "real_prob_pct": round(combined_prob * 100.0, 1) if top_coupon else None,
        "note": "Sélection optimisée par probabilité réelle (marge bookmaker retirée). Aucun gain garanti.",
    },
}

with open("matches.json", "w", encoding="utf-8") as f:
    json.dump(output, f, ensure_ascii=False, indent=2)

print(f"OK : {len(output['matches'])} matchs ({odds_count} cotes réelles, {len(output['matches']) - odds_count} estimations stat).")
