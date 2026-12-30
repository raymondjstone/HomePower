# SolaX hybrid

Profile `solax_hybrid` · driver `solax` · connection: **local Modbus TCP** (LAN port or a gateway; port 502, unit id 1).

SolaX's Modbus protocol (Gen4 / Gen5 remote control), as the homeassistant-solax-modbus integration defines it.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 0x001C (%) | With two batteries (Gen5, Gen6): 0x003C, or 0x012E before protocol 100: both together. | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | 0x0016 (s16, W, + charging) | Gen5, Gen6: the second battery's 0x0129 added. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `temp_c` | 0x0018 (°C) | The colder of the two where there is a second (0x0131). | Battery temperature (cold-weather checks, health trend). |
| `pv_w` | 0x000A + 0x000B (W) | Gen5, Gen6: inputs 3 and 4 as well (0x0124; Gen6 also 0x002C to 0x0030; the X3-Aelio inputs 4 to 6 at 0x002E to 0x0030). | `… Solar power` sensor, solar used. |
| `grid_w` | 0x0046 (s32, W, + export) | Turned round. | The house's grid figure (once it has read anything but 0), unless a meter or sensor is chosen, or "measures the whole house" is No. |
| `mode, set_power_w` | What HomePower sent last | After a restart: Auto, so it is sent again. | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | "SolaX Hybrid" |
| Capacity, limits | Entered by you |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge / Discharge at P W | One write at 0x7C: remote control on, power mode, active power ±P less its solar now (+ in), 180 s duration (renewed every minute, every 9 seconds while there is sun). |
| Hold | The same with its solar, up to the house's use where its grid meter reads something: the surplus charges the battery, or goes out when it is full. |
| Auto | 0x7C block zeroed: remote control off. |

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
