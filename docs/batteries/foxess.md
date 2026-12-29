# FoxESS H1 / H3

Profile `foxess_h1` · Profile `foxess_h3` · driver `foxess` · connection: **local Modbus TCP** (LAN port, port 502, unit id 247).

FoxESS's Modbus protocol for H1 / H3, as the foxess_modbus integration defines it. The profile picks the single- or three-phase map.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 31024 (H1) / 31038 (H3), % | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | 31022 / 31036 (s16, W, + discharging) | Turned round. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `pv_w` | 31002 + 31005, or 39280 + 39282 (+ 39284 + 39286) on the H1 G2 and newer KH (W) | Strings 3 and 4 of an older KH are not read. | `… Solar power` sensor, the house's use. |
| `temp_c` | 31023 / 31037 (0.1 °C) | — | Battery temperature (cold-weather checks, health trend). |
| `mode, set_power_w` | 44000 remote control on / off, 44002 its power | Off → Auto. On: what HomePower sent while the power is still that; else 0 → Hold, and the sign gives Charge / Discharge. | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | The family chosen (H1 or H3) |
| Capacity, limits | Entered by you |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge / Discharge at P W | 44001 = 300 s timeout, 44002 = ∓P + its solar now (+ out), 44000 = 1 (remote control on). Sent again every minute, every 9 seconds while there is sun. |
| Hold | The same with its solar, up to the house's use (31016; H3 31029-31): the surplus charges the battery, or goes out when it is full. |
| Auto | 44000 = 0. |

## Backup reserve

Holding 41011, *Min SoC (On Grid)*: whole %, 10–100. Read every ten minutes and when the Inverters tab asks for it; written only when you change it on the battery's card there. HomePower's own planning counts what it keeps back as not usable, except in a power cut.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
