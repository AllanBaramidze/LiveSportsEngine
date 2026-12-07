"""Create each game's Polymarket market row, then record price snapshots: fetch -> parse -> store."""

# TODO(poly 4): create market rows: for each game from the repository,
#   get_market(poly_slug) -> parse_market -> insert -> commit.
#   One bad game must not stop the others.

# TODO(poly 10): take snapshots: fetch Gamma and CLOB, parse each half, add market_id, status
#   and ingest_time, insert, commit, then write the latest price to Valkey.
#   If one request fails, still save the other half.
#   Game finished or market closed: save a last row and delete the Valkey key.
