from datetime import datetime

from pydantic import BaseModel

class PregameCreate(BaseModel):
    """ESPN's pregame prediction for one game, ready to be written to its `matches` row.

    Field names match the columns on `Match`, because the repository passes them straight into
    the update.

    Attributes:
        predicted_home: Home win chance, 0 to 100 (`espn_observations` uses 0 to 1).
        predicted_away: Away win chance, 0 to 100.
        predicted_tie: Tie chance, 0 to 100; `None` when ESPN sends none.
        pts_margin_diff: Predicted point margin from home's side; positive means home is favored.
        home_expected_pts: Expected home points; `None` when ESPN sends none.
        away_expected_pts: Expected away points; `None` when ESPN sends none.
        matchup_quality: ESPN's matchup quality score.
        predicted_at: When ESPN last changed the prediction (`lastModified`).
    """

    predicted_home: float
    predicted_away: float
    predicted_tie: float | None
    pts_margin_diff: float
    home_expected_pts: float | None
    away_expected_pts: float | None
    matchup_quality: float
    predicted_at: datetime