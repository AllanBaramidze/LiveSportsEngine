def same_team(espn_name: str, polymarket_name: str) -> bool:
    """Whether the names mean the same team: "New York Knicks" is "Knicks" and "New York Knicks".
    The space stops "Charlotte Hornets" from matching "nets".
    """
    if not polymarket_name:
        return False
    return espn_name == polymarket_name or espn_name.endswith(" " + polymarket_name)