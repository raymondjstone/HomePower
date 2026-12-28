# Victron GX system (read-only)

Profile `victron_gx` · driver `modbus_generic` · connection: **local Modbus TCP**, a register map you describe in JSON
(`core/modbus_map.py`) · read every 10 s.

Preset map (GX system registers, unit 100):

| Field | Register |
|---|---|
| `soc` | 843, u16 (%) |
| `power_w` | 842, i16, + charging |
| `grid_w` | 820 + 821 + 822 (L1–L3), i16, + import |

Enable it on the GX device: Settings > Services > Modbus/TCP. **Read-only**: shown and recorded, never controlled. Unverified on hardware.

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | The map's `soc` register (required) | Type u16/i16/u32/i32, `scale`, FC 3 or 4; several `addrs` are added together. | Battery card and the `… charge` sensor; the `Home battery` % and `Stored energy` sensors (charge × capacity, all batteries); goal and schedule planning (energy still needed to reach a target); the engine's minimum-charge and reserve guards; usable energy and run time (Overview, readiness); room for solar; the savings ledger and battery losses (energy held at the start and end of a day); weekly round-trip efficiency (change in stored energy); measured capacity (`core/capacity.py`); Test control (did it move?); low-charge notification; spare-solar diverter; grid-event log; checked as bad data when outside 0–100 %. |
| `power_w` | The map's `power` register (required) | `positive_is: discharging` turns it round to + charging. | Battery card and the `… power` sensor; the `Battery power` total sensor; integrated every cycle into HomePower's own `… energy charged` / `… energy discharged` counters (`bat:<id>_in/_out`), which feed the Energy dashboard, cycles, efficiency (when the battery has no counters of its own), the savings ledger, battery losses, power-efficiency bands and plan-vs-actual; Test control and the command check (did it follow?); the learnt charge rate; the house figure (through the battery's AC side when it gives none); zero-import and peak shaving. |
| `grid_w` | The map's `grid` (optional) | `positive_is: export` turns it round to + importing. | A candidate whole-house grid reading (grid source `battery` in Settings > Grid meter), used only when the battery is set to, or is known to, measure the whole house; the grid-sources comparison on Diagnostics; the bad-data check. |
| `pv_w` | The map's `pv` (optional) |  | The `… solar power` sensor; HomePower's `Solar energy` total; remembers that the battery has panels (for `solar: auto`); room for solar; the house figure (other inverters' solar is what is left over); solar used. |
| `load_w` | The map's `load` (optional) |  | The house figure only as a fallback: with no grid reading and no smart meter measuring the house, a battery that measures the whole house first, else the largest load any battery reports. A 0 counts as no reading. |
| `mode`, `set_power_w` | The map's `mode` and `setpoint` (both, or neither = read-only) | `mode` ≠ `control_value` → Auto; else set point (|sp| < 1 → Hold, sign gives Charge/Discharge per `positive_is`). | Compared with what HomePower wants (`core/reconcile.py`) to decide whether a command must be sent again; shown on the battery card. |
| everything else | — | Not read. | — |

## Control

Only with both `setpoint` and `mode` in the map: Charge/Discharge write `mode` = `control_value` then the signed set point
(capped at the battery's limits; refused if it would not fit the register); Hold writes 0; Auto writes set point 0 and `mode` =
`auto_value`.

## Home Assistant sensors for this battery

Every battery gets: `… charge` (%), `… power` (W, + charging), `… solar power` (W), `… target` (what HomePower is asking of it,
or `monitor_only`), `… energy charged` / `… energy discharged` (kWh, HomePower's counting), `… round-trip efficiency` (%),
`… cycles`, `… state of health` (%, where the battery reports one) and `… measured capacity` (kWh, HomePower's measurement).
It also counts in the whole-home sensors (`Battery power`, `Stored energy`, `Home battery`, `House power`, the energy totals and savings).

## What HomePower works out from these readings

| Figure | How it is worked out | Where it is used |
|---|---|---|
| Battery AC side (`battery_ac_w`) | The AC figure the battery reports (see `ac_w` above); with none, its solar less its charging (`pv_w − power_w`). | The house figure, the Flow tab. |
| House use now | Grid + every battery's AC side + solar from other inverters − what sockets on a battery's backup port draw. Fallbacks: smart meters' house figure, then a battery's own load reading. | `House power` sensor, Flow tab, `House energy used`, load profile (usual use by half-hour), solar room's learnt base load. |
| Solar used (`battery_pv_used`) | The battery's solar, capped at its AC side plus its charging (clipped solar its inverter could not use is left out). | `Solar energy used` sensor, self-consumption. |
| Energy charged / discharged | `power_w` integrated over time every cycle (trapezium rule; a gap longer than a few minutes is not filled). | `… energy charged` / `… energy discharged` sensors, Energy dashboard. |
| Stored energy | charge % × the capacity set for the battery. | `Stored energy`, run time, readiness, losses, savings ledger. |
| Usable energy | (charge % − minimum charge) × capacity. | Overview run time, readiness, export budget. |
| Cycles | Energy discharged ÷ capacity: from the battery's own lifetime discharge counter where it has one, else HomePower's. | `… cycles` sensor, wear-aware sharing between batteries. |
| Round-trip efficiency | Discharged ÷ charged over the recorded life, from HomePower's counting on the AC side. The battery's own lifetime counters (which count at the cells and read near 100 %) are used only while the energy check shows HomePower's counting clearly short of them two days running. Weekly figure: (out + change in stored energy) ÷ in, per ISO week, on one source only. | `… round-trip efficiency` sensor, Insights > Health, the value of storing a kWh, efficient-first sharing, degraded-efficiency alert. |
| Measured capacity | From long charges and discharges: energy counted against the change in charge %. | `… measured capacity` sensor, Insights > Health. |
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
