# Solis hybrid (and Zonneplan Nexus)

Profile `solis_hybrid` · Profile `zonneplan_nexus` · driver `solis` · connection: **local Modbus TCP** through a gateway on the COM port (port 502, unit id 1).

Solis's hybrid Modbus document (input registers FC04, holding FC03 / FC16), as the solis-modbus integrations define it. Zonneplan's Nexus is a Solis hybrid: Zonneplan steers it from its cloud too, so use HomePower's control only with Zonneplan's steering off.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 33139 (%) | — | Battery card, `… charge` sensor, planning, reserve guards, Test control. |
| `soh` | 33140 (%) | — | `… state of health` sensor. |
| `power_w` | 33149–33150 (u32, W) with the direction 33135 | 0 charging, 1 discharging. | Battery card, `… power` sensor, own energy counters, Test control, zero-import. |
| `ac_w` | 33079 (s32, W) | — | The house figure (`core/models.battery_ac_w`). |
| `temp_c` | 34351 (0.1 °C), its hottest cell | — | Battery temperature (cold-weather checks, health trend). |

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
| Hold | Not offered: Solis's own modes keep the battery otherwise. |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
