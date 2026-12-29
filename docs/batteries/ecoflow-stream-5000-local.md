# EcoFlow STREAM 5000 / AC 5000 (ES5000) — local Modbus

Profile `ecoflow_stream_5000_local` · driver `ecoflow_modbus` · connection: **local Modbus TCP** (port 502, unit 1, words high
first) · read every 10 s.

Register map from EcoFlow's official Home Assistant integration. Switch it on in the EcoFlow app: STREAM system > Energy
management > Device integration > Third-party control > Modbus TCP (off by default). Needs firmware 1.1.7.28 or later.

## Readings

One read per cycle: 9 registers from 0x0206 (load, grid, solar, battery as floats, then SOC), plus the control point.

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `load_w` | Holding 0x0206–0x0207 (+40001 on the wire), 32-bit float, W | NaN or absurd (≥ 10⁷) → none. | The house figure only as a fallback: with no grid reading and no smart meter measuring the house, a battery that measures the whole house first, else the largest load any battery reports. A 0 counts as no reading. |
| `grid_w` | 0x0208–0x0209, float W | As above. | The house grid reading under grid source `battery` (grid meter "auto" counts it as measuring the whole house). Grid-sources comparison on Diagnostics. |
| `pv_w` | 0x020A–0x020B, float W | As above. | The `… Solar power` sensor; HomePower's `Solar energy` total; remembers that the battery has panels (for `solar: auto`); room for solar; the house figure (other inverters' solar is what is left over); solar used. |
| `power_w` | 0x020C–0x020D, float W | EcoFlow counts + charging; kept as read (the `reverse_sign` option flips only the set point). | Battery card and the `… Power` sensor; the `Battery power` total sensor; integrated every cycle into HomePower's own `… Energy charged` / `… Energy discharged` counters (`bat:<id>_in/_out`), which feed the Energy dashboard, cycles, efficiency (when the battery has no counters of its own), the savings ledger, battery losses, power-efficiency bands and plan-vs-actual; Test control and the command check (did it follow?); the learnt charge rate; the house figure (through the battery's AC side when it gives none); zero-import and peak shaving. |
| `soc` | 0x020E | Over 100 → none. | Battery card and the `… Charge` sensor; the `Home battery` % and `Stored energy` sensors (charge × capacity, all batteries); goal and schedule planning (energy still needed to reach a target); the engine's minimum-charge and reserve guards; usable energy and run time (Overview, readiness); room for solar; the savings ledger and battery losses (energy held at the start and end of a day); weekly round-trip efficiency (change in stored energy); measured capacity (`core/capacity.py`); Test control (did it move?); low-charge notification; spare-solar diverter; grid-event log; checked as bad data when outside 0–100 %. |
| `mode`, `set_power_w` | 0x1610 control point, 0x1611 battery target (signed 16-bit W) | Point 1 = HomePower sets the battery: target 0 → Hold, + → Charge, − → Discharge (× −1 with `reverse_sign`). Any other point → Auto. | Compared with what HomePower wants (`core/reconcile.py`) to decide whether a command must be sent again; shown on the battery card. |
| `ac_w` | — | Not given: worked out as solar − charging. | The house figure (`core/models.battery_ac_w`: what each battery puts into the house); solar actually used (`battery_pv_used`). |
| everything else | — | Not read over Modbus. | — |

## Identity (probe)

| Item | Taken from |
|---|---|
| Serial | 0x0003, 8 registers of text; `ES21…` = STREAM 5000, `ES22…` = STREAM AC 5000 |
| Firmware | 0x000B–0x000C (four bytes as a.b.c.d) |
| Capacity | 0x0227–0x0228 (Wh) |
| Max discharge / charge | 0x0221–0x0222 / 0x0223–0x0224 (W) |
| Minimum charge | 0x2200 |

## Control

