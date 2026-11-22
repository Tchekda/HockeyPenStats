import bs4
import json
import requests
import os
from collections import defaultdict

CACHE_PATH = "data/finished_games.json"
CACHE_VERSION = 2


def _team_id(team):
    if not team or team.get("id") is None:
        return None
    return int(team["id"])


def _distinguishing_letter(city, other_cities):
    city = (city or "").upper()
    for index, letter in enumerate(city):
        if all(index >= len(other) or other[index] != letter for other in other_cities):
            return letter
    return ""


def build_abbreviation_resolver(games):
    teams = {}
    for game in games:
        for side in ("receveur", "visiteur"):
            team = game.get(side) or {}
            team_id = _team_id(team)
            if team_id is not None:
                teams[team_id] = team

    grouped = defaultdict(list)
    for team_id, team in teams.items():
        abbreviation = (team.get("abreviation") or "").strip().upper()
        if abbreviation:
            grouped[abbreviation].append(team_id)

    resolver = {}
    used = set()
    for abbreviation, team_ids in grouped.items():
        for team_id in sorted(team_ids):
            candidate = abbreviation
            if candidate in used:
                city = teams[team_id].get("libelle_court") or ""
                other_cities = [
                    teams[other_id].get("libelle_court") or ""
                    for other_id in team_ids
                    if other_id != team_id
                ]
                candidate = f"{abbreviation}{_distinguishing_letter(city, other_cities)}"
                suffix = 2
                while candidate in used:
                    candidate = f"{abbreviation}{suffix}"
                    suffix += 1
            used.add(candidate)
            resolver[team_id] = candidate

    ambiguous = {abbreviation for abbreviation, team_ids in grouped.items() if len(team_ids) > 1}
    return resolver, ambiguous


def _format_abbreviation(team, resolver):
    team_id = _team_id(team)
    if team_id in resolver:
        return resolver[team_id]
    return (team or {}).get("abreviation") or ""


def get_all_magnus_games():
    url = "https://liguemagnus.com/wp-admin/admin-ajax.php"
    data = {
        "action": "get_rencontres",
        "page": "",
        "equipe_id": "",
        "competition_id": 240,
        "phase_id": 714,
        "date_min": "",
        "date_max": "",
        "par_page": 300,
        "journee": "",
        "limite": 0
    }
    response = requests.post(url, data=data)
    return response.json()

def get_all_d1_games():
    url = "https://www.hockeyfrance.com/competitions/wp-admin/admin-ajax.php"
    data= {
        "action": "get_rencontres",
        "page": "",
        "equipe_id": "",
        "competition_id": 241,
        "phase_id": 721,
        "date_min": "",
        "date_max": "",
        "par_page": 300,
        "journee": "",
        "limite": 0
    }
    response = requests.post(url, data=data)
    return response.json()

def get_game_penalties(base_url, game_id: int, abbreviation_resolver) -> str:
    url = f"{base_url}/rencontre/{game_id}/"
    response = requests.get(url)
    """
    Extract attributes from the <live-rencontre-container> element
    """
    soup = bs4.BeautifulSoup(response.text, 'html.parser')
    live_rencontre_container = soup.find('live-rencontre-container')
    game_data = json.loads(live_rencontre_container.attrs[':data'])
    # with open(f"game_{game_id}.json", 'w') as f:
    #     json.dump(game_data, f, indent=4)

    game_events = game_data['evenements']
    game_penalties = [event for event in game_events if event['type'] == 'SANCTION']

    print(len(game_penalties), "penalties in game", game_id)

    formatted_penalties = []
    for penalty in game_penalties:
        if penalty['sanction'] is None:
            print("Penalty without sanction in game", url)
            continue
        formatted_penalty = [
            "/".join(game_data['date_rencontre_non_formate'].split(' ')[0].replace('-', '/').split('/')[::-1]),
            _format_abbreviation(game_data['receveur'], abbreviation_resolver),
            _format_abbreviation(game_data['visiteur'], abbreviation_resolver),
            f"{int(penalty['temps']/3600):02}:{(int(penalty['temps']/60)%60):02}:{(penalty['temps']%60):02}",
            _format_abbreviation(penalty['equipe'], abbreviation_resolver),
            penalty['joueur']['nom_complet'] if penalty['joueur'] else "",
            penalty['substitution']['nom_complet'] if penalty['substitution'] else "",
            f"{penalty['temps_penalite'] if penalty['temps_penalite'] else 2}:00",
            penalty['sanction']['code'],
        ]
        formatted_penalties.append(formatted_penalty)

    formatted_dump = "\n".join("\t".join(str(cell) for cell in row) for row in formatted_penalties)

    # with open(f"game_{game_id}_penalties.txt", 'w') as f:
    #     f.write(formatted_dump)
    return formatted_dump

