# Anker SOLIX X1

Profile `anker_x1` · driver `anker_modbus` (X1 mode: `house_meter`, `watchdog`) · connection: **local Modbus TCP** · read every 10 s.

Reference: Anker's own *X1 Series Modbus Protocol* V1.0.0 (`core/anker_x1_map.py`), with meanings seen on real units from the
open-source X1 integrations. On the X1, 32-bit values come **low word first** and text holds its characters **low byte first**;
the word order is still learnt from the readings before anything 32-bit is trusted or written.

The X1 is installed at the grid connection, so its grid figure is taken to cover the whole house (unless you set its grid
meter to "no"), and its external meter can be added as a smart meter of its own (below).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | Input 10014 | %. | Battery card and the `… Charge` sensor; the `Home battery` % and `Stored energy` sensors (charge × capacity, all batteries); goal and schedule planning (energy still needed to reach a target); the engine's minimum-charge and reserve guards; usable energy and run time (Overview, readiness); room for solar; the savings ledger and battery losses (energy held at the start and end of a day); weekly round-trip efficiency (change in stored energy); measured capacity (`core/capacity.py`); Test control (did it move?); low-charge notification; spare-solar diverter; grid-event log; checked as bad data when outside 0–100 %. |
| `power_w` | Input 10008–10009, signed 32-bit W | X1 counts − charging; turned round (+ charging). | Battery card and the `… Power` sensor; the `Battery power` total sensor; integrated every cycle into HomePower's own `… Energy charged` / `… Energy discharged` counters (`bat:<id>_in/_out`), which feed the Energy dashboard, cycles, efficiency (when the battery has no counters of its own), the savings ledger, battery losses, power-efficiency bands and plan-vs-actual; Test control and the command check (did it follow?); the learnt charge rate; the house figure (through the battery's AC side when it gives none); zero-import and peak shaving. |
| `pv_w` | Input 10183–10184 (the inverter's total of its PV inputs, every 15 s), else 10002–10003 | 10183 is used while fresh (≤ 60 s old) and ≤ 200 kW; 10002 reads about 100 W low on real units, so it is only the fallback. | The `… Solar power` sensor; HomePower's `Solar energy` total; remembers that the battery has panels (for `solar: auto`); room for solar; the house figure (other inverters' solar is what is left over); solar used. |
| `pv_strings` | Input 10167–10182: PV1–PV8 voltage (0.1 V) and current (0.01 A), every 15 s | Negative read as 0. | `… PVn voltage/current/power` sensors; PV health: a string giving (almost) nothing while the others produce, or a share of the day well below its usual one, two days running (`core/pv_health.py`). |
| `pv_total_w` | Input 10183–10184, 32-bit W | Not read until the word order is known (read backwards, 388 W is 25 MW). | `… PV input power` sensor. |
| `pv_ext_w` | Input 10004–10005 (3rd-party PV) | As a size; over 100 kW is none. | Solar from another inverter, when no meter gives it. |
| `ac_w` | Worked out: 10002 PV power + 10008 battery power (the inverter's PV less its charging) | Its own 10006 does not add up with its battery and solar, so it is not used. | The house figure (`core/models.battery_ac_w`: what each battery puts into the house); solar actually used (`battery_pv_used`). |
| `grid_w` | Input 10012–10013, signed 32-bit W (+ importing) | Only a meter reading while its external meter answers (see `grid_metered`). | The house grid reading (grid source `battery` in Settings > Grid meter): with grid meter "auto" the X1 counts as measuring the whole house while its external meter answers; "yes" always, "no" never. Grid-sources comparison on Diagnostics. |
| `grid_metered` | Input 10631: its external meter's status (once a minute) | 0 normal; 1 offline, 3 fault → False. | With `grid meter: auto`, a False here keeps its grid figure out of the house grid reading; Diagnostics. |
| `load_w` | Input 10010–10011, signed 32-bit W | What its own building uses. | The house figure only as a fallback: with no grid reading and no smart meter measuring the house, a battery that measures the whole house first, else the largest load any battery reports. A 0 counts as no reading. |
| `mode`, `set_power_w` | Holding 10064 and 10071–10072 | As the Solarbanks: 3 = third-party control; set point sign gives Charge/Discharge/Hold. | Compared with what HomePower wants (`core/reconcile.py`) to decide whether a command must be sent again; shown on the battery card. |
| `status` | Input 10000 | 1 on-grid, 2 off-grid, 3 standby, 4 fault. | `… Operating status` sensor. |
| `off_grid`, `protected` | Input 10000 (plant status) | 2 → off-grid (and protected); 1 → on-grid. | While off-grid HomePower sends no commands (the inverter is running the house); alert; grid-event log. |
| `alarms` | Input 10042–10049 (System Alarm 1–8, in the main block) | Bits turned into text with Anker's X1 alarm list (`core/anker_x1_map.alarm_texts`). | One alert per active alarm; battery card. |
| `avail_charge_w`, `avail_discharge_w` | Input 10036 / 10038, 32-bit W | 0 is a reading; negative or over 100 kW none. | Sensors; caps forced charging; alert when charging is wanted and 0 W is offered. |
| `packs` | Count 10249; each pack n at 10284 + 56(n−1): live block at +34 (12 registers) every 5 min; model/serial/software at +0 (34 registers) every 6 h | Per pack: rated capacity (u32, 0.1 kWh), status (1 charging … 6 heating), voltage 0.1 V, power (X1 + discharging, turned round), SOC, SOH, max and min temperature (whole °C, signed). An empty place (no voltage, no capacity) is skipped. | Battery sheet (packs); pack voltages feed the health trend; the coldest pack is the battery temperature. |
| `temp_c` | Coldest pack's minimum temperature; without pack readings the inverter's 10156 | Whole degrees from packs: 0 is a real reading here. | `… Battery temperature`; cold charging limits (Hold below 0 °C, half power below 5 °C). |
| `inner_temp_c` | Input 10156, signed, 0.1 °C (once a minute) | The inverter's internal temperature. | Health trend (running hot). |
| `soh` | Input 10257 (every 5 min) | 0 or over 100 is none. | `… State of health`; capacity warning. |
| `rated_kwh` | Input 10250–10251, 0.1 kWh (with the pack count) |  | Battery sheet; capacity at setup. |
| `firmware` | Input 10112, 6 registers of text, low byte first (every 6 h) |  | Firmware-change notice with what to re-check; picks the scale of its energy counters; Diagnostics. |
| `own_kwh` | Input 10262–10265: lifetime charged / discharged | 0.01 kWh on firmware 1.0.16/17/19/20.x, 0.1 kWh on 1.0.18.x; on any other firmware **not read** (no guessing). | Cycles sensor and wear-aware sharing; the energy check (and its own round-trip figure); round-trip efficiency (sensor and weekly Health) only while HomePower's counting is shown to miss energy. |
| `limits`, `eps_w`, `totals` | — | Solarbank only: not read on the X1. | — |
| `export_limit_w` | Holding 10074–10076, its own export limit (every 5 min) | Percent of 10124, or watts; off → none. | Plans for paid export (Settings > Paid export, optional). |
| `pack_v` | Each pack's voltage (from `packs`) | Packs that give none are left out. | Health trend (pack voltage spread). |

## Identity (setup / probe)

| Item | Taken from |
|---|---|
| Serial number | Input 10100, 8 registers, low byte first |
| Model | Input 10090, 10 registers, low byte first |
| Firmware | Input 10112, 6 registers |
| Rated capacity | Input 10250–10251, 0.1 kWh |
| Max charge / discharge | Input 10036 / 10038 |

## The X1's external meter (added as a smart meter)

When an "Anker X1 meter" is added on the Meters tab, the X1 reads the meter's copy of its registers right after its own
(blocks 10620–10647 and 10648–10664) on the same connection. From them: per-phase voltage (10632, 0.1 V; whole volts on
firmware 1.0.19.16), current (10635, 0.01 A; whole amps, rounded
down, on firmware 1.0.20.5, which gives whole volts too), power, power factor (10648, 0.001), frequency (10649, 0.01 Hz) and the meter's own
import/export counters (10650–10665, 0.01 kWh). Its grid energy totals are built from those counters' **rises** only; a count
lower than the last is a misread until it has stayed lower for a while (`coord_meters._count_meter_grid`).

## Control (what HomePower writes)

| Wanted | Writes |
|---|---|
| Take control | Saves the work mode (10064) and the comms watchdog (10080), writes 10064 = 3 and the watchdog = 600 s, so the X1 returns to the app's mode by itself if HomePower stops talking to it. |
| Charge / Discharge at P W | 10071–10072 = −P / +P (signed 32-bit), capped at the battery's limits |
| Hold | Set point 0 |
| Auto | Set point 0, the saved watchdog back (only if it is still HomePower's 600 s), the saved work mode back |
| Keep-alive | Re-sends the set point (feeds the watchdog) |
| House import / export limit (Settings, optional) | Mirrored into 10074–10079 (export/import mode and value; mode 2 = fixed watts, up to 30 kW). A limit HomePower did not write is only ever tightened; clearing HomePower's limit puts back exactly what was there before. |
| Its own export limit, read (Settings > Paid export, optional) | 10074–10076 read every 5 minutes (mode 1 = percent of the rated power in 10124, mode 2 = watts). With *Plan paid export within the Anker X1's own export limit* on, the day plan keeps paid export within it. Read only, never written by this. |

Settings sheet: work mode 10064 (Anker's list plus values seen on real units), export/import limit mode 10074/10077 and value
10075/10078 (W in fixed mode, % in percentage mode), comms watchdog 10080 (30–3600 s).

## Home Assistant sensors for this battery

Every battery gets: `… Charge` (%), `… Power` (W, + charging), `… Solar power` (W), `… Target` (what HomePower is asking of it,
or `monitor_only`), `… Energy charged` / `… Energy discharged` (kWh, HomePower's counting), `… Round-trip efficiency` (%),
`… Cycles`, `… State of health` (%, where the battery reports one) and `… Measured capacity` (kWh, HomePower's measurement).
It also counts in the whole-home sensors (`Battery power`, `Stored energy`, `Home battery`, `House power`, the energy totals and savings).

X1: `… Battery temperature`, `… Operating status`, `… Available charging/discharging power`, `… PV input power`, and for each of
PV1–PV8 `… PVn voltage`, `… PVn current`, `… PVn power` (V × A).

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

## Known quirks

* A firmware fault has been seen where the battery-power register reads 0 W while the charge falls, or under-reports charging
  from AC: the energy check compares HomePower's counting with the X1's own counters and says so.
* The energy-counter scale depends on the firmware (above); an unknown firmware gives no own counters rather than a guess.

## Conventions

* HomePower's sign: **power is + while charging, − while discharging**; grid is + while importing. Readings are turned round
  where the battery counts the other way, so everything downstream uses one convention.
* A reading the battery does not give is `None` (unknown), never 0: features that need it switch off rather than guess.
* The panel's battery sheet (the cog on a battery card) lists every raw value the battery answered, named as the vendor's own
  documents and Home Assistant integrations name them (`core/device_details.py`), so anything not described here can still be seen.
* All readings go into the bug-report file with serial numbers, addresses and keys removed.

## Backup reserve

The X1 has its reserve in Anker's cloud only, not in a register: with your Anker login (the one for its schedules) it is
read and changed on its card on the Inverters tab, up to 80 %, the highest the app's own slider is known to give.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
