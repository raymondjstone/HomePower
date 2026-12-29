# AlphaESS SMILE

Profile `alphaess` · driver `alphaess` · connection: **local Modbus TCP** (port 502, unit id 85).

AlphaESS's own Modbus register list (holding registers, FC03 / FC16), as the alphaess-modbus integrations define it.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 0x0102 (0.1 %) | Outside 0–100 → none. | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | 0x0126 (s16, W, + discharging) | Turned round (+ charging). | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `pv_w` | 0x041F, 0x0423 … 0x0433 (u32, W), added up | — | `… Solar power` sensor, solar used. |
| `pv_ext_w` | 0x00A1 (i32, W) | Its size, whichever sign. | Solar from another inverter, where AlphaESS's PV meter is fitted. |
| `ac_w` | 0x040C–0x040D (s32, W) | + into the house. | The house figure (`core/models.battery_ac_w`). |
| `temp_c` | 0x010D (0.1 °C), its coldest cell | The hottest (0x0110) where that reads 0. | Battery temperature (cold-weather checks, health trend). |
| `soh` | 0x011B (0.1 %) | — | `… State of health` sensor. |
| `own_kwh` | 0x0120 / 0x0122 (u32, 0.1 kWh) | Both needed. | Cycles and the energy check (Insights). |
| `mode, set_power_w` | dispatch block 0x0880–0x088A | Dispatch on: its power and direction. | Compared with what HomePower wants, to decide whether to send again. |
| `inner_temp_c` | 0x0110 (0.1 °C), its hottest cell | — | Health trend (running hot). |
| `avail_charge_w`, `avail_discharge_w` | 0x012C / 0x012D (W) | — | The most a charge asks for now; the available-power sensors. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Serial | 0x0743, 8 registers (text) |
| Capacity | 0x0119 (0.1 kWh) × 100 |
| Max charge / discharge | 0x012C / 0x012D (BMS limits, W) |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge / Discharge at P W | Dispatch block at 0x0880: start 1, active power 32000 ∓ P, SOC limit, a 300 s duration (renewed every minute). |
| Hold | Dispatch at 0 W. |
| Auto | Dispatch start 0: the inverter's own mode again (it also ends by itself when the duration runs out). |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
