# APsystems EZ1 (local API)

Kind `apsystems_ez1` · reader `Ez1MeterSource` (`meter_sources.py`) · client `drivers/apsystems_ez1.py` · connection:
**local HTTP API** (port 8050, no account, no cloud) · read with the batteries, every cycle.

**Models:** the EZ1-M (the 600 / 800 W two-panel microinverter sold in most UK and European plug-in kits), and other EZ1
models whose firmware has the local API.

Switch the EZ1 to **Local Mode** in the AP EasyPower app (Settings > Local mode, then Continuous) and give its IP address: its
local API answers only then. The API is from APsystems' *EZ1 Local API* manual and Home Assistant's own APsystems integration
(read for the protocol only).

## Readings

One request per cycle, `GET /getOutputData`; `GET /getDeviceInfo` for its details, about once an hour.

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `solar_w` (channel `pv`) | `p1` + `p2` (W, each panel input) | Numbers or numeric strings; one missing → the other alone, both → none. | Its card (Inverters tab); solar from another inverter (`solar_ext_w`): the house figure, solar used, forecast against what came, room for solar, diversion, reports. |
| `input_w` | `p1`, `p2` | — | Its card's details (each panel). |
| `today_kwh` | `e1` + `e2` (kWh since start-up today) | One missing → the other alone. | Its card's details. |
| `lifetime_kwh` | `te1` + `te2` (kWh) | One missing → the other alone. | Its card's details. |
| `serial` | `/getDeviceInfo` → `deviceId` | — | Its card's details; finding it again. |
| `firmware` | `devVer` | — | Its card's details. |
| `min_w`, `max_w` | `minPower`, `maxPower` (W) | Missing → 30 W and 800 W. | The output limit's range. |

A reply that is not HTTP 200 with `"message": "SUCCESS"` and a `data` object is a failed read: the card says why. An EZ1 that
does not answer is asked again after 30 s, then less often (5 minutes at most); its last reading is kept for a minute.
No answer while the sun is down (Home Assistant's `sun.sun` is `below_horizon`), or while it is under 15° with the last
output read under 25 W (it faded out at dusk, or is not up yet after dawn), is read as 0 W of solar, *Asleep* on the card,
not as an inverter gone: an EZ1 runs on its panels and switches itself off, and no daily "no reading" alert is raised. One that
stops answering while it made power, or with the sun high, is a failed read. Its output limit is left alone while asleep.

## Output limit

Only with **Limit plug-in solar output** on in Settings ([how it decides](limiting-output.md)).

| Wanted | Request |
|---|---|
| Read the limit | `GET /getMaxPower` → `maxPower` (W) |
| Set the limit | `GET /setMaxPower?p=W` (within `minPower`–`maxPower`) |

Current EZ1 firmware keeps this limit in working memory; older firmware wrote it to flash, so HomePower changes it at most
once every half minute and only by a worthwhile step.

See also: [the list of plug-in solar](README.md), [the APsystems integration way in](apsystems-integration.md).
