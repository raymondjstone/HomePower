"""Common data model shared by all device adapters."""
from __future__ import annotations
from typing import Any

from dataclasses import dataclass, field
from enum import StrEnum


class Mode(StrEnum):
    """Manufacturer-neutral operating modes."""

    AUTO = "auto"            # device's own self-consumption logic
    CHARGE = "charge"        # force charge (from grid/solar)
    DISCHARGE = "discharge"  # force discharge
    HOLD = "hold"            # idle: neither charge nor discharge


@dataclass(frozen=True, slots=True)
class Capabilities:
    """Per-device limits. Never assume two devices share these."""

    capacity_wh: int
    max_charge_w: int
    max_discharge_w: int
    min_soc: int = 0
    supported_modes: frozenset[Mode] = frozenset(Mode)
    power_control: bool = True   # False: Charge is on/off only (the battery picks its own rate), so surplus-tracking is not possible


@dataclass(frozen=True, slots=True)
class Desired:
    """What the controller wants a device to be doing."""

    mode: Mode = Mode.AUTO
    power_w: int | None = None      # charge/discharge setpoint
    target_soc: int | None = None   # stop charging at this SOC
    reserve_soc: int | None = None  # don't discharge below this


@dataclass(frozen=True, slots=True)
class Pack:
    """One battery pack of a battery that takes several (an X1's 5 kWh modules), as the battery reports it."""

    n: int                                  # its place, from 1
    model: str | None = None
    serial: str | None = None
    software: str | None = None
    capacity_kwh: float | None = None       # rated
    status: str | None = None               # charging / discharging / standby / sleep / SOC/SOH correction / heating
    voltage_v: float | None = None
    power_w: float | None = None            # + charging, - discharging (a moment's reading: it jumps about)
    soc: float | None = None
    soh: float | None = None
    temp_min_c: float | None = None
    temp_max_c: float | None = None


@dataclass(frozen=True, slots=True)
class Actual:
    """Read-back state from a device."""

    online: bool
    soc: float | None = None
    power_w: float | None = None    # + charging, - discharging
    mode: Mode | None = None
    set_power_w: int | None = None
    target_soc: int | None = None
    reserve_soc: int | None = None
    protected: bool = False         # manufacturer protection/calibration active
    grid_w: float | None = None     # house grid power if the device can see it (+ importing)
    pv_w: float | None = None
    grid_metered: bool | None = None  # X1: its external grid meter answers (status 10631 = 0); False = its grid figure is no meter reading. A large Sunsynk: False until its scale is known (#1394)
    pv_ext_w: float | None = None   # solar from another inverter that the battery's own meter measures (Anker 10004, Sigenergy 30194, a Sessy's clamps, a GX's PV inverters); never in pv_w
    # what the battery puts out on its AC side now (+ into the house, - taken from it: its own solar and battery together),
    # when the battery says (Solarbank 10006, an X1's inverter PV less its charging, a STREAM's onGridPwr). None: worked out
    # as its solar - its charging. Weak solar its inverter cannot start on (clipped) reads in pv_w but is not in this.
    ac_w: float | None = None
    ac_port_apart: bool = False     # its ac_w is its grid side only, its backup port not in it (a STREAM 5000's onGridPwr: #318)
    load_w: float | None = None
    limits: tuple[Any, ...] | None = None     # the battery's own (charge limit %, discharge limit %, backup reserve %, backup on) - Solarbank; EcoFlow (charge, discharge, None, False)
    firmware: str | None = None     # software version the device reports (X1)
    temp_c: float | None = None     # battery temperature: an X1's coldest pack (its inverter's own is not the battery's)
    temp_zero: bool = False         # its temp_c of exactly 0 is a real reading, not a register with no value (core/cold.ZeroSeen)
    alarms: tuple[str, ...] = ()              # active alarms the device reports, as plain text (X1)
    off_grid: bool | None = None    # the device reports the grid is lost (None = it cannot tell)
    export_limit_w: float | None = None  # X1: its own export limit (10074-10076, an installer's grid-code limit) in watts, 0 = no export at all; None = off or not read (#687)
    pv_strings: tuple[tuple[float, float], ...] = ()          # X1: (volts, amps) of each of PV1-PV8 (registers 10167-10182); () = not read yet
    pv_total_w: float | None = None  # X1: the inverter's own total PV power (register 10183)
    pack_v: tuple[Any, ...] = ()              # X1: raw voltage reading of each battery pack (for the health trend)
    packs: tuple[Pack, ...] = ()              # X1: each battery pack, as it reports it (read every few minutes)
    rated_kwh: float | None = None  # Anker: the battery's rated capacity as it reports it, expansion batteries included (10250)
    inner_temp_c: float | None = None  # the health trend's "running hot" check: an X1's inverter's, others' hottest cell or electronics
    gone: bool = False              # not read, and known to be off the network (not just a refused or unanswered request)
    own_kwh: tuple[float, float] | None = None   # the battery's own lifetime (charged, discharged) kWh, where it reports them
    soh: float | None = None        # the state of health (%) the battery reports, where it does (X1, EcoFlow)
    status: str | None = None       # Anker: the system's own status (on_grid / off_grid / standby / fault, register 10000)
    avail_charge_w: float | None = None      # Anker: the charging power available now (10036, it falls when the battery is cold)
    avail_discharge_w: float | None = None   # Anker: the discharging power available now (10038)
    maybe: tuple[Mode, ...] = ()    # mode None because its option stands for these modes alike (#562); () with mode None = not known at all
    eps_w: float | None = None      # Solarbank: what its off-grid (backup) port gives now (10233-10234)
    sockets_on: tuple[str, ...] | None = None   # EcoFlow: its own outlets switched on ("AC 1"...); () none on; None = not reported (#312)
    outlets_w: float | None = None  # EcoFlow STREAM: what its own AC outlets give now, added up (powGetSchuko1 / 2: #556)

    def could_be(self, mode: Mode) -> bool:
        """Nothing it reports says it is in another mode than this one."""
        return self.mode is mode or (self.mode is None and (not self.maybe or mode in self.maybe))
    totals: dict[str, float] | None = None   # Solarbank: the system's own lifetime kWh: charge, discharge, load, grid_in, grid_out
    not_charging: str | None = None     # why it takes no power although told to charge, where it says so (a whole sentence, #1205)
    # the setpoint's resolution where it is coarse (GoodWe's eco mode power: 1 % of the inverter's power): a set_power_w read
    # back within half a step of what was asked is the same setpoint (#490)
    set_power_step_w: float | None = None
    set_power_top_w: int | None = None      # the most its hardware takes as a set point, where that held the last one back (#760)


