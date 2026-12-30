# Marstek Venus E / A / D

Profile `marstek_venus` · driver `marstek` · connection: **local Modbus TCP** (a gateway on its RS485 port, or the Venus E v3's own; port 502, unit id 1).

Marstek's Venus Modbus register list (and the maps the community Marstek integrations use). The model chosen picks the map. A **Venus E Max**
uses the Venus E v3's (from a scan of one in marstek_venus_modbus's issue #315; not tried with HomePower): choose "Venus E v3 / E Max".

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 32104 (E v1/v2, A, D) or 34002 (0.1 %, E v3) | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | 32102 (s32) / 30001 (s16), W | + charging. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `ac_w` | 32202 (s32) / 30006 (s16), W | — | The house figure (`core/models.battery_ac_w`). |
| `temp_c` | 35011, its coldest cell (0.1 °C; 1 °C on E v1/v2) | The hottest (35010) or its electronics' (35000) where it has none. | Battery temperature (cold-weather checks, health trend). |
| `own_kwh` | 33000–33003 (0.01 kWh) | Both needed. | Cycles and the energy check (Insights). |
| `inner_temp_c` | 35000 (0.1 °C) | — | Health trend (running hot). |
| `mode, set_power_w` | 42000 RS485 control, 42010 forced mode, 42020 / 42021 charge / discharge power | RS485 control off → Auto; on with nothing forced → Hold. | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | The model chosen (its register map) |
| Name / serial | 31000, 10 registers (text) |
| Capacity | 32105 (Wh) |
| Max charge / discharge | 2500 W each (its RS485 control limit) |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge / Discharge at P W | 42000 = 0x55AA (RS485 control on), 42020 / 42021 = P, 42010 = 1 / 2. |
| Hold | RS485 control on, 42010 = 0. |
| Auto | 42010 = 0, then 42000 = 0x55BB (RS485 control off: its own mode). If it is still under control after that, or is again within ten minutes, it is told again (three times at most), and the next attempt also writes the work mode it reads (43000) back to itself, which ends the control. |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
