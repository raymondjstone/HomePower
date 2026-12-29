# EcoFlow STREAM AC 5000 / ES5000 — cloud

Profile `ecoflow_stream_ac_5000` · driver `ecoflow_stream` · connection: **EcoFlow cloud, developer API** (Access Key + Secret Key from
developer.ecoflow.com) · default charge rate assumed 3000 W (it cannot be set).

This model uses EcoFlow's "STREAM 5000 Series" settings (reserve switch + level under `bpBackupConfig`, `workMode`). Control is experimental and untested on hardware; the ES22 (AC) variant may be refused by EcoFlow's API. For readings every few seconds and real power set points, see the [local Modbus profile](ecoflow-stream-5000-local.md).

## How readings arrive

1. **Poll**: `GET /iot-open/sign/device/quota/all?sn=…` (HMAC-SHA256 signed; if the account rejects that form, the signed POST
   `/iot-open/sign/device/quota` for a fixed list of keys). At most every 30 s (rate limit); after a rate limit or refusal
   HomePower waits 5 minutes.
2. **Live updates** (Settings > EcoFlow live, on by default): EcoFlow's MQTT broker (address and login from
   `/iot-open/sign/certification`) pushes changes, folded into the last full reading; while pushes flow, polling drops to
   every 5 minutes.
