import asyncio
import json
from src.client.espn.espn_client import EspnClient


async def main() -> None:
    async with EspnClient() as espn:
        result = await espn.get_pre_match_predictions("basketball", "nba", "401909317")
        # print(json.dumps(result, indent=2, default=str)[:3000]) # Raw payload | works
        await get_away_team(result)


async def get_away_team(data: dict):
    stats = data["awayTeam"]["statistics"]

    win_prob = next(
        item["value"] for item in stats if item["name"] == "gameProjection"
    )
    matchup_quality = next(
        item["value"] for item in stats if item["name"] == "matchupQuality"
    )
    tcl = next(
        item["value"] for item in stats if item["name"] == "teamChanceLoss"
    )
    home_pt_diff = next(
        item["value"] for item in stats if item["name"] == "teamPredPtDiff"
    )


    print(f"win prob: {win_prob}\n mq: {matchup_quality}\n tcl: {tcl}\n home pt diff: {home_pt_diff}" )


if __name__ == "__main__":
    asyncio.run(main())