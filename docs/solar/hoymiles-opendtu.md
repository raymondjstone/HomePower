# Hoymiles through OpenDTU (local API)

Kind `opendtu` · reader `OpenDtuMeterSource` (`meter_sources.py`) · client `drivers/opendtu.py` · connection: **local HTTP
API** of the OpenDTU (port 80, no cloud) · read with the batteries, every cycle.

**Models:** every inverter OpenDTU supports: Hoymiles HM-300 / 350 / 400 / 600 / 700 / 800 / 1000 / 1200 / 1500, HMS-300 to
HMS-2000 (1T, 2T, 4T) and HMT-1600 to HMT-2250 (HMS and HMT need OpenDTU's CMT2300A radio), and the TSUN inverters that are
Hoymiles inside. Hoymiles microinverters are in many UK plug-in kits.

OpenDTU is the open radio bridge (an ESP32 board) most Hoymiles inverters are read through. Give its IP address: every
inverter on it is added up into one solar reading. The API is from OpenDTU's own web API documentation and source
(`tbnobody/OpenDTU`, read for the protocol only).

## Readings

One request per cycle: `GET /api/livedata/status`.

| HomePower field | Taken from | Checks and scaling | Used for |
|---|---|---|---|
| `solar_w` (channel `pv`) | `total.Power.v` (W) | Missing → each inverter's `AC["0"].Power.v` added up. | Its card (Inverters tab); solar from another inverter (`solar_ext_w`): the house figure, solar used, forecast against what came, room for solar, diversion, reports. |
| `inverters` | `inverters[].name` | — | Its card's details. |
| `serial` | `inverters[].serial` | Joined. | Its card's details. |
| `reachable` | `inverters[].reachable` | Counted. | Its card's details (an inverter asleep at night is not reachable). |
| `today_kwh` | `total.YieldDay.v` (Wh) | ÷ 1000. | Its card's details. |
| `lifetime_kwh` | `total.YieldTotal.v` (kWh) | — | Its card's details. |

A reply that is not HTTP 200 with a JSON object is a failed read: the card says why. An OpenDTU that does not answer is asked
again after 30 s, then less often (5 minutes at most).
No answer while the sun is down (Home Assistant's `sun.sun` is `below_horizon`), or while it is under 15° with the last
output read under 25 W (it faded out at dusk, or is not up yet after dawn), is read as 0 W of solar, *Asleep* on the card,
not as an inverter gone (some people switch theirs off for the night), and no daily "no reading" alert is raised. One that
stops answering while it made power, or with the sun high, is a failed read. Its output limit is left alone while asleep.

## Output limit

Only with **Limit plug-in solar output** on in Settings ([how it decides](limiting-output.md)), and only with OpenDTU's
**admin password** in its form (kept on the server: never sent to the panel, and blanked in a backup unless you ask for
secrets).

| Wanted | Request |
|---|---|
| Read the limits | `GET /api/limit/status` → per serial: `limit_relative` (%) and `max_power` (W) |
| Set a limit | `POST /api/limit/config`, form field `data` = `{"serial", "limit_type": 1, "limit_value": %}` (basic login `admin`) |

The OpenDTU's limit is the sum of each inverter's `limit_relative` × `max_power`; a new limit gives every inverter the same
percentage. `limit_type` 1 is the **non-persistent relative** limit: it lives in the inverter's working memory and is gone
at its next start-up. HomePower never uses the persistent limit, which is written to the inverter's EEPROM.

See also: [the list of plug-in solar](README.md), [OpenDTU over MQTT](opendtu-ahoydtu-mqtt.md).
