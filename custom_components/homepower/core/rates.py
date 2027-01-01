"""Electricity price slots: parse them from an HA entity's attributes, or from a simple fixed tariff."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone, tzinfo
from statistics import median
from typing import Any, cast

from .clock import local_at

SLOT = timedelta(minutes=30)
_START = ("start", "valid_from", "from", "start_time", "hour", "time", "timestamp")
_END = ("end", "valid_to", "to", "end_time", "till")
_PRICE = ("value_inc_vat", "value", "price", "value_exc_vat", "rate", "price_per_kwh", "per_kwh")
_LISTS = ("prices", "data", "forecasts")       # ENTSO-E and Frank Energie, EPEX Spot, Amber


@dataclass(frozen=True, slots=True)
class Slot:
    start: datetime
    end: datetime
    price: float

    def clipped(self, lo: datetime, hi: datetime) -> "Slot | None":
        s, e = max(self.start, lo), min(self.end, hi)
        return Slot(s, e, self.price) if e > s else None


def _dt(v: Any, tz: tzinfo | None = None) -> datetime | None:
    """Parse a timestamp; one without a timezone is read in `tz` (local time), else UTC.
    Always a UTC instant: two times of one zone are compared by the clock on the wall, which goes back in the autumn (#817)."""
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    if isinstance(v, datetime):
        # "no end" (9999) and "never" (0001) as some services write them: turned to UTC they would overflow (#810)
        t: datetime = v if 1 < v.year < 9999 else v.replace(year=min(max(v.year, 2), 9998))
        return (t if t.tzinfo is not None else t.replace(tzinfo=tz or timezone.utc)).astimezone(timezone.utc)
    return None


def _first(d: dict[str, Any], keys: tuple[Any, ...]) -> Any:
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


def _missing_ends(items: list[Any], tz: tzinfo | None = None, start: tuple[str, ...] = _START, end: tuple[str, ...] = _END) -> dict[datetime, datetime]:
    """For a list that gives starts only: each entry lasts until the next one (a quarter of an hour to an hour), the last as
    long as the one before it."""
    starts = {s for it in items if isinstance(it, dict) and _first(it, end) is None and (s := _dt(_first(it, start), tz)) is not None}
    order = sorted(starts, key=lambda t: t.astimezone(timezone.utc))
    out: dict[datetime, datetime] = {}
    gap = SLOT
    for a, b in zip(order, [*order[1:], None]):
        if b is not None:
            step = b.astimezone(timezone.utc) - a.astimezone(timezone.utc)
            gap = step if timedelta() < step <= timedelta(hours=1) else SLOT
        out[a] = a.astimezone(timezone.utc) + gap
    return out


def parse_rates(attrs: dict[str, Any] | None, tz: tzinfo | None = None) -> list[Slot]:
    """Understands the common shapes: Octopus `rates`, Nord Pool style `raw_today`/`raw_tomorrow`,
    `today`/`tomorrow` lists of {start, end, value}, Energi Data Service's hours without an end, and one list of the
    coming prices (ENTSO-E, EPEX Spot, Frank Energie, Amber)."""
    attrs = attrs or {}
    lists: list[list[Any]] = []
    if isinstance(attrs.get("rates"), list):
        lists.append(attrs["rates"])
    for a, b in (("raw_today", "raw_tomorrow"), ("today", "tomorrow")):
        if isinstance(attrs.get(a), list) and attrs[a] and isinstance(attrs[a][0], dict):
            lists.append(attrs[a] + (attrs.get(b) if isinstance(attrs.get(b), list) else []))
            break
    if not lists:
        lists += [attrs[k] for k in _LISTS if isinstance(attrs.get(k), list)][:1]
    out: list[Slot] = []
    for items in lists:
        ends = _missing_ends(items, tz)
        for it in items:
            if not isinstance(it, dict):
                continue
            s, e, p = _dt(_first(it, _START), tz), _dt(_first(it, _END), tz), _first(it, _PRICE)
            if s is None or p is None:
                continue
            try:
                price = float(p)
            except (TypeError, ValueError, OverflowError):
                continue
            if price != price or abs(price) == float("inf"):
                continue                                  # "nan" / "inf": no price (it would wreck the cheapest-slot ordering)
            e = e if e is not None and e > s else ends.get(s, s + SLOT)
            out.append(Slot(s.astimezone(timezone.utc), e.astimezone(timezone.utc), price))
    # a sensor giving the same half-hours twice (`rates` and `today`/`tomorrow` both): each moment is priced once, the first
    # list's slot kept. Counted twice, the planner booked a half-hour's charging twice over and the battery finished short (#332)
    by_start = sorted(out, key=lambda x: x.start)
    if all(a.end <= b.start for a, b in zip(by_start, by_start[1:])):
        return by_start                               # (the usual case: nothing overlaps)
    kept: list[Slot] = []
    for x in out:
        if not any(x.start < k.end and k.start < x.end for k in kept):
            kept.append(x)
    kept.sort(key=lambda x: x.start)
    return kept


def _inside(tt: time, windows: list[tuple[time, time]]) -> bool:
    return any((a <= tt < b) if a < b else (tt >= a or tt < b) for a, b in windows)


def _next_edge(t: datetime, at: time) -> datetime:
    """The first `at` (local time of day) after `t`."""
    edge = local_at(t.date(), at, t.tzinfo)
    return edge if edge > t else local_at(t.date() + timedelta(days=1), at, t.tzinfo)


def cheapest_first(slots: list[Slot]) -> Callable[[Slot], tuple[Any, ...]]:
    """The order half-hours are filled in: by price, then the earliest. Those dearer than the cheapest are only for what the cheap
    hours cannot give, and of these the ones after the cheap hours began come first, then the nearest before: bought on the evening
    before, it would go round through a battery that is running the house, or be used up again before the night (#1018)."""
    low = min(slots, key=lambda s: (s.price, s.start)).start if slots else None

    def order(s: Slot) -> tuple[Any, ...]:
        early = low is not None and s.start < low
        return (s.price, early, -s.start.timestamp() if early else s.start.timestamp())
    return order


class RateTable:
    """Prices from parsed slots, with an optional fixed two-rate tariff as the fallback."""

    def __init__(self, slots: list[Slot] | None = None, peak: float | None = None, offpeak: float | None = None,
                 offpeak_start: time | None = None, offpeak_end: time | None = None,
                 extra_windows: list[tuple[time, time]] | None = None, dear: float | None = None,
                 dear_windows: list[tuple[time, time]] | None = None) -> None:
        self.slots = slots or []
        self.peak, self.offpeak = peak, offpeak
        self.offpeak_start, self.offpeak_end = offpeak_start, offpeak_end
        # every cheap period of the day (tariffs such as Cosy have several); end <= start crosses midnight
        # (a window that starts where it ends would read as cheap all day: none)
        self.windows: list[tuple[time, time]] = [(a, b) for a, b in ([(offpeak_start, offpeak_end)] if offpeak_start and offpeak_end else [])
                                                 + list(extra_windows or []) if a != b]
        # a third rate (#421): the peak hours to keep off the grid (Flux, Cosy, 100Green and the like, 16:00-19:00 say), dearer
        # than the standard rate. The hours alone still mark them (the prices may come from a sensor); the price fills them in
        self.dear = dear
        self.dear_windows: list[tuple[time, time]] = [(a, b) for a, b in (dear_windows or []) if a != b]

    def in_cheap_window(self, tt: time) -> bool:
        # (peak hours priced at the peak rate win over cheap ones typed across them, here as in the price: #421)
        return _inside(tt, self.windows) and not (self.dear is not None and _inside(tt, self.dear_windows))

    def in_dear_window(self, tt: time) -> bool:
        return _inside(tt, self.dear_windows)

    def dear_view(self, now: datetime) -> dict[str, Any] | None:
        """The peak hours for the panel: whether `now` is in one, when it ends (or the next one starts) and the hours."""
        if not self.dear_windows:
            return None
        hours = [f"{a:%H:%M}-{b:%H:%M}" for a, b in sorted(self.dear_windows)]
        t, guard = now, now + timedelta(hours=24)
        if self.in_dear_window(now.time()):
            while t < guard and self.in_dear_window(t.time()):        # back-to-back peak hours count as one
                t = min(_next_edge(t, b) for a, b in self.dear_windows if _inside(t.time(), [(a, b)]))
            return {"now": True, "until": t.isoformat(), "hours": hours, "price": self.dear}
        start = min(_next_edge(now, a) for a, _ in self.dear_windows)
        return {"now": False, "next": start.isoformat(), "hours": hours, "price": self.dear}

    def cheap_window_end(self, now: datetime) -> datetime | None:
        """When the cheap window `now` is in ends (None when `now` is not in one). Back-to-back windows count as one."""
        t, guard = now, now + timedelta(hours=24)
        if not self.in_cheap_window(t.time()):
            return None
        while t < guard:
            if not self.in_cheap_window(t.time()):
                return t
            ends = [_next_edge(t, b) for a, b in self.windows if _inside(t.time(), [(a, b)])]
            if self.dear is not None:              # a priced peak beginning inside it ends it there (#421)
                ends = [min([e] + [d for d in (_next_edge(t, a) for a, _ in self.dear_windows) if d < e]) for e in ends]
            t = max(ends)
        return t

    def next_cheap_end(self, now: datetime) -> datetime | None:
        """When the cheap window `now` is in ends, or else when the next one does (None with no cheap windows)."""
        end = self.cheap_window_end(now)
        if end is not None or not self.windows:
            return end
        a = cast(tuple[int, time], self.minutes_to_cheap(now.time()))[1]
        # outside every window, a start not still to come today is tomorrow's
        return self.cheap_window_end(local_at(now.date() + timedelta(days=int(a <= now.time())), a, now.tzinfo))

    def after_main_window(self, now: datetime) -> tuple[datetime, float] | None:
        """When the main (first typed) cheap window next ends, with any that carry straight on from it, and the hours from then
        until the next cheap one: with several a day (Cosy) the batteries only have to last to that, not a whole day (#730)."""
        if not self.windows:
            return None
        a, b = self.windows[0]
        ends = []
        for add in (-1, 0, 1):
            day = now.date() + timedelta(days=add)
            ends.append(self.cheap_window_end(local_at(day, a, now.tzinfo)) or local_at(day + timedelta(days=int(b <= a)), b, now.tzinfo))
        end = next(e for e in ends if e > now)
        gap = cast(tuple[int, time], self.minutes_to_cheap(end.time()))[0]
        return end, (gap or 1440) / 60

    def minutes_to_cheap(self, tt: time) -> tuple[int, time] | None:
        """Minutes from `tt` until the next cheap window starts (0 = it starts right now), and that start time."""
        best = None
        for a, _ in self.windows:
            m = (a.hour * 60 + a.minute - tt.hour * 60 - tt.minute) % 1440
            if best is None or m < best[0]:
                best = (m, a)
        return best

    def _fixed(self, t: datetime) -> float | None:
        if self.peak is None and self.offpeak is None and self.dear is None:
            return None
        if self.dear is not None and self.in_dear_window(t.time()):
            return self.dear                               # (peak hours win over cheap ones typed across them)
        if self.peak is None and self.offpeak is None:
            return None
        if self.offpeak is not None and self.in_cheap_window(t.time()):
            return self.offpeak
        return self.peak if self.peak is not None else self.offpeak

    def price_at(self, t: datetime) -> float | None:
        for s in self.slots:
            if s.start <= t < s.end:
                return s.price
        return self._fixed(t)

    def slots_between(self, lo: datetime, hi: datetime) -> list[Slot]:
        """Price slots covering [lo, hi): parsed ones where known, fixed-tariff half-hours elsewhere. Slot times are UTC instants;
        use .astimezone(local) for a time of day."""
        tz = lo.tzinfo
        lo_u, hi_u = lo.astimezone(timezone.utc), hi.astimezone(timezone.utc)      # real instants: a 23- or 25-hour day is stepped correctly
        out = [c for s in self.slots if (c := s.clipped(lo_u, hi_u))]
        if self.peak is None and self.offpeak is None and self.dear is None:
            return sorted(out, key=lambda x: x.start)
        covered = sorted((s.start, s.end) for s in out)
        # cheap or peak hours that begin or end off the half-hour (Economy 7 at 00:45-07:45): the price changes there too (#721)
        odd = {x.hour * 3600 + x.minute * 60 + x.second for w in (*self.windows, *self.dear_windows) for x in w if x.minute % 30 or x.second}
        t = lo_u
        while t < hi_u:
            inside = max((b for a, b in covered if a <= t < b), default=None)
            if inside is not None:
                t = inside                                 # a known price: the fixed tariff fills only around it
                continue
            local = t.astimezone(tz) if tz else t
            to_edge = timedelta(minutes=30 - local.minute % 30, seconds=-local.second, microseconds=-local.microsecond)   # to the next local half-hour
            # ...or to the next known price, whichever comes first: one that starts off the half-hour (an Intelligent Octopus
            # dispatch at 13:15, prices on the hour in a zone 45 minutes off it) is never overlapped, nor a gap left after it
            clock = local.hour * 3600 + local.minute * 60 + local.second
            end = min([hi_u, t + to_edge] + [a for a, _ in covered if a > t]
                      + [t + timedelta(seconds=(x - clock) % 86400, microseconds=-local.microsecond) for x in odd if x != clock])
            p = self._fixed(local)
            if p is not None:
                out.append(Slot(t, end, p))
            t = end
        return sorted(out, key=lambda x: x.start)         # UTC instants: subtracting two datetimes of one zone ignores a clock change


    def slots_to(self, now: datetime, by: datetime) -> tuple[list[Slot], datetime | None]:
        """`slots_between`, and where the published prices end before `by` (tomorrow's come out in the afternoon) those of the same
        time of day a day earlier, until they are out: else a night that is cheap every day is not seen before then, and an appliance
        run asked for in the morning goes by day (#912). Also the moment the estimate begins (None: all known)."""
        slots, tz = self.slots_between(now, by), now.tzinfo
        if not slots or len(self.slots) < 3 or slots[-1].end >= by.astimezone(timezone.utc):
            return slots, None
        end = since = slots[-1].end
        for s in sorted(self.slots, key=lambda x: x.start):
            a, b = ((t.astimezone(tz) + timedelta(days=1)).astimezone(timezone.utc) for t in (s.start, s.end))      # (the same time by the clock)
            if (c := Slot(a, b, s.price).clipped(end, by.astimezone(timezone.utc)) if b > a else None) is not None:
                slots.append(c)
                end = c.end
        return slots, since if end > since else None


def per_kwh_scale(unit: Any) -> float:
    """What turns a price sensor's figures into prices per kWh: a price per MWh (Nord Pool and the like can be set up to
    give EUR/MWh) is a thousandth of that a kWh; anything else is taken as it is."""
    return 0.001 if str(unit or "").strip().lower().replace(" ", "").endswith("/mwh") else 1.0


HUNDREDTHS = ("p", "pence", "c", "ct", "cent", "cents", "¢", "öre", "ore", "øre", "gbx", "rp", "rp.", "rappen", "gr", "gr.", "grosz")


def in_hundredths(money: Any) -> bool:
    """Is this unit of money a hundredth of the currency: pence, cents, öre, Rappen, grosz?"""
    m = str(money or "").strip()
    return m == "GBp" or m.lower() in HUNDREDTHS     # (the financial code for pence; GBP is pounds, #856)


def unit_kind(unit: Any) -> str | None:
    """"pence" or "main" when a price sensor's unit says which (p/kWh, c/kWh, ct/kWh; GBP/kWh, EUR/kWh, £/kWh, a price per
    MWh, which is read per kWh in main units), else None."""
    full = str(unit or "").replace(" ", "")
    u = full.lower()
    if "/" not in u or not u.endswith(("/kwh", "/mwh")):
        return None
    cur = u.rsplit("/", 1)[0]
    if u.endswith("/mwh"):
        return "main"
    if in_hundredths(full.rsplit("/", 1)[0]):
        return "pence"
    return "main" if cur else None


def cut_at(slots: list[Slot], other: list[Slot]) -> list[Slot]:
    """The slots, cut wherever `other`'s begin or end: each piece then has one price in both (export prices a quarter of an hour
    long beside an import tariff in half-hours or hours, #814)."""
    edges = sorted({t.astimezone(timezone.utc) for x in other for t in (x.start, x.end)})
    out = []
    for s in slots:
        lo = s.start
        for t in edges:
            if lo < t < s.end:
                out.append(Slot(lo, t, s.price))
                lo = t
        out.append(Slot(lo, s.end, s.price))
    return out


def dump_slots(slots: list[Slot], since: datetime) -> list[list[float]]:
    """The slots that end after `since`, to keep in a file: [start, end, price], times as seconds."""
    return [[s.start.timestamp(), s.end.timestamp(), s.price] for s in slots if s.end > since]


def load_slots(rows: Any) -> list[Slot]:
    """Slots kept by dump_slots; anything that is none is left out."""
    out = []
    for r in rows if isinstance(rows, list) else []:
        try:
            a, b, p = (float(x) for x in r)
            if a < b and abs(p) < 1e9:
                out.append(Slot(datetime.fromtimestamp(a, timezone.utc), datetime.fromtimestamp(b, timezone.utc), p))
        except (TypeError, ValueError, OverflowError, OSError):
            continue
    return out


def scaled(slots: list[Slot], k: float) -> list[Slot]:
    return slots if k == 1.0 else [Slot(s.start, s.end, s.price * k) for s in slots]


# a kWh costs 5 or more of these, and nobody counts in their hundredths (#1303)
SMALL_UNITS = ("kč", "czk", "¥", "jpy", "ft", "huf", "₹", "inr", "₩", "krw", "₴", "uah", "₺", "try", "isk", "₽", "rub", "฿", "thb", "₱", "php",
               "nt$", "twd", "rsd", "₫", "vnd", "idr", "₸", "kzt", "clp", "cop", "ars", "pkr", "lkr", "bdt", "₦", "ngn", "kes", "egp", "mkd", "amd")


def small_unit(currency: Any) -> bool:
    return str(currency or "").strip().lower() in SMALL_UNITS


def in_pounds(currency: Any) -> bool:
    """The home pays in pounds (also when no currency is given: the default): British tariffs can be compared with its own (#1312)."""
    return str(currency or "").strip().lower() in ("", "£", "gbp")


def to_main_units(price: float, unit: str = "auto") -> float:
    """Convert a rate to pounds/euros per kWh. "auto" treats values of 5 or more as pence/cents
    (UK rates are 5-70p; the same in pounds is 0.05-0.70, so the two never overlap)."""
    if unit == "pence" or (unit == "auto" and abs(price) >= 5):
        return price / 100
    return price


@dataclass(frozen=True, slots=True)
class InferredTariff:
    start: time
    end: time          # end <= start means the cheap window crosses midnight
    offpeak: float
    peak: float
    days: float        # how much history the guess is based on


def dump_inferred(t: InferredTariff) -> list[Any]:
    return [t.start.isoformat(), t.end.isoformat(), t.offpeak, t.peak, t.days]


def load_inferred(v: Any) -> InferredTariff | None:
    try:
        a, b, off, peak, days = v
        nums = [float(x) for x in (off, peak, days)]
        return InferredTariff(time.fromisoformat(a), time.fromisoformat(b), *nums) if all(abs(x) < 1e6 for x in nums) else None
    except (TypeError, ValueError):
        return None


def _bucket(t: datetime) -> int:
    return t.hour * 2 + t.minute // 30


MAX_LEVELS = 6       # more prices than this over the day: one that follows the market, not a set of rates


def infer_offpeak(samples: list[tuple[datetime, float]], until: datetime, tz: tzinfo | None = None, min_days: float = 1.0,
                  min_spread: float = 0.2) -> InferredTariff | None:
    """Find the recurring cheap (night) window from a price sensor's history.

    `samples` are (changed_at, price) pairs; each price holds until the next change (the last until `until`).
    The history is read half-hour by half-hour in local time (the price in its middle: a sensor changes seconds after the
    half-hour, and read at its first moment every window came out half an hour late, #1343), the median price per time of day is taken, and the
    longest run (it may wrap midnight) of half-hours at the lowest rate (with many prices: below the midpoint) is the cheap window. Returns None for a
    flat tariff, too little history, or prices that do not repeat as one block (e.g. a fully dynamic tariff)."""
    parsed: list[Any] = [(_dt(t, tz), p) for t, p in samples]
    pts: list[Any] = sorted(((t, p) for t, p in parsed if t is not None and p is not None), key=lambda x: x[0])
    if len(pts) < 2:
        return None
    span = until - pts[0][0]
    if span < timedelta(days=min_days):
        return None
    zone = tz if tz is not None else pts[0][0].tzinfo           # the clock the half-hours are read on
    utc = timezone.utc
    pts = [(t.astimezone(utc), p) for t, p in pts]               # stepped as real time, so 23- and 25-hour days stay whole
    until = until.astimezone(utc)
    per: list[list[float]] = [[] for _ in range(48)]
    first = pts[0][0].astimezone(zone)
    t = pts[0][0] - timedelta(minutes=first.minute % 30, seconds=first.second, microseconds=first.microsecond)
    i = 0
    while (mid_t := t + SLOT / 2) < until:
        while i + 1 < len(pts) and pts[i + 1][0] <= mid_t:
            i += 1
        if pts[i][0] <= mid_t:
            per[_bucket(t.astimezone(zone))].append(pts[i][1])
        t += SLOT
    if any(not b for b in per):
        return None
    med = [median(b) for b in per]
    lo, hi = min(med), max(med)
    if hi <= 0 or (hi - lo) / abs(hi) < min_spread:
        return None
    mid = (lo + hi) / 2
    levels = sorted(set(med))
    if len(levels) <= MAX_LEVELS:
        # a few rates, not a market price: the cheap one is the lowest (with any close to it). Flux's standard rate is half-way between its
        # other two, so by the middle a penny's rounding made 21 hours a day the cheap ones (#1227)
        mid = next(b for a, b in zip(levels, levels[1:]) if b - a >= (hi - lo) / MAX_LEVELS)
    cheap = [m < mid for m in med]
    for k in range(48):                           # a single odd half-hour inside a block is noise
        if not cheap[k] and cheap[k - 1] and cheap[(k + 1) % 48]:
            cheap[k] = True
    if all(cheap):
        return None
    # longest circular run of cheap half-hours
    first_off = next(k for k in range(48) if not cheap[k])
    best, best_start, run, run_start = 0, 0, 0, 0
    for n in range(1, 49):
        k = (first_off + n) % 48
        if cheap[k]:
            if run == 0:
                run_start = k
            run += 1
            if run > best:
                best, best_start = run, run_start
        else:
            run = 0
    if best == 0 or best < 0.6 * sum(cheap):      # cheap half-hours scattered about: not a fixed window
        return None
    idx = {(best_start + n) % 48 for n in range(best)}
    off = median([med[k] for k in idx])
    on = median([med[k] for k in range(48) if k not in idx and not cheap[k]] or [hi])
    end_b = (best_start + best) % 48
    return InferredTariff(time(best_start // 2, (best_start % 2) * 30), time(end_b // 2, (end_b % 2) * 30),
                          float(off), float(on), span.total_seconds() / 86400)