3. Keys are flattened (`20_1.soc`, `sysEnergyStreamReport-bpSoc` → `soc`, `bpSoc`) and numeric strings turned into numbers
   (`drivers/ecoflow.normalise`).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | `f32ShowSoc`, else `soc`, else `cmsBattSoc` (first one in 1–100); else any key named like `soc` that is not a setting; else `bpSoc` | Over 100 is no charge level (#324). Ultra / Ultra X report `cmsBattSoc` as 0, hence the order. | Battery card and the `… Charge` sensor; the `Home battery` % and `Stored energy` sensors (charge × capacity, all batteries); goal and schedule planning (energy still needed to reach a target); the engine's minimum-charge and reserve guards; usable energy and run time (Overview, readiness); room for solar; the savings ledger and battery losses (energy held at the start and end of a day); weekly round-trip efficiency (change in stored energy); measured capacity (`core/capacity.py`); Test control (did it move?); low-charge notification; spare-solar diverter; grid-event log; checked as bad data when outside 0–100 %. |
| `power_w` | `powGetBpCms`, else `bpPwr`, else a key named like battery power (not a setting, limit, voltage or temperature) | EcoFlow already counts + charging. | Battery card and the `… Power` sensor; the `Battery power` total sensor; integrated every cycle into HomePower's own `… Energy charged` / `… Energy discharged` counters (`bat:<id>_in/_out`), which feed the Energy dashboard, cycles, efficiency (when the battery has no counters of its own), the savings ledger, battery losses, power-efficiency bands and plan-vs-actual; Test control and the command check (did it follow?); the learnt charge rate; the house figure (through the battery's AC side when it gives none); zero-import and peak shaving. |
| `grid_w` | `powGetSysGrid`, else `gridPwr`, else `gridConnectionPower` |  | The house grid reading under grid source `cloud` in Settings > Grid meter (by default the last resort); with grid meter "auto" an EcoFlow counts as measuring the whole house. Grid-sources comparison on Diagnostics. |
| `pv_w` | `powGetPvSum`, else `pvPwr` | Screened: the cloud sometimes reports grid-charge power as solar with the grid at exactly 0; a large reading equal to the charge power, grid 0, jumped from a much lower one in the last 2 min, is replaced by the last good value (at most twice in a row). | The `… Solar power` sensor; HomePower's `Solar energy` total; remembers that the battery has panels (for `solar: auto`); room for solar; the house figure (other inverters' solar is what is left over); solar used. |
| `load_w` | `powGetSysLoad`, else `loadPwr` |  | The house figure only as a fallback: with no grid reading and no smart meter measuring the house, a battery that measures the whole house first, else the largest load any battery reports. A 0 counts as no reading. |
| `ac_w`, `ac_port_apart` | `onGridPwr` (+ out to the house side), where the model sends it | Its grid side only: its own AC socket is **not** in it (verified live, #318), so sockets on the battery are not taken off the house figure. | The house figure (`core/models.battery_ac_w`: what each battery puts into the house); solar actually used (`battery_pv_used`). |
| `mode` | Worked out from the backup reserve: `backupReverseSoc`, or `backupSoc` while `backupSocOnOff` is on (5000 series) | Reserve at the floor (min charge + 3.5) → Auto; reserve > charge + 1.5 → Charge; reserve ≥ 95 or ≥ charge − 1.5 → Hold; else Auto. A held battery sitting at its floor reads as Hold. | Compared with what HomePower wants (`core/reconcile.py`) to decide whether a command must be sent again; shown on the battery card. |
| `pv_strings` | `plugInInfoPv{,2,3,4}Vol` and `…Amp` | Missing inputs read as (0, 0); none sent → no strings. | PV health; Diagnostics. |
| `own_kwh` | `accuChgEnergy` / `accuDsgEnergy` (Wh → kWh) | Only when both are sent and positive. An ES5000 read live on 26-12-2026 sent neither: the energy check then lists it with HomePower's count only (#861). | Cycles sensor and wear-aware sharing; the energy check (and its own round-trip figure); round-trip efficiency (sensor and weekly Health) only while HomePower's counting is shown to miss energy. |
| `soh` | `soh`, else `cmsBattSoh` | 0 or over 100 is none. | `… State of health`; capacity warning. |
| `sockets_on` | `relay2Onoff` (AC 1), `relay3Onoff` (AC 2), `acSocketOnoff` (AC socket) | () all off; None when none are sent. | Battery card shows which of its own outlets are on (#312). |
| `set_power_w`, `target_soc`, `reserve_soc`, `temp_c`, `limits`, `alarms`, `packs`, `firmware`, `status`, `avail_*`, `eps_w`, `totals` | — | Not decoded from the cloud API. | Raw values are still on the battery sheet. |
| `outlets_w` | `powGetSchuko1` + `powGetSchuko2` (W), where the model sends them | — | What its own AC outlets give now: the backup port figure. |

Setting changes made in the EcoFlow app are noticed between readings (booleans, text, keys named like settings, every `cfg…` key and
the charge limits; live figures, timestamps and serials are ignored) and listed on the battery card and in Diagnostics.

## Identity

| Item | Taken from |
|---|---|
| Serial | The device chosen from the account's device list (`/iot-open/sign/device/list`) |
| Model | `productName` |
| Capacity | `cmsBattFullEnergy` (Wh) |
| Stored energy (battery sheet) | `cmsBattFullEnergy` × `cmsBattSoc` ÷ 100 |

## Control

| Wanted | Command (developer API, `cmdId` 38) |
|---|---|
| Take control | Reads fresh and **saves** the reserve switch (`backupSocOnOff`), level (`backupSoc`) and operating mode (`workMode`) |
| Hold / Charge | `workMode` = `SELF_CONSUMPTION` (if it was something else), then `bpBackupConfig` = {on, level}: the current charge for Hold, the target for Charge |
| Discharge | Not possible: refused |
| Auto | Puts back the saved switch, level and operating mode, each only if it was not changed in the app meanwhile; an unknown original is left alone |

Because the power cannot be set, this battery is `power_control: False`: surplus-tracking and spread charging do not apply,
and planning assumes it charges at its learnt (or default) rate.

Settings sheet (`core/device_settings.ecoflow_settings`), for the keys the battery sent: AC 1 / AC 2 outputs, feed-in control
(`feedGridMode`), operating modes (self-powered, AI, scheduled, time-of-use: locked while HomePower controls it), backup
reserve level (3 above the discharge limit up to 95 %).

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
