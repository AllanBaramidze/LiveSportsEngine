"""SQL for `polymarket_matches` and `polymarket_observations`. Never commits; the service does."""

# TODO(poly 3): insert a PolymarketMatchCreate (do nothing if the game already has that market),
#   and list games that need one: poly_slug set, not `post`, starting within 24 h, no row yet.

# TODO(poly 9): insert a PolymarketObservationCreate, and list the markets to poll:
#   game is `in`, or `pre` and starting within 30 min.
