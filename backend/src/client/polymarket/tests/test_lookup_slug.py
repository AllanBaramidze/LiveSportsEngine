# TODO(poly 1): scratch script, not a test. Save its output as a JSON fixture and write real
#   parse_market tests in backend/tests/, then delete this file.
import httpx
import json

def gammaApi(poly_slug: str):
    URL = httpx.get(f"https://gamma-api.polymarket.com/markets?slug={poly_slug}")
    formatted_json = json.dumps(URL.json(), indent=4)
    print(formatted_json)

if __name__ == "__main__":
    gammaApi("nba-bos-det-2026-12-05")
