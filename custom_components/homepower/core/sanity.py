"""Plain checks that a battery is really doing what it was told, and that its readings agree with the house meter.

No Home Assistant imports, so they are unit-tested directly.
"""
from __future__ import annotations
from typing import Any

CHARGING_W = 50          # below this a battery told to charge is not really charging
STUCK_AFTER_S = 20 * 60  # told to charge, but nothing happened for this long
SIGN_MIN_W = 300         # both readings must be clearly away from zero before their signs are compared


class ChargeWatch:
    """Notices a battery that was told to charge, accepted the command, and then did nothing (state bytes say Charge,
    power and charge level say otherwise). One entry per battery."""

    def __init__(self, after_s: float = STUCK_AFTER_S) -> None:
        self.after_s = after_s
        self._since: dict[str, tuple[float, float]] = {}      # id -> (when it started waiting, charge level then)

    def stuck(self, did: str, wanted: bool, soc: float | None, power_w: float | None, target: float | None, now_s: float) -> bool:
        if (not wanted or soc is None or (target is not None and soc >= target - 1)
                or (power_w is not None and power_w >= CHARGING_W)):
            self._since.pop(did, None)
            return False
        since, soc0 = self._since.setdefault(did, (now_s, soc))
        if soc >= soc0 + 1:                                   # the level is rising: it is charging, whatever the power says
            self._since[did] = (now_s, soc)
            return False
        return now_s - since >= self.after_s

    def forget(self, did: str) -> None:
        self._since.pop(did, None)


LEAK_W, LEAK_PCT = 100, 3     # told to hold, but giving this much all the while, and the charge level down by this much


class HoldWatch:
    """Notices a battery that was told to hold its charge, and goes on discharging (#1196). One entry per battery."""

    def __init__(self, after_s: float = STUCK_AFTER_S) -> None:
        self.after_s = after_s
        self._since: dict[str, tuple[float, float]] = {}      # id -> (since when it has been giving power, charge level then)

    def leaking(self, did: str, held: bool, soc: float | None, power_w: float | None, own_sockets_w: float | None, now_s: float) -> bool:
        if not held or soc is None or power_w is None or -power_w - (own_sockets_w or 0.0) < LEAK_W:
            self._since.pop(did, None)
            return False
        since, soc0 = self._since.setdefault(did, (now_s, soc))
        return now_s - since >= self.after_s and soc <= soc0 - LEAK_PCT

    def forget(self, did: str) -> None:
        self._since.pop(did, None)


DISAGREE_MIN_W, DISAGREE_SHARE = 300.0, 0.3


def readings_disagree(a: float | None, b: float | None, min_w: float = DISAGREE_MIN_W, share: float = DISAGREE_SHARE) -> bool:
    """Two readings that should both be the house's grid power (+ importing) clearly differ: by more than `min_w` and more
    than `share` of the larger. Readings taken a few seconds apart differ a little; one that measures something else (a
    battery's own socket, another building) differs a lot, or points the other way."""
    if a is None or b is None:
        return False
    gap = abs(a - b)
    return gap > min_w and gap > share * max(abs(a), abs(b))


# Readings of one grid taken seconds apart, while the batteries or a cooker swing it by a kilowatt, differ by over 300 W time and
# again but as often up as down: over the hour the middle difference and the average one stay near nothing. A meter on some of
# the house's circuits is off in one direction. (A week of a real house's grid meter against its Glow: 98 % of the time judged
# right, 78 % by the single samples alone, #871.)
SWING_MIN_SAMPLES, SWING_MEDIAN_W, SWING_MEAN_W = 30, 100.0, 200.0


