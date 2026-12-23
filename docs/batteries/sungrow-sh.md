# Sungrow SH hybrid

Profile `sungrow_sh` · driver `sungrow` · connection: **local Modbus TCP** (LAN port or WiNet-S LAN; port 502, unit id 1).

Sungrow's hybrid Modbus document, as the mkaiser Sungrow-SHx-Inverter-Modbus-Home-Assistant configuration defines it.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 13022 (0.1 %) | — | Battery card, `… charge` sensor, planning, reserve guards, Test control. |
| `soh` | 13023 (0.1 %) | — | `… state of health` sensor. |
| `temp_c` | 13024 (0.1 °C) | — | Battery temperature (cold-weather checks, health trend). |
| `power_w` | 5213 (s32, W, + discharging) where present | Turned round.  0x7FFFFFFF (no value, as while the inverter restarts) is unknown. | Battery card, `… power` sensor, own energy counters, Test control, zero-import. |
| `load_w` | 13007 (s32, W) | — | House load when no other meter gives it. |
| `grid_w` | 13009 (s32, W, + export) | Turned round. | Grid figure when the battery is the grid meter. |
| `pv_w` | 5016 (u32, W) | — | `… solar power` sensor, solar used. |
| `own_kwh` | 13040 / 13026 (0.1 kWh) | — | Cycles and the energy check (Insights). |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Serial | input 4989, 10 registers (text) |
| Max charge / discharge | holding 33046 / 33047 (× 10 W) |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge / Discharge at P W | 13051 = P (at most the inverter's rated battery power, input 5627 x 100 W), 13050 = 0xAA / 0xBB, 13049 = 2 (forced EMS); the EMS mode it had is saved first. |
| Hold | 13050 = 0xCC (stop) in forced EMS. |
| Auto | 13050 = 0xCC, then 13049 = the EMS mode it had (self-consumption if it is forced and the mode it had is unknown; an EMS mode HomePower never changed is left as it is). |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
