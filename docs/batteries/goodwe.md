# GoodWe hybrid (GoodWe integration)

Profile `goodwe` · driver `goodwe_entities` · connection: **another integration's entities** (the community GoodWe integration, `mletenay/home-assistant-goodwe-inverter` from HACS, local). The one that comes with Home Assistant has no eco mode power, so it is not enough.

The integration's operation mode select and eco mode numbers. The eco mode power is a percentage of the inverter's power, so the battery's max charge and discharge power must be right.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | Battery state of charge sensor | — | Battery card, `… charge` sensor, planning, reserve guards, Test control. |
| `power_w` | Battery power sensor | It is + discharging: turned round (the form's box starts ticked). | Battery card, `… power` sensor, own energy counters, Test control, zero-import. |
| `mode` | Operation mode select | Eco discharge stands for Discharge and Hold: unknown. | Compared with what HomePower wants, to decide whether to send again. |
| `set_power_w` | Eco mode power (%) | × the larger of max charge / discharge. |  |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Readings | The entities you picked |
| Capacity, limits | Entered by you (the eco mode power % is worked out from the larger limit) |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge at P W | Eco mode SoC = target, eco mode power = P as a %, mode eco charge. |
| Discharge at P W | Eco mode power = P as a %, mode eco discharge. |
| Hold | Eco mode power 0 %, mode eco discharge. |
| Auto | Mode general. |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