def same_but_swinging(both: list[tuple[float, float]]) -> bool:
    """Two readings whose samples differ only by when each was taken."""
    if len(both) < SWING_MIN_SAMPLES:
        return False
    gaps = sorted(x - y for x, y in both)
    return abs(gaps[len(gaps) // 2]) <= SWING_MEDIAN_W and abs(sum(gaps) / len(gaps)) <= SWING_MEAN_W


def mirror_images(a: float | None, b: float | None, min_w: float = DISAGREE_MIN_W) -> bool:
    """Two readings of the same thing that are each other turned round (+1.2 kW against -1.2 kW, give or take): one of them
    reads the wrong way round, rather than measuring something else."""
    if a is None or b is None or min(abs(a), abs(b)) < min_w or (a > 0) == (b > 0):
        return False
    return abs(a + b) <= 0.25 * max(abs(a), abs(b))


REVERSED_MIN_W = 200.0


def cannot_export(night: bool, battery_out_w: float, solar_w: float) -> bool:
    """With nothing that makes power (night, no battery discharging, no solar measured) a house cannot export: a grid
    reading that says it does reads the wrong way round."""
    return night and battery_out_w < 50 and solar_w < 20


def grid_sign_mismatch(meter_w: float | None, device_w: float | None, min_w: float = SIGN_MIN_W) -> bool:
    """The house meter and a battery's own grid reading point opposite ways by a clear margin (import is positive for both)."""
    if meter_w is None or device_w is None or abs(meter_w) < min_w or abs(device_w) < min_w:
        return False
    return (meter_w > 0) != (device_w > 0)


def cycling_margin(buy: float, avoided: float, efficiency: float, wear: float = 0.0) -> dict[str, Any]:
    """What storing one kWh is worth: `buy` is what it costs to charge it, `avoided` what the energy would otherwise cost
    (or earn if exported) when it is used later, `efficiency` the battery's round trip (0-1), `wear` what cycling a kWh
    through the battery costs in wear. Prices in the same unit."""
    eff = min(1.0, max(0.05, efficiency))
    wear = max(0.0, wear)
    net = avoided * eff - buy - wear
    return {"net_per_kwh": round(net, 4), "worth_it": net > 0, "break_even_price": round((buy + wear) / eff, 4),
            "efficiency_pct": round(eff * 100, 1), "wear_per_kwh": round(wear, 4)}


# ---------------------------------------------------------------- batteries that cannot be told a power


class RateLearner:
    """Learns the power a battery really charges at when it picks its own rate (EcoFlow): the median of recent readings
    taken while it was told to charge. Until it has enough samples the per-model estimate is used."""

    MIN_SAMPLES = 6
    KEEP = 20
    MIN_W = 500          # slower than this is a battery tapering or being throttled, not its rate
    SLOWS_PCT = 80       # one charging hard slows from about here: with a rate known, readings above do not change it (#885)

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self.rates: dict[str, int] = {k: int(v) for k, v in (data.items() if isinstance(data, dict) else ())
                                      if isinstance(v, (int, float)) and 1 <= v < 1e6}     # (under 1 W: 0 once whole, then divided by)
        self._samples: dict[str, list[float]] = {}

    def observe(self, did: str, charging_wanted: bool, power_w: float | None, soc: float | None) -> bool:
        """Returns True when the learned rate for this battery changed (so the caller can save it)."""
        if not charging_wanted or power_w is None or power_w < self.MIN_W or (soc is not None and soc >= (self.SLOWS_PCT if did in self.rates else 97)):
            return False
        s = self._samples.setdefault(did, [])
        s.append(float(power_w))
        del s[:-self.KEEP]
        if len(s) < self.MIN_SAMPLES:
            return False
        med = sorted(s)[len(s) // 2]
        old = self.rates.get(did)
        if old is None or abs(med - old) / old >= 0.10:
            self.rates[did] = int(round(med, -1))
            return True
        return False

    def forget(self, did: str) -> None:
        self.rates.pop(did, None)
        self._samples.pop(did, None)


def next_unconfirmed(unconfirmed: int, waited: int, remaining: bool, slow: bool, grace: int = 1) -> tuple[int, int]:
    """After a command the battery still disagrees. A slow (cloud) battery gets one cycle's grace before that counts as
    'not following commands'. Returns the new (unconfirmed, waited)."""
    if not remaining:
        return 0, 0
    if slow and waited < grace:
        return unconfirmed, waited + 1
    return unconfirmed + 1, waited


class CommandBudget:
    """At most `limit` non-Auto commands per battery per day, so a flapping plan cannot hammer a rate-limited cloud."""

    def __init__(self, limit: int = 150, data: dict[str, Any] | None = None) -> None:
        self.limit = limit
        self._n: dict[str, tuple[str, int]] = {}
        for did, kept in (data or {}).items():          # (a damaged one counts as none sent)
            if isinstance(kept, list) and len(kept) == 2 and isinstance(kept[0], str) and type(kept[1]) is int:
                self._n[did] = (kept[0], kept[1])

    def dump(self, day: str) -> dict[str, Any]:
        """To keep over a restart: the day's commands are the day's (#1393), and those of other days nobody's (#1422)."""
        return {did: list(v) for did, v in self._n.items() if v[0] == day}

    def used(self, did: str, day: str) -> int:
        """How many of today's commands this battery has had."""
        d, n = self._n.get(did, (day, 0))
        return n if d == day else 0

    def spent(self, did: str, day: str) -> bool:
        """Has this battery had all of today's commands?"""
        return self.used(did, day) >= self.limit

    def wait_s(self, did: str, day: str) -> float:
        """How long a hold that comes and goes is to last, for the commands to last the day: not at all while most of them are left, ten
        minutes once few are (#1387), and an hour for the last ones, or the night had them all. A longer one from the start left a battery
        half empty beside a heat pump that turns every few minutes (#1391)."""
        share = self.used(did, day) / self.limit
        return 0.0 if share < 0.4 else 120.0 if share < 0.8 else 600.0 if share < 0.9 else 3600.0

    def allow(self, did: str, day: str, is_auto: bool) -> bool:
        d, n = self._n.get(did, (day, 0))
        if d != day:
            d, n = day, 0
        if is_auto:
            return True                    # handing a battery back is always allowed
        if n >= self.limit:
            self._n[did] = (d, n)
            return False
        self._n[did] = (d, n + 1)
        return True


# Anker's own words (issues 76, 81 and 124 of anker-charging/ha-anker-solix-official): a Solarbank's Modbus server stops while the battery
# cannot reach Anker's cloud, and returns when it can again. Confirmed by Anker as a firmware defect, for these two models.
_CLOUD_DEPENDENT = ("anker_e5000_pro", "anker_solarbank_max_ac")
SOLARBANK_CLOUD_HINT = ("The Solarbank 4 and Max AC stop answering on your network while they cannot reach Anker's cloud, even if the app showed them online "
                        "a moment ago. Opening the Anker app, or the battery getting its internet connection back, brings it back. Anker has confirmed this as a "
                        "firmware defect and is rolling out a fix; it is not a HomePower setting.")


def offline_hint(kind: str | None, shared_with: list[str] | None = None, host: str = "", serial: bool = False) -> str | None:
    """Why a battery of this kind may be unreachable even though it is working, when that is known; else None. shared_with:
    the other integrations set up at the same address (an Anker battery takes one Modbus connection at a time, #536). serial:
    HomePower knows the battery's serial number, so it can find the battery at a new address by itself."""
    out = [SOLARBANK_CLOUD_HINT] if kind in _CLOUD_DEPENDENT else []
    if shared_with and str(kind or "").startswith("anker"):
        out.insert(0, f"{' and '.join(shared_with)} also {'reads' if len(shared_with) == 1 else 'read'} this battery at {host or 'its address'}: "
                      "an Anker battery answers one Modbus connection at a time, so they keep knocking each other off. Remove it from one "
                      "of them (HomePower reads everything it needs itself).")
    if host:                # reached at an IP address: the router may have given it a new one (#536)
        out.append("If the router has given it a new IP address, "
                   + ("HomePower finds it there by its serial number once it has been silent ten minutes (Settings > Find batteries "
                      "automatically). " if serial or str(kind or "").startswith("anker") else
                      "type the new address on the Inverters tab (Edit): this battery has not told HomePower its serial number, so it cannot be "
                      "recognised at another address. ")
                   + FIXED_IP_HINT)
    return " ".join(out) or None


FIXED_IP_HINT = ("Giving it a fixed IP address in your router (a DHCP reservation, in the router's settings) keeps it at the same "
                 "address, so this cannot happen.")


def _bare_host(v: Any) -> str:
    """An address as another integration may store it (http://192.168.1.50:502/, a host name in capitals) as the bare host."""
    h = str(v or "").strip().lower().split("://", 1)[-1].split("/", 1)[0]
    if h.startswith("["):                                   # [fe80::1]:502
        return h[1:].split("]", 1)[0]
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h   # (more than one colon: a bare IPv6 address, no port)


def shared_address(entries: list[tuple[str, dict[str, Any]]], host: str) -> list[str]:
    """The titles of other integrations' entries (title, data) set up at this address, each once."""
    keys = ("host", "ip_address", "ip", "address")
    want = _bare_host(host)
    out: list[str] = []
    for title, data in entries:
        if want and any(_bare_host(data.get(k)) == want for k in keys) and title not in out:
            out.append(title)
    return out


def explain_idle(*, control_enabled: bool, paused: bool, dry_run: bool, online: bool, off_grid: bool, protected: bool,
                 last_error: str | None, guard_held: bool, unconfirmed: int, awaiting_confirm: bool = False, hint: str | None = None,
                 read_only: bool = False) -> str | None:
    """The main reason a battery is not being driven right now, in plain words (None = nothing is in the way)."""
    if not online:
        return "Offline: HomePower cannot read it." + (" " + hint if hint else "")
    if off_grid:
        return "The grid is down: the battery runs the house itself and gets no commands."
    if read_only:
        return "This battery can only be read: there is nothing for HomePower to send it."
    if not control_enabled:
        return "Monitor only: 'Let HomePower send commands' is off for this battery."
    if paused:
        return "HomePower is paused."
    if dry_run:
        return "Test run is on: plans are worked out but nothing is sent."
    if awaiting_confirm:
        return "Waiting for you to allow the first command to this battery (button on its card)."
    if protected:
        return "The battery's own protection is active; HomePower does not override it."
    if last_error:
        return last_error
    if guard_held:
        return "Held by the software charge limit."
    if unconfirmed:
        return "The last command is not confirmed by the battery yet."
    return None


def reverse_fix(key: str, flipped: set[str] | frozenset[str] = frozenset()) -> str:
    """What turns a whole-house grid reading the other way round, for a reading HomePower takes as reversed: `flipped` holds
    the readings set to read reversed now (a smart meter's grid part with Reverse ticked; "inuse" with the grid sensor's
    'positive when exporting' ticked), whose fix is to untick it, not tick it."""
    if key.startswith("meter."):
        return "untick Reverse on its grid part (it is ticked)" if key in flipped else "tick Reverse on its grid part"
    if key == "inuse" and "inuse.glow" in flipped:       # the Glow cloud sensor, found by itself: it is turned round only once picked
        return "pick it in Settings > Grid meter as the grid sensor and tick 'positive when exporting'"
    if key == "inuse":
        return ("untick 'positive when exporting' in Settings > Grid meter (it is ticked)" if key in flipped
                else "tick 'positive when exporting' in Settings > Grid meter")
    return "check which way round it is set up"


def judge_grid_sources(samples: list[dict[str, float]], names: dict[str, str], prefer: str | None = None,
                       flipped: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:
    """Which whole-house grid reading is right, from samples taken together (each: source key -> watts). The reference is
    the Glow display (the supplier's own meter) when it is among them, else the reading that agrees with the most others.
    Each source: its latest and average reading, how often it agreed with the reference, whether it is the reference turned
    round, and what to do about one that is off."""
    keys = sorted({k for s in samples for k in s})
    if len(keys) < 2 or len(samples) < 3:
        return {"reference": None, "sources": []}

    def agree(a: str, b: str) -> float | None:
        both = [(s[a], s[b]) for s in samples if a in s and b in s]
        return None if len(both) < 3 else sum(1 for x, y in both if not readings_disagree(x, y)) / len(both)

    if "glow" in keys:
        ref = "glow"
    else:
        score = {k: sum(v for o in keys if o != k and (v := agree(k, o)) is not None) for k in keys}
        ref = max(keys, key=lambda k: (score[k], k == prefer, k == "inuse"))     # a tie: the reading in use
    undecided = "glow" not in keys and len(keys) == 2          # two readings and no supplier's meter: either could be wrong
    out = []
    for k in keys:
        vals = [s[k] for s in samples if k in s]
        a = None if k == ref else agree(k, ref)
        both = [(s[k], s[ref]) for s in samples if k in s and ref in s]
        # judged on the samples clear of zero only: near 0 W (batteries holding the grid there) two readings agree whichever
        # way round one of them is, so counting those would hide a meter that is turned round behind its "agreeing" ones
        telling = [(x, y) for x, y in both if min(abs(x), abs(y)) >= DISAGREE_MIN_W]
        mirrored = k != ref and len(telling) >= 3 and sum(1 for x, y in telling if mirror_images(x, y)) >= 0.6 * len(telling)
        swinging = a is not None and a < 0.9 and same_but_swinging(both)
        if k == ref:
            verdict = "reference"
        elif a is None:
            verdict = "not enough readings yet"
        elif mirrored:
            verdict = ("reads the wrong way round: " + reverse_fix(k, flipped)) if k.startswith("meter.") or k == "inuse" else "reads the wrong way round"
        elif a >= 0.9:
            verdict = "agrees"
        elif swinging:
            verdict = "agrees on average (single readings are taken seconds apart, while the power swings)"
        elif undecided:
            verdict = ("disagrees with the reading in use: one of the two does not measure the whole house (with a third reading, "
                       "such as a Glow display, HomePower can tell which)")
        elif k.startswith(("bat.", "cloud.")):
            verdict = "does not measure the whole house: set Inverters > a battery > Edit > Limits > \"Does this battery's meter measure the whole house?\" to No"
        elif k.startswith("meter."):
            verdict = "does not measure the whole house: check which part its grid clamp is on (or set that part to something else)"
        else:
            verdict = "does not match: check the sensor picked in Settings > Grid meter"
        out.append({"key": k, "name": names.get(k, k), "now_w": round(vals[-1]), "avg_w": round(sum(vals) / len(vals)),
                    "agree_pct": None if a is None else round(100 * a), "ok": k == ref or (a is not None and (a >= 0.9 or swinging) and not mirrored),
                    "verdict": verdict})
    out.sort(key=lambda x: (x["key"] != ref, x["ok"], x["name"]))
    return {"reference": ref, "reference_name": names.get(ref, ref), "sources": out}
