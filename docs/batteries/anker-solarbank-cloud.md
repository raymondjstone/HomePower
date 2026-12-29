# Anker SOLIX Solarbank 2 / 3 (Anker Solix integration)

Profile `anker_solarbank_cloud` · driver `anker_solix_cloud` · connection: **another integration's entities** (thomluther/ha-anker-solix, Anker's cloud).

For Solarbanks without local Modbus. Readings arrive about once a minute through Anker's cloud.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | State of charge sensor | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | Battery power sensor (+ charging, flip if needed) | — | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `mode` | Usage mode select | Manual stands for both Discharge and Hold, so it reads as unknown. | Compared with what HomePower wants, to decide whether to send again. |
| `set_power_w` | System output preset | — |  |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Readings | The entities you picked |
| Capacity, limits | Entered by you |

## Control

| Wanted | What HomePower sends |
|---|---|
| Discharge at P W | Output preset P, usage mode manual. |
| Hold | Output preset 0 W, usage mode manual. |
| Auto | The usage mode picked for Auto. |
| Charge | Not offered: it cannot be told to charge from the grid. |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