@dataclass(slots=True)
class DeviceConfig:
    device_id: str
    name: str
    kind: str                       # anker_x1 | anker_e5000 | ecoflow_ultra_x | ecoflow_es5000
    caps: Capabilities
    priority: int = 0               # lower = gets its power first when a total limit is shared out
    extra: dict[str, Any] = field(default_factory=dict)


def backup_port_w(a: Actual) -> float | None:
    """What a battery gives the sockets on its backup port now, from its own readings (#556): its port's power (Anker), its own
    AC outlets' (EcoFlow STREAM), or, where its AC figure is its grid side only (a STREAM 5000), what its battery and solar put
    out beyond that. None when it does not say (nor for a STREAM 5000 taking power in: its losses would count as the port's)."""
    if a.eps_w is not None:
        return max(0.0, a.eps_w)
    if a.outlets_w is not None:
        return max(0.0, a.outlets_w)
    if a.ac_port_apart and a.ac_w is not None and a.ac_w >= 0 and a.power_w is not None:
        return max(0.0, (a.pv_w or 0.0) - a.power_w - a.ac_w)
    return None


def battery_ac_w(a: Actual) -> float:
    """What a battery puts out on its AC side now (+ into the house): what it reports, else its solar less its charging (its
    power is + charging). Weak solar its inverter cannot start on is then not counted as reaching the house."""
    if a.ac_w is not None:
        return a.ac_w
    return (a.pv_w or 0.0) - (a.power_w or 0.0)


def heating_w(a: Actual) -> float | None:
    """A battery heating itself (a Solarbank in the cold): what goes into it that does not charge the battery. In: its AC side
    (when it takes power in) and its own solar; out: its battery's charge. Only while it takes power in on its AC side (as the
    Anker SOLIX Extras integration counts it): at other times the small conversion losses would read as heating. None without
    the readings it needs.
    Its backup port is not taken off (#335): while a Solarbank takes power in, the port is fed from the grid straight through
    and its AC figure (10006) leaves it out (live: 950 W in, 950 W charging, 270 W on the port); taking the port off hid any
    heating up to the port's load."""
    if a.ac_w is None or a.power_w is None:
        return None
    if a.ac_w >= 0:
        return 0.0
    return float(round(max(0.0, -a.ac_w + max(0.0, a.pv_w or 0.0) - a.power_w)))


def battery_pv_used(a: Actual) -> float | None:
    """How much of a battery's own solar (pv_w, what its panels give) it actually uses now: its AC side plus its charging,
    never more than its panels give. What its inverter loses, and weak solar it cannot start on (clipped), read in pv_w but not here. With no
    AC figure from the battery, all of it."""
    if a.pv_w is None:
        return None
    if a.ac_w is None or a.power_w is None:
        return a.pv_w
    return max(0.0, min(a.pv_w, a.ac_w + a.power_w))
