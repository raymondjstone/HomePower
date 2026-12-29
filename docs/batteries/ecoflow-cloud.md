# EcoFlow DELTA Pro 3, DELTA 2 / 3, RIVER, OCEAN Pro and Smart Home Panel (through EcoFlow-Cloud)

Profile `ecoflow_cloud_delta_pro_3` (DELTA Pro 3) · Profile `ecoflow_cloud_delta` (DELTA 2, 2 Max, DELTA 3, 3 Plus, 3 Classic, 3 1500,
3 1000 Air, 3 Max Plus) · Profile `ecoflow_cloud_river` (RIVER 2 / RIVER 3) · Profile `ecoflow_cloud_ocean_pro`
(OCEAN Pro) · Profile `ecoflow_cloud_smart_home_panel` (Smart Home Panel 2 / 3) · driver `ecoflow_cloud_entities` · connection: **another integration's entities** (EcoFlow-Cloud, domain `ecoflow_cloud`).

These EcoFlow devices are read through the community [EcoFlow-Cloud](https://github.com/tolwi/hassio-ecoflow-cloud)
integration, which reaches them with the developer keys or with the EcoFlow app's login. The RIVER 3, OCEAN Pro and Smart Home
Panel 3 are on the app login only. Pick the device under **Auto-fill from a device**: the entities are found by name.

**Monitor only.** HomePower never sends these devices anything. They keep running on their own settings and the EcoFlow app's.
Their readings count in the house figures, plans and reports. Auto is the only mode.

**Not verified on hardware by HomePower yet.** The entity names and signs are from EcoFlow-Cloud's source (read for the entities
only, no code taken).

## Readings

| HomePower field | Taken from (EcoFlow-Cloud entity) | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | Battery Level (the whole unit, any extra battery included), or Combined Battery Level (a Smart Home Panel's batteries together). Auto-fill never picks Main Battery Level (the main pack alone) or an extra battery's own level (Slave 1 Battery Level) | Unavailable or unknown: the battery reads offline. | Battery card, `… Charge` sensor, planning. |
| `power_w` | Battery Power (OCEAN Pro), else Storage Output Power (Smart Home Panel 3, turned round), else Total In Power − Total Out Power (DELTA Pro 3, DELTA 2 / 3, RIVER) | + charging; kW → W. In − out counts the device's own losses as discharging. | Battery card, `… Power` sensor, own energy counters. |
| `pv_w` | Total Solar (OCEAN Pro), Solar In Power (RIVER, DELTA 2 / 3), Solar High + Low Voltage Input Power (DELTA Pro 3), Solar (1) + (2) In Power (DELTA 2 Max), Solar In Power + Solar Input Power (MPPT 2) (DELTA 3 Plus) | The inputs added together. | `… Solar power` sensor, solar used. |

## On the Meters tab

These EcoFlow-Cloud devices are offered on the Meters tab (offered only: nothing is added without you):

| Device | Channel | Role |
|---|---|---|
| Smart Home Panel 2 / 3, OCEAN Smart Panel | Grid Power | Grid |
| Smart Meter (developer keys or app login) | Grid power | Grid |
| PowerStream | Solar inputs 1 and 2 | Solar |
| WAVE 3 | AC In Power | A circuit |
| Smart Generator | Total Out Power | A circuit (Generator output) |

The OCEAN Pro inverter's own grid figure is not offered: EcoFlow-Cloud notes it reads about 1.8 times high.

## Identity (probe)

| Item | Taken from |
|---|---|
| Readings | The entities you picked |
| Capacity, max charge / discharge, lowest charge | Entered by you |

## Control

None: HomePower plans around these batteries but never sends them a command.

See also: [the STREAM family over the developer API](ecoflow-stream-ac.md), [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
