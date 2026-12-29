# SolarEdge StorEdge / Home Battery

Profile `solaredge_storedge` · driver `solaredge` · connection: **local Modbus TCP** (port 1502 or 502, unit id 1).

SolarEdge's storage control registers, as the solaredge-modbus-multi integration defines them. 32-bit values are low word first.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 57732 (float, state of energy %) | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `soh` | 57730 (float, %) | — | `… State of health` sensor. |
| `power_w` | 57716 (float, W, + charging) | — | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `pv_w` | 40100 × 10^40101 (the inverter's DC power, W) + battery power | The battery's part taken out; never below 0. | `… Solar power` sensor, the house's use. |
| `temp_c` | 57708 (float, °C) | — | Battery temperature (cold-weather checks, health trend). |
| `own_kwh` | 57722 / 57718 (u64 Wh) | — | Cycles and the energy check (Insights). |
| `mode, set_power_w` | 57348 control mode, 57357 command mode, 57358 / 57360 limits | Remote control only. | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | 57616, 16 registers (text) |
| Serial | 57648, 16 registers (text) |
| Capacity | 57666 (float, Wh); a second and third battery (256 and 768 registers on) are added, and read with the first as one battery |
| Max charge / discharge | 57668 / 57670 (float, W) |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge at P W | AC charge policy 1, charge limit P, command mode 3 (solar and grid), timeout 3600 s, control mode 4 (remote). |
| Discharge at P W | Discharge limit P, command mode 4 (maximise export). |
| Hold | Command mode 1 (charge from excess solar only). |
| Auto | Control mode, AC charge policy, default mode and timeout back as they were. |

Remote control (57348 = 4) is switched on first: the remote-control registers apply only in it.

## Backup reserve

Holding 57352, the reserved energy for backup: a float, %, 0–100. Read every ten minutes and when the Inverters tab asks for it; written only when you change it on the battery's card there. HomePower's own planning counts what it keeps back as not usable, except in a power cut.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
