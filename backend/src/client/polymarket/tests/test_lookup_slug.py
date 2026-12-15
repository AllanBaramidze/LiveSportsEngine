import httpx
import json
from src.client.polymarket.parser import parse_games, parse_market

def gammaApi(poly_slug: str):
    URL = httpx.get(f"https://gamma-api.polymarket.com/markets?slug={poly_slug}")
    formatted_json = json.dumps(URL.json(), indent=4)
    data = URL.json()
    print(formatted_json)
    # print(parse_games(data))


if __name__ == "__main__":
    # gammaApi("nba-was-bos-2026-12-14")
    gammaApi("nba-phi-orl-2026-12-14")