def _cached_rows_use_abbreviation(cached_dump, abbreviations):
    if not abbreviations:
        return False
    for line in cached_dump.split("\n"):
        fields = line.split("\t")
        if len(fields) > 4 and (fields[1] in abbreviations or fields[2] in abbreviations or fields[4] in abbreviations):
            return True
    return False


def _load_cache():
    if not os.path.exists(CACHE_PATH):
        return {}, 0
    with open(CACHE_PATH, 'r') as f:
        payload = json.load(f)
    if isinstance(payload, dict) and "version" in payload and "games" in payload:
        return payload["games"], payload["version"]
    return payload, 0


def _save_cache(data):
    with open(CACHE_PATH, 'w') as f:
        json.dump({"version": CACHE_VERSION, "games": data}, f, indent=4)


def _needs_refresh(cached_dump, abbreviations, stale_cache):
    if cached_dump is None:
        return True
    return stale_cache and _cached_rows_use_abbreviation(cached_dump, abbreviations)


def main():
    magnus_games = get_all_magnus_games()
    magnus_all_games = magnus_games['data']['data']
    magnus_resolver, magnus_ambiguous = build_abbreviation_resolver(magnus_all_games)
    finished_magnus_games = [game for game in magnus_all_games if game['etat'] == 'T']
    print(len(finished_magnus_games), "out of", len(magnus_all_games), "Magnus games are finished")
    data, cache_version = _load_cache()
    stale_cache = cache_version < CACHE_VERSION
    for game in finished_magnus_games:
        cached_dump = data.get(str(game['id']))
        if not _needs_refresh(cached_dump, magnus_ambiguous, stale_cache):
            continue
        try:
            data[str(game['id'])] = get_game_penalties("https://liguemagnus.com", game['id'], magnus_resolver)
        except Exception as e:
            print("Error processing game", game['id'], ":", e)

    d1_games = get_all_d1_games()
    d1_all_games = d1_games['data']['data']
    d1_resolver, d1_ambiguous = build_abbreviation_resolver(d1_all_games)
    finished_d1_games = [game for game in d1_all_games if game['etat'] == 'T']
    print(len(finished_d1_games), "out of", len(d1_all_games), "D1 games are finished")

    for game in finished_d1_games:
        cached_dump = data.get(str(game['id']))
        if not _needs_refresh(cached_dump, d1_ambiguous, stale_cache):
            continue
        try:
            data[str(game['id'])] = get_game_penalties("https://www.hockeyfrance.com/competitions", game['id'], d1_resolver)
        except Exception as e:
            print("Error processing game", game['id'], ":", e)

    _save_cache(data)

    magnus_lines = []
    for game in finished_magnus_games:
        if str(game['id']) not in data:
            continue
        penalties = data[str(game['id'])].split("\n")
        for penalty in penalties:
            penalty_data = penalty.split("\t")
            line = "".join([f"<td>{data}</td>" for data in penalty_data])
            magnus_lines.append(f"<tr>{line}</tr>")
    d1_lines = []
    for game in finished_d1_games:
        if str(game['id']) not in data:
            continue
        penalties = data[str(game['id'])].split("\n")
        for penalty in penalties:
            penalty_data = penalty.split("\t")
            line = "".join([f"<td>{data}</td>" for data in penalty_data])
            d1_lines.append(f"<tr>{line}</tr>")
    with open("template_table.html", 'r') as f:
        html_content = f.read()
    with open("data/magnus.html", 'w') as f:
        f.write(html_content.replace("%DATA%", "\n".join(magnus_lines)))
    with open("data/d1.html", 'w') as f:
        f.write(html_content.replace("%DATA%", "\n".join(d1_lines)))

    magnus_lines = [data[str(game['id'])] for game in finished_magnus_games if str(game['id']) in data]
    d1_lines = [data[str(game['id'])] for game in finished_d1_games if str(game['id']) in data]
    with open("template_index.html", 'r') as f:
        html_content = f.read()
    with open("data/index.html", 'w') as f:
        f.write(html_content.replace("%MAGNUS_DATA%", "\n".join(magnus_lines)).replace("%D1_DATA%", "\n".join(d1_lines)))


if __name__ == "__main__":
    main()