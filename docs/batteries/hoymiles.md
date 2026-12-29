# Hoymiles micro-storage

Profile `hoymiles_ms_a2` · Profile `hoymiles_hibattery` · driver `hoymiles` · connection: **MQTT** through Home Assistant's own MQTT connection.

The S-Miles Home MQTT service publishes discovery-style topics to the broker Home Assistant uses; HomePower stores no broker credentials.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | `…/quick/state` → `sys_soc` (%) | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | `sys_bat_p` (W, + discharging) | Turned round. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `ac_w` | `sys_plug_p` (W, + out) | — | The house figure (`core/models.battery_ac_w`). |
| `pv_w` | `sys_pv_p` (W) | — | `… Solar power` sensor, solar used. |
| `temp_c` | `…/device/state` → `bat_temp` | — | Battery temperature (cold-weather checks, health trend). |
| `mode, set_power_w` | `…/system/state` → `ems_mode`, and what HomePower sent | Not mqtt_ctrl → Auto. | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Device id | The `<id>` in its topics (shown as its serial) |
| Readings | The first `…/quick/state` message (setup waits up to 15 s for it) |
| Capacity, limits | Entered by you |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge / Discharge at P W | `…/select/<id>/ems_mode/command` = mqtt_ctrl, `…/number/<id>/power_ctrl/set` = −P / +P, again every 30 s. |
| Hold | Set point 0. |
| Auto | Set point 0, EMS mode general. |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