| Wanted | Writes |
|---|---|
| Keep-alive | 0x025F = 1 at least every 20 s (the device stops following without it); refused while only reading → ignored |
| Charge / Discharge at P W | 0x1611 = ±P (≤ 32 kW, capped at the battery's limits), then 0x1610 = 1 |
| Hold | 0x1611 = 0, 0x1610 = 1 |
| Auto | Only if the point is HomePower's (1): another tool's saved point and target are put back, else 0x1611 = 0 and 0x1610 = 0 (the device's own energy management) |

The sign of 0x1611 is assumed (+ charging) until confirmed on hardware: run Test control, and tick "Reverse the charge/discharge
sign" if it moves the opposite way.

## Home Assistant sensors for this battery

Every battery gets: `… Charge` (%), `… Power` (W, + charging), `… Solar power` (W), `… Target` (what HomePower is asking of it,
or `monitor_only`), `… Energy charged` / `… Energy discharged` (kWh, HomePower's counting), `… Round-trip efficiency` (%),
`… Cycles`, `… State of health` (%, where the battery reports one) and `… Measured capacity` (kWh, HomePower's measurement).
It also counts in the whole-home sensors (`Battery power`, `Stored energy`, `Home battery`, `House power`, the energy totals and savings).

## What HomePower works out from these readings

| Figure | How it is worked out | Where it is used |
|---|---|---|
| Battery AC side (`battery_ac_w`) | The AC figure the battery reports (see `ac_w` above); with none, its solar less its charging (`pv_w − power_w`). | The house figure, the Flow tab. |
| House use now | Grid + every battery's AC side + solar from other inverters − what sockets on a battery's backup port draw. Fallbacks: smart meters' house figure, then a battery's own load reading. | `House power` sensor, Flow tab, `House energy used`, load profile (usual use by half-hour), solar room's learnt base load. |
| Solar used (`battery_pv_used`) | The battery's solar, capped at its AC side plus its charging (clipped solar its inverter could not use is left out). | `Solar energy used` sensor, self-consumption. |
| Energy charged / discharged | `power_w` integrated over time every cycle (trapezium rule; a gap longer than a few minutes is not filled). | `… Energy charged` / `… Energy discharged` sensors, Energy dashboard. |
| Stored energy | charge % × the capacity set for the battery. | `Stored energy`, run time, readiness, losses, savings ledger. |
| Usable energy | (charge % − minimum charge) × capacity. | Overview run time, readiness, export budget. |
| Cycles | Energy discharged ÷ capacity: from the battery's own lifetime discharge counter where it has one, else HomePower's. | `… Cycles` sensor, wear-aware sharing between batteries. |
| Round-trip efficiency | Discharged ÷ charged over the recorded life, from HomePower's counting on the AC side. The battery's own lifetime counters (which count at the cells and read near 100 %) are used only while the energy check shows HomePower's counting clearly short of them two days running. Weekly figure: (out + change in stored energy) ÷ in, per ISO week, on one source only. | `… Round-trip efficiency` sensor, Insights > Health, the value of storing a kWh, efficient-first sharing, degraded-efficiency alert. |
| Measured capacity | From long charges and discharges: energy counted against the change in charge %. | `… Measured capacity` sensor, Insights > Health. |
| Savings | Each kWh discharged valued at the price it avoided, less what it cost to charge (average cost of the energy held). | `Savings today/this month`, `Battery savings`, Insights. |
| Losses | Energy in − energy out − (stored at end − stored at start), per day; plus energy lost while idle. | Insights > Battery losses (when switched on). |
| Availability | Share of the day the battery answered, dropouts, longest gap. | Insights > Readings, daily summary. |
| Energy check | HomePower's daily counted in/out against the battery's own lifetime counters, where it has them. | Insights > Energy check; a message when HomePower counts clearly less. |

## Conventions

* HomePower's sign: **power is + while charging, − while discharging**; grid is + while importing. Readings are turned round
  where the battery counts the other way, so everything downstream uses one convention.
* A reading the battery does not give is `None` (unknown), never 0: features that need it switch off rather than guess.
* The panel's battery sheet (the cog on a battery card) lists every raw value the battery answered, named as the vendor's own
  documents and Home Assistant integrations name them (`core/device_details.py`), so anything not described here can still be seen.
* All readings go into the bug-report file with serial numbers, addresses and keys removed.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
