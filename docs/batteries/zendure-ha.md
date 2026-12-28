# Zendure Hub, Hyper, ACE and AIO (through Zendure-HA)

Profile `zendure_ha` · driver `zendure_ha` · connection: **another integration's entities** (Zendure-HA, domain `zendure_ha`).

The Hub 1200 / 2000, Hyper 2000, ACE 1500 and AIO 2400 have no local HTTP API: they talk MQTT only, to Zendure's cloud or to
a local broker. Zendure's own Home Assistant integration, [Zendure-HA](https://github.com/Zendure/Zendure-HA), already speaks
that, so HomePower drives its entities. Pick the device under **Auto-fill from a device**: the entities are found by name.

Set **Zendure Manager > Operation** to **Off** in Zendure-HA: in any other mode its own power manager sets the limits itself
whenever the P1 meter changes. HomePower will not steer while it is on and says why.

**Zendure-HA 2** (pre-releases since December 2026) has no AC Operation Mode to set, so with it HomePower reads the battery but
cannot steer it, and says so when a command is due. Stay on Zendure-HA 1.4 to steer it.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The entity names and values are from
Zendure-HA's source (read for the entities only, no code taken).

## Readings

| HomePower field | Taken from (Zendure-HA entity) | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | Battery (SoC) (`electricLevel`, %) | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | Battery Charge Power − Battery Discharge Power (`outputPackPower` − `packInputPower`, W) | + charging; kW → W. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `ac_w` | Output Home Power − Grid Input Power (optional) | + into the house. | The house figure. |
| `pv_w` | Solar Input Power (optional) | — | `… Solar power` sensor, solar used. |
| `mode, set_power_w` | AC Operation Mode (`input` / `output`), AC Input Limit, Output Limit | Auto unless HomePower set it. | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in Zendure-HA, with units, and the Zendure
Manager's Operation.

## Identity (probe)

| Item | Taken from |
|---|---|
| Readings | The entities you picked |
| Max charge / discharge | The AC Input Limit and Output Limit entities' own maximum (Hyper 2000 1200 / 1200 W, Hub 1200 and 2000 and AIO 2400 0 / 1200 W, ACE 1500 900 / 800 W) |
| Capacity, lowest charge | Entered by you |

## Control

| Wanted | What HomePower sets |
|---|---|
| Charge at P W | AC Input Limit P, then AC Operation Mode `input`. |
| Discharge at P W | Output Limit P, then AC Operation Mode `output`. |
| Hold | Output Limit 0, then `output` (its solar still charges it). |
| Auto | The AC mode and both limits as they were. |

A Hub or AIO cannot charge from the grid: set its max charge to 0. The AC mode changed back, or a limit HomePower set put to
0, means something else is steering it (the Zendure Manager, or a schedule in the Zendure app): the next command says so.

HomePower keeps the mode and limits the device had across a restart; after a restart while held the device is read as it
is (not as Auto), so it is handed back.

See also: [the SolarFlow over its local API](zendure-solarflow.md), [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
