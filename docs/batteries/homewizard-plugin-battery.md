# HomeWizard Plug-In Battery

Profile `homewizard_plugin_battery` · driver `homewizard_battery` · connection: **local API v2** (HTTPS with a token) of the P1 meter and a battery.

HomeWizard's API v2 documentation. HomePower pairs when Test connection is pressed within 30 s of the device's button press; the tokens are kept by HomePower, never in the battery's settings.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | battery `/api/measurement` → `state_of_charge_pct` | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | P1 meter `/api/batteries` → `power_w` (+ charging) | — | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `own_kwh` | battery `energy_import_kwh` / `energy_export_kwh` | — | Cycles and the energy check (Insights). |
| `mode` | `/api/batteries` → `mode` | zero or predictive → Auto, standby → Hold, to_full → Charge. | Compared with what HomePower wants, to decide whether to send again. |
| `not_charging` | told to charge, and put on standby because every battery is full | — | A charge that adds nothing is then not counted as one that failed. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Capacity | 2.7 kWh × `battery_count` |
| Max charge / discharge | `max_consumption_w` / `max_production_w` |
| Pairing | A token for the P1 meter and the battery, asked for when Test connection is pressed within 30 s of their button |

## Control

| Wanted | What HomePower sends |
|---|---|
| Auto | `PUT /api/batteries` with the mode it had before HomePower changed it (`zero` or `predictive`; `zero` when unknown), and with `zero` the permissions it had (else both). Nothing when it runs by itself already. |
| Hold | `{"mode": "standby"}` |
| Charge | `{"mode": "to_full"}` (its own rate). It ends by itself when every battery is full, and the group would go back to zero: told to charge still, it is put on standby until it can take more. |
| Discharge | Not offered: on zero they cover the house themselves. |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
