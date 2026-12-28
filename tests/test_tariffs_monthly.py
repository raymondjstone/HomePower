"""Each tariff's cost month by month, and when another one has been cheaper for long enough to say so (core/tariffs.py)."""
import pytest

from core.tariffs import monthly, parse_tariffs


def days(month: str, n: int, kwh_per_slot: float) -> dict[str, dict[str, list[float]]]:
    return {f"{month}-{d:02d}": {"imp": [kwh_per_slot] * 48, "exp": [0.0] * 48} for d in range(1, n + 1)}


def test_a_cheaper_run_counts_only_the_months_back_to_the_last_one_that_was_not_cheaper():
    # "Flat" costs a fixed 0.30/kWh; "Standing" has a cheaper unit rate but a large daily standing charge, so it is cheaper
    # only in months of heavy use. Use: light in July, heavy August to October, November still in progress.
    ts = parse_tariffs("Flat; peak=0.30\nStanding; peak=0.20; standing=3.00")
    usage = {**days("2026-07", 31, 0.1), **days("2026-08", 31, 1.0), **days("2026-09", 30, 1.0), **days("2026-10", 31, 1.0),
             **days("2026-11", 5, 1.0)}
    out = monthly(usage, ts)
    assert out["months"] == ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
    flat, std = out["totals"]["Flat"], out["totals"]["Standing"]
    assert std[0] > flat[0] and all(std[i] < flat[i] for i in (1, 2, 3))      # dearer in July, cheaper since
    flag = out["cheaper_than_current"]
    assert flag == {"tariff": "Standing", "current": "Flat", "months": 3, "saved": round(sum(flat[i] - std[i] for i in (1, 2, 3)), 2)}

    # Only two cheaper months before a dearer one: not enough to say so.
    usage2 = {**days("2026-08", 31, 0.1), **days("2026-09", 30, 1.0), **days("2026-10", 31, 1.0), **days("2026-11", 5, 1.0)}
    assert monthly(usage2, ts)["cheaper_than_current"] is None


def test_the_tariff_that_saved_most_is_named_and_a_part_first_month_is_left_out():
    ts = parse_tariffs("Flat; peak=0.30\nA; peak=0.29\nB; peak=0.20")
    # recording began on the 20th of July: that month does not count, so August to October make the three months
    usage = {**{f"2026-07-{d}": {"imp": [1.0] * 48, "exp": [0.0] * 48} for d in range(20, 32)},
             **days("2026-08", 31, 1.0), **days("2026-09", 30, 1.0), **days("2026-10", 31, 1.0), **days("2026-11", 2, 1.0)}
    flag = monthly(usage, ts)["cheaper_than_current"]
    assert flag["tariff"] == "B" and flag["months"] == 3


def test_a_tariff_with_an_absurd_price_or_name_is_refused():
    import pytest
    from core.tariffs import parse_tariffs

    for bad in ("Go; peak=1e308", "Go; peak=0.3; export=-2000", "Go; peak=0.3; cheap=5000; window=00:30-05:30", "Go; peak=0.3; standing=-1",
                "Go; peak=0.3; standing=1001", "x" * 61 + "; peak=0.3"):
        with pytest.raises(ValueError):
            parse_tariffs(bad)
    ok = parse_tariffs("Agile; peak=0.3; cheap=-0.05; window=13:00-16:00; export=-0.02; standing=0.6\n" + "y" * 60 + "; peak=1000")
    assert ok[0]["cheap"] == -0.05 and ok[1]["peak"] == 1000, "negative prices and the largest are kept"


def test_a_compared_tariff_whose_cheap_window_starts_where_it_ends_is_refused():
    import pytest
    from core.tariffs import parse_tariffs

    with pytest.raises(ValueError, match="different times"):
        parse_tariffs("Go; peak=0.27; cheap=0.08; window=13:00-13:00")


def test_a_price_with_a_decimal_comma_or_a_currency_sign():
    """0,28 as much of Europe writes it (#1084)."""
    [t] = parse_tariffs("Go; peak=0,28; cheap=€0,07; window=00:30-05:30, 13:00-16:00; export=£ 0.15; standing=,45")
    assert (t["peak"], t["cheap"], t["export"], t["standing"], len(t["windows"])) == (0.28, 0.07, 0.15, 0.45, 2)
    assert parse_tariffs("Neg; peak=-0,02")[0]["peak"] == -0.02
    for bad in ("1,234.5", "0,28,1", "", "x"):
        with pytest.raises(ValueError, match="standing=.* is not a number"):
            parse_tariffs(f"Go; peak=0.28; standing={bad}")
