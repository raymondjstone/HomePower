# Sunsynk / Deye hybrid

Profile `sunsynk_hybrid` · driver `sunsynk` · connection: **local Modbus TCP** through a gateway on the RS485 port (port 502, unit id 1).

The register maps from kellerza/sunsynk (MIT) and Deye's Modbus document. Register 0 tells single- from three-phase; high-voltage three-phase models are refused, and so is a type HomePower does not know until you choose the model by hand.

**Not verified on hardware by HomePower yet:** run Test control before relying on it. The register map / API is from the vendor's documentation and the integrations named below (read for the protocol only, no code taken).

## Readings

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `soc` | 184 / 588 (%) | A second battery (589, larger three-phase models): the average of the two. | Battery card, `… Charge` sensor, planning, reserve guards, Test control. |
| `power_w` | 190 / 590 (s16, W, + discharging), and 595 of a second battery | Turned round. | Battery card, `… Power` sensor, own energy counters, Test control, zero-import. |
| `grid_w` | 172 / 619, the external clamp (s16, W, + import); without one 169 / 625, the inverter's grid port | The clamp counts once it has read anything but 0, or with the load limit on "zero export to CT". Some 16 and 18 kW single-phase firmware gives a tenth of it, so from 15 kW it is the house's grid figure only if you say so. | The house's grid figure (once it has read anything but 0), unless a meter or sensor is chosen, or "measures the whole house" is No. |
| `load_w` | 178 / 653 (W) | — | House load when no other meter gives it. |
| `pv_w` | 186 to 189 / 672 to 675 (W), added up | Inputs 3 and 4 only on larger models. | `… Solar power` sensor, solar used. |
| `temp_c` | 182 / 586 (0.1 °C − 100) | — | Battery temperature (cold-weather checks, health trend). |
| `own_kwh` | 72–75 / 516–519 (0.1 kWh) | — | Cycles and the energy check (Insights). |
| `mode, set_power_w` | What HomePower set for the program slot in force | Another slot → Auto, set again. | Compared with what HomePower wants, to decide whether to send again. |
| `grid_metered` | 16 (rated power) | From 15 kW up, single-phase: its grid readings are not used for the house. | The house's grid figure. |

The battery's sheet (the cog on its card) lists every value read, named as in the vendor's own integration, with units.

## Identity (probe)

| Item | Taken from |
|---|---|
| Model | Register 0 (device type): single-phase or three-phase LV; HV refused |
| Serial | 3-7 (text) |
| Capacity, limits | Entered by you |

## Control

| Wanted | What HomePower sends |
|---|---|
| Hold | The slot in force: capacity = charge level now (raised again for every 3 % the sun adds, or 1 % once it starts to give power), its grid-charge flag off; Use Timer on and every weekday's bit. |
| Charge to T % | The slot: capacity = T, grid-charge flag on; grid charge enabled and its current ≈ P / battery voltage, at most the battery charge current set in the inverter (210 / 108; 185 A where it does not say). |
| Discharge at P W | Load limit = selling first, the slot's power = P, capacity = the reserve, sell flag on. |
| Auto | Every register HomePower changed back as it was (saved before the first change, kept across a restart); nothing else. |

The slot in force is the one the inverter's own clock is in (22–24 / 62–64), or Home Assistant's time where that is no date and time.

Only registers that differ are written (they are kept in the inverter's settings memory). One Modbus client at a time on RS485.

Most days that is some 20-60 writes. A house import limit adds to them: the charge current follows what the house leaves free,
which in a simulated night came to 65 writes at a limit of 4 kW and 170 at 3 kW, with a load that changed every minute. Every
write wears that memory a little, so set the limit no lower than your supply needs.

Each reading checks that the slot still does what was asked (Use Timer on, the grid-charge flag, the capacity, selling first for
Discharge). If not, the battery is shown on Auto and the command is sent again; when that happens twice in a row within 5 minutes
of sending, the command is reported as failed: some RS485 ports of these inverters can only be read (#1192).

Only the registers HomePower changed go back on Auto: a setting changed in the inverter's menu while it held the battery is yours, and stays. Every weekday's bit in register 248 / 146 (bits 1-7, Monday first) is switched on with Use Timer, or the slot would not apply (a slot that runs past midnight must still apply the next day).

See also: [the list of batteries](README.md), [`docs/DESIGN.md`](../DESIGN.md).
