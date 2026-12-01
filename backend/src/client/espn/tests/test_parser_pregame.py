"""
curl -s "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/401909317/competitions/401909317/predictor"
"""

NBApayload = {
  "name": "New Orleans Pelicans at Sacramento Kings",
  "shortName": "NO @ SAC",
  "lastModified": "2026-12-01T03:58Z",
  "homeTeam": {
    "team": {"$ref": "http://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/seasons/2027/teams/23"}
  },
  "awayTeam": {
    "team": {"$ref": "http://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/seasons/2027/teams/3"},
    "statistics": [
      {"name": "gameProjection", "value": 55.862, "displayValue": "55.9"},
      {"name": "matchupQuality", "value": 8.582, "displayValue": "8.582"},
      {"name": "teamChanceLoss", "value": 44.138, "displayValue": "44.1"},
      {"name": "teamPredPtDiff", "value": 1.851, "displayValue": "1.851"},
      {"name": "teamExpectedPts", "value": 117.741, "displayValue": "117.741"},
      {"name": "oppExpectedPts", "value": 115.89, "displayValue": "115.890"}
    ]
  }
}

NFLpayload = {
  "name": "Chicago Bears at Detroit Lions",
  "shortName": "CHI @ DET",
  "lastModified": "2026-11-25T22:02Z",
  "homeTeam": {
    "team": {"$ref": "http://sports.core.api.espn.com/v2/sports/football/leagues/nfl/seasons/2026/teams/8"},
    "statistics": [
      {"name": "gameProjection", "value": 55.33, "displayValue": "55.3"},
      {"name": "matchupQuality", "value": 87.423, "displayValue": "87.4"},
      {"name": "oppSeasonStrengthFbsRank", "value": 0.0, "displayValue": "0"},
      {"name": "oppSeasonStrengthRating", "value": 3.731, "displayValue": "3.7"},
      {"name": "teamChanceLoss", "value": 44.314, "displayValue": "44.3"},
      {"name": "teamChanceTie", "value": 0.356, "displayValue": ".4"},
      {"name": "teamPredPtDiff", "value": 1.357, "displayValue": "1.4"}
    ]
  },
  "awayTeam": {
    "team": {"$ref": "http://sports.core.api.espn.com/v2/sports/football/leagues/nfl/seasons/2026/teams/3"},
    "statistics": [
      {"name": "gameProjection", "value": 44.314, "displayValue": "44.3"},
      {"name": "matchupQuality", "value": 87.423, "displayValue": "87.4"},
      {"name": "oppSeasonStrengthFbsRank", "value": 0.0, "displayValue": "0"},
      {"name": "oppSeasonStrengthRating", "value": 3.828, "displayValue": "3.8"},
      {"name": "teamChanceLoss", "value": 55.33, "displayValue": "55.3"},
      {"name": "teamChanceTie", "value": 0.356, "displayValue": ".4"},
      {"name": "teamPredPtDiff", "value": -1.357, "displayValue": "-1.4"}
    ]
  }
}

from src.client.espn.parser import parse_pregame

if __name__ == "__main__":
    print(parse_pregame(NBApayload))
    print(parse_pregame(NFLpayload))



