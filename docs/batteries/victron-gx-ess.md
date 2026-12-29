# Victron GX with ESS (control)

Profile `victron_gx_ess` · driver `victron` · connection: **local Modbus TCP** to the GX device (port 502, system unit 100, VE.Bus unit as set).

Victron's CCGX Modbus TCP register list (the dbus-modbustcp attribute list).

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 843 (%) | — | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | 842 (s16, W, + charging) | — | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `grid_w` | 820–822 (s16, W per phase) | Summed. | The house's grid figure (once it has read anything but 0), unless a meter or sensor is chosen, or "measures the whole house" is No. |
| `load_w` | 817–819 (W per phase) | Summed. | House load when no other meter gives it. |
| `pv_w` | 850 (DC: the MPPTs) | — | `… Solar power` sensor, solar used. |
| `pv_ext_w` | 808–810 (on the AC output) + 811–813 (on the grid side) | — | Solar from another inverter: the external solar sensor, the house's solar and use. Not used while a smart meter measures solar. |
| `mode, set_power_w` | 2902 ESS mode (3 = external) and what HomePower set | — | Compared with what HomePower wants, to decide whether to send again. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | "Victron ESS (GX)" |
| Readings | Charge level, battery, grid, solar and load, so you can check the unit ids |
| Capacity, limits | Entered by you |

## Control

| Wanted | What HomePower sends |
|---|---|
| Charge / Discharge at P W | Saves the ESS mode, sets 2902 = 3 and the grid setpoint (VE.Bus 37 / 40 / 41) = battery power + what the Multi's AC output gives (VE.Bus 23–25, 10 W) − DC solar, worked out again every 9 s. |
| Hold | Setpoint = AC output − DC solar (battery at 0 W). |
| Auto | Setpoints 0, ESS mode back as it was (1 if it is on external control and the mode it had is unknown; a mode HomePower never changed is left as it is). |

After a restart while held, ESS mode 3 with HomePower's saved ESS mode reads as Hold, so it is handed back; ESS mode 3 set by another tool reads as unknown and is left alone.

## Backup reserve

Holding 2901, ESS *Minimum SOC (unless grid fails)*: 0.1 %, in steps of 5 % (written with function 6). Read every ten minutes and when the Inverters tab asks for it; written only when you change it on the battery's card there. HomePower's own planning counts what it keeps back as not usable, except in a power cut.

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
