"""Observed monthly return, using per-user summaries rather than summed daily users."""

from calendar import monthrange
from collections import defaultdict
from datetime import date


def month_at_offset(month: str, offset: int) -> str:
    year, number = map(int, month.split("-"))
    index = year * 12 + number - 1 + offset
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def complete_month(month: str, start: date, end: date) -> bool:
    year, number = map(int, month.split("-"))
    return start <= date(year, number, 1) and end >= date(
        year, number, monthrange(year, number)[1]
    )


def monthly_retention(rows: list[dict], start: date, end: date) -> dict:
    """First observed means within the requested scope/window, never registration."""
    monthly_users = defaultdict(set)
    monthly_uses = defaultdict(int)
    observed_months = set()
    first_month = {}
    for row in rows:
        if (
            row.get("initiator") == "administrator_recovery"
            or row.get("availability") == "unavailable"
        ):
            continue
        month = row["day"][:7]
        observed_months.add(month)
        if not row["successes"]:
            continue
        user = row["user_id"]
        monthly_users[month].add(user)
        monthly_uses[month] += row["successes"]
        first_month[user] = min(first_month.get(user, month), month)

    cohorts = defaultdict(set)
    for user, month in first_month.items():
        cohorts[month].add(user)
    usage = []
    for month in sorted(observed_months):
        active = monthly_users[month]
        new = cohorts[month]
        usage.append(
            {
                "month": month,
                "active_users": len(active),
                "newly_observed_users": len(new),
                "returning_users": len(active - new),
                "total_uses": monthly_uses[month],
                "complete_month": complete_month(month, start, end),
            }
        )

    retention = []
    for month, members in sorted(cohorts.items()):
        returns = []
        for offset in (1, 2, 3):
            target = month_at_offset(month, offset)
            measurable = (
                complete_month(target, start, end) and target in observed_months
            )
            returned = len(members & monthly_users[target]) if measurable else None
            returns.append(
                {
                    "months_later": offset,
                    "returned_users": returned,
                    "rate": returned / len(members) if measurable else None,
                }
            )
        retention.append({"month": month, "users": len(members), "returns": returns})
    return {"monthly_usage": usage, "cohorts": retention}
