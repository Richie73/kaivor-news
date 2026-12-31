"""FP110: live football scores (Premier League + England) from ESPN's free
scoreboard feed.

No API key, no signup: https://site.api.espn.com/apis/site/v2/sports/soccer/
{league}/scoreboard returns the current gameweek's fixtures with live
scores, the match clock and results. The feed is unofficial and updates
roughly every 30-60 seconds during play, so scores are near-live, not
truly instant (see CHANGELOG_FP110.txt).

England play across several competitions (friendlies, Nations League,
World Cup qualifiers, Euro qualifiers, World Cup, Euros), so their games
are picked out of those scoreboards by team name; there is nothing to
show between international windows.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any

import requests

ESPN_SCOREBOARD_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/scoreboard"
)
PREMIER_LEAGUE = "eng.1"
# Competitions England can appear in. Each scoreboard is fetched in
# parallel; leagues that fail just contribute nothing.
ENGLAND_LEAGUES = (
    "fifa.friendly",
    "uefa.nations",
    "fifa.worldq.uefa",
    "uefa.euroq",
    "fifa.world",
    "uefa.euro",
)
ENGLAND_TEAM_NAME = "England"

# 30 seconds: the client polls every 30s while the Sport view is open,
# and ESPN's own data moves on a similar cadence.
SCORES_TTL = 30
_FETCH_TIMEOUT_SECONDS = 10
_MAX_MATCHES_PER_LIST = 20

_SCORES_CACHE = {"data": None, "fetched_at": 0}


def _competitor(competitors: list[dict[str, Any]], home_away: str) -> dict[str, Any]:
    for competitor in competitors:
        if competitor.get("homeAway") == home_away:
            return competitor
    return competitors[0] if competitors else {}


def _score_value(competitor: dict[str, Any]) -> int | None:
    raw = competitor.get("score")
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def parse_scoreboard(payload: dict[str, Any], league: str) -> list[dict[str, Any]]:
    """Map one ESPN scoreboard payload to Kaivor match dicts."""
    matches: list[dict[str, Any]] = []
    for event in payload.get("events") or []:
        competitions = event.get("competitions") or []
        if not competitions:
            continue
        competition = competitions[0]
        competitors = competition.get("competitors") or []
        if len(competitors) < 2:
            continue
        home = _competitor(competitors, "home")
        away = _competitor(competitors, "away")
        home_team = home.get("team") or {}
        away_team = away.get("team") or {}
        status = event.get("status") or {}
        state = (status.get("type") or {}).get("state") or "pre"
        matches.append(
            {
                "id": str(event.get("id") or competition.get("id") or ""),
                "league": league,
                "home": str(home_team.get("displayName") or ""),
                "home_short": str(home_team.get("shortDisplayName") or home_team.get("displayName") or ""),
                "home_score": _score_value(home),
                "away": str(away_team.get("displayName") or ""),
                "away_short": str(away_team.get("shortDisplayName") or away_team.get("displayName") or ""),
                "away_score": _score_value(away),
                "state": state if state in {"pre", "in", "post"} else "pre",
                "clock": str(status.get("displayClock") or ""),
                "detail": str((status.get("type") or {}).get("detail") or ""),
                "date": str(event.get("date") or competition.get("date") or ""),
            }
        )
    return matches


# A finished match older than a week is stale — ESPN's England
# scoreboards still return old finals (e.g. Euro 2024), which would
# clutter the Hub with results from months ago. Live and upcoming
# games are never filtered.
_STALE_RESULT_DAYS = 7


def _is_stale_result(match: dict[str, Any]) -> bool:
    if match.get("state") != "post":
        return False
    raw = match.get("date") or ""
    try:
        played = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if played.tzinfo is None:
        played = played.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - played).days > _STALE_RESULT_DAYS


def _sort_key(match: dict[str, Any]) -> tuple[int, str]:
    # Live games first, then scheduled by kickoff, then finished.
    group = {"in": 0, "pre": 1, "post": 2}.get(match.get("state"), 1)
    return (group, match.get("date") or "")


def fetch_league_scores(league: str) -> list[dict[str, Any]]:
    """Fetch and parse one league's scoreboard. Raises on failure."""
    response = requests.get(
        ESPN_SCOREBOARD_URL.format(league=league),
        headers={"User-Agent": "Kaivor-News/FP110"},
        timeout=_FETCH_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return parse_scoreboard(response.json(), league)


def fetch_all_scores() -> dict[str, Any]:
    """Fetch the Premier League plus every England competition in parallel."""
    leagues = [PREMIER_LEAGUE, *ENGLAND_LEAGUES]
    premier_league: list[dict[str, Any]] = []
    england: list[dict[str, Any]] = []
    failures = 0
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {executor.submit(fetch_league_scores, league): league for league in leagues}
        for future in as_completed(futures):
            league = futures[future]
            try:
                matches = future.result()
            except Exception:
                failures += 1
                continue
            if league == PREMIER_LEAGUE:
                premier_league.extend(matches)
            else:
                england.extend(
                    match
                    for match in matches
                    if match["home"] == ENGLAND_TEAM_NAME or match["away"] == ENGLAND_TEAM_NAME
                )
    if failures == len(leagues):
        return {
            "status": "error",
            "error": "The scores feed could not be reached.",
            "updated": int(time.time()),
            "premier_league": [],
            "england": [],
            "live_count": 0,
        }
    premier_league = [m for m in premier_league if not _is_stale_result(m)]
    england = [m for m in england if not _is_stale_result(m)]
    premier_league.sort(key=_sort_key)
    england.sort(key=_sort_key)
    all_matches = premier_league + england
    return {
        "status": "ok",
        "updated": int(time.time()),
        "premier_league": premier_league[:_MAX_MATCHES_PER_LIST],
        "england": england[:_MAX_MATCHES_PER_LIST],
        "live_count": sum(1 for match in all_matches if match["state"] == "in"),
        "liverpool": get_liverpool(),
    }


def get_scores() -> dict[str, Any]:
    """Cached fetch (30s). Errors are cached too, like travel/warnings."""
    now = time.time()
    if _SCORES_CACHE["data"] is not None and now - _SCORES_CACHE["fetched_at"] < SCORES_TTL:
        return _SCORES_CACHE["data"]
    result = fetch_all_scores()
    _SCORES_CACHE["data"] = result
    _SCORES_CACHE["fetched_at"] = now
    return result


# FP145: Liverpool next fixture, live match and recent form for the
# live pill and the Hub bento card. ESPN's team-schedule endpoint
# with ?fixture=true returns upcoming fixtures per competition; the
# plain schedule returns played Premier League matches with winner
# flags, which is where the form dots come from. Cached 15 minutes:
# fixtures and form move slowly, and the live score itself still
# comes from the 30-second scoreboard above. Any failure returns
# None fields rather than invented data.
LIVERPOOL_TEAM_ID = "364"
LIVERPOOL_COMPETITIONS = {
    "eng.1": "Premier League",
    "eng.league_cup": "Carabao Cup",
    "eng.fa": "FA Cup",
    "uefa.champions": "Champions League",
}
_LIVERPOOL_TTL = 900
_LIVERPOOL_CACHE = {"data": None, "fetched_at": 0}


def _schedule_url(league: str, fixture: bool) -> str:
    url = (
        "https://site.api.espn.com/apis/site/v2/sports/soccer/"
        f"{league}/teams/{LIVERPOOL_TEAM_ID}/schedule"
    )
    return url + "?fixture=true" if fixture else url


def _fetch_schedule(league: str, fixture: bool) -> list[dict[str, Any]]:
    response = requests.get(
        _schedule_url(league, fixture),
        headers={"User-Agent": "Kaivor-News/FP145"},
        timeout=_FETCH_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return response.json().get("events") or []


# FP233: UK broadcasters only. ESPN broadcast data is US-first
# (Peacock, USA Network...); a US channel must never be presented
# as the UK channel, so anything not recognisably UK is dropped
# and the channel stays honestly unknown.
UK_BROADCASTERS = (
    "sky sports", "tnt sports", "bbc one", "bbc two", "bbc iplayer",
    "itv1", "itv4", "itv", "amazon prime video", "prime video",
    "premier sports", "discovery+",
)


def uk_channel_from_competition(competition: dict[str, Any]) -> str | None:
    """UK TV channel named in ESPN broadcast data, or None. Pure."""
    names: list[str] = []
    for broadcast in competition.get("broadcasts") or []:
        if isinstance(broadcast, dict):
            names.extend(str(n) for n in broadcast.get("names") or [])
    for geo in competition.get("geoBroadcasts") or []:
        if isinstance(geo, dict):
            media = geo.get("media") or {}
            if isinstance(media, dict):
                names.append(str(media.get("shortName") or media.get("name") or ""))
    found = []
    for name in names:
        clean = name.strip()
        if clean and any(clean.lower().startswith(uk) or uk in clean.lower()
                         for uk in UK_BROADCASTERS):
            if clean not in found:
                found.append(clean)
    return ", ".join(found) if found else None


def _event_link(event: dict[str, Any]) -> str:
    """Real ESPN match link from the payload, or "". Pure."""
    for link in event.get("links") or []:
        if isinstance(link, dict) and str(link.get("href") or "").startswith("http"):
            rel = " ".join(link.get("rel") or []).lower()
            if "summary" in rel or "gamecast" in rel or not rel:
                return str(link["href"])
    for link in event.get("links") or []:
        if isinstance(link, dict) and str(link.get("href") or "").startswith("http"):
            return str(link["href"])
    return ""


def parse_liverpool_fixture(event: dict[str, Any], league: str) -> dict[str, Any] | None:
    """One schedule event -> Kaivor fixture dict (or None if unusable)."""
    competitions = event.get("competitions") or []
    if not competitions:
        return None
    competitors = competitions[0].get("competitors") or []
    if len(competitors) < 2:
        return None
    home = _competitor(competitors, "home")
    away = _competitor(competitors, "away")
    home_team = home.get("team") or {}
    away_team = away.get("team") or {}
    date = str(event.get("date") or competitions[0].get("date") or "")
    if not date:
        return None
    return {
        "date": date,
        "competition": LIVERPOOL_COMPETITIONS.get(league, league),
        "home": str(home_team.get("displayName") or ""),
        "home_short": str(home_team.get("shortDisplayName") or home_team.get("displayName") or ""),
        "away": str(away_team.get("displayName") or ""),
        "away_short": str(away_team.get("shortDisplayName") or away_team.get("displayName") or ""),
        "liverpool_home": str(home_team.get("id") or "") == LIVERPOOL_TEAM_ID,
        "opponent": str((away_team if str(home_team.get("id") or "") == LIVERPOOL_TEAM_ID
                         else home_team).get("displayName") or ""),
        "uk_channel": uk_channel_from_competition(competitions[0]),
        "link": _event_link(event),
    }


def pick_next_fixture(fixtures: list[dict[str, Any]], now: datetime) -> dict[str, Any] | None:
    """Earliest fixture still in the future (2h grace for a live game)."""
    upcoming = []
    for fixture in fixtures:
        try:
            when = datetime.fromisoformat(str(fixture["date"]).replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if (when - now).total_seconds() > -2 * 3600:
            upcoming.append((when, fixture))
    if not upcoming:
        return None
    upcoming.sort(key=lambda pair: pair[0])
    return upcoming[0][1]


def parse_liverpool_form(events: list[dict[str, Any]], limit: int = 5) -> list[str]:
    """Last `limit` Premier League results as W/D/L, oldest first."""
    results = []
    for event in events:  # ESPN returns newest first
        competitions = event.get("competitions") or []
        if not competitions:
            continue
        competitors = competitions[0].get("competitors") or []
        mine = next(
            (c for c in competitors if str((c.get("team") or {}).get("id") or "") == LIVERPOOL_TEAM_ID),
            None,
        )
        if mine is None:
            continue
        score = mine.get("score")
        value = score.get("value") if isinstance(score, dict) else score
        if value is None:
            continue
        others = [c for c in competitors if c is not mine]
        other_score = others[0].get("score") if others else None
        other_value = other_score.get("value") if isinstance(other_score, dict) else other_score
        if other_value is None:
            continue
        if float(value) > float(other_value):
            results.append("W")
        elif float(value) < float(other_value):
            results.append("L")
        else:
            results.append("D")
        if len(results) >= limit:
            break
    return list(reversed(results))


def fetch_liverpool() -> dict[str, Any]:
    fixtures: list[dict[str, Any]] = []
    form: list[str] = []
    with ThreadPoolExecutor(max_workers=5) as executor:
        jobs = {
            executor.submit(_fetch_schedule, league, True): ("fixture", league)
            for league in LIVERPOOL_COMPETITIONS
        }
        jobs[executor.submit(_fetch_schedule, PREMIER_LEAGUE, False)] = ("results", PREMIER_LEAGUE)
        for future in as_completed(jobs):
            kind, league = jobs[future]
            try:
                events = future.result()
            except Exception:
                continue
            if kind == "fixture":
                for event in events:
                    parsed = parse_liverpool_fixture(event, league)
                    if parsed:
                        fixtures.append(parsed)
            else:
                form = parse_liverpool_form(events)
    return {
        "next_fixture": pick_next_fixture(fixtures, datetime.now(timezone.utc)),
        "form": form,
    }


def get_liverpool() -> dict[str, Any]:
    now = time.time()
    if _LIVERPOOL_CACHE["data"] is not None and now - _LIVERPOOL_CACHE["fetched_at"] < _LIVERPOOL_TTL:
        return _LIVERPOOL_CACHE["data"]
    try:
        result = fetch_liverpool()
    except Exception:
        result = {"next_fixture": None, "form": []}
    _LIVERPOOL_CACHE["data"] = result
    _LIVERPOOL_CACHE["fetched_at"] = now
    return result
