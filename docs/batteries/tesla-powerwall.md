# Tesla Powerwall

Profile `tesla_powerwall` · driver `tesla_powerwall` · connection: **another integration's entities** (Tesla Fleet or Teslemetry).

Tesla's gateway no longer takes settings locally: the Tesla Fleet / Teslemetry integration's entities are driven instead.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | Percentage charged sensor | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | Battery power sensor (W or kW, + discharging) | kW → W, turned round. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `grid_w, pv_w` | Grid and solar power sensors (optional) | kW → W. | The house's grid figure (once it has read anything but 0), unless a meter or sensor is chosen, or "measures the whole house" is No. |
| `mode` | What HomePower set (kept across a restart) | — | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Readings | The entities you picked |
| Capacity, limits | Entered by you |

## Control

| Wanted | What HomePower sends |
|---|---|
| Hold | Operation mode self-consumption, backup reserve = charge level now (100 % when that is above 80 %: Tesla resets 81-99 % to 80 %), grid charging off. The reserve goes up along with what the sun adds, 3 % at a time (1 % once it starts to give power). |
| Charge to T % | Backup reserve = T, grid charging on. T of 81-99 %: reserve 100 %, and grid charging switched off at T. |
| Auto | Backup reserve, operation mode and grid charging back as they were. |
| Discharge | Not offered. |

While HomePower holds or charges it, a reserve that reads lower, or another operation mode, 10 minutes after it was sent (changed in
the Tesla app) is set again; a reserve raised there stays until Auto. Within 3 minutes of a command everything is sent, whatever Tesla still shows.

## Backup reserve

The integration's backup reserve number: Tesla takes 0–80 % or 100 %. Read when the Inverters tab asks for it, and written only when you change it on the battery's card there. While HomePower has it raised for a Hold or a
charge, the card shows your own level and it cannot be changed. HomePower's own planning counts what it keeps back as not usable, except in a power cut.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
