# Indevolt SolidFlex / PowerFlex

Profile `indevolt` · driver `indevolt` · connection: **local HTTP RPC API** (port 8080, no cloud).

Indevolt's local API document. At least a second between requests; HomePower reads once per cycle in one request.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | point 6002 (%) | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | point 6000 (W, + discharging), direction from 6001 | 6001 says charging (1001) or discharging (1002); while it says neither, 6000's own sign is turned round. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `ac_w` | 2278 − 667 (W) | + into the house. | The house figure (`core/models.battery_ac_w`). |
| `pv_w` | point 1501 (W) | — | `… Solar power` sensor, solar used. |
| `own_kwh` | points 6006 / 6007 (kWh) | Both needed. | Cycles and the energy check (Insights). |
| `temp_c` | point 9012, else 7605 (°C; first generation: pack 1) | — | Battery temperature (cold-weather checks, health trend). |
| `mode, set_power_w` | 7101 energy mode (4 = realtime) and what HomePower sent | — | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | point 1 (model code: 1200 / 2000 / 3000 / 3600) |
| Serial, firmware | `Sys.GetConfig` → `device.sn`, `f_ver` |
| Max charge / discharge | points 114 / 115 (W) |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge at P W | `Indevolt.SetData` 47015 = [1, P, target SOC] (working memory only). |
| Discharge at P W | 47015 = [2, P, reserve SOC]. |
| Hold, Auto | 47015 = [0, 0, 0] (stop). |

The command cannot be read back and is lost when the battery restarts: one that reports it stands still (6001 = 1000), short of the
charge level it was to stop at, is sent the command again every 5 minutes.

HomePower never writes the work mode (it is kept in flash): put the battery in Realtime mode in the Indevolt app.

HomePower keeps the command it sent across a restart: a command left running after a restart reads as Hold, so it is stopped.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
