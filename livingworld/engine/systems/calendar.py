"""Calendar: marks new years and seasons. Bookkeeping only; changes no state."""

from __future__ import annotations

from livingworld.engine.events import EventType, TurnContext, register

NAME = "calendar"
SEASONS = {3: "spring", 6: "summer", 9: "autumn", 12: "winter"}

register(EventType("calendar.year_began", NAME, None, bookkeeping=True))
register(EventType("calendar.season_began", NAME, None, bookkeeping=True))


def run(ctx: TurnContext) -> None:
    year, month = ctx.date.year, ctx.date.month
    if month == 1:
        ctx.emit("calendar.year_began", details={"year": year}, summary_params={"year": year})
    if month in SEASONS:
        ctx.emit(
            "calendar.season_began",
            details={"season": SEASONS[month], "year": year},
            summary_params={"season": SEASONS[month], "year": year},
        )
