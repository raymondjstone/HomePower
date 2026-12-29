# APsystems EZHI

Profile `apsystems_ezhi` · driver `apsystems_ezhi` · connection: **local HTTP API** (port 80, no account, no cloud) · read
every 10 s.

Switch the EZHI to **Local Mode** in the AP EasyPower app first: its local API answers only then, and only then does it
follow a set point. The API and its signs are from APsystems' local API manual and the Omnibattery integration's notes
(read for the protocol only). **Not verified on hardware by HomePower yet:** run Test control before relying on it.

In Local Mode the EZHI has no energy management of its own: it holds whatever set point it was given. So HomePower's *Auto*
(hand back) sets 0 W. To have it cover the house, choose it as the **zero-import battery** in Settings: HomePower then
follows the grid meter with it.

## Readings

Two requests per cycle: `GET /getOutputData` and `GET /getPower`; `GET /getDeviceInfo` for the firmware, about once an hour.

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | `batSoc` (%) | Outside 0–100 → none. | Battery card and the `… Charge` sensor; the whole-home charge and stored-energy sensors; planning, reserve guards, Test control. |
| `power_w` | `batP` (W) | The EZHI counts + charging, as HomePower does. | Battery card and the `… Power` sensor; HomePower's own energy charged / discharged counters; Test control and the command check; zero-import. |
| `pv_w` | `pvP` (W) | — | The `… Solar power` sensor, solar energy and solar used. |
| `ac_w` | `ogP` (W), its grid-side port | Turned round: the EZHI counts − for power it gives out, HomePower + into the house. | The house figure (`core/models.battery_ac_w`), solar used. |
| `temp_c` | `batTemp` (°C) | — | Battery temperature (cold-weather checks, the health trend). |
| `soh` | `batSoh` (%) | — | The `… State of health` sensor. |
| `own_kwh` | `batCTE`, `batDTE` (lifetime kWh, battery side) | Both needed. | Cycles and the energy check (Insights). |
| `mode`, `set_power_w` | `/getPower` → `power` (W) | + → Discharge, − → Charge, 0 → Hold when HomePower set Hold, else Auto. | Compared with what HomePower wants to decide whether to send again. |
| `firmware` | `/getDeviceInfo` → `devVer` | — | Firmware changes (Insights, the battery's sheet). |

The battery's sheet (the cog on its card) lists every value `/getOutputData` returned, named as in APsystems' manual.

## Identity (probe)

| Item | Taken from |
|---|---|
| Serial | `/getDeviceInfo` → `deviceId` |
| Firmware | `devVer` |
| Capacity | `batteryCapacity` (kWh × 1000) |
| Max charge / discharge | 1200 W each (the API's limit) |

## Control

| Wanted | Request |
|---|---|
| Charge at P W | `GET /setPower?p=-P` (P ≤ 1200 W and the battery's own limit) |
| Discharge at P W | `GET /setPower?p=P` |
| Hold, Auto | `GET /setPower?p=0` |

The set point is the EZHI's grid-side port, not its battery: holding at 0 W its own panels still charge the battery, and
Discharge P W is P W into the house, solar first. `/setPower` answers SUCCESS in every mode but only acts in Local Mode, so
each command is checked against `/getPower`; when it does not hold what was sent, the command fails with a message to
switch Local Mode on.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
