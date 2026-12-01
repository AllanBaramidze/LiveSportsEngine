"""Pure functions that turn raw ESPN JSON into the app's own types.

No network and no database here, so every function can be tested against a saved JSON file.
The client fetches, these functions interpret, and the service decides what to store.
"""

from datetime import datetime
from typing import Any

from src.schemas.espn_observation import EspnObservationCreate
from src.schemas.match import MatchCreate
from src.schemas.pregame import PregameCreate

def parse_pregame(data: dict[str, Any]) -> PregameCreate:
    """Turn ESPN's `/predictor` JSON into a `PregameCreate` told from home and away's sides.

    ESPN writes the statistics from one team's point of view: `team...` values belong to that
    team and `opp...` values to its opponent. The home block is used when it has statistics
    (as in NFL), otherwise the away block (as in NBA), and the values are assigned to home and
    away accordingly.

    Args:
        data: Response of the core `/predictor` endpoint.

    Returns:
        The game's prediction. Tie chance and expected points are `None` when ESPN sends none.

    Raises:
        KeyError: A required block or statistic is missing.
        pydantic.ValidationError: A value has the wrong type.
    """
    # Which block has the stats? NFL has them under homeTeam, NBA has only awayTeam
    stats_are_home = "statistics" in data["homeTeam"]
    side = "homeTeam" if stats_are_home else "awayTeam"
    values = {stat["name"]: stat["value"] for stat in data[side]["statistics"]}

    # Read them all
    team_prob = values["gameProjection"]
    opp_prob = values["teamChanceLoss"]
    team_margin = values["teamPredPtDiff"]
    team_pts = values.get("teamExpectedPts")
    opp_pts = values.get("oppExpectedPts")

    # Translate them
    if stats_are_home:
        home_prob, away_prob = team_prob, opp_prob
        home_pts, away_pts = team_pts, opp_pts
        home_margin = team_margin
    else:
        home_prob, away_prob = opp_prob, team_prob
        home_pts, away_pts = opp_pts, team_pts
        home_margin = -team_margin

    return PregameCreate(
        predicted_home=home_prob,
        predicted_away=away_prob,
        predicted_tie=values.get("teamChanceTie"),
        pts_margin_diff=home_margin,
        home_expected_pts=home_pts,
        away_expected_pts=away_pts,
        matchup_quality=values["matchupQuality"],
        predicted_at=data["lastModified"],
    )


def parse_scoreboard(data: dict[str, Any], league: str, sport: str) -> list[MatchCreate]:
    """Turn a raw ESPN scoreboard payload into `MatchCreate` objects, one per event.

    Home and away are read from each competitor's `homeAway` field, because the order of
    `competitors` is not reliable. `sport` and `league` are not in ESPN's JSON in a usable
    form, so the caller passes them in.

    Args:
        data: Scoreboard JSON for one league and one day.
        league: League code, e.g. `nba`.
        sport: ESPN sport name, e.g. `basketball`.

    Returns:
        The games in ESPN's order; empty if the day has no events.
    """
    games = []
    for event in data.get("events", []):
        competitors = event["competitions"][0]["competitors"]
        # competitors[0] isn't always home, instead using ESPN's homeAway field.
        teams = {c["homeAway"]: c["team"]["displayName"] for c in competitors}
        sides = {c["homeAway"]: c for c in event["competitions"][0]["competitors"]}
        away, home = sides["away"], sides["home"]
        games.append(
            MatchCreate(
                espn_id=event["id"],
                league=league,
                sport=sport,
                matchup=event["name"],
                status=event["status"]["type"]["state"],
                home_team=teams["home"],
                home_score=home["score"],
                away_team=teams["away"],
                away_score=away["score"],
                date=event["date"],  # pydantic parses ESPN's ISO string into a datetime
            )
        )
    return games


def parse_state(data: dict[str, Any]) -> str:
    """Read a game's state from ESPN's core `/status` JSON.

    Args:
        data: Response of the core `/status` endpoint (also `status` in `get_game_info`).

    Returns:
        `"pre"` (not started), `"in"` (live) or `"post"` (finished).
    """
    return data["type"]["state"]


def parse_observations(data: dict[str, Any], espn_id: str, ingest_time: datetime) -> list[EspnObservationCreate]:
    """Pair each reading with its play and build the rows for `espn_observations`.

    ESPN keeps two lists per game, win-probability readings and plays, matched by play id.
    The reading carries the probabilities; the play carries the time, period, clock and score.

    Args:
        data: Result of `EspnClient.get_game_info` (`readings`, `plays` and `count` are used).
        espn_id: ESPN event id of the game.
        ingest_time: When the data was received (UTC); set by the caller, since it is not in
            ESPN's JSON.

    Returns:
        One observation per reading, in the order given (oldest to newest). A reading whose
        play is missing from `data` is skipped; it is picked up again on a later poll.
    """
    plays_by_id = {play["id"]: play for play in data["plays"]}  # lookup table, built once

    observations = []
    for reading in data["readings"]:  # one reading at a time (oldest → newest)
        play_id = reading["play"]["$ref"].split("/plays/")[1].split("?")[0]
        play = plays_by_id.get(play_id)
        if play is None:  # its play isn't in this poll yet
            continue  # skip it; the next poll retries

        clock_info = play.get("clock")
        clock = clock_info["displayValue"] if clock_info else None

        observations.append(
            EspnObservationCreate(
                espn_id=espn_id,
                play_id=play["id"],
                wall_clock=play["wallclock"],
                period=play["period"]["number"],
                clock=clock,
                espn_home_prob=reading["homeWinPercentage"],
                espn_tie_prob=reading.get("tiePercentage"),
                espn_away_prob=reading["awayWinPercentage"],
                ingest_time=ingest_time,
                espn_reading_count=data["count"],
                home_score=play["homeScore"],
                away_score=play["awayScore"],
            )
        )
    return observations