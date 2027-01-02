# Solis hybrid (and Zonneplan Nexus)

Profile `solis_hybrid` · Profile `zonneplan_nexus` · driver `solis` · connection: **local Modbus TCP** through a gateway on the COM port (port 502, unit id 1).

Solis's hybrid Modbus document (input registers FC04, holding FC03 / FC16), as the solis-modbus integrations define it. Zonneplan's Nexus is a Solis hybrid: Zonneplan steers it from its cloud too, so use HomePower's control only with Zonneplan's steering off.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 33139 (%) | The average with a second battery's (34278). | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `soh` | 33140 (%) | — | `… State of health` sensor. |
| `power_w` | 33149–33150 (s32, W) with the direction 33135; a second battery's 34368 (34291: its direction) added | 0 charging, 1 discharging; its own sign, which some firmware gives, is not used. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `pv_w` | 33057 (u32, W) | — | `… Solar power` sensor, the house's use. |
| `pv_ext_w` | 33314–33315 (i32, W), meter 2 | Only when 33300's high byte is 3 ("grid + PV inverter") and meter 2 has a voltage (33302); below 0 (the inverter's standby use at night) counts as 0. | The house's use. |
| `temp_c` | 34350 (0.1 °C), its coldest cell | The hottest (34351) where that reads 0. | Battery temperature (cold-weather checks, health trend). |
| `inner_temp_c` | 34351 (0.1 °C) | — | Health trend (running hot). |
| `mode, set_power_w` | 43135 force mode, 43136 / 43129 charge / discharge power (10 W) | None forced → Auto. | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | "Solis hybrid" (it does not report one HomePower reads) |
| Capacity, limits | Entered by you |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge at P W | 43135 = 1 (remote charge), 43136 = P / 10, 43282 = 5 (minutes). |
| Discharge at P W | 43135 = 2, 43129 = P / 10, 43282 = 5. |
| Auto | 43135 = 0: the inverter's own mode. |
| Hold | Not offered: Solis's own modes keep the battery otherwise. While another battery buys from or sells to the grid, where others are held, it is charged at 100 W instead, so that it does not empty itself into that one or take in what it sells. |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
