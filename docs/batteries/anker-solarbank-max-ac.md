# Anker SOLIX Solarbank Max AC

Profile `anker_solarbank_max_ac` · driver `anker_modbus` · connection: **local Modbus TCP** (no cloud) · read every 10 s.

HomePower talks to the battery directly (`drivers/anker.py`). Switch on Modbus TCP in the Anker app (device > Settings >
Three-Party Control Settings). The battery takes one controlling Modbus client: switch off any other tool that talks to it.

Register numbers below are Anker's, as in its published Modbus protocol and the open-source integrations that use it. Each
cycle reads input registers 10000–10050 (FC04) and holding registers 10060–10072 (FC03) in two requests; slower extras are
read once a minute (or every 5 minutes) on the same connection. 32-bit values are two registers; which word comes first is
**learnt from the battery's own readings** (`detect_word_order` over the power pairs), and nothing 32-bit is written, and the
lifetime totals are not read, until it is known.

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | Input register 10014 (FC04) | % as the battery gives it. | Battery card and the `… Charge` sensor; the `Home battery` % and `Stored energy` sensors (charge × capacity, all batteries); goal and schedule planning (energy still needed to reach a target); the engine's minimum-charge and reserve guards; usable energy and run time (Overview, readiness); room for solar; the savings ledger and battery losses (energy held at the start and end of a day); weekly round-trip efficiency (change in stored energy); measured capacity (`core/capacity.py`); Test control (did it move?); low-charge notification; spare-solar diverter; grid-event log; checked as bad data when outside 0–100 %. |
| `power_w` | Input 10008–10009, signed 32-bit W | Anker counts − charging; HomePower turns it round (+ charging). | Battery card and the `… Power` sensor; the `Battery power` total sensor; integrated every cycle into HomePower's own `… Energy charged` / `… Energy discharged` counters (`bat:<id>_in/_out`), which feed the Energy dashboard, cycles, efficiency (when the battery has no counters of its own), the savings ledger, battery losses, power-efficiency bands and plan-vs-actual; Test control and the command check (did it follow?); the learnt charge rate; the house figure (through the battery's AC side when it gives none); zero-import and peak shaving. |
| `pv_w` | Input 10002–10003, signed 32-bit W ("PV power") |  | The `… Solar power` sensor; HomePower's `Solar energy` total; remembers that the battery has panels (for `solar: auto`); room for solar; the house figure (other inverters' solar is what is left over); solar used. |
| `pv_ext_w` | Input 10004–10005 ("3rd party PV power": another inverter's solar, as the Anker smart meter paired with it measures it) | Read as a size (direction not documented); over 100 kW is no reading. | Solar from another inverter when no smart meter gives it; remembers that such solar exists (room for solar at night). |
| `ac_w` | Input 10006–10007, signed 32-bit W: the inverter's whole AC output | Includes the backup port while discharging; while it takes power in, the port is fed past the battery and is not in it (seen live, #320/#335). | The house figure (`core/models.battery_ac_w`: what each battery puts into the house); solar actually used (`battery_pv_used`); battery heating (`heating_w`). |
| `grid_w` | Input 10012–10013, signed 32-bit W (+ importing) | What its paired Anker meter (or its own socket) sees. | Used as the house grid reading (grid source `battery` in Settings > Grid meter) only when you set the battery's grid meter to "yes": with "auto" a Solarbank is not taken to measure the whole house. Also the grid-sources comparison on Diagnostics. |
| `load_w` | Input 10010–10011, signed 32-bit W | What the battery supplies its own output (often a fixed output setting). | The house figure only as a fallback: with no grid reading and no smart meter measuring the house, a battery that measures the whole house first, else the largest load any battery reports. A 0 counts as no reading. |
| `mode`, `set_power_w` | Holding 10064 (work mode) and 10071–10072 (signed 32-bit set point) | 10064 = 3 (third-party control): set point 0 → Hold, > 0 → Discharge, < 0 → Charge. Any other work mode → Auto. | Compared with what HomePower wants (`core/reconcile.py`) to decide whether a command must be sent again; shown on the battery card. |
| `status` | Input 10000 | 1 on-grid, 2 off-grid, 3 standby, 4 fault. | `… Operating status` sensor. |
| `soh` | Input 10015 | % ; 0 or above 100 is no reading. | `… State of health` sensor; capacity warning. |
| `avail_charge_w`, `avail_discharge_w` | Input 10036–10037 and 10038–10039, 32-bit W | 0 is a real reading (full, empty or too cold); negative or over 100 kW is none. | `… Available charging/discharging power` sensors; caps a forced charge (`core/cold.py`); an alert when grid charging is wanted but 0 W is on offer. |
| `temp_c` | Input 10156, signed, 0.1 °C (once a minute) | Read as the battery's temperature. | `… Battery temperature` sensor; cold charging: Hold below 0 °C, half power below 5 °C (a reading of exactly 0.0 is taken as missing); health trend. |
| `limits` | Holding 60000–60003 (once a minute): charge limit %, discharge limit %, backup reserve %, backup reserve on/off |  | A goal never plans to charge above the battery's own charge limit; Inverters > a battery > Details (shown and changeable). |
| `rated_kwh` | Input 10250–10251, 0.1 kWh, expansion batteries included (every 5 minutes) | 0 or over 1000 kWh is no reading. | Battery sheet; offered as the capacity when the battery is added (probe). |
| `own_kwh` | Input 10262–10265: lifetime charged / discharged, 0.1 kWh (once a minute) | Both 0 means the firmware does not keep them (not reported). These count at the cells (charging about 10 % below the AC side, discharging about 15 % above, seen on an E5000 Pro). | Cycles sensor and wear-aware sharing; the energy check (and its own round-trip figure); round-trip efficiency (sensor and weekly Health) only while HomePower's counting is shown to miss energy. |
| `totals` | Input 10022 charge, 10024 discharge, 10026 load, 10030 grid import, 10034 grid export: 32-bit, 0.1 kWh | Never allowed to go down; a first value or a jump over 5 kWh is taken only when the next read agrees; not read until the word order is known. | `… own total …` sensors (TOTAL_INCREASING, for the Energy dashboard). |
| `firmware`, `alarms`, `packs`, `inner_temp_c`, `pv_strings`, `pv_total_w`, `off_grid`, `grid_metered` | — | X1 only: not read on this model. | — |
| `eps_w` | Input 10233–10234, signed 32-bit W: what the off-grid (backup) port gives now (read every cycle) | A model that refuses the register is not asked again; any other failure leaves it unknown this cycle. | `… Backup port power` sensor; the battery card on Overview ("backup" figure). |

## Identity (read when the battery is added or probed)

| Item | Taken from |
|---|---|
| Serial number | Input 10100, 8 registers of text |
| Model | Input 32768, 16 registers of text |
| Rated capacity | Input 10250–10251, 0.1 kWh |
| Maximum charge / discharge power | Input 10036 / 10038 at the moment of setup |
| Minimum charge | Holding 60001 (its discharge limit), where the model has it |

## Control (what HomePower writes)

| Wanted | Writes |
|---|---|
| Take control | Reads and **saves** the current work mode (10064), then writes 10064 = 3 (third-party control). The saved mode survives restarts. |
| Charge at P W | 10071–10072 = −P (signed 32-bit), P capped at the battery's maximum charge power |
| Discharge at P W | 10071–10072 = +P, capped at its maximum discharge power |
| Hold | 10071–10072 = 0 |
| Auto (hand back) | Set point 0, then the saved work mode back into 10064. With no saved mode it is left alone (never a made-up mode). If someone already chose another mode in the app, that is kept. |
| Keep-alive | Re-sends the current set point unchanged |

Settings sheet (`core/device_settings.py`): operating mode (only the modes in the battery's own mode mask, input 32774),
charging limit 60000 (80–100 %), discharge limit 60001 (0–20 %), backup reserve 60002 (only while the reserve switch 60003 is
on; kept between the discharge and charge limits); setting mask 32775 decides which are offered. The reserve switch itself is
read-only here: it is set in the Anker app, or on the battery's card on the Inverters tab with your Anker login.

## Home Assistant sensors for this battery

Every battery gets: `… Charge` (%), `… Power` (W, + charging), `… Solar power` (W), `… Target` (what HomePower is asking of it,
or `monitor_only`), `… Energy charged` / `… Energy discharged` (kWh, HomePower's counting), `… Round-trip efficiency` (%),
`… Cycles`, `… State of health` (%, where the battery reports one) and `… Measured capacity` (kWh, HomePower's measurement).
It also counts in the whole-home sensors (`Battery power`, `Stored energy`, `Home battery`, `House power`, the energy totals and savings).

Anker-only: `… Battery temperature`, `… Operating status`, `… Available charging power`, `… Available discharging power`,
`… Battery heating power`.
* `… own total charge/discharge/load/grid import/grid export` (kWh): the battery's lifetime totals above.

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

Specific to this battery:

* **Battery heating** (`heating_w`): while the battery takes power in on its AC side, what goes in that does not charge it: −AC side + solar − charging. → `… Battery heating power` sensor. 0 at other times.
* **Backup port and the house figure**: sockets added on the battery's backup port are taken off the house figure (they are
  powered through the battery's output). See `coord_sockets._backup_port_w`.

## Not available on this model

* No grid-loss signal is trusted from it (only an X1's status stops control).
* No per-pack data, firmware version or alarm list (X1 only).

## Conventions

* HomePower's sign: **power is + while charging, − while discharging**; grid is + while importing. Readings are turned round
  where the battery counts the other way, so everything downstream uses one convention.
* A reading the battery does not give is `None` (unknown), never 0: features that need it switch off rather than guess.
* The panel's battery sheet (the cog on a battery card) lists every raw value the battery answered, named as the vendor's own
  documents and Home Assistant integrations name them (`core/device_details.py`), so anything not described here can still be seen.
* All readings go into the bug-report file with serial numbers, addresses and keys removed.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
