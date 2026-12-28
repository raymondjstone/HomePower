# Sessy

Profile `sessy` · driver `sessy` · connection: **local HTTP API** of its dongle (port 80, basic authentication).

Sessy's local API documentation: the username and password are printed on the dongle.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | `/api/v1/power/status` → `sessy.state_of_charge` (0–1) | × 100. | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | `sessy.power` (W, + discharging) | Turned round. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `pv_ext_w` | `renewable_energy_phase1..3.power` (what its clamps measure on the house's inverters) | Summed. | Solar from another inverter: the external solar sensor, the house's solar and use. Not used while a smart meter measures solar. |
| `own_kwh` | `/api/v1/energy/status` import / export Wh | ÷ 1000. | Cycles and the energy check (Insights). |
| `firmware` | `/api/v1/ota/status` | — | Firmware changes (Insights, the battery's sheet). |
| `mode, set_power_w` | `active_strategy` and `power_setpoint` | Auto unless on the API strategy. | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | "Sessy" |
| Max charge / discharge | 2200 W / 1700 W (the API's limits) |
| Login | Checked by reading the active strategy |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge / Discharge at P W | Strategy `POWER_STRATEGY_API`, then `POST /api/v1/power/setpoint` −P / +P (2.2 kW / 1.7 kW at most). |
| Hold | Setpoint 0. |
| Auto | The strategy it had (else `POWER_STRATEGY_NOM`). |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
