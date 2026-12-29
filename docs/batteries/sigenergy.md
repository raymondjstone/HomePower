# Sigenergy SigenStor / Sigen hybrid

Profile `sigenergy` · driver `sigenergy` · connection: **local Modbus TCP** (port 502, the plant: unit id 247).

Sigenergy's Modbus protocol, as the Sigenergy Local Modbus integration (TypQxQ, MIT) defines it. Read-only registers are input
registers (FC04), settings holding registers (FC03 / FC16); 32- and 64-bit values high word first. The plant stands for every
inverter and battery of the system.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map is from the vendor's
documentation and the integration named above (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 30014 (0.1 %) | Outside 0–100 → none. | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | 30037 (s32, W, + charging) | — | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `grid_w` | 30005 (s32, W, + import) | — | The house's grid figure (once it has read anything but 0), unless a meter or sensor is chosen, or "measures the whole house" is No. |
| `pv_w` | 30035 (s32, W) | — | `… Solar power` sensor, solar used. |
| `pv_ext_w` | 30194 (s32, W) | Below 0 (its own use at night) counts as 0. | Solar from another maker's inverter: the house's solar and use. |
| `soh` | 30087 (0.1 %) | 0 or above 100 → none. | `… State of health` sensor. |
| `own_kwh` | 30200 / 30204 (u64, 0.01 kWh) | Both needed. | Cycles and the energy check (Insights). |
| `avail_charge_w`, `avail_discharge_w` | 30047 / 30049 (u32, W) | — | What the battery can take or give now. |
| `status` | 30051 running state | — | The battery's sheet. |
| `mode, set_power_w` | 30003 EMS work mode, 40029 remote EMS, 40031 control mode, 40032 / 40034 limits | Not remote EMS → Auto. | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Capacity | 30083 (u32, 0.01 kWh) |
| Max charge / discharge | 30068 / 30070 (u32, W) |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge at P W | 40032 = P, 40029 = 1 (remote EMS), 40031 = 3 (command charging, grid first). |
| Discharge at P W | 40034 = P, remote EMS, 40031 = 6 (command discharging, ESS first). |
| Hold | Remote EMS, 40031 = 1 (standby). |
| Auto | Both limits, the control mode and remote EMS back as they were (saved before the first change, kept across a restart). |

Remote EMS is switched on before the control mode is written: the control mode applies only in it. Remote EMS left on after a
restart reads as the mode its control mode says, so it is handed back.

## Backup reserve

Holding 40046, *[ESS] Backup SOC*: 0.1 %, 0–100 %. Read every ten minutes and when the Inverters tab asks for it; written only when you change it on the battery's card there. HomePower's own planning counts what it keeps back as not usable, except in a power cut.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
