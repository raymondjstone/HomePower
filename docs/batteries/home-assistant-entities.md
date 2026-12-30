# Other battery (Home Assistant entities)

Profile `custom` · driver `entities` · connection: **entities of another Home Assistant integration** you choose
(`adapters/ha_entities.py`, `core/strategies.py`) · read every 10 s from Home Assistant's state machine.

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | The `State of charge (%)` entity you pick (required) | `unavailable`/`unknown`/NaN → none. | Battery card and the `… Charge` sensor; the `Home battery` % and `Stored energy` sensors (charge × capacity, all batteries); goal and schedule planning (energy still needed to reach a target); the engine's minimum-charge and reserve guards; usable energy and run time (Overview, readiness); room for solar; the savings ledger and battery losses (energy held at the start and end of a day); weekly round-trip efficiency (change in stored energy); measured capacity (`core/capacity.py`); Test control (did it move?); low-charge notification; spare-solar diverter; grid-event log; checked as bad data when outside 0–100 %. |
| `power_w` | The `Battery power` entity (required) | kW sensors are turned into W; "invert power" turns the sign round to + charging. | Battery card and the `… Power` sensor; the `Battery power` total sensor; integrated every cycle into HomePower's own `… Energy charged` / `… Energy discharged` counters (`bat:<id>_in/_out`), which feed the Energy dashboard, cycles, efficiency (when the battery has no counters of its own), the savings ledger, battery losses, power-efficiency bands and plan-vs-actual; Test control and the command check (did it follow?); the learnt charge rate; the house figure (through the battery's AC side when it gives none); zero-import and peak shaving. |
| `mode` | The `Operating mode` select (required) | Mapped back through your mode map; an option that stands for two modes reads as "one of these two" (`maybe`): neither is sent again because of it, any other mode is. The select unavailable → the battery is offline. | Compared with what HomePower wants (`core/reconcile.py`) to decide whether a command must be sent again; shown on the battery card. |
| `set_power_w` | The power set point number; while discharging, the discharge set point where you picked one |  | Compared with the wanted power so an unchanged command is not re-sent; Diagnostics. |
| `target_soc`, `reserve_soc` | The optional target / reserve numbers |  | Diagnostics. |
| `protected` | The optional protection binary sensor (`on`) |  | While on, HomePower does not override the battery. |
| everything else | — | Not read. | — |

## Control

Service calls, limits first and the mode last (so a mode change never runs on a stale set point): reserve and target numbers
(`number`/`input_number.set_value`), the power set point (capped at the battery's limits, kept inside the number entity's own
min/max, sent in kW where the entity is in kW), then the mode select (`select`/`input_select.select_option`) with the option your
mode map gives.

A battery with a separate set point for discharging: pick it under *Discharge power setpoint*. A battery with no hold or idle mode:
leave *Hold / idle* unused, and HomePower never plans one.

One option for both *Charge* and *Discharge* ("Manual", say) needs a power set point for each: HomePower sets the other one to
0 W first. With only one set point nothing would say which way the power goes, so such a battery is never told to discharge.

*Test control* waits up to 45 seconds for the new mode to show, as some integrations show it only at their next refresh.

### Solis through the Solis Modbus integration (Pho3niX90/solis_modbus)

Not tried on an inverter by HomePower; worked out from that integration's source.

| Field | Entity or option |
|---|---|
| Operating mode | `RC Force Charge/Discharge` |
| Charge/discharge power setpoint | `RC Force Battery Charge Power` |
| Discharge power setpoint | `RC Force Battery Discharge Power` |
| Auto | `None` |
| Charge / Discharge | `Solis RC Force Battery Charge` / `Solis RC Force Battery Discharge` |
| Hold | not used: the inverter has none |

The inverter drops the force mode by itself after `RC Timeout` (5 minutes unless changed, 30 at most). Set it to 30: HomePower
sends the command again once the mode shows `None`. Only one program should control the inverter: two that both set the force mode
(HomePower and Predbat, say) undo each other's commands.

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
