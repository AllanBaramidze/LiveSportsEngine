from datetime import datetime

from pydantic import BaseModel

class PregameCreate(BaseModel):
    predicted_home: float
    predicted_away: float
    predicted_away_chance_loss: float
    predicted_tie: float | None
    pts_margin_diff: float
    home_expected_pts: float
    away_expected_pts: float
    matchup_quality: float
    predicted_at: datetime