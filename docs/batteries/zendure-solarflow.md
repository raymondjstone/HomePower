# Zendure SolarFlow

Profile `zendure_solarflow` · driver `zendure` · connection: **local HTTP API** (port 80, no account, no cloud).

Zendure's zenSDK local API: `GET /properties/report`, `POST /properties/write`. Switch it on first: in the Zendure app add
HEMS for the device, then leave HEMS again (newer firmware keeps the local API off until then). HEMS must stay off.

With HEMS off, a SolarFlow does not charge from the grid while something draws power from its off-grid socket (`pass` 3): that is
Zendure's design. The alert *told to charge but is not charging* says so when it is the cause.

Found by itself: a SolarFlow with its local API on announces itself (mDNS `_zendure._tcp`, named `Zendure-<model>-<MAC>`)
and is offered in Settings > Devices & services; its MAC address tells two apart and follows one that moves to another
address. A Zendure smart meter announces itself the same way and is left alone. A SolarFlow with no battery pack
(`packNum` 0) is refused here, with a pointer to [plug-in solar](../solar/zendure-solarflow.md); one HomePower already reads
as plug-in solar is not offered.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | `electricLevel` (%) | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | `outputPackPower` − `packInputPower` (W) | + charging. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `ac_w` | `outputHomePower` − `gridInputPower` (W) | + into the house. | The house figure (`core/models.battery_ac_w`). |
| `pv_w` | `solarInputPower` (W) | — | `… Solar power` sensor, solar used. |
| `temp_c` | The coldest pack's `maxTemp`, else `hyperTmp` (0.1 K from 273.1 K) | To °C: (value − 2731) / 10, as Zendure-HA. | Battery temperature (cold-weather checks, health trend). |
| `packs` | `packData`: `sn`, `socLevel`, `state` (0 standby, 1 charging, 2 discharging), `heatState`, `power`, `maxTemp`, `totalVol`, `softVersion` | Power signed by its state (+ charging); a voltage over 200 read as 0.01 V. | The packs on the battery card and its sheet. |
| `mode, set_power_w` | `acMode`, `inputLimit`, `outputLimit` | Auto unless HomePower set it. | Compared with what HomePower wants, to decide whether to send again. |
| `eps_w`, `ac_port_apart` | `gridOffPower` (W) | Its off-grid socket. Not part of `ac_w`; below 0 (a solar inverter on it) counts as 0. | The backup port's power, the sockets on it, the alert *not holding its charge*. |
| `not_charging` | `pass` 3 with `gridOffPower` above 0, while told to charge and `outputPackPower` is 0 | — | The words of the alert *told to charge but is not charging*, and of Test control. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | `product` |
| Serial | `sn` |
| Max charge / discharge | `chargeMaxLimit` / `inverseMaxPower` (W) |
| Lowest charge | `minSoc` (0.1 %) |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge at P W | `acMode` 1, `inputLimit` P, `smartMode` 1 (working memory, not flash). |
| Discharge at P W | `acMode` 2, `outputLimit` P, `smartMode` 1. |
| Hold | `acMode` 2 at 0 W. |
| Auto | The mode and limits it had, `smartMode` 0. |

The AC mode changed back, or a limit HomePower set put to 0, means HEMS is on, or the device is paired with a PowerHub (`powerhubStatus` 1), which puts every local setpoint back: the next command says which. A limit merely trimmed to the device's own maximum is not that.

HomePower keeps the mode and limits the SolarFlow had across a restart; after a restart while held the device is read as it is (not as Auto), so it is handed back.

Older Zendure devices without this local API (Hub, Hyper 2000, ACE 1500, AIO 2400): see [zendure-ha.md](zendure-ha.md).

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
