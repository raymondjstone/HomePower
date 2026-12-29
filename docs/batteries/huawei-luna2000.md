# Huawei SUN2000 with LUNA2000

Profile `huawei_luna2000` · driver `huawei` · connection: **local Modbus TCP** through the Smart Dongle (port 502, unit id 1).

Huawei's SUN2000 Modbus interface definitions, as the huawei-solar library (wlcrs) documents them. HomePower waits 1.5 s after connecting, as the dongle needs.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 37760 (0.1 %, both battery units), else 37004 (the first unit) | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | 37765 (s32, W, + charging, both units), else 37001 | — | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `pv_w` | 32064 (s32, W) | Inverter DC input. | `… Solar power` sensor, solar used. |
| `grid_w` | 37113 (s32, W, + export) | Turned round (+ import). | The house's grid figure (once it has read anything but 0), unless a meter or sensor is chosen, or "measures the whole house" is No. |
| `temp_c` | 37022 (0.1 °C) | — | Battery temperature (cold-weather checks, health trend). |
| `own_kwh` | 37066 / 37068 (0.01 kWh) and the second unit's 37753 / 37755, added up | Both needed. 37780 / 37782 only where the second unit's are not answered. | Cycles and the energy check (Insights). |
| `mode, set_power_w` | 47100 forcible mode, 47247 / 47249 powers | — | Compared with what HomePower wants, to decide whether to send again. |
| `avail_charge_w`, `avail_discharge_w` | 37046 / 37048 (u32, W) | — | The most a charge asks for now; the available-power sensors. |
| `status` | 37762 (both units), else 37000 | — | `… Operating status` sensor. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | 30000, 15 registers (text) |
| Serial | 30015, 10 registers (text) |
| Capacity | 37758 (u32, Wh) |
| Max charge / discharge | 37046 / 37048 (u32, W) |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge at P W | 47247 = P, 47083 = 10 (a 10-minute period), 47246 = 0 (by time), 47100 = 1 (forcible charge); sent again every 4 minutes, so it ends by itself 10 minutes after HomePower stops. |
| Discharge at P W | 47249 = P, then 47100 = 2 (forcible discharge). |
| Hold | Forcible charge at 0 W. |
| Auto | 47100 = 0 (stop), 47249 = 0, 47083 = 0. |

## Backup reserve

Holding 47102, *Backup power SOC*: 0.1 %, 0–100 %. Read every ten minutes and when the Inverters tab asks for it; written only when you change it on the battery's card there. HomePower's own planning counts what it keeps back as not usable, except in a power cut.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
