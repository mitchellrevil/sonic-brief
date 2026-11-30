from datetime import date

from app.services.analytics.activity_retention import monthly_retention


def row(user, day, successes=1, initiator="user"):
    return {"user_id": user, "day": day, "successes": successes, "initiator": initiator}


def test_monthly_users_are_distinct_across_days_and_features_and_recovery_is_excluded():
    rows = [
        row("a", "2026-01-02"),
        row("a", "2026-01-03"),
        row("a", "2026-01-03"),
        row("b", "2026-01-10"),
        row("a", "2026-02-02"),
        row("c", "2026-02-10"),
        row("a", "2026-02-11", initiator="administrator_recovery"),
    ]
    result = monthly_retention(rows, date(2026, 1, 1), date(2026, 2, 28))
    assert result["monthly_usage"] == [
        {
            "month": "2026-01",
            "active_users": 2,
            "newly_observed_users": 2,
            "returning_users": 0,
            "total_uses": 4,
            "complete_month": True,
        },
        {
            "month": "2026-02",
            "active_users": 2,
            "newly_observed_users": 1,
            "returning_users": 1,
            "total_uses": 2,
            "complete_month": True,
        },
    ]
    assert result["cohorts"][0]["returns"][0] == {
        "months_later": 1,
        "returned_users": 1,
        "rate": 0.5,
    }


def test_return_is_a_later_calendar_month_not_continuous_use():
    rows = [row("a", "2025-12-31"), row("a", "2026-02-01"), row("b", "2026-01-20")]
    result = monthly_retention(rows, date(2025, 12, 1), date(2026, 2, 28))
    returns = result["cohorts"][0]["returns"]
    assert returns[0] == {"months_later": 1, "returned_users": 0, "rate": 0.0}
    assert returns[1] == {"months_later": 2, "returned_users": 1, "rate": 1.0}
    assert returns[2]["rate"] is None


def test_partial_and_unobserved_months_do_not_become_zero_retention():
    rows = [row("a", "2026-01-01"), row("a", "2026-03-01")]
    result = monthly_retention(rows, date(2026, 1, 1), date(2026, 3, 8))
    assert all(item["rate"] is None for item in result["cohorts"][0]["returns"])
    assert result["monthly_usage"][-1]["complete_month"] is False


def test_exposure_without_success_observes_the_month_but_does_not_activate_a_user():
    result = monthly_retention(
        [row("a", "2026-01-01"), row("b", "2026-02-01", 0)],
        date(2026, 1, 1),
        date(2026, 2, 28),
    )
    assert result["monthly_usage"][-1]["active_users"] == 0
    assert result["cohorts"][0]["returns"][0]["rate"] == 0
