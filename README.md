# HomePower

A Home Assistant custom integration that is a **central battery manager** for home batteries. It connects to most
batteries **directly** (no vendor integration needed), shows them in a sidebar panel, and schedules and optimises how they
charge and discharge.

**Supported manufacturers:** Anker SOLIX, EcoFlow STREAM, AlphaESS, APsystems, FoxESS, GoodWe, HomeWizard, Hoymiles, Huawei, Indevolt, Marstek, Sessy, Sigenergy, SolarEdge, Solis (and the Zonneplan Nexus), SolaX, Sungrow, Sunsynk / Deye, Tesla Powerwall, Victron and Zendure, plus any battery with a Modbus TCP register map or Home Assistant entities. Tesla
Powerwall, GoodWe, the Anker Solarbank 2 / 3 and the older Zendure models are driven through their own Home Assistant integration's entities; every
other one is reached on your network. See [Supported batteries](#supported-batteries) for the models and modes.

**Plug-in solar** (a microinverter with no battery): APsystems EZ1, Hoymiles (through OpenDTU, AhoyDTU or the Hoymiles Wi-Fi
integration), EcoFlow PowerStream, Enphase, and any kit through a smart plug, read as solar and optionally turned down
while exporting does harm. See [Plug-in solar](#plug-in-solar).

> **Use as is, at your own risk.** HomePower is provided free, "as is", without warranty of any kind, and no liability is
> accepted for any loss or damage arising from its use: to batteries, inverters or other equipment, to your home, from
> energy bills or tariff costs, or from lost power or data. It is not made, endorsed or supported by Anker, EcoFlow,
> Hildebrand, Octopus or any other manufacturer or supplier it works with (every battery maker listed below included). It sends commands to your batteries: check what
> it does, and keep within your equipment's own limits and the manufacturer's instructions. See [Disclaimer](#disclaimer).

## ▶ [Watch the HomePower video](https://www.youtube.com/watch?v=qVNSPHF0my8)

[![Watch the HomePower promo video on YouTube](https://img.youtube.com/vi/qVNSPHF0my8/maxresdefault.jpg)](https://www.youtube.com/watch?v=qVNSPHF0my8)

**Contents:** [Install](#install) · [Screenshots](#screenshots) · [Use cases](#use-cases) · [Supported batteries](#supported-batteries) · [Getting started](#getting-started) ·
[How data is updated](#how-data-is-updated) · [How HomePower decides](#how-homepower-decides) · [Schedules](#schedules) · [Goals](#goals) ·
[Tariff and prices](#tariff-and-prices) · [Grid reading](#grid-reading) · [Smart meters](#smart-meters) · [Plug-in solar](#plug-in-solar) · [Sockets](#sockets) · [Solar](#solar) ·
[Limits and protection](#limits-and-protection) · [Trying control first](#trying-control-first) · [Taking and handing back control](#taking-and-handing-back-control) ·
[Modes, scenes and overrides](#modes-scenes-and-overrides) ·
[Several batteries](#several-batteries) · [Messages and alerts](#messages-and-alerts) · [The panel](#the-panel) ·
[Power cuts in your area](#power-cuts-in-your-area-uk-only) · [Weather warnings](#weather-warnings) · [Lightning](#lightning) · [Settings reference](#settings-reference) · [Entities, services and card](#entities-services-and-card) ·
[Troubleshooting](#troubleshooting) ·
[EcoFlow protocol notes](#ecoflow-protocol-notes) · [Generic Modbus map](#generic-modbus-register-map) · [Savings](#how-savings-are-estimated) ·
[Removing HomePower](#removing-homepower) · [Known limits](#known-limits) · [Disclaimer](#disclaimer)

## Install

**Home Assistant Marketplace (recommended):** HomePower is listed in the Marketplace, so there is no repository to add.

1. This button opens your own Home Assistant and starts setting up HomePower:

   [![Open your Home Assistant instance and start setting up HomePower.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=homepower)

2. If Home Assistant does not have HomePower yet, go to *Settings > Marketplace*, search for **HomePower Battery
   Manager** and select **Install**, which takes you into its setup.
3. Add batteries from the **HomePower** sidebar panel or the integration's **Configure** menu.

The Marketplace is what used to be called HACS: from Home Assistant 2026.11 it is built in, and an existing HACS
installation is moved into it automatically. On an older Home Assistant, open **HACS** instead, search for the same name,
download it, restart, then use the button above or *Settings > Devices & services > Add integration > HomePower*.

**Manual:** copy `custom_components/homepower` into your Home Assistant `custom_components` folder and restart.

HomePower is set up once per Home Assistant (a second copy cannot be added). Tested on Home Assistant Core 2026.2 and
2026.12.3 (Python 3.13 and 3.14).

## Screenshots

The HomePower panel, shown with a made-up home.

### Overview

All batteries together (what they hold, and how much of it is usable above each one's minimum or its own backup reserve),
each battery, savings and the price now.

![The Overview tab: all batteries together, each battery, savings and the price now](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/overview.png)

### Flow

Live power between the grid, solar, the batteries and the house, and out of the house to its sockets.

![The Flow tab: live power between the grid, solar, the batteries, the house and its sockets](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/flow.png)

### Plan

Goals, prices with the planned charging, and what happens next.

![The Plan tab: goals, prices with the planned charging, and what happens next](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/plan.png)

### Schedules

Today at a glance, and each schedule.

![The Schedules tab: today at a glance, and each schedule](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/schedules.png)

Below HomePower's own schedules, the ones set in the makers' apps, when you add the app's login: the
[Anker app's](#schedules-set-in-the-anker-app) slots, and the [EcoFlow app's](#schedules-set-in-the-ecoflow-app) tasks,
each with Edit. A battery HomePower only watches follows its app's schedule, and the Plan tab shows it as that battery's plan.

![Schedules set in the Anker app and in the EcoFlow app, on the Schedules tab](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/app-schedules.png)

### Inverters

Two parts: inverters **with a battery** (and solar, if they have panels) and inverters with **solar only** (plug-in solar,
see [Plug-in solar](#plug-in-solar)). Add, edit and control each battery. A battery made of several packs (an Anker X1's 5 kWh modules) shows them on its card:
how many, their model, the capacity they add up to, the coldest and hottest pack, and each pack's charge (its health, state
and temperatures on hovering it); its details sheet has a row per pack with its voltage, power, software and serial number.
A Solarbank shows the capacity it reports with its expansion batteries. Where that is not the capacity HomePower is set to
(an expansion battery added or removed since), the card says so.

Each card also shows the battery's own **backup reserve**, the charge it keeps back for a power cut or bad weather, where the
battery has one: drag the handle or type the figure, then *Set*. Where changing it goes through Anker's cloud and there is no
login yet, the card has a button for it. See [Backup reserve](#modes-scenes-and-overrides).

![The Inverters tab: each battery, with its backup reserve on a bar that can be dragged](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/inverters.png)

### Meters

Smart meters on the grid connection or on another inverter's solar, with their live readings.

![The Meters tab: a smart meter's grid and solar readings](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/meters.png)

### IHD

Your smart meter's in-home display or meter reader (Hildebrand Glow, HomeWizard P1, Tibber Pulse, geo, Octopus Home Mini,
n3rgy): power now, electricity and gas used today and their cost, the rates, the meter readings and the display.

![The IHD tab: power now, electricity and gas today with their cost, the rates and each meter](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/ihd.png)

### Sockets

Smart plugs and sub-meters inside the house: power now, energy, share of the house and cost today, and the last week.

![The Sockets tab: each socket's power now, energy, share and cost today, and the last week](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/sockets.png)

### Power cuts

UK only, and optional: the power cuts, live and planned, that your electricity network operator (DNO) lists for your postcode,
or every one it lists, and a map of them with the postcode areas they are in. See [Power cuts in your area](#power-cuts-in-your-area-uk-only).

![The Power cuts tab: a cut listed for the home's postcode, the map with a pin for each cut, then all of the operator's live faults and planned cuts](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/powercuts.png)

### Weather warnings

Optional: the official weather warnings issued for your home, in the UK and 38 other countries, with messages to your phone if
you want them. See [Weather warnings](#weather-warnings).

![The Weather tab: a warning in force for the home and one to come, each with its level, times, area and what to do](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/weather.png)

### Lightning

Optional: recent lightning around your home on a map, with a message when it is closer than the distance you set. See
[Lightning](#lightning).

![The Lightning tab: the nearest strike and flash, and a map of a storm coming towards the home](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/lightning.png)

### Insights

Savings, what your recorded usage would have cost on other tariffs, battery health (round-trip efficiency week by week, and the
capacity measured from long charges and discharges) and plan against actual.

![The Insights tab: savings, tariffs compared, battery health and plan against actual](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/insights.png)

### Settings

The grid reading and where it comes from, limits, tariff and prices, solar, alerts, backups and the rest of HomePower's
settings. **Search the settings** at the top finds one by its name or by what it does: each match says which part of Settings it
is in, and choosing it takes you there.

![The Settings tab: the grid reading and its sources, and the limits](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/settings.png)

### Diagnostics

Each battery's connection and what HomePower last asked of it, register tools, a port scan, why each battery did what it
did, and buttons to report an issue or download a debug file.

![The Diagnostics tab: each battery's connection, register tools, the port scan and why each battery did what it did](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/diagnostics.png)

### Help

Common questions with their answers in plain words, and a search box: why a battery is not charging, a device that keeps
going offline, giving devices a fixed IP address, monitor-only, solar that does not show, sharing an inverter with another
program, tariffs, and how to report a problem. Each answer has a button to the tab where it is acted on. The **?** next to
an offline battery, the paused banner and *Why idle* opens the matching question; the fixed-address tip under an address
box in a form opens its answer in place (*Why, and how?*), so nothing typed in the form is lost. The Help tab is
the **?** at the right-hand end of the tab bar.

![The Help tab: common questions, one open with its answer](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/help.png)

## Use cases

What people set HomePower up to do, and where each is described:

- **Charge on a cheap night rate, run the house on it by day** (Octopus Go, Intelligent, Cosy, Economy 7 and the like):
  enter the cheap-rate hours, add a goal such as "90 % by 07:00", and HomePower charges in the cheapest half-hours before
  then. See [Goals](#goals) and [Tariff and prices](#tariff-and-prices).
- **Follow a dynamic tariff** (Octopus Agile, Nord Pool): HomePower reads the price entity and charges in the cheapest
  slots before a goal's deadline. See [Tariff and prices](#tariff-and-prices).
- **Use more of your own solar:** charge from surplus only, leave room in the battery for tomorrow's forecast, and switch
  on a load such as an immersion heater once the battery is full. See [Solar](#solar).
- **Sell at the best price:** export stored energy only in the best-paid half-hours, down to a level you choose. See
  [Paid export](#paid-export).
- **Take part in saving sessions** (Octopus Saving Sessions or similar, from a binary sensor, calendar or event entity): charge beforehand, then run the
  house and export through the event. See [Grid events](#grid-events-saving-sessions).
- **Keep power for a storm or outage:** backup mode keeps a reserve, by hand or while an entity (a weather alert) is on, and
  the reserve set in each battery itself can be changed on its card.
  See [Modes, scenes and overrides](#modes-scenes-and-overrides).
- **Know about a power cut or bad weather:** a tab with the cuts your network operator lists for your postcode (UK only), and one
  with the official weather warnings for your home (39 countries), which can also be sent to your phone or Pushover. Each is off
  until you set it up. See [Power cuts in your area](#power-cuts-in-your-area-uk-only) and [Weather warnings](#weather-warnings).
- **Never import, or never export past a limit:** one battery follows the grid meter to hold import at 0 W, and the
  import / export limits cap the house. See [Limits and protection](#limits-and-protection).
- **Manage batteries from two makers as one:** an Anker and an EcoFlow side by side, sharing one plan and one set of
  limits, shown as one home battery. See [Several batteries](#several-batteries).
- **See what the batteries earn:** savings, export earnings and round-trip efficiency, as sensors for the Energy
  dashboard. See [Entities, services and card](#entities-services-and-card) and [How savings are estimated](#how-savings-are-estimated).
- **Just watch:** a new battery is monitor-only, so HomePower can be used purely as a dashboard without sending a single command.

## Supported batteries

| Battery | How HomePower connects | Modes |
|---|---|---|
| Anker SOLIX Solarbank Max AC / Max, XE AC / XE, Solarbank 4 E5000 Pro, X1 | Local **Modbus TCP** on your network (switch it on in the Anker app: device > Settings > Three-Party Control). HomePower scans your network and finds the battery. | Auto, Charge, Discharge, Hold |
| Anker SOLIX Power Dock, with the Solarbanks paired with it (Solarbank E1600, 2 E1600 Pro / Plus / AC, 3 E2700 Pro, and a Solarbank 4 / Max / Max AC in its system) | Local **Modbus TCP** to the Dock (Anker app: the Dock's Home Setup page; needs Dock firmware 1.0.3.0+ and app 3.27.0+). The Dock is read and controlled as the whole system, one battery: add the Dock only, not its batteries as well. Not yet checked on real hardware. | Auto, Charge, Discharge, Hold |
| EcoFlow STREAM AC / Pro / Ultra / Ultra X / Max | EcoFlow's own **developer API**: create an Access Key and Secret Key at developer.ecoflow.com; HomePower lists the batteries on your account. | Auto, Hold, Charge (on/off, own rate) |
| EcoFlow STREAM AC 5000 (ES5000, serial ES21/ES22) | The same developer API (EcoFlow's "STREAM 5000 Series" settings) | Auto, Hold, Charge (experimental) |
| EcoFlow STREAM 5000 / AC 5000 - **local Modbus** (firmware 1.1.7.28 or later) | The battery's own Modbus TCP "third-party control", no cloud | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| APsystems EZHI | Its own **local API** (Local Mode in the AP EasyPower app), no cloud | Auto, Hold, Charge and Discharge in watts, up to 1200 W (not yet verified on hardware) |
| Anker SOLIX Solarbank 2 / 3 | The community **Anker Solix** integration's entities (Anker's cloud) | Auto, Hold, Discharge in watts (not yet verified on hardware) |
| HomeWizard Plug-In Battery | HomeWizard's **local API v2**, through the P1 meter (paired by a button press) | Auto, Hold, Charge (own rate) (not yet verified on hardware) |
| Tesla Powerwall 2 / 3 | The **Tesla Fleet** or **Teslemetry** integration's entities (Tesla's cloud) | Auto, Hold, Charge (own rate, via the backup reserve) (not yet verified on hardware) |
| Indevolt SolidFlex / PowerFlex | Its own **local API** (Realtime mode in the Indevolt app), no cloud | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| Zendure SolarFlow 800 / 1600 / 2400 / Mix | Its own **local API** (switch it on by adding HEMS in the Zendure app, then leaving HEMS again; HEMS stays off), no cloud. Found on your network by itself; shows each battery pack. | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| Zendure Hub 1200 / 2000, Hyper 2000, ACE 1500, AIO 2400 | Zendure's own **Zendure-HA** integration's entities (its power manager set to Off) | Auto, Hold, Charge and Discharge in watts; a Hub or AIO cannot charge from the grid (not yet verified on hardware) |
| EcoFlow DELTA Pro 3, DELTA 2 / DELTA 3, RIVER 2 / RIVER 3, OCEAN Pro, Smart Home Panel 2 / 3 | The community **EcoFlow-Cloud** integration's entities (developer keys or the app login) | Monitor only: read, never sent anything (not yet verified on hardware). A Smart Home Panel's or OCEAN Smart Panel's grid power, a WAVE 3's draw and a Smart Generator's output are offered on the Meters tab |
| Marstek Venus E (v1/v2, v3, E Max) / A / D | Local **Modbus TCP** (a gateway on its RS485 port, or the Venus E v3's own) | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| Sessy | Its dongle's **local API** (the login printed on it), no cloud | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| Hoymiles MS-A2, HiBattery 1920 AC / 4020 AC / X | The S-Miles **MQTT** service on Home Assistant's own MQTT broker | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| Huawei SUN2000 with LUNA2000 | Local **Modbus TCP** through the Smart Dongle | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| FoxESS H1 / H3 (and AC / AIO) | Local **Modbus TCP** (LAN port) | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| Sungrow SH hybrid | Local **Modbus TCP** (LAN port) | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| SolaX hybrid (Gen4 / Gen5) | Local **Modbus TCP** (LAN port or a gateway) | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| GoodWe ET / EH / BT / BH | the community **GoodWe** integration's entities (`mletenay/home-assistant-goodwe-inverter`, from HACS; local) | Auto, Hold, Charge and Discharge (as a % of the inverter's power) (not yet verified on hardware) |
| Victron GX with ESS | Local **Modbus TCP** to the GX device (ESS mode 3) | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| Sigenergy SigenStor / Sigen hybrid | Local **Modbus TCP** (the plant, unit id 247; Remote EMS) | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| SolarEdge StorEdge / Home Battery | Local **Modbus TCP** (SetApp) | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| AlphaESS SMILE | Local **Modbus TCP** (unit id 85) | Auto, Hold, Charge and Discharge in watts (not yet verified on hardware) |
| Solis hybrid, Zonneplan Nexus | Local **Modbus TCP** through a gateway on the COM port | Auto, Charge and Discharge in watts (not yet verified on hardware) |
| Sunsynk / Deye hybrid (single- or three-phase LV) | Local **Modbus TCP** through a gateway on its RS485 port (program slots) | Auto, Hold, Charge, Discharge in watts (not yet verified on hardware) |
| Victron GX (read-only) | Modbus TCP, register map built in | Monitor only |
| Any Modbus TCP battery | You describe its registers as a small JSON map ([see below](#generic-modbus-register-map)) | Auto, plus Charge/Discharge/Hold if the map has a setpoint and mode register |
| Anything else | Advanced: choose Home Assistant entities that read and control it | Auto, Charge, Discharge, Hold |

**Where each figure comes from:** [docs/batteries](docs/batteries/README.md) has a page per battery: every reading HomePower
takes from it (register, API key or entity), how it is checked and scaled, what is worked out from it, and where it is used.

The four modes mean: **Auto** = the battery runs its own logic; **Charge** / **Discharge** = at a power HomePower sets;
**Hold** = neither charge nor discharge from the battery's store.

- **EcoFlow limitation:** EcoFlow's cloud developer API has no charge/discharge power setpoint (the ES5000 can use its local Modbus connection
  instead, which does: see the table above and [EcoFlow protocol notes](#ecoflow-protocol-notes)). Auto = the battery's own settings, exactly as they were before HomePower changed them. Hold = the backup reserve is raised to the battery's current charge level, so
  it stops discharging and is not told to top up from the grid (its own panels still charge it). Charge = the reserve is
  raised to the target (95 % at most), so the battery tops itself up from the grid at its own rate: the power you set is
  not sent, and a solar-only schedule holds the battery instead of grid-charging it, or leaves it to its own control while there is
  solar to spare. There is no force discharge.
  Raising the reserve is the same method other tools use to grid-charge a STREAM (the evcc EV-charging controller documents
  setting the backup reserve to its upper limit for grid charging, and notes that EcoFlow keeps the reserve at least 3 points
  above the discharge limit and that active control overwrites the reserve set in the EcoFlow app; HomePower puts your own
  reserve back on Auto). That is independent support for the idea, not a test on your battery: use Test control, which reports
  whether the battery really started charging.
- **Regions:** Anker control is local and works in any region; grid feed-in is off by default in IT/ES/TH/VN/PH. For EcoFlow
  pick your account's region (`api-e.ecoflow.com` Europe, `api-a.ecoflow.com` Americas, `api.ecoflow.com` elsewhere).
- **Anker's X1 register list:** Anker publishes the X1's Modbus registers as [Anker SOLIX X1 Series Modbus Protocol V1.0.0](https://salesforce-knowledge-download.s3.us-west-2.amazonaws.com/000029136/en_US/000029136.pdf) (PDF). HomePower's X1 support and the register compare names are based on it; on a real X1 its 32-bit numbers come low word first and its text registers hold their characters low byte first, which HomePower handles.
- **One controller per battery:** an Anker battery accepts one controlling Modbus client. Switch off any other integration
  or tool that talks to it over Modbus.
- **What has been checked on real hardware:** readings from an Anker X1, an Anker E5000 Pro, an EcoFlow STREAM Ultra X and an ES5000.
  For most models, sending commands is tested against simulators only (proven so far: the Anker SOLIX X1), which is why new batteries start monitor-only.
  [Smart meters](#smart-meters) are read from the vendors' own register maps and Home Assistant's sensors, tested against
  simulators; use **Test** in the meter's form to check the readings and which way the grid figure reads.

## Getting started

1. **Add a battery** (panel > Inverters > Add battery, or Configure > Add battery). Anker batteries are found by a network scan;
   EcoFlow batteries are listed from your account once you enter your keys. Capacity, power limits and minimum charge are
   read from the battery itself where it reports them. (An Anker Solarbank reports the power it takes *just now*, which is
   less while it is cold or nearly full: if it was added then, the setup check on the Plan tab says so once it offers more, and
   you can put it right under Edit > Limits.) Batteries on your network may also simply turn up as **discovered**
   in Settings > Devices & services: see [Batteries found automatically](#batteries-found-automatically).
2. **Check the readings.** A new battery is **monitor-only**: HomePower reads and shows it but sends no commands.
3. **Allow control** on the battery when you are ready, then run **Test control** (Diagnostics). The test sends a tiny,
   safe command, checks the battery follows it (that the setting reads back, and whether its power really changes), and hands it back. Taking control changes settings in the battery itself
   (its work mode, backup reserve or control point): note down your settings in the vendor app first, and check them
   there after HomePower hands the battery back. See [Taking and handing back control](#taking-and-handing-back-control).
4. **Enter your tariff** (Settings > Tariff & prices) and, if you want peak shaving, the export limit or solar-only
   charging, make sure there is a [grid reading](#grid-reading).
5. **Add a smart meter** if you have one (the **Meters** tab), and always add solar on another inverter: a clamp on it
   (a meter's solar part), or the inverter itself (Inverters > *Add plug-in solar*); without one HomePower cannot see that
   solar. See [Smart meters](#smart-meters) and [Plug-in solar](#plug-in-solar).
6. **Add schedules or goals.**

The **Setup check** (on Overview until everything is done or dismissed, always on Diagnostics) lists each of these with a
*Fix* or *Test now* button, and a *Dismiss* button for one you do not mean to fix: it leaves Overview for good (kept over
restarts and in backups), and Diagnostics still lists it, marked, with *Show again* to bring it back. It checks: batteries reporting, control allowed and tested, prices known, cheap-rate hours confirmed, grid reading
available and live. It also names settings that are switched on but cannot do anything as things stand: a goal or schedule
whose batteries are all monitor-only (or removed), paid export with no export price, peak shaving with no import limit, a battery that picks its own charging power
(EcoFlow through the cloud) under a power limit that never has room for it,
charging before a grid event with no event entity, a surplus load with no switch, a diverter power number with no surplus
load, a zero-import battery that cannot be controlled, a cold-weather target with no forecast, the idle drain message with
the losses report off, letting the room for solar off (or charging to 100 %) with no full-charge reminder period, emptying a battery before a full charge that is off, quiet hours with no phone to
send alerts to, savings from before with no system cost for payback, the bill check's cost sensor with no import sensor,
heating and hot water as storage with both its rise and its drop at 0 degrees, a backup mode number with no level (or a
level with no number), a reserve for frosty nights without its temperature, heater or weather entity, a postcode for power
cuts with no network operator, choosing half-hours by carbon with no carbon forecast, and a notify service or chosen
entity that no longer exists or has been unavailable for a day (its integration is off or removed), a load rule's or a schedule's
condition included (judged once Home Assistant has finished starting).

### Batteries found automatically

Batteries can be added by hand as above, or found for you:

- **EcoFlow STREAM** batteries with Modbus TCP switched on (EcoFlow app: STREAM system > Energy management > Device
  integration > Third-party control) announce themselves on your network (zeroconf `_ecoflow._tcp`), and Home Assistant
  passes them to HomePower. They are added as *EcoFlow STREAM 5000 / AC 5000 (ES5000) - local Modbus*.
- **Anker** batteries and smart meters announce themselves too (mDNS `_anker_power._udp`, with their serial number), so
  they are found as soon as they are on the network; a smart meter is offered on the **Meters** tab (under *Found*), not
  here. HomePower also looks for Anker batteries itself, for any that do not announce themselves: the same network scan as
  *Add battery*, a couple of minutes after Home Assistant starts and then every 12 hours. It reads only, and never contacts an address HomePower
  already talks to, nor one Anker's own integration is set up to read (an Anker battery accepts one Modbus client at a time). It scans your own subnet only (at most a /24),
  and only private addresses.
- **Zendure SolarFlow** batteries with their local API switched on announce themselves as well (mDNS `_zendure._tcp`, named
  after their model and MAC address, which tells two apart and follows one that moves to another address). They are added
  as *Zendure SolarFlow*. One with no battery pack is plug-in solar, not a battery: adding it says so (add it under
  Inverters > *Solar only*), and once it is read there it is not offered again, and is followed to a new address. A Zendure smart meter announces itself the
  same way and is left alone.

A battery found this way appears under **Settings > Devices & services** as *Discovered: HomePower*. Press **Add**, give
it a name (and, for an Anker Solarbank, pick the model: an X1 is recognised by itself), and it is added
**monitor-only**, like any new battery; HomePower asks only for what the battery does not report. **Ignore** keeps
that battery from being offered again. If HomePower is not set up yet, adding a discovered battery sets it up with that
battery.

**A battery that moves to another IP address** (a new DHCP lease) is recognised by its serial number, and its address is
updated by itself the next time it is found; nothing has to be re-entered. Any battery reached at an IP address that has
not answered for ten minutes is looked for at once (at most once an hour) rather than at the next twice-daily scan: an
Anker battery by the scan, any other by asking the devices on its old network, on its own port, for their serial number.
It is moved only to an address where the same serial number answers. One still not found is looked for less and less
often (1, 2, 4... hours later, at most once a day), because the search connects to the other devices on its port, and a
device that takes one Modbus connection at a time may be another program's; once it answers again, a later silence
starts afresh. HomePower learns each battery's serial number while
it answers (over its own connection), so batteries added before serials were kept are followed too. Twice a day it also checks that each
battery is still the one at its address: two that the router gave each other's are put right. A battery whose
driver reads no serial number (a generic Modbus or local-API battery, a Powerwall, a HomeWizard battery) cannot be told
apart from another device, so it is never moved: its new address is typed in Inverters > Edit.

**Give each device a fixed IP address.** Every battery, meter, plug-in solar inverter or bridge HomePower reaches at an IP
address is best given a fixed one in your router (a *DHCP reservation* or *static lease*, in the router's settings, usually
under LAN or DHCP). Then the router never hands it a new address, and HomePower never loses touch with it. Without one, a
device the router moves goes unread until it is found again (by its serial number, within the hour, as above; a device
that reports no serial number needs its new address typed in). The panel
shows this tip under every address box, and in the alert when a battery at an address stops answering.

Switch it all off with Settings > Finding batteries > *Find batteries automatically*: then nothing is scanned and nothing
is offered.

## How data is updated

HomePower polls: the batteries do not push their readings to Home Assistant (the one exception is EcoFlow's opt-in live feed, below).

| What | How often |
|---|---|
| Every battery's readings, the decision, and any command | Every **10 seconds**, all batteries in one cycle. A command is sent only when the battery is not already doing it, then read back to confirm. |
| Anker X1 extras | PV string voltages and currents every 15 s; temperature every minute; battery packs (charge, health, voltage, power, temperatures) every 5 minutes; software version, and each pack's model, serial and software, every 6 hours |
| EcoFlow (developer API) | Every **30 seconds** through EcoFlow's cloud (the cycles in between use the last reading). With the opt-in [live feed](#settings-reference) on, readings arrive over EcoFlow's MQTT feed within seconds instead; if it cannot connect, the 30-second polling carries on and the feed is tried again every 10 minutes. After a rate limit or a refused request EcoFlow is left alone for 5 minutes. |
| EcoFlow (local Modbus) | Every 10 seconds, like Anker |
| Grid reading, price, solar forecast, weather and other entities you chose | Read from Home Assistant's own state each cycle, so they are as fresh as the integration behind them. A grid reading older than 5 minutes is not steered by. |
| Schedules set in the Anker app ([optional](#schedules-set-in-the-anker-app)) | At start, every 30 minutes, and on *Refresh*; after a failure, 5 minutes later (2 minutes for the first one after a start) |
| Schedules set in the EcoFlow app ([optional](#schedules-set-in-the-ecoflow-app)) | The same: at start, every 30 minutes, and on *Refresh*. A read takes a few seconds up to about a minute (the STREAM Ultra X sends its schedule only in its full report) |
| Cheap-rate hours learned from a price sensor's history | Re-checked every 6 hours |
| Power cuts your network operator lists ([optional, UK only](#power-cuts-in-your-area-uk-only)) | At most once an hour, failed looks and restarts included, and on *Refresh now* (Power cuts tab or Settings), at most once a minute |
| Lightning seen by satellite ([optional](#lightning)) | One small request and one picture about every 5 minutes, only with the Lightning tab on |
| Official weather warnings ([optional](#weather-warnings)) | At most once an hour, every 30 minutes with messages on, failed looks and restarts included, and on *Refresh now* (Weather tab or Settings), at most once a minute |
| Energy, money and plan history | Saved every 5 minutes, and at shutdown |

When a battery stops answering, its last readings are shown as **stale**, and after the *offline after* setting (5 minutes
by default) it is shown **offline** and its sensors become unavailable. A battery the network reports as not there at all is
shown offline straight away. Its readings come back as soon as it answers again; nothing has to be reloaded.

A battery that has stopped answering does not hold up the others: each round waits at most 2 seconds for it, and its answer is
used when it comes. Energy is counted across a gap of up to 5 minutes in the readings of a battery, a meter, a socket or the
grid, from the reading before it to the one after it. The energy of a longer gap is left out, as nobody measured it (a socket's
own rule is under [Sockets](#sockets-1)).

## How HomePower decides

Every 10 seconds HomePower reads all batteries, decides what each should do, sends a command only where the battery is not
already doing it, and reads back to confirm. For each battery the first of these that applies wins:

1. **Manual override** ("charge now for 2 hours")
2. **Backup reserve** (backup mode)
3. **Grid event** (a saving session: see [Grid events](#grid-events-saving-sessions))
4. **Schedule**
5. **Paid to import** (a price below zero; off by default: Settings > below-zero prices)
6. **Goal plan**
7. **Zero-import battery** (the one battery chosen to hold grid import at 0 W)
8. **Paid export** (off by default: see [Paid export](#paid-export))

Then, for batteries nobody has instructed (and, for peak shaving, those whose charging has no room under the limit): **peak shaving** and **export limiting**, **hold-back** (reserve role, save for
peak hours, at its goal, beside a battery that charges from the grid or sells), and finally **hand-back** to the battery's own control. Device limits, charge-level limits and the overall
caps are applied to whatever was decided. Every decision has a visible reason: the *Why* chip on each battery, and the
battery's *target* sensor (*Paused* while HomePower is paused, *Monitor only* for a battery whose control is off, *Left to
the battery* when nothing applies; in automations its states are `paused`, `monitor_only`, `unmanaged` and the modes). In a test
run it shows the plan, as nothing is sent then: its `sent` attribute is false, and `not_sent_because` says why (`test_run`, `offline`,
`waiting` for you to allow the first command, `protected`, `limit` for the day's commands, `paused` or `monitor_only`).

## Schedules

A schedule tells one, several or all batteries to Charge, Discharge, Hold or run on Auto during a time window.

- **When:** start and end time (may cross midnight), days of the week, an optional season (for example 1 Nov to 28 Feb),
  or a single date. *All day* ignores the times.
- **Only while an entity is on:** follow a tariff or on/off entity instead of, or as well as, the clock.
- **Presence:** always, only when home, or only when away.
- **Power and limits:** a power in watts, a charge level to stop charging at, and a reserve to stop discharging at.
- **Share one total across several batteries:** give a total power and HomePower splits it by capacity and charge level.
- **Priority:** when two schedules overlap on a battery the higher priority wins. The Plan tab lists clashes.
- **Where a charge schedule takes its energy from:**
  - *Grid:* charge at the set power.
  - *Solar only:* follow the grid meter and charge only with what would otherwise be exported, never importing to charge.
    Needs a live grid reading; while there is no surplus the battery is held. On batteries that only support Hold
    (EcoFlow) the battery is held so its own panels charge it.
  - *Grid + solar:* the set power, plus any spare solar on top.

Schedules can be added and edited in the panel (Schedules tab) or with the Configure forms.

### Schedules set in the Anker app

Optional, for the **Solarbank 4 E5000 Pro** and the **X1**: the Schedules tab can show the schedule you set in the Anker app,
and the Plan tab then shows it as that battery's plan. Press **Add your Anker login** on the Schedules tab and enter the
email address and password you use in the Anker app (and the account's region).

- On the Schedules tab every slot is a card with its times, power and days, and **Today** shows the day's slots for each
  battery (the Overview's *Today's plan* too).
- Each battery has **one** plan on the timelines. While HomePower only watches the battery (or is paused), that is
  the app's schedule, in place of HomePower's. While HomePower controls it, HomePower's instructions come first and the
  app's schedule fills the time between them, which is when the battery is back under its own control.
- Each bar has the power set for it (*Charge 1000 W*; *max* where it is a limit, as in the EcoFlow app); a short one has the
  power alone. Hover over it for the rest.
- It is read at every start of Home Assistant, every half hour (so a change made in the app turns up by itself) and when
  you press **Refresh Anker**.
- What was last read is kept, and shown at once after a restart. If the first read then fails (the network may still be
  starting), it is tried again after 2 minutes, then every 5; until one works the last schedules stay, with when they were read.
- **Edit** on a slot opens the same editor as **Edit schedule** (beside the battery's name), with that slot picked out.
- **Edit schedule** on the **Solarbank 4 E5000 Pro** changes the whole schedule: add, change or remove slots, set what each
  does (charge, discharge, self-consumption, standby, or discharge at 0 W) and its power, and set which days each group of slots
  runs on (for example one plan for weekdays and another for the weekend). It also switches the app between *Custom* and
  *Self-consumption*. Times are on the hour or half hour, at most 3 slots a day, slots must not overlap, and every day is in one group. The schedule is read
  again before a change is made, and if it was changed in the app in the meantime nothing is sent. Otherwise it is saved as the app
  saves it (Anker's cloud passes it on to the battery) and read back. HomePower sees that the cloud has the change, not the
  battery's own answer, so look at the battery after the first change. Optional (Settings > Anker app, off by default): also
  listen for the battery's own answer over Anker's MQTT while saving, and say so if the battery refuses the schedule (for
  example one that breaks its 3-slots-a-day rule). If HomePower cannot listen, or hears nothing, the save goes ahead as without it.
- **Edit schedule** on the **X1** does the same for its charging and self-consumption slots, and for the level a charging slot
  charges to; times can be any minute, up to 24 slots. The X1 is sent the plan and has to accept it, then it is saved so that the
  app shows it too. The same slots run every day, and discharging and standby slots are set in the app for now: how the app sends
  those to the X1 is not known yet.
- The **X1's rate plan** as entered in the app (super off-peak, off-peak, mid-peak and peak, with seasons, weekdays and weekends,
  and prices) is shown under its slots, and each slot says which rates it runs in. HomePower plans with its own prices, not these,
  unless you switch on *Fill blank prices from the rate plan in the Anker app* (Settings > Anker app, off by default): then
  prices and cheap hours you have left blank are taken from today's rates in the plan. Prices you typed in, and those found in a
  price sensor's history, come first.
- Unless you press Edit and Save (or change a [backup reserve](#modes-scenes-and-overrides) that goes through this login) nothing in the app or the battery is changed, and what HomePower sends to batteries does not
  depend on any of this: control works as before, with or without the login.
- The mode the app has the battery in is shown. In any other than *Custom* (self-consumption, time of use, smart (AI), bill
  saving, time slot, backup, severe weather, off-grid) the Schedules tab says the schedule is not in use and the timelines show
  HomePower's plan: what the battery decides for itself in those modes is not shown.
- On the X1 a charge slot's power is what it takes from the grid: any solar is charged on top of it.
- The login is kept in Home Assistant's storage and sent only to Anker, the password encrypted; it is not in HomePower's
  backup files or the debug file. Anker blocks a login for a day after repeated failures, so one that is refused is not
  tried again until you enter it again. A login that asks for a verification code cannot be used.

These schedules, the X1's backup reserve and switching a Solarbank's reserve on or off are the only parts of HomePower's Anker
support that use Anker's cloud; readings and control stay on your own network.
Anker does not publish this interface, so an update on their side can stop it working. Other Solarbanks may show their
schedule too, but only the two models above have been checked.

### Schedules set in the EcoFlow app

Optional, for the **STREAM 5000** (ES5000) and the **STREAM Ultra X**: the Schedules tab can show the schedule (the
*tasks*) you set in the EcoFlow app, and change a task for you; the Plan tab then shows it as that battery's plan. Press
**Add your EcoFlow app login** on the Schedules tab and enter the email address and password you use in the EcoFlow app. The access and secret keys HomePower reads
EcoFlow batteries with (EcoFlow's developer API) do not give the schedules, so the app's own login is needed; logging in
from HomePower does not log the app out.

- On the timelines it works as the Anker schedules above: one plan per battery, the app's tasks in place of HomePower's
  while HomePower only watches the battery. A battery is matched by the serial number it was added with.
- *Schedules set in the EcoFlow app*, on the Schedules tab, has a card for every task (on or off; a
  one-off task with its date) with **Edit**: switch a task on or
  off, or change its start, its end, the level it charges to and its grid charging limit. Days, the kind of task (charge
  or discharge) and adding or deleting tasks stay in the app.
- **Tasks must not overlap.** The batteries accept overlapping tasks without complaint, so HomePower checks first and
  refuses a change that would make two tasks that are switched on overlap. A task cannot run on past midnight: end it at
  00:00 and start the next one then.
- Tasks already set to overlap in the app can be pointed out: switch on the warning under Settings > EcoFlow (off by default)
  and the Schedules tab names each pair of switched-on tasks that overlap.
- The battery is asked for its tasks again before a change is made, so one made in the app since is not undone; if the task
  itself was changed there meanwhile, nothing is sent and the new version is shown.
- A change is sent to the battery the way the EcoFlow app sends it, and HomePower waits for the battery to show it (the
  STREAM 5000 answers at once; the Ultra X shows it in its next full report, within about a minute) before saying it is
  done. The app shows the change too.
- The mode the app has the battery in is shown. In any other than *Scheduled* (self-powered, AI, time of use) the Schedules tab
  says the tasks are not in use and the timelines show HomePower's plan, not what the battery decides for itself.
- What HomePower itself sends to batteries does not depend on any of this. If HomePower controls a battery, its own
  instructions come first, as they would over a schedule you set in the app.
- The login is kept in Home Assistant's storage and sent only to EcoFlow; it is not in HomePower's backup files or the
  debug file. A login that is refused is not tried again until you enter it again.

EcoFlow does not publish this interface (it is the app's own), so an update on their side can stop it working. Other
EcoFlow batteries are listed if they report a schedule the same way, but only the two models above have been checked.

## Goals

A goal is "be at 90% by 07:00". HomePower works out how much energy is missing and charges in the **cheapest half-hours**
before the deadline, re-planning every cycle as prices and the charge level change.

- **Days** the deadline applies to, which batteries, and an optional cap on charging power.
- **House limits:** the plan keeps to the total charge cap and the import limit in Settings (less what the house usually uses),
  so it takes more half-hours where they allow less power, and says so when there is not enough time. The battery with the
  lower priority number is planned first, and of several goals the one due first. What the cheap hours cannot give is bought
  after them, if there is time before the deadline, or just before them: not hours earlier, at the same price. Where the batteries
  do not all fit under it, they change places only at the start of a quarter of an hour: what is charging goes on until then.
- **Charge from:** *grid* (cheapest half-hours), *solar only* (surplus, nothing from the grid), or *solar first, then the
  cheapest grid half-hours* for what is still missing. Between solar and grid slots the battery is left to its own control,
  so it can still power the house. At its goal, with nothing clearly cheaper coming before the goal is due, it is held:
  what it gave the house would only be bought back.
- **Charge less when the coming solar forecast is good** (Solcast, Forecast.Solar, Open-Meteo or your own sensor): less is bought from the grid.
  Worth ticking with solar panels where export pays less than your cheap rate, or nothing, and with half-hourly prices both ways
  (on 100 days of real Agile prices it saved £1 to £22 in every home tried). Where export pays clearly more than the cheap rate
  (7p nights and 15p export, say) leave it off: filling up at night and selling the sun earns more. HomePower compares the prices in
  Settings: a goal set the dearer way says so, and a new goal starts with it ticked where it saves and there is a forecast.
  *Solar first* alone does not look at the forecast.
- **Work the target out from my usual use:** HomePower learns your house's load, and that of the sockets on your batteries'
  backup ports, for each half-hour (weekdays and weekends separately, and the use while you are away apart from both) and charges only what the coming day is expected to need (with what the batteries lose giving it back, once their round trip has been measured), never above the target you set. Learning takes a
  few days; until then the target you set is used.
- **Export price:** when you are paid more to export than it costs to buy the energy back at your cheapest rate, solar
  goals leave the surplus to export.

- **Lowest carbon** (Settings > Lowest carbon, optional): choose the half-hours goals charge in by price and the grid's
  carbon intensity together. 0% is cheapest only (the default), 100% greenest only, anything between a blend. The carbon
  forecast comes from a sensor that lists `{from, to, intensity}` slots (a carbon intensity integration), or, if you switch
  it on, from National Grid ESO's free carbon intensity API for Great Britain: the national forecast, with no account or key,
  and nothing about your home is sent.

- **Likely finish:** each goal card shows where its batteries are likely to finish, as a range ("between 84% and 90%, most
  likely 88%"), from how closely they have really charged at the power they were told (the poorer and better tenth of the
  recorded charging half-hours) and the time left before the deadline to make up for it, within the limits set. It says when
  the middle of the range falls short of the target, and that it is still
  learning until a few half-hours of charging are recorded.
- **Rest level while away** (Settings > Backup & away, 0 = off): while away mode is on, goals charge no higher than this
  level (50-60% is typical for a long absence: cells age slowest about half full). Your own Away switch rests them at
  once; away read from an entity (a person, `zone.home`) only once it has lasted a day, so a day out does not leave the
  batteries short for the evening.

The Plan tab shows the goals, a **price chart for the next 24 hours** with the half-hours HomePower will charge in, and a
timeline of what each battery will do: a manual override that is running, a grid event, your schedules, charging while
you are paid to import, and the goals' charging, in the order HomePower goes by.

**Run an appliance at the cheapest time** (Plan tab): pick the switch that starts it (a dishwasher, washing machine or
dryer on a smart plug, say), how long it runs and when it must be finished. HomePower finds the cheapest run of that length
before then from the prices, switches it on at the start and, if ticked, off at the end. The runs are listed with their
start, average price and state, and can be cancelled. A run still waiting is planned again when new prices are known (tomorrow's
are usually published in the afternoon; until then today's at the same times are taken) and moves if they make it cheaper. With no prices for those hours (a plain "price now" sensor) it goes
in the cheap-rate hours where they are known, and otherwise starts at once. A run left on at the end simply finishes. If the switch will
not go off (at the end, or when cancelled), the run shows **switching off** and HomePower tries again each minute until it
does, giving up 12 hours after the deadline. While HomePower is paused, or in a test run, a run that is due waits (and says so); it
begins when that ends, if it can still finish in time. One that is running already is still switched off at its end.
The appliance must start by itself when its power comes on.

## Tariff and prices

Prices are needed for goals, savings and the cheap-rate features. Any of these work:

- **A rates sensor** with a list of `{start, end, value}` in its attributes (Octopus, Agile, Nord Pool...), the lists
  of Energi Data Service, ENTSO-E, EPEX Spot, Frank Energie or Amber (each price lasts until the next one), or a plain
  "price now" sensor. For Home Assistant's own Nord Pool, Tibber, EnergyZero and easyEnergy integrations pick the sensor
  of the current price: HomePower asks the integration for today's and tomorrow's list itself. The Hildebrand Glow rate sensor is found automatically. With a price-now sensor (or a flat rate),
  the prices cannot say when the cheap rate is, so the cheap hours you type (or HomePower finds) decide it: for the
  cheap-rate share, the month's cheap-rate column and diverting surplus at the cheap rate. Prices and cheap hours you leave
  blank are filled in from that sensor's recorded history (the price levels the IHD tab's **Tariff** card shows) once a
  day or so is recorded, so a Glow's rate alone is enough to plan with; what you type always wins.
- **A simple two-rate tariff:** type the standard rate, the cheap rate and when the cheap rate starts and ends. Quick-fill
  buttons cover Octopus Go, Intelligent Octopus Go, Economy 7, 23:30 - 07:30 and Cosy Octopus.
- **Several cheap periods a day:** add more windows, for example `13:00-16:00, 22:00-00:00`
  (`1pm-4pm`, `1300-1600` and `13-16` are read too).
- **A peak rate too** (optional, #421): tariffs such as Octopus Flux, Cosy and 100Green have a third, dearer rate at the
  busiest time of day. Type the peak rate and its hours (for example `16:00-19:00`); the *Octopus Flux* quick-fill
  button fills Flux's cheap and peak hours. The peak half-hours are priced at the peak rate, so charging and *keep stored
  energy for dearer hours* plan around them; the Plan tab's price chart draws them red and the Overview price tile says
  when it is peak (or when the next peak begins). With a rates sensor the hours alone are enough: its prices are used.
  Without typed hours, a sensor whose prices have three levels or more (Flux, Agile) has its dearest half-hours drawn as
  peak. Export can follow the same hours: an export price for the peak hours and one for the cheap hours (Flux pays more
  at the peak), each falling back to the export price when left empty. *Compare tariffs* lines take `dear=` and
  `dear_window=` too, and the ready-made Flux and Cosy lines include their peak (with live Octopus prices, today's peak
  rate; with a "price now" sensor such as a Glow's, the dearest of the price levels it recorded, in its hours). Where
  peak hours overlap cheap ones, the peak wins: those half-hours are not cheap. A peak price without peak hours is
  refused, since it would do nothing.
- **Worked out from history:** if you leave the times empty, HomePower estimates the cheap period from two weeks of the
  rates sensor's history. Such sensors can run up to an hour late, so this is an estimate (the end is pulled back half an
  hour to be safe). Times you type always win.
- **Your tariff, guessed from your import:** with batteries on a time-of-use tariff most of the grid import falls in the
  cheap hours. After a few days HomePower matches the half-hours it recorded against common UK tariffs (Octopus Go,
  Intelligent Octopus Go, Economy 7 at 00:30 or 23:30, Octopus Flux, Cosy Octopus) or, failing those, the window where the
  import is most concentrated, and Settings > Tariff & prices offers it with a *Use these hours* button (not when those are already
  the cheap-rate hours set). It is never applied by itself.
- **Compare tariffs:** Settings > Compare tariffs has *Add common UK tariffs*, which fills in your own tariff (from the
  prices in use) and the common time-of-use ones at typical prices, keeping lines already there. Put in the prices each
  supplier quotes you before relying on the result. With a currency other than pounds the button is *Add my tariff* and adds
  only your own: the common ones are British.
- **Live Octopus prices** (optional, Settings > Compare tariffs, #411): choose your region (the letter on your bill or
  in your MPAN's distributor) and *Add common UK tariffs* fills in Octopus Go, Cosy Octopus, Octopus Flux and Flexible
  Octopus at today's unit rates and standing charge for that region, read from Octopus's public price list a few
  times a day (no account; only the region letter is sent). Tariffs it has no price for keep their typical prices.

If a price sensor drops out, the prices it already gave are used until they run out.

Rates in pence/cents or pounds/euros are detected automatically, or you can say which: from the price sensor's own unit where it gives one (p/kWh, c/kWh or ct/kWh are pence/cents; GBP/kWh, EUR/kWh or £/kWh are pounds/euros), else from the whole price table (if any price is 5 or more it is pence/cents, so a 3.5p slot or a 4.1p export rate is read correctly). In a currency where 5 or more a kWh is an ordinary price (Kč, ¥, ₹, Ft and the like) prices are taken as whole units. A sensor giving prices per MWh (Nord Pool can) is read per kWh. A sensor listing the same half-hours twice (in `rates` and in `today`/`tomorrow`) has each priced once. Clock-change days (23 and 25 hours) are planned in real time, so a fixed cheap window keeps its true length.

**Save the battery for peak hours** (optional) holds the batteries during cheap-rate periods so their charge is kept for
the expensive hours, the zero-import battery's too. It never holds a battery while that battery's own panels are producing, nor any while there is
spare solar. (With *Keep stored energy for dearer hours* on as well, one with its own panels is held too on a dull day, when the house uses all of their sun as it comes.) One that is already charging by itself, from a plan in its own app, is left
to it. It is meant for a tariff with one cheap
rate, where it can save a lot with a battery that panels fill. With half-hourly prices "cheap" is much of the day, and on 130 days of
real Agile prices it cost a little in most homes tried and more with a large battery and panels: leave it off there.

**Intelligent Octopus extra cheap slots** (optional): pick the Octopus Energy integration's *intelligent dispatching* sensor
(Settings > Tariff & prices; HomePower names it there when it finds one). The extra cheap slots it lists outside your fixed cheap
window are priced at the cheap rate, so goals and the day plan can use them and everything that asks "is it cheap now?"
counts them. Only Octopus's own smart charging counts: a bump charge you ask for in the app is billed at the normal rate,
so it is left out, as the Octopus Energy integration does. While a dispatch runs, the batteries are held (the zero-import battery too), so they are not emptied into the
car while the house is on the cheap rate anyway. If the sensor drops out during a dispatch, they stay held for 10 minutes more, or to
the end of the slot it had listed.

**Below-zero prices** (optional, off by default; Agile "plunge" slots): while you are paid to import, every battery that can
charge fills up whatever the goals say, and the Solar surplus switch is turned on. While exporting would cost money (an export
price below zero), batteries nobody has told what to do soak up the spare solar instead of letting it go out; they never
charge from the grid for it. Schedules, manual overrides, backup mode and grid events still come first.

**Battery wear** (optional, *Battery wear per kWh*): what cycling one kWh through the battery costs in wear, in the same
unit as the prices. A rough figure is the battery's price divided by (its capacity in kWh × its rated cycles): 4000 / (10 ×
6000) = 0.067, about 6.7p. Paid export and the *is storing worth it* figure in Insights must beat it, and spare solar is
left to export when storing it would earn less than the wear it costs.

### Paid export

Off by default (Settings > Paid export). Batteries discharge to the grid when **exporting pays more than buying the
energy back later**, and in the **best-paid half-hours** for what is stored:

- **The day plan.** From the prices, HomePower works out where the stored energy is worth most between now and the
  cheapest coming import price (when refilling is cheap again): running the house in the dearest half-hours, or exporting
  at full power in the best-paid ones. Uses are taken best-paid first while the energy lasts, so on Agile Outgoing the
  battery is not sold at 15p in the afternoon when the 18:00 peak pays 30p. Exporting in a half-hour also runs the house
  there first, as a battery always does: while it uses more than expected, and importing costs more than exporting pays, the
  batteries give that too. The house's usual use is learned (400 W is assumed until it is). The plan is
  worked out again every cycle as prices, charge and use change, and the Plan tab's price chart shows it. It looks 24 hours
  ahead, and up to 48 when tomorrow's prices are known (Agile publishes them at about 16:00), but never past the deadline of
  a goal that charges from the grid, and not past 24 hours while a charge schedule exists: those refill the batteries at
  their own time, so the plan must not value the energy against a cheaper price after them.
  Each half-hour's export is kept within the house's **export limit** (Settings > Limits), so with a 3.6 kW limit the
  energy is spread over more half-hours instead of being planned for ones it cannot all leave in. An Anker X1 also has
  its own export limit, often set by the installer for the grid connection: tick **Plan paid export within the Anker
  X1's own export limit** (optional, off by default) and HomePower reads it from the X1 every few minutes and plans
  within it too (the lower of the two counts). The X1 holds its own limit whatever it is told to discharge.

- The export price comes from an **export price sensor** (Octopus Agile Outgoing, Flux, Nord Pool...: price slots in its
  attributes, or a plain sensor whose state is the price now), or the fixed export price under Tariff.
- Exporting must beat the cheapest import price in the next 24 hours divided by the batteries' own measured round trip (85%
  until it is known: the energy lost putting it back into the battery), plus the battery wear above.
- That holds where something charges the batteries from the grid: a goal, or a charge schedule that runs within the next two days
  (either for a battery HomePower can tell to charge, not a monitor-only one), or the battery's own app (HomePower
  sees whether they were charged from the grid in the last week). If nothing does, energy sold is not bought back at the
  cheapest price: the house pays the usual one later. Then the plan sells only for more than half the average import price. The
  same where the goal uses the solar forecast: it leaves what was sold to the sun.
- A battery never goes below the level you set; the plan itself keeps what the house needs until the cheapest price
  comes round. Several batteries share the export power by the energy each has stored.
- Paid export does not take a battery below its goal's level when the energy would have to be bought back, before the goal
  is due, for more than it was sold for, nor below the level of a goal that charges from solar: the sun would only put it back.
  (A goal due only after another day's sun, 20 hours or more from now, does not keep a dear evening from being sold.)
- While one battery sells (by a Discharge schedule too, where exporting pays), another that has nothing left to sell, or cannot be
  told to discharge, is held, so it does not charge from what is being sold. Spare solar goes straight out once more stored energy would not earn more later; only what would go over the export limit is stored.
- Only batteries that can be told a discharge power take part (not EcoFlow over the cloud). Overrides, backup mode, grid
  events, schedules, goals and the zero-import battery all come first; load rules and the export limit still apply.
- Insights shows what exporting pays now against what buying back costs.

### Grid events (saving sessions)

Settings > Grid events: pick one or more entities (comma-separated) that say when an event runs: the Octopus Energy
integration's saving-session binary sensor or its event entity (which lists the sessions you joined), a calendar (on while
one of its events runs), or an `input_boolean`. While an event runs, every battery that can discharges down to its minimum to run the house, and nothing charges from the grid
(the export limit may still charge from power that would otherwise go out over the limit). A battery that cannot be told
to discharge is handed back to its own control, which powers the house, or held while the others send power out (it would
only charge from that). Manual overrides and backup mode still come
first. The start and end are logged under Activity (Overview tab), and the Plan tab's price chart shades the event.

**Charge up before the event** (optional, a percentage): when the entity says when the next event starts (a calendar or the
Octopus Energy saving-session sensor or event entity; a plain on/off helper cannot; all-day calendar entries are ignored), a
goal charges the batteries to that level in the cheapest half-hours before it starts, so there is more to sell during the
session. It is not held back by *leave room for the solar forecast*, since the energy is meant to go out during the event.

### Free electricity sessions

Settings > Prices > Free electricity sessions (#1442, off until an entity is filled in): one or more entities that show when electricity is
free, such as the calendar or the events entity of the Octopus Energy integration for its free electricity (Power Up) sessions.

- **During** a session every battery that can be told to charges from the grid at full power, within your import limit, and a full one is
  held so that the house uses the grid. Manual overrides, backup mode, grid events and your schedules still come first.
- **Before** one that starts within a day, the charge bought from the grid stops short, so that there is room for what the session can
  bring, less what the house is likely to use until then. It never stops below the batteries' minimum and that use.
- Suppliers give only what you use **above your usual** for nothing, so HomePower still counts costs and savings at your normal prices: what it
  shows for such a day is on the low side.

## Grid reading

Peak shaving, the export limit, solar-only charging, the zero-import battery and savings need to know what the house is
importing or exporting. In **Settings > Grid meter** you choose which sources to use and in what order; the first one with
a reading is used, and an unticked one is never used:

- **Your own sensor:** an import sensor, optionally an export sensor to subtract. Each may be a power sensor (W/kW) or a
  cumulative energy counter (Wh/kWh). A counter that reads lower than before gives no reading until it either rises from
  there (a reset, such as a daily counter at midnight: used at once) or comes back (a misread: skipped, never counted as
  a burst of power). Tick *positive when exporting* if it is the other way round. With an export sensor set,
  both must have a reading: while one is missing the next source is used.
- **A smart meter** added on the Meters tab (see [Smart meters](#smart-meters)) with a channel on the grid connection.
  One that Diagnostics' comparison of the grid readings finds does not measure the whole house (it disagrees with the
  readings that agree, or reads the wrong way round) is passed over, and the next one is used: a clamp on the house's own
  circuits taken for the grid would count the house's use twice. With only two readings to compare and no Glow display,
  HomePower cannot tell which is wrong, so the meter is still used.
  Each smart meter with a grid part also has a row of its own in the order, so one can come before another (an X1's own
  meter before a smart meter on the house's circuits, say), sit above or below the other sources, or be unticked and
  never used. **Any other smart meter** covers the meters not given a row, such as one added later.
- **A battery that measures the whole house.** Each battery has a setting for this. An Anker X1 sits at the grid connection
  and does, and so does a hybrid inverter installed with its own meter or clamp there (Huawei, Sungrow, SolaX, Sigenergy,
  Sunsynk / Deye, Victron, Powerwall), once it has read anything but 0; plug-in batteries normally only measure themselves and are not used unless you say so. (Some
  single-phase Sunsynk / Deye of 15 kW and more count the grid in tens of watts: HomePower works out which within a minute of it giving or taking 500 W, and uses it from then on.)
- **Hildebrand Glow**: the [IHD tab](#in-home-displays-ihd)'s Glow account, or the Hildebrand Glow (DCC) integration,
  found automatically. Best is the **Glow display's own live feed** (Glow Bright IHD or Glow Stick):
  in the Glow app, under the display's settings, switch on **MQTT** and point it at the broker Home Assistant uses (for
  example the Mosquitto add-on: its address, port 1883, and a Home Assistant user name and password). HomePower then
  reads the meter's live power from it (about every 10 seconds, any topic prefix) with nothing else to set up. With two
  displays on one broker (two supplies), it follows the first one heard while that one keeps sending, rather than
  switching between two meters. Without
  that feed, or when it goes quiet for a minute, the Hildebrand cloud sensor is used, which can run many minutes late.
- **A meter reader added on the IHD tab**: a [HomeWizard P1 meter](#homewizard-p1-meter), read every 5 seconds on your
  network, while its reading is fresh; else a [Tibber Pulse](#tibber-pulse), read every 5 seconds through its bridge;
  else a [geo display](#geo), read every two minutes; else an [Octopus Home Mini](#octopus-home-mini), read once a
  minute, while it is sending.
- **EcoFlow's cloud figure**, as a last resort.

Settings shows which source is in use. The setup check warns when the reading is more than two minutes old, and a reading
more than five minutes old is not used to steer solar charging.
A reading that is missing once or twice (a battery, its charge level or power, or the grid) changes nothing: the last one stands in for up
to a minute, a charge level for two. Nor does a charge level that goes back and forth by a point.

A reading can also be later than it says, when a sensor passes on what its meter showed 10 or 20 seconds before. HomePower
finds that out by itself from how the reading follows the batteries, and allows for it, so batteries do not swing up and down
after a late reading (the debug file shows the delay it found as `meter_delay_s`). What a battery on its own control does in the
meantime is taken as its answer to the house, not as an export or an import of its own.

When several batteries could stand for the house, one you set to **Yes** ("Does this battery's meter measure the whole
house?") comes before one that only usually does, then the order of your battery list. An Anker X1 counts as measuring
the house only while its own grid meter answers (without it, the X1's grid figure is no meter reading); set it to **No**
if the X1 is on another building's supply or a circuit of its own. If two readings that should both be the house's grid
(batteries, smart meters, your sensor) clearly disagree for 10 minutes (more than 300 W and 30% apart), an alert names
both and the one in use, so the one that does not measure the whole house can be set to No.

## Smart meters

A smart meter tells HomePower what the whole house does at the grid connection, and how much **solar from another
inverter** there is (panels not wired through a battery, such as an older solar system with its own inverter). Without one,
HomePower only knows about solar a battery reports itself. A meter that is not at the grid connection can measure the
**house's whole use** or **circuits** instead (a clamp on the house's own supply after the batteries, or on a ring main).
HomePower reads a meter every cycle and never controls it. Meters have a tab of their own in the panel: **Meters**.

Meters HomePower can read:

| Meter | How HomePower reads it | Before you add it |
|---|---|---|
| **Anker SOLIX Smart Meter Gen 2** | Directly, over Modbus TCP on your network | In the Anker app open the Smart Meter > Settings and switch on **Modbus TCP**. Note the meter's IP address (your router's device list shows it; give it a fixed address there if you can). |
| **Anker SOLIX P1 Meter** | Directly, over Modbus TCP on your network | Needs the meter's firmware 3.0.0.2+ and the Anker app 3.27.0+. Switch on **Modbus TCP** in the app as for the Gen 2. It gives one figure, the grid connection's (from your smart meter's P1 port), plus its import / export kWh. Found by itself like the Gen 2. |
| The meter wired to an **Anker SOLIX X1** | Through the X1 itself: the X1 keeps its own copy of the meter's readings, read over the Modbus connection HomePower already has to the X1 (no address, no second connection) | Add the X1 on the Inverters tab. Its meter is then listed under **Found**. |
| **Shelly** energy meter (Pro 3EM, Pro EM, 3EM, EM...), for example the one an EcoFlow STREAM is paired with | Through Home Assistant's own Shelly integration | Add the Shelly in Settings > Devices & services (Home Assistant usually finds it by itself). |
| A meter in **Anker's official integration**, or an **EcoFlow Smart Meter** in the EcoFlow-Cloud integration | Through that integration's sensors | Nothing: it is found by itself (below). |
| **Plug-in solar**: an APsystems EZ1, Hoymiles through OpenDTU, a Zendure SolarFlow with no battery pack, and microinverters in other integrations | See [Plug-in solar](#plug-in-solar) | |
| **Any other meter or solar inverter** Home Assistant already shows | Its power (W / kW) or energy (kWh) sensors | Have the sensors in Home Assistant. |

### Adding a meter

1. Open HomePower in the sidebar and go to the **Meters** tab.
2. If your meter is listed under **Found**, click it: the form opens filled in. Otherwise click **Look for meters** (this
   also scans your network for Anker meters, which takes a few seconds), or **Add smart meter** to fill in the form yourself.
3. **Which meter?** Pick the kind. For an Anker meter, type its IP address (the port is 502 and the unit ID 1 unless you
   changed them). For a Shelly, pick it from the list. For any other meter, pick any of its grid sensor, its solar sensor,
   its house sensor, and its circuits (**Add a circuit**, then a sensor and a name for each).
4. **What each part measures.** Every clamp set, clamp or phase is one of:
   - **Grid connection**: it measures what the house takes from or gives to the grid. HomePower expects + while importing;
     tick **Reverse** if yours reads the other way round.
   - **Solar (another inverter)**: it measures the output of a solar inverter that is not part of a battery. Which way the
     clamp faces does not matter: solar is read as a size, and under 10 W counts as none (an inverter's own draw at night).
   - **House use**: the house's whole use, measured directly (a clamp on the house's supply after the batteries). It is
     never taken as a grid reading. With no grid reading, it is the house's figure (before any battery's own load figure);
     the meter gets a house power and a house energy sensor.
   - **A circuit**: one circuit's use (a ring main, a heat pump, a garage). It is shown just as a [socket](#sockets) is: its own
     branch on the Flow chart, its energy, share of the house and cost on the Sockets tab (where it is marked as the meter's,
     and edited on the Meters tab), and an energy sensor for the Energy dashboard. It is named by the part's **Name**.
   - **Not used**: nothing HomePower needs (an empty clamp set, say).

   Several grid channels (a three-phase meter with no total, say) are added together, and so are several solar or house
   ones. A meter that measures only the house or circuits needs no grid part at all.
5. Click **Test**. It reads the meter once and shows each part's reading and the grid and solar figures. Check that the grid
   figure says **import** while the house is using power from the grid (at night with the batteries idle, for example). If
   it says export, tick Reverse and test again.
6. Give the meter a name and click **Save**.

Usual setups:

- **Anker Smart Meter Gen 2:** CT1 on the grid connection and CT2 on the other solar inverter (the defaults). With nothing
  on CT2, set it to Not used.
- **Shelly Pro 3EM / 3EM** on a three-phase supply: the total is the grid (or the three phases, on a 3EM without a total);
  HomePower suggests that. A phase used for solar instead can be set to Solar; the others stay Grid.
- **Shelly Pro EM / EM** (two clamps): usually clamp 1 on the grid and clamp 2 on the solar inverter, as HomePower suggests.
- **A Shelly plug or PM Mini on a (balcony) solar inverter:** it is not listed as a Shelly meter (it is a plug, and every
  plug in the house would be listed). Add it as **Other meter or solar inverter** and pick its power sensor as the solar
  sensor.
- **EcoFlow STREAM with a Shelly:** the STREAM already passes on the Shelly's grid figure, but not its solar. Add the Shelly
  here so HomePower gets the solar from another inverter, and a grid reading that does not depend on EcoFlow's cloud.
- **Anker X1:** add **Anker SOLIX X1's own meter** from **Found** (or pick the kind and then the X1). Its one part is the grid
  connection. Its card shows what the X1 reads from the meter: each phase's power, the voltage, the power factor and the
  meter's own import / export kWh counters, which HomePower's energy figures for it are counted from. If the X1 says its
  meter is offline or at fault, the meter shows no reading and says so. One meter per X1; removing the X1 from HomePower
  removes its meter too (with its sensors and energy).
- **Anker's own integration already reads the meter:** add it from **Found** rather than as an Anker Smart Meter Gen 2.
  HomePower then uses that integration's sensors, so the meter, which may accept only one Modbus connection, is not asked
  for a second one.

### After adding it

- The meter's card shows whether it is reading, its grid and solar figures, and each part's own reading. **Edit** changes
  the meter or removes it (removing it from HomePower leaves the meter itself untouched).
- Each meter is a device of its own in Home Assistant (*HomePower* + its name), with a **grid power** sensor and/or a
  **solar power** sensor, and for an Anker meter each clamp set's power (as diagnostics). The model, serial and firmware are
  filled in once the meter has been read.
- **Energy for the Energy dashboard:** each meter also has **grid energy imported** and **grid energy exported** (for an
  Anker meter, what its own kWh counters add from when it was added, including while Home Assistant was restarting; for
  other meters HomePower adds up the grid power) and **solar energy** (added up by HomePower). They only ever go up:
  ticking Reverse changes where the next energy is counted, never what is already counted, and a meter whose counters
  reset or change steps (a firmware update) simply carries on. A count lower than before is taken as a misread, adding
  nothing, until it has stayed lower for 10 minutes; only then is it a reset. Use them as the Energy dashboard's grid and solar sources,
  instead of HomePower's whole-house totals, if you prefer the meter's own figures; not both for the same thing.
- HomePower's lifetime energy and money totals (and a Glow meter's register) are written to Home Assistant once a minute at most, to keep its database
  small (a new row every few seconds otherwise). Nothing is lost: the next one has it all. To make it smaller still, set
  **Settings > Home Assistant's database**: with 20 there, a power sensor is written again once it has moved by 20 W, or after
  a minute, which roughly halves their rows. An automation sees a smaller change up to a minute late; HomePower itself uses
  every reading. It is off (0) unless you set it.
- **Grid reading:** a meter with a grid part is a source for HomePower's grid reading. In **Settings > Grid meter** it is
  "A smart meter added on the Meters tab": by default it is used after your own sensor and before the batteries' readings.
  Move it or untick it there. See [Grid reading](#grid-reading).
- **Solar from another inverter** counts in HomePower's solar energy, the house's use, self-consumption, the Flow tab and
  the forecast comparison, and has a sensor of its own (*Solar power (other inverter)*, on the HomePower device). It is
  never counted as a battery's own solar, since it does not charge a battery directly.
- **Counted once:** solar comes from the meters that measure it. When none does, HomePower uses an Anker battery's own
  "3rd party PV power" reading (the solar its paired Anker meter measures; the Solarbanks and the X1 report it), so the same
  solar is never counted twice. A battery that reads 0 there because nothing is paired adds nothing.
- **When a meter stops answering:** its last reading is kept for a minute (one missed reading is not a meter gone). After
  that its card says why it has no reading, its sensors become unavailable, and its figures are not used until it answers
  again. Meanwhile the grid reading moves to the next source in the order. An Anker meter that does not answer is asked
  again after 30 seconds, then less and less often (every 5 minutes at most), so a meter that is switched off does not slow
  HomePower down; its card says when it will try again, and **Test** always tries at once.
- **Alert:** a meter that has had no reading for as long as a battery takes to count as offline (Settings, "offline after",
  5 minutes by default) raises an alert: a notification (and on your phone, if you chose that), a banner in the panel and
  an entry under Settings > Repairs saying what HomePower is going without. It clears itself when the meter answers again,
  and goes if you remove the meter.

### Found by themselves

The **Meters** tab lists meters HomePower does not read yet, each one click to add (check what each part measures,
then save):

- Shelly energy meters in Home Assistant's Shelly integration (plugs and relays that report power are left out);
- meters in **Anker's official integration** (a Smart Meter Gen 2's CT1 / CT2 power sensors, a P1 Meter's one figure), and EcoFlow Smart Meters in the
  **EcoFlow-Cloud integration**. An Anker meter that Anker's integration reads is offered that way only, not also as found
  on the network, and neither is offered once HomePower reads that meter over Modbus;
- **Anker Smart Meter Gen 2s and P1 Meters on your network**, found by the same quiet scan that finds Anker batteries (after start-up and
  twice a day, Settings > "Find batteries automatically"), or straight away with **Look for meters**. The scan never
  contacts a meter HomePower already reads, and a meter that has moved to another address (recognised by its serial) gets
  its new address.

### If it does not work

- **Anker meter: "No reading"**: check that Modbus TCP is on for the meter in the Anker app, that the IP address is right,
  and that nothing else reads the meter over Modbus (Anker's own integration, for example: add the meter from Found
  instead, as above).
- **Not in Found**: an Anker meter needs Modbus TCP switched on, and a Shelly must be in Home Assistant's Shelly
  integration. You can always add a meter by hand.
- **The grid figure has the wrong sign**: tick Reverse on its grid part (Test shows which way it reads). HomePower spots
  this by itself too: a meter that says the house is exporting at night, with no battery discharging and no solar, for
  half an hour, raises an alert (a house cannot export with nothing making power). And when two whole-house readings are
  mirror images of each other (+1.2 kW against −1.2 kW), the disagreement alert says one of them reads the wrong way round.
- **Solar shows on the wrong clamp, or the house's use looks wrong**: edit the meter and check which part is Grid and which
  is Solar. A solar clamp counted as Grid makes the house look as if it imports less than it does.
- For a bug report, the **Download debug file** button (Diagnostics tab) includes each meter's kind, parts and readings,
  without names, addresses or serial numbers.

## Plug-in solar

Plug-in solar is a solar inverter with **no battery**: a balcony, shed or garden panel kit of up to 800 W plugged into an
ordinary socket (legal in the UK since 2026; "balcony solar" elsewhere in Europe). HomePower adds each one as a smart meter
with a **solar** part, so what it makes is counted as solar from another inverter, once: in the house figure, solar used,
the forecast comparison, room for solar, diversion and the reports.

| Inverter | How HomePower reads it | Output limit |
|---|---|---|
| **APsystems EZ1** (EZ1-M and other EZ1 models with the local API) | Directly, over its local API (Local Mode in the AP EasyPower app), no cloud | Yes |
| **Hoymiles HM / HMS / HMT** on an **OpenDTU** | Directly, over OpenDTU's local API: every inverter on it added up | Yes, with OpenDTU's admin password |
| Hoymiles on an **OpenDTU or AhoyDTU** sending to Home Assistant over **MQTT** | Found by itself: each inverter's AC power sensor | OpenDTU's non-persistent limit |
| Hoymiles **HMS-…W-…T** Wi-Fi inverters, DTU-WLite / DTU-Pro | Found by itself (Hoymiles Wi-Fi integration) | No (its limit is persistent) |
| APsystems EZ1 in Home Assistant's **APsystems** integration | Found by itself | Yes |
| **EcoFlow PowerStream** 600 / 800 W | Found by itself (EcoFlow-Cloud integration) | No |
| **Enphase** IQ microinverters behind an Envoy | Found by itself (Enphase Envoy integration) | No |
| **Zendure SolarFlow 800 / 800 Pro with no battery pack** | Directly, over its local API (or found by itself in Zendure-HA while it has no pack) | Yes, over its local API (working memory only) |
| **Any other kit** (TSUNESS, UKSOL, Perlight, PatioSun, Deye, Growatt ...) | Plug it into a smart plug that measures power and pick the plug's power sensor, or any sensor for the inverter's output | If you pick a number entity for its limit |

Add one on the **Inverters** tab, under *Solar only*: **Add plug-in solar**, choose the kind and give its IP address (or,
for any other kit, its output sensor), or click it under **Found** (**Look for plug-in solar** offers microinverters other
integrations have set up). It is a solar inverter throughout, not a meter: its own device in Home Assistant with its
*solar power* and *solar energy* sensors, and alerts that name it one (*Solar inverter Balcony has no reading*, under
Repairs as *solar inverter offline*). The Meters tab keeps meters of the grid, the house and circuits; a meter of solar
alone is a solar-only inverter too. Use one way in per inverter, or its solar is counted twice. An inverter that runs on
its panels (an EZ1) and stops answering at night, or at dusk and dawn once its output has faded, is read as 0 W, *asleep*,
not as an inverter gone.

**Limit plug-in solar output** (Settings, off by default): while exporting costs money (a negative export price) or goes
over your export limit, HomePower turns the inverter's output limit down by what is still exported after the batteries
have taken what they can, turns it up again as the house uses more (also while a battery is what runs it), and puts your own limit back afterwards, when paused, in a test run, when the meter is edited or
removed and when HomePower stops. It uses only limits kept in the inverter's working memory, changes them at most once every half
minute, and leaves alone a limit you change yourself. The meter card shows *Output limited to … W* while it holds one.

**Where each figure comes from:** [docs/solar](docs/solar/README.md) has a page per way in: the models, every reading
(API field or entity), how it is checked and scaled, the output limit's requests, and how limiting decides.

## Sockets

A **socket** is a sensor Home Assistant already has that measures power used *inside* the house: a smart plug, a
sub-meter on a circuit, an appliance monitor. Add them by hand on the **Sockets** tab (HomePower lists the power and energy
sensors not used for anything else, smart plugs first, but never adds one by itself). HomePower only reads them.

A smart meter's part set to **A circuit** (see [Smart meters](#smart-meters)) is a socket too: it is listed on the Sockets tab
with the others, marked as that meter's, located under the meter's name, and changed or removed by editing the meter
(**Edit its meter**). Everything below applies to it, except that it is always powered from the house.

- **The sensor** can be power (W, kW or any other unit of power Home Assistant offers) or an energy counter (Wh, kWh, MJ and so on: its power is worked out as the counter moves).
  Tick **Reverse** for one that reads negative while drawing power; the form shows what the sensor reads as you pick it.
  A sensor already used for the grid reading, a smart meter or a battery cannot be a socket too, and a socket's sensor
  cannot then be picked for any of those (it would be counted twice).
- **Location** (optional): a room, say "Kitchen". The Flow chart shows each socket by its name with its location under
  it, and sockets in the same location side by side.
- **Feeds a battery**: for a plug that charges a battery HomePower already counts (a plug-in battery's charger). Its power
  is that battery's charging, so it is kept out of the house's use.
- **Powered from**: the house (the usual), or a battery, for a circuit run from that battery's own backup (EPS) sockets rather
  than plugged in to the house. The Flow chart then draws it below that battery, the power going from the battery to it. It
  is not part of the house's use: it is left out of the sockets' total, Unallocated and its share of the house. The line
  from that battery into the house carries the battery's power less what its backup port gives the sockets on it (that
  power is drawn on their own lines, not counted into the house as well), and so does the house's figure when HomePower
  works it out from the grid, battery and solar flows. A battery that reports its grid side on its own (a STREAM 5000-series
  battery) already leaves its backup port out of that figure, so nothing is taken off it again: it shows 0 W into
  the house while it only runs the sockets on its port. If that battery is removed, the socket is drawn from the house again.
  When such a socket's sensor has no reading (its integration is down, say), its power is worked out from what the battery
  says its port gives (Anker Solarbank and X1, EcoFlow STREAM), less the sockets on it that do read; two or more without a
  reading share it by what each last drew, or usually draws. The chart shows these as *~330 W*, and they are not added to the
  socket's energy or cost. A battery that does not report its port: the socket's last reading stands for an hour.
  If the house itself is wired to run from a battery's backup sockets, tick **Its backup (EPS) sockets power the house** on
  that battery (Inverters > Edit): sockets on them are then the house's own use, drawn from the house and counted in it.

Once there is a socket, the **Flow** chart shows a row of them above the house, each by its name, taking power from it (and those on a
battery's backup sockets below that battery), and **Unallocated**: the house's use the sockets do not measure, the house's
figure less every socket the house powers (never below 0). Unallocated is there whenever any socket is. A socket with no reading, or drawing power with no update for an hour, is shown but
not counted (its energy is added when its next reading comes, for up to 12 hours: a sensor that sends only changes says nothing while its load is steady), unless it is on a battery's backup port, as above (one at 0 W may send nothing for hours: that stands); if the sockets add up to more than the house is using, the chart says so (two may measure the same thing).

The Sockets tab shows each one's power now, its energy, share of the house's use and cost today (at the price of each
moment), today by half hour and the last 7 days. HomePower adds up each socket's energy itself (kept 35 days by day, and
for good as **HomePower &lt;socket&gt; energy**, a sensor for the Energy dashboard's individual devices). Sockets go in
backups and the debug file (without their names or sensors).

## In-home displays (IHD)

The **IHD** tab connects your smart meter's in-home display account or meter reader. Today that is **Hildebrand Glow**
(the Bright app's login, with or without a Glow display or Glow Stick), the **HomeWizard Wi-Fi P1 meter** (see
[below](#homewizard-p1-meter)), the **Tibber Pulse** ([below](#tibber-pulse)), **geo** displays ([below](#geo)), the **Octopus Home Mini**
([below](#octopus-home-mini)) and **n3rgy** ([below](#n3rgy)). The top of the tab shows the figures at a glance, from whatever is set up: power now
(importing or exporting; a P1 meter's first, as it is seconds old), electricity and gas used today with their cost, the
total cost today, export today, the unit rate and standing charge, and a P1 meter's gas reading. With a Glow account
HomePower shows, for each smart meter (electricity and gas):

- usage today (from the DCC, half-hourly; until about 01:05 it shows yesterday's, as the DCC is still completing it),
  cost today, export today (where the account has an export meter), the unit rate, standing charge and tariff;
- with a Glow display: its power now and the meter's own register;
- the meter points (verified or not, and until when the data may be read; their numbers are on the diagnostic sensors
  only) and whether each Glow display is online (it sent something in the last 10 minutes).

Each is a sensor on a device per meter (**Smart electricity meter**, **Smart gas meter**), with the same names, units and
state classes the Hildebrand Glow (DCC) integration gives them, so **Usage (today)** and **Cost (today)** go straight into
the Energy dashboard. The DCC data is asked for every 5 minutes, but only in the half-hour windows when there can be
something new; a display's power and last-seen time once a minute. HomePower also uses the display's power as a grid
reading (see [Grid reading](#grid-reading)) and its rate sensor as the price now when you have not picked one.

**The display's MQTT feed.** Tick *Use the display's MQTT feed* (needs the MQTT integration, and the display publishing
to the broker Home Assistant uses) and usage today, the rates, the meter registers (gas in m³) and the power come from the
display every few seconds instead of from Hildebrand's servers. A zero or a dip in a register, and any fall in today's
usage other than the daily reset just after midnight, is left out, so the Energy dashboard never counts a register twice.
The topic prefix is optional: empty accepts the display's messages under any prefix. The export register is made but
switched off; switch it on if you export. If the feed goes quiet for 5 minutes (the display or the broker down), the
figures come from Hildebrand's servers until it sends again: the display's power through the API where the account has
it, today's usage from the DCC's half hours (never shown going down within the day), the rates from the tariff; the
registers keep the feed's last values. The meter's card on the IHD tab says when this is happening.

**Catch up** asks Hildebrand to fetch the newest readings from the DCC, and **Clear cache** makes it drop what it
cached, for readings that look stale; both then read the data again at once. They are also the `homepower.glow_catchup`
and `homepower.glow_clear_cache` actions.

**Moving from the Hildebrand Glow (DCC) integration.** When that integration is set up, the IHD tab offers to **take
over** from it: its login (and MQTT choice) is kept in HomePower, the integration is turned off (not deleted: turn it on
again under Settings > Devices & services if you change your mind, after removing the account here), its sensors move
to HomePower **under the same entity ids**, with what you set on them (name, icon, area, display unit, hidden or
disabled), so dashboards, automations and the Energy dashboard's history carry on. HomePower restarts to make them. A sensor HomePower had already made for the same meter
gives way to the Glow one's id.

The login is kept in HomePower's own storage, like EcoFlow's keys: never in backups, the debug file or diagnostics. If
Hildebrand refuses it later, the tab says so and HomePower stops asking until you enter it again. **Remove** forgets the
login and removes the sensors and their devices (their history stays in Home Assistant).

### HomeWizard P1 meter

A HomeWizard **Wi-Fi P1 meter** plugs into a smart meter's P1 (DSMR) port and answers on your home network. Add it on the
IHD tab with its IP address (as the HomeWizard app shows it; give it a fixed address in your router), in one of two ways:

- **Save** reads it over its **Local API** (v1): switch that on first in the HomeWizard app (Settings > Meters > your
  meter > Local API).
- **Pair with the button** uses its newer API (v2, recent firmware): press the button on the P1 meter within a minute.
  HomePower then gets its own token and reads it over HTTPS, checked against HomeWizard's own certificate. A token the
  meter refuses later is said on the tab: remove the meter and pair it again.

It is read every 5 seconds. Each meter is a device (**HomeWizard**) with **Power (now)** (negative while exporting),
**Energy imported** and **Energy exported** (its registers: ready for the Energy dashboard), **Gas** (m³, where a gas
meter is connected to the smart meter) and **Tariff now**; each phase's power, voltage and current, each tariff's
registers and the Wi-Fi strength are made too but switched off. Power is left unavailable once it has not answered for 30
seconds; the registers keep their last value. The settings (and the token) are kept in HomePower's own storage, never in
backups or diagnostics (which leave out its serial and address too).

HomePower can use its power as the grid reading: **A meter reader added on the IHD tab** in Settings > Grid
meter (after the Glow display; an order saved before it existed gets it after the Glow, or last but the
cloud figure without one). Only the P1 meter is read so far (not HomeWizard's sockets or kWh meters).

### Octopus Home Mini

The Octopus Home Mini sends your electricity smart meter's readings to Octopus; HomePower reads them back through
Octopus's API. **Add Octopus account** asks for the account number (A-…) and an API key (on octopus.energy under
Personal details > API access; it is kept in Home Assistant and sent only to Octopus). The account's smart electricity
meters are found from it, and each is read once a minute (Octopus allows about 100 requests an hour; after a failure, such
as a rate limit, reads slow down, doubling each time up to 15 minutes, and come back to once a minute when they work).

For each meter there is a device with: **Power (now)** (the newest half hour's demand, while the Home Mini is sending),
**Usage today** (today's half hours added up), **Energy imported** (the register, for the Energy dashboard) and
**Energy exported** (made but switched off; switch it on if you export). If the key is refused later, it is not tried
again until you save it again. Its power can be the grid reading (**A meter reader added on the IHD tab**, after a P1
meter). Gas is not read: the Home Mini's gas comes only every half hour, and late.

### Tibber Pulse

The Tibber Pulse IR reads your meter's optical port; its bridge keeps the meter's newest SML frame, and HomePower reads
it on your home network every 5 seconds. **Add Tibber Pulse** asks for the bridge's address, the password printed on it
(like `AD56-54BA`) and the Pulse's node number (1 unless the bridge has more than one). The bridge's web server is off
until you switch it on once: unplug and replug the bridge twice, three seconds apart, so it opens its own Wi-Fi
(`Tibber Bridge`, the same password), open `http://10.133.70.1/` (user `admin`, that password), and set
`webserver_force_enable` (param 39) to true and store it (newer firmware: in its console, `param_set 39 TRUE` then
`param_store`); then replug it. The Pulse P1/HAN models are not read this way.

There is a device with **Power (now)**, **Energy imported** and **Energy exported** (for the Energy dashboard) and, made
but switched off, the power per phase where the meter sends it. A meter that sends the power drawn and the power fed in
apart (no net power) has the second taken off the first, so exporting reads below 0. Its power can be the grid reading (after a P1 meter). A
refused password is not tried again until you save it again.

### n3rgy

n3rgy gives a home's own smart meter data from the DCC, keyed by the in-home display's MAC address, once the home is
signed up on n3rgy's consumer site (data.n3rgy.com) with that MAC and the MPAN. **Add n3rgy** asks for the MAC (with or
without hyphens). Electricity and gas (where n3rgy has them) are read every half hour, slower after a failure: each has a
device with **Usage today** (the half hours come in hours late, so it lags), **Usage yesterday** (once all of its half
hours have come) and **Newest half hour**. Gas is in m³ unless n3rgy says kWh. It is historic, so there is no power now
and it is never the grid reading.

### geo

A geo Trio (with its Wi-Fi module) or SeeZero display sends to geo's cloud; HomePower reads it there with the geo app's
login (email address and password), every two minutes, slower after a failure. geo retired its Geo Home app in October
2026; logins through the SeeZero app still answer, but geo may switch the service off. For electricity and gas there is a
device each with **Power (now)**, **Usage today**, **Cost today**, **Unit rate** and **Meter reading** (kWh; gas in m³),
where geo gives them. The electricity power can be the grid reading (after a P1 meter and a Tibber Pulse). A refused
login is not tried again until you save it again.

### Chameleon displays

A Chameleon display (IHD3 / IHD6, CAD or not) sends its readings only to Chameleon's own cloud, which offers no consumer
interface (no local feed, no public API), so the display itself cannot be read. Its smart meter can be: the IHD tab's
**Chameleon** card offers both ways, each opening its form:

- **the Bright app** (Hildebrand's, free): sign up in the app with your meter's details, then add that login as the Glow
  account above. With no Glow hardware it gives the DCC's half hours (usage, cost, rates), hours behind;
- **n3rgy** ([above](#n3rgy)), keyed by the Chameleon display's MAC address (in its settings).

For the power second by second, a Glow display or Glow Stick paired with the meter (then read as Glow) adds it.

## Solar

- **Panels per battery:** each battery can be marked as having solar panels (yes / no / detect automatically when it
  reports solar power). Its card shows the solar power.
- **Solar-only and grid + solar charging** for schedules and goals, described above.
- **Today's solar forecast** (when Forecast.Solar, Solcast or Open-Meteo Solar Forecast is set up; found automatically): an Overview tile shows the
  day's forecast, how much your batteries have measured so far, how much is still to come (from the hour-by-hour
  forecast) and tomorrow's figure. With several installed Forecast.Solar is used, then Solcast; they are never added together.
- **Forecast against what came** (Insights): each day's forecast (the total first seen that day, which is what the day was
  planned with) beside the solar measured, for the last 30 days, with how close the forecast has been as a percentage;
  and today or yesterday hour by hour (each hour's forecast as it stood when the hour began: later revisions, and the
  estimated actuals Solcast puts in place of past hours, do not overwrite it),
  with a CSV of the daily figures. Measured solar is what your batteries report, plus solar from another inverter that a
  [smart meter](#smart-meters) measures. The forecast history is kept for 120 days.
- **Leave room for the solar forecast** (on by default). Batteries with panels are charged overnight only as far as the
  next day's solar allows, so the sun never has to be wasted on a full battery. Where export pays clearly more than the cheap
  rate and all the spare solar can go out, switch it off: a full battery and sold sun earn more (about 30p a day in the home
  tried, at 7p nights and 15p export). The goals on the Plan tab say so when your prices are like that.
  - The day's forecast (Forecast.Solar, Solcast or Open-Meteo, found automatically, or a "tomorrow" sensor you pick) is spread over
    the hours between sunrise and sunset (worked out from your home location, as the Sun integration does), most at
    midday.
  - From the end of the cheap rate, the house's **base load** (Settings, in watts; or, if you choose *Use the base load
    HomePower has learnt*, your house's average use in daylight hours on that kind of day, from what HomePower has
    recorded, shown beside the typed value) is taken from the batteries outside cheap-rate hours, and from solar first once the sun is up. So the hours between the cheap rate ending and the sun
    getting strong use some of the battery, which makes room for the afternoon's solar.
  - HomePower works through the day in 15-minute steps and picks the **highest charge level at which the battery never
    goes over 100%**. A battery cannot go below its minimum charge; from there the grid runs the house.
  - The forecast is shared between the batteries with panels by capacity (10 kWh and 5 kWh batteries get 2/3 and 1/3); the
    base load is shared between all batteries by capacity.
  - Grid charging from schedules and goals stops at that level (the reason says "room left for solar"), and a battery
    charging itself from the cheap rate (its own time-of-use setting) is held there. Manual overrides and backup mode are
    not limited. The battery card shows "Room for solar: up to X%", and Settings > Solar forecast explains the figures.
  - Without a forecast, solar counts as zero and batteries charge fully; the setup check suggests adding Forecast.Solar,
    Solcast or Open-Meteo. Only batteries marked as having panels (or that have reported solar power) are limited, and, once solar
    from another inverter is measured (a [smart meter](#smart-meters), or an Anker battery's paired meter), the batteries
    that soak it up by themselves: those that measure the whole house, and those whose paired meter sees that solar.
- **How much of the forecast to use** (Settings > Solar forecast, 100% by default): 75% means HomePower plans with three
  quarters of every forecast figure, for room for solar, goals, the dull-day reserve and the Overview tile. The Insights
  comparison keeps the forecast as given, so its percentage shows what to set.
- **Learn that percentage from my own panels** (Settings > Solar forecast, off by default, #1445): HomePower compares the forecast as first
  seen each day with the solar measured over the last six weeks, leaves out the few days furthest off, and uses what it finds (between 50%
  and 130%) in place of the typed percentage. It needs 10 days; until then the typed one is used. Settings shows what is in use. Leave it
  off if your panels are often turned down because the batteries are full and nothing may be exported: they would seem to give less than
  they can.
- **Solar forecast for goals:** a goal can also charge less when the solar after its deadline is forecast to be good (a goal
  due before sunset uses that day's forecast; one due after sunset, the next day's), using the share of forecast solar that reaches the battery. The forecast is the sensor you pick, or
  else Forecast.Solar / Solcast / Open-Meteo, found automatically.
- **Solar string health (Anker X1, EcoFlow STREAM):** each PV input's volts, amps and watts are shown in the battery's details sheet and
  under Insights > Solar strings. Every string is compared with the others on the same inverter, so the weather cancels
  out. An alert is raised when a string that normally produces gives almost nothing for half an hour while the others
  produce well (a blown fuse, a pulled connector, a failed optimiser), or when two days running its share of the day's solar is under 60% of
  its usual share, or it gives under half of what it usually does against the other strings (new shading, dirt, a failing
  panel; not when another string has just recovered, which lowers this one's share too). The usual share needs three days with at least
  1 kWh of solar; a string never seen above 30 V counts as unused.
- **Solar-surplus load:** switch on a chosen switch (an immersion heater, for example) while the home battery is full (or at the charge limit set in the batteries' own app) and
  you are exporting more than a set power, and off again when it would need grid power. It is released while HomePower is
  paused.

## Limits and protection

- **House import limit:** caps total charging so charging never pushes import over it. A manual override gets its power first, then
  the batteries by their priority; a battery held or cut by the limit says so. A battery that takes no power setting charges at all of its power
  or not at all: with no room for that it is left to its own control while there is spare solar, which it then stores, and held otherwise.
- **Peak shaving:** with it on, batteries also discharge to keep whole-house import under the limit. What a
  battery is told to charge from the grid does not count: that is cut to the room under the limit instead. While the house by
  itself is over the limit, a battery that was to charge for a goal or schedule helps too, after the others, and charges again
  once there is room; one charging by hand or for a power cut does not. One that is selling (paid export) gives more than it
  sells while the house needs it. A battery that takes no order to discharge is not held back by HomePower's own choice meanwhile (to
  save its charge, say): let go, it runs the house by itself until the peak is over (and up to ten minutes longer, or an hour for the last ones, once many of a cloud battery's commands for the day
  are used). One you hold yourself stays held.
- **Export limit (G98/G99):** trims discharge, then charges, to stay under an export limit. A battery that takes no power setting cannot be charged
  for it: HomePower does not hold it while the sun alone is over the limit, so it takes that in on its own control.
- **Sunsynk / Deye under a limit:** such an inverter keeps every power it is sent in its settings memory, which wears with each
  write. A raise of less than 15 % therefore waits until ten minutes after the last order, and once a limit has lowered it more than six times within an hour, so does any other (at once by hand, in a grid event and for peak shaving).
- **Overall caps** on total charge and total discharge power across all batteries. A battery that picks its own charge rate only
  charges when the cap has room for its full rate. They limit what HomePower tells the batteries: one on its own control follows the house,
  and where the import or export limit needs more than the cap lets HomePower ask for, a battery that does more by itself is left to it.
- **Charge-level limits:** each battery's minimum charge is respected with a margin so it does not flap on and off.
- **Protect loads:** don't charge and/or discharge while a chosen entity is on or above a power (EV charger, heat pump...).
  The setup check points out the power sensor of a common EV charger (evcc, zappi, Ohme, Wallbox, Tesla, KEBA, Easee, Hypervolt,
  Pod Point, go-e...) or heat pump that no rule covers yet, so a battery is not emptied into the car. Or tick *Keep the
  batteries out of EV chargers and heat pumps found automatically*: each one found acts as a rule (no discharging while it
  draws over 1 kW), and charging alongside it stays within the house import limit. A busy load whose sensor drops out counts
  as busy for up to ten minutes more. A battery on its own control is held as well while the load is busy (spare solar still goes
  into it), then given back. One that charges itself from a schedule in its own app is left to it.
- **Cold batteries:** where a battery reports its temperature, a charge HomePower asks for is halved below 5 °C and turned
  into Hold below 0 °C; and wherever a battery says how much charging power it can take now (an Anker lowers it when cold),
  it is never asked for more. The battery's reason says so. An X1's temperature is its coldest pack's (its own
  internal temperature is the inverter's, often 10 °C or more warmer in winter). A reading of exactly 0 °C is taken as not reported (a battery
  without the reading answers 0). Charging that keeps export under the export limit is left as it is (less of it would
  put export over the limit; the battery's own protection still limits a cold battery).
- **An Anker that heats itself** (optional, off by default: Edit battery > *It heats itself when asked for full power in the
  cold*, #689): Anker says some models switch their heating on only when asked for more power than they offer while cold.
  With it ticked, a battery below 11 °C is asked for its full charging power instead of the careful limits above (below 0 °C
  too), and its reason says so. If it refuses, or neither charges nor heats within 15 minutes, the careful limits apply again
  for an hour. Not yet proven on every model: watch it on the first cold night, and leave it off for a battery without heating.
- **Manufacturer protection:** if a battery reports its own protection is active, HomePower does not override it and
  raises an alert.
- **Batteries without Hold** (Solis, Zonneplan Nexus, some set up from entities): while another battery buys from or sells to the
  grid, the others are held, or the energy would only go round between them. One that has no Hold is charged at 100 W instead (not when it is
  too cold to charge, or while a load rule stops all charging: then it is left to its own control).
- **Commands are verified** by reading back, and not re-sent more often than the re-apply cooldown. A power changed by less than
  15 % waits for the cooldown too, except one that brings a limit you set back: that is sent at once.
- **Hand-back:** a battery HomePower forced is handed back to its own control when it is no longer needed. What is
  changed and what is put back is described in [Taking and handing back control](#taking-and-handing-back-control).
- **Watchdog:** on batteries with a communications watchdog (X1) it is fed while the battery is forced, so the battery
  reverts by itself if Home Assistant stops.
- **If the decision logic ever fails**, no commands are sent that cycle and a note says so.

## Trying control first

A new battery is monitor-only. Two things help decide whether to let HomePower control it:

- **If HomePower had controlled it** (Insights): for each monitor-only battery HomePower works out, every cycle, what it
  would tell it to do if it could control every battery (the zero-import battery, holds, peak shaving and paid export
  included, not just schedules and goals), and sets that against what the battery really did, at the price of the moment.
  The card shows the last 7 days: about how much money that would have saved (or cost), the energy that would have moved
  differently, and how much more or less it would hold now. It is an estimate: losses in the battery are left out, and the
  would-be battery is kept between its lowest charge and full.
- **Trial of control** (Inverters tab, on a monitor-only battery: *Trial: 1 day* or *Trial: 7 days*): HomePower switches
  control on and walks the battery through it, watching each step: an hour on Hold (it must stop discharging), then an
  hour charging gently at 500 W or less (a battery that picks its own rate, such as an EcoFlow over the cloud, at that rate;
  or discharging, if it is too full to charge; a battery that fills up, or runs down to its lowest, during that hour turns
  round, or the step is skipped when it cannot), then normal control for the trial's
  days. If a step is not followed, cannot be judged after three tries (no power reading, say), or the battery follows the plan less than 60% of the time once it has had six hours,
  HomePower hands it back to its own control, switches control off again and tells you why (if switching control off
  cannot be saved at that moment, it is tried again every 10 seconds until it is). *End trial, keep control* and
  *End trial and hand back* stop it early. Nothing is judged while HomePower is paused or in a test run, and a step starts again after an order you gave the battery by hand, a control test, a power cut or its own protection; days it did not watch (also with Home Assistant off or the battery offline) do not count.

## Taking and handing back control

> **Warning: check your settings in the vendor app (Anker, EcoFlow, Sunsynk, Victron...) after HomePower hands a battery back.** To control a
> battery HomePower changes settings in the battery itself. It saves what was there and puts it back, but it cannot
> promise the battery ends up exactly as you left it: some settings are not restored (see below), a hand-back can fail or
> be skipped, and the vendor's app or cloud may change things on its own. Before you allow control, note down the settings
> listed below; after HomePower lets go of the battery, open the vendor app and check them.

### What HomePower changes when it takes control

HomePower takes no control while a battery is **monitor-only** (the default for a new battery), while HomePower is paused
or in Safe mode, or during a test run (Settings: *dry run*), though a hand-back is still sent in all of these. Once control
is allowed, the first Charge, Discharge or Hold command changes:

| Battery | Changed while HomePower controls it | Saved first, and put back on hand-back |
|---|---|---|
| Anker (Modbus) | Work mode (register 10064) set to *third-party control*; power setpoint (10071). X1: communications watchdog (10080) set to 600 s | The work mode it had, and on the X1 the watchdog it had. An X1 handed back to *Dynamic Tariff* or *app-managed* does not start the Anker app's schedule again by itself (seen on firmware 1.0.19.16), so an alert asks you to choose the mode again in the Anker app |
| EcoFlow STREAM Ultra / Ultra X (cloud) | Backup reserve raised (Hold: to the current charge level; Charge: to the target, 95 % at most) | The backup reserve it had. The energy strategy (self-powered, AI, time-of-use, scheduled) is never changed |
| EcoFlow STREAM 5000 series (cloud) | Operating mode set to *Self-consumption*; backup reserve switched on and raised | The reserve switch and level, and the operating mode it had |
| EcoFlow ES5000 (local Modbus) | Control point set to *battery*, battery power target; keep-alive written every 20 s | The control point another tool had set, if any; otherwise the battery's own energy management (control point 0) |
| AlphaESS, Huawei, Solis, SolaX, FoxESS (Modbus) | The inverter's own timed remote-control / dispatch command, renewed while held | Nothing: the command ends by itself, and hand-back switches it off |
| Sigenergy (Modbus) | Remote EMS switched on, its control mode and the ESS charging / discharging limit | All of those as they were |
| Sungrow, Victron, SolarEdge (Modbus) | Sungrow: EMS mode set to forced. Victron: ESS mode 3 and the grid setpoint. SolarEdge: storage control mode remote, AC charge policy, default mode, timeout | The EMS / ESS mode, and SolarEdge's storage settings, it had |
| Sunsynk / Deye (Modbus) | The program slot in force (capacity, power, grid-charge and sell flags), Use Timer, load limit, grid charge enable and current | Every one of those registers as it was |
| Marstek (Modbus) | RS485 control mode switched on, force mode and power | Nothing: hand-back switches RS485 control off (its own mode) |
| Zendure, Sessy (local API) | Zendure: AC mode and limits (in working memory). Sessy: active strategy set to API, setpoint | Zendure's mode and limits, Sessy's strategy |
| Indevolt, Hoymiles, HomeWizard | Indevolt: the realtime command (working memory). Hoymiles: EMS mode mqtt_ctrl and its set point. HomeWizard: the group mode | Hand-back stops Indevolt, puts Hoymiles back on general, and HomeWizard on the mode and permissions it had (zero when unknown) |
| Tesla Powerwall (entities) | Backup reserve, operation mode (self-consumption), grid charging | All three as they were |
| Zendure through Zendure-HA (entities) | AC mode, AC input limit and output limit | All three as they were |
| Generic Modbus map / Home Assistant entities | The mode and power registers or entities you mapped | Nothing is saved: hand-back writes the *Auto* value or option you mapped |

What the battery had is read from the battery itself just before the first change, and saved with HomePower's other
state, so a Home Assistant restart while a battery is held does not lose it. A command that a battery drops after a while
(SolarEdge, Victron, AlphaESS, FoxESS, Huawei, Solis, Hoymiles) is sent once more after a restart, and kept going from then on.
Choose another working mode in the app of a Sungrow,
SolarEdge, Victron, Sessy or HomeWizard while HomePower holds it, and that one goes back instead.

### When HomePower hands a battery back

When no schedule, goal or override needs it any more; when you switch control off for it (monitor-only); when you delete
it; on **Safe mode**; when HomePower is reloaded, removed or Home Assistant shuts down; after a restart if it was left
held; from the *Hand back to Auto* button on a phone alert. **Pause** does not hand back: it leaves batteries as they are
(except that an Anker X1 is no longer kept alive while paused, so its watchdog returns it to its own control after 10 minutes;
likewise a command that runs out on the battery's side is no longer renewed, so an AlphaESS, Huawei, Solis, SolaX, FoxESS,
SolarEdge, Victron or Hoymiles battery goes back to its own control within minutes).

A hand-back that fails (the battery is offline, EcoFlow's cloud refuses or rate-limits it) is retried until it works,
and a *command failed* alert says so meanwhile. If Home Assistant stops while a battery is held, nothing is handed back
until it starts again: the Anker X1 reverts by itself through its watchdog after 10 minutes; other batteries stay as
HomePower left them.

### What hand-back puts back, and what it leaves alone

- **Exactly what was saved**, never a made-up default. If HomePower does not know what the battery had (for example a
  takeover saved by an older HomePower version, or a battery already in third-party control when HomePower found it), it
  leaves the battery as it is and logs a warning telling you to set it in the vendor app. An Anker battery in third-party
  control then gets HomePower's own charge or discharge power taken back to 0 W, so it does not go on with it.
- **Changes you made in the vendor app meanwhile are kept.** HomePower remembers every reserve it wrote, and only undoes
  its own: a different reserve, an Anker work mode other than third-party control, or a STREAM 5000 operating mode other
  than self-consumption is taken as your newer choice and left as it is.

### What to check in the vendor app afterwards

- **Anker app:** the work mode (self-consumption, time-of-use, custom...) and anything that depends on it, such as
  time-of-use plans.
- **Anker X1:** the communications watchdog (put back to what it had, unless you changed it meanwhile). If you turned on
  *Also set the X1's own import and export limits to HomePower's* (Settings): HomePower takes its limits back off, putting
  back what each one had before (an installer's limit, or off), when you clear the limit, turn the option off, switch the
  X1 to monitor-only, delete it or remove HomePower. They are deliberately left in place over a restart or reload, so they
  still hold while Home Assistant is down, and they stay if the X1 cannot be reached at that moment (the log says so; when
  you delete an X1 that cannot be reached, a Home Assistant notification tells you to check its limits in the Anker app).
  Check them in the app, or with your installer if the limits are part of your grid connection agreement.
- **EcoFlow app (Ultra / Ultra X):** the backup reserve, and that the energy strategy is still the one you use.
- **EcoFlow app (STREAM 5000 series):** the backup reserve switch and level, and the operating mode (timer tasks, AI
  mode...), including any timer tasks themselves.
- **EcoFlow ES5000 over local Modbus:** that the battery is back on its own energy management, and whether you still want
  *Third-party control* (Modbus TCP) switched on in Energy management.
- **Generic Modbus / entity batteries:** the mode the battery is in, since HomePower puts back the *Auto* value you mapped
  rather than what the battery had.

Check especially after removing HomePower, switching a battery to monitor-only, Safe mode, a restart or a HomePower update
while a battery was held, a hand-back while the battery was offline, a *command failed* alert, or a log warning that a
battery was "left as it is". EcoFlow's app can take a few minutes to show the settings HomePower wrote or put back.

## Modes, scenes and overrides

- **Pause:** HomePower keeps reading but sends no commands.
- **Test run (dry run):** Settings > Test run. HomePower works out its plan as normal but sends nothing; each command it would have sent is listed under Activity (Overview tab) as `DRY RUN: would send ...`. Unlike Pause, the plan keeps being worked out, so it is the safe way to try new schedules, goals or a new battery.
- **Grid down (Anker X1):** when an X1 reports the grid is lost it is running the house itself, so HomePower sends it no commands until the grid is back, shows a *Grid down* chip and raises an alert. Backup mode is not switched on for you, because it would stop the battery discharging below the reserve during the outage.
- **Tariff comparison (Insights):** HomePower records your grid import and export every half-hour (about 200 days; the half-hourly house load and solar are kept for the what-if below). List other tariffs in Settings > Compare tariffs, one per line (`Octopus Go; peak=0.28; cheap=0.07; window=00:30-05:30; export=0.15; standing=0.45`; rates per kWh, standing per day; a tariff with a peak rate adds `dear=0.42; dear_window=16:00-19:00`), and Insights prices the same recorded usage on each. It is what your house and battery actually did, so a tariff that suits a different battery schedule could do better than shown. A *Month by month* chart shows each tariff's cost per month, and if another tariff would have been cheaper than the first one you list (taken to be the one you are on) for the last three or more complete months, Insights says so and sends one heads-up a day.
- **Surplus load in cheap hours:** the solar-surplus switch can also be switched on during cheap-rate hours (Settings > Solar surplus).
- **Anker X1 own limits (experimental, off by default):** mirrors HomePower's import and export limit into the X1's own limit registers so they hold if Home Assistant is down. A limit HomePower wrote itself follows your setting up and down, but never above an installer's limit it took the place of; a limit set by anyone else (an installer's grid-code limit) is only ever tightened, never raised or switched off. When HomePower's limit is no longer wanted (cleared, option off, X1 monitor-only or deleted, HomePower removed) the slot gets back exactly what it had before HomePower first wrote it, so a tightened installer limit returns to the installer's value rather than to off. A limit above 30 kW, more than the X1's limit takes, is not mirrored (treated as none). The addresses (10074-10079) are the ones in Anker's own X1 Modbus protocol document.
- **Backup reserve (Inverters tab, on each battery's card):** the charge the battery itself keeps back for a power cut or bad weather. Drag the
  handle along the bar, or type the figure, then press *Set*: nothing is sent before that. Shown for Anker Solarbank 4 batteries, the Anker X1,
  EcoFlow STREAM, Tesla Powerwall, Victron, Sigenergy, Huawei, Sungrow, SolarEdge and FoxESS (H1 / H3), where the battery gives one; other makes have no
  such setting HomePower knows of. An **X1** has its reserve in Anker's cloud only, so it needs the Anker login, and
  goes from 0 to 80 % (changing it is untested on a real X1 so far). A **Solarbank's** level is set in the battery directly; switching its
  reserve on or off goes through Anker's cloud, as in the Anker app, so that needs the Anker login too (HomePower then waits for the battery itself to
  show it). Where the login is missing or refused, the card has a button for it. On the **STREAM 5000**
  series setting a level switches the reserve on. EcoFlow and Tesla batteries are held and charged by raising this same reserve: while HomePower is doing
  that, the card shows your own level and it cannot be changed until it has ended. This is separate from *Backup reserve* in Settings,
  which is what HomePower's own backup mode tops up to.
- **Battery details (the cog on a battery card, or *Details* on the Inverters tab):** everything about one battery in one place, laid out like its page in Home Assistant. *Readings now*, a chart of its *Charge level* over the last hour to 3 days, and *HomePower's settings for it*; *Settings you can change*, with the same limits and rules as the vendor's own integration (see below); *On the battery itself*, which is what the battery reports (an Anker's named registers with units, an EcoFlow's values named the way the EcoFlow integration names them); *Why it did that*, one list of what HomePower told it to do and why (with the readings behind each decision: charge, grid, price, cheap rate, backup or away) and what happened (commands sent, results, alerts), newest first, and its firmware changes; and the matching *Home Assistant device* with its controls and sensors. Changes to the battery's own settings always ask first, are checked before anything is sent, and can only be made by an administrator.
  - *Anker Solarbank:* operating mode (only the modes that battery supports), charging limit (80-100 %), discharge limit (0-20 %) and backup reserve (0-100 %, only while the reserve is switched on; kept between the discharge and charging limits).
  - *Anker X1:* work mode, export and import limit mode and value (watts, or percent of rated power), and the comms watchdog (30-3600 s).
  - *EcoFlow STREAM (cloud):* AC 1 and AC 2 outputs, feed-in control, the self-powered and AI operating modes, and the backup reserve level (3-95 %, at least 3 above the discharge limit). The STREAM 5000 series is read-only here for now.
  - What HomePower itself drives on a battery (an Anker's operating mode, an EcoFlow's reserve level and operating modes) is shown but locked while HomePower controls that battery; turn on *monitor only* in Edit to change it yourself.
  - The controls of the matching Home Assistant device (numbers, choices, switches, buttons) work as they do on the device's own page, through Home Assistant's services.
- **Readings stale, not Offline:** a failed read is often just another integration holding the battery's Modbus connection for a moment, so a battery is only shown Offline (and the offline alert raised) once reads have failed for the time set in Settings > Limits > "Show a battery offline after" (5 minutes by default), or straight away when the network reports the battery is not there. Until then it shows "Readings stale" with its last good values. Control is unchanged: nothing is commanded or counted from a battery that was not read. Either way its Details give the reason the last read failed, also when the read ended in an error of HomePower's own or took longer than 20 seconds; both of those are written to Home Assistant's log as a warning, once for each reason. A time-out on the very first read after a start, while Home Assistant is still starting everything else, is written at info instead (Diagnostics' start note says which batteries have answered since), and as a warning if the next read runs out of time too.
- **A damaged saved file never stops HomePower:** if a setting or part of HomePower's saved state cannot be read (a hand-edited or damaged file), that part is left at its default or dropped, and the rest loads as normal. Settings left at their defaults are named in Home Assistant's log as a warning ("these saved settings cannot be used and are left at their defaults until saved again: ..."); saving Settings again replaces them.
- **A Solarbank 4 or Max AC that keeps showing Offline:** on these two, Anker has confirmed a firmware defect: the battery's Modbus service stops answering while the battery cannot reach Anker's cloud, and comes back when it can (opening the Anker app prompts it to reconnect). HomePower cannot change that, but it says so on the battery's card and in its sheet, with when it was last read and why the last read failed (refused, no reply, connected but silent, closed), and keeps the last ten dropouts and how long each lasted (Details > Connection). It also waits properly for a battery that answers slowly instead of giving up and asking again, which used to show a slow-but-working battery as offline. Installing Anker's firmware update that makes the Modbus service independent of the cloud is the real fix.
- **Register compare (Anker, Diagnostics tab):** for finding which register an app setting lives in. *Registers: save baseline* reads the battery's registers (read-only), you change one setting in the Anker app, then *Registers: compare* lists what changed, naming each register from Anker's [register list](https://salesforce-knowledge-download.s3.us-west-2.amazonaws.com/000029136/en_US/000029136.pdf) where it is in there (an X1, or the Solarbank limits). Power, energy and temperature readings move by themselves, so they are tucked into a collapsed list; what is left is what you changed. A register listed as *not in Anker's list* is one the document does not cover.
- **Registers: show all (Anker, Diagnostics tab):** reads every register the battery answers (read-only) and lists them with the register number, its name where Anker's list has one, the holding and input value and, for text registers such as the model and software version, the text. Filter by number or name, tick *Only registers in Anker's list*, or press *Download CSV* to save the lot. A 32-bit value is two registers (the X1 sends the low half first) and negative numbers show as 65536 minus their size.
- **Registers: watch (Anker, Diagnostics tab):** pick registers (for example `10000-10015, 10062-10080`), press Start and change one setting in the vendor app. HomePower reads them every 3 seconds (read-only), highlights the ones that move and keeps a list of the changes, with power and charge readings dimmed. It is the quickest way to find which register an app setting lives in, for example the grid-failure sensitivity. *Show all* also adds a *32-bit value* column that joins the two registers of a pair for you.
- **Register labels:** in *Registers: watch*, press *Label* beside a register (or in the list of changes) to give it your own name, such as "grid fail sensitivity". Labels are saved per battery, shown in the watch and in *Show all* (and its CSV), and *Share findings* downloads them as a small JSON file you can post for others.
- **If the grid went down now (Overview):** how long the batteries could run the house: the usable energy (above each battery's minimum, its own backup reserve included, as a power cut is what that is for: the note says how much that is) against your learned usual use for the coming hours, or the current load until that is learned, the sockets on the batteries' backup ports included. What the batteries lose on the way out is taken off, once their round trip has been measured. It ignores solar, so it is the cautious figure. It also assumes the batteries can power the house in a power cut: a plug-in battery powers only its own backup (EPS) sockets then, so while any battery is not marked *Its backup (EPS) sockets power the house* the figure says so. The same estimate is added to the grid-down alert.
- **Why it did that (Diagnostics):** each time a battery's instruction changes, HomePower keeps what it was told, the reason, and the readings behind it (charge level, grid power, price, cheap rate, backup / away / pause, solar forecast, reserve floor, room-for-solar limit); what was only planned (a monitor-only battery, paused, a test run) is marked as not sent. Click one to open it.
- **What if I changed the battery settings? (Insights):** HomePower now also records your house load and solar every half-hour. Once it has at least 3 days it replays them through a simple battery model on the first tariff in Compare tariffs (with none listed, at the prices HomePower goes by), with two sets of reserve and cheap-rate top-up percentages side by side, and shows the cost difference. The what-if side can also add battery capacity (kWh, with power in proportion: another battery like yours) and scale the solar (150 % = half as much again), to see what an expansion would have saved. With a top-up set, the house runs from the grid in cheap hours while the battery fills, as HomePower does. It is an estimate (with the losses measured on your batteries, 5% each way until they are; all batteries as one, none of HomePower's other rules).
- **Which settings would save me money? (Insights, off until switched on in Settings > Prices > Money settings check, #1441):** press *Work it
  out* and HomePower replays up to 60 days of recorded house load and solar (at least 14) on the first tariff in Compare tariffs (with none listed, at the prices HomePower goes by), with each money
  setting changed on its own: charging to 50, 80 or 100% in the cheap hours, *Save the battery for peak hours*, *Keep stored energy for dearer
  hours* and paid export. It lists what each would save a month, or saves already, the largest first, and the best of them together. It changes
  nothing. An estimate like the what-if's, with your battery wear and export limit counted; the use to come is taken as the average of those
  days. Charging by a schedule in the Anker or EcoFlow app counts as charging you do already; where HomePower cannot read it, it goes by what
  you bought outside the cheap hours (#1460). Of levels that cost the same, the fullest is advised: it leaves more for a power cut. Half-hourly prices such as Agile are not in it. No tariff has to be picked or listed: the rates your IHD shows are enough.

  ![Insights, Which settings would save me money: each money setting, how it is now, and what it would save or cost a month](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/money-check.png)

- **Weekly digest:** tick *Also send a weekly digest* in Settings > Alerts for one message every Monday (at the daily summary time, or 08:00; up to Thursday when Home Assistant was off on Monday): savings, grid use, outages, each battery's round-trip efficiency over the week just ended (left out when that week could not be judged) and health, and any cheaper-tariff flag.
- **Clocks about to change:** tick *Tell me the day before the clocks change* in Settings > Alerts for a message the day before (at the daily summary time, or 08:00) that says when and by how much, and that your cheap rate times may vary: some meters and tariffs, many Economy 7 ones among them, do not move with the clocks. It lists the cheap hours HomePower goes by, so you can check them. Off by default.
- **Downloads and charts:** the tariff comparison (with its monthly table) and the grid outage list have a *Download CSV* link, and the temperature and pack balance card draws each battery's daily peak temperature as a line over up to 60 days.
- **A battery's own sockets in use:** a small green socket icon by the battery's name (Overview and Batteries) and on its
  circle in the Flow chart, while one of its own outlets is switched on (EcoFlow: a STREAM's AC 1 / AC 2, or a STREAM
  5000-series' AC socket) or its backup port gives power (Anker E5000 Pro: 10 W or more). Hover over it to see which, and
  the Solarbank's power. Anker reports the port's power rather than a switch, so an idle port with nothing drawing shows
  nothing. An EcoFlow outlet's use counts as the battery discharging: EcoFlow's cloud gives no separate reading for it.
- **Grid outages (Insights):** each time an X1 reports the grid down, HomePower records when it started and ended and the charge level at both, so you can see how often the grid drops and whether the battery rode through.
- **Battery temperature and pack balance (Insights; temperature from any battery that reports it, pack voltages from an X1):** the hottest temperature each day and how far apart the battery pack voltages are (a percentage of their average) for the last 14 days. HomePower alerts you if the spread doubles against its usual on two of three days (one moment at the end of a charge does not count) or a battery's temperature (an X1's: inside its inverter) passes 65 °C.
- **Reserve by solar forecast (Settings > Backup & away):** set a forecast threshold in kWh and a reserve percentage. On a day forecast below the threshold (today's forecast before midday, tomorrow's after) batteries are not drained below the reserve; on a sunny day they go down to their normal minimum. Unlike backup mode it never charges from the grid, it only stops discharging. Needs a solar forecast.
- **Hold window (Schedules):** a one-day *Hold* schedule with a date, start and end, for an expensive evening event or a planned outage. Batteries neither charge nor discharge for the time. Recurring holds use an ordinary schedule with the Hold mode.
- **What HomePower reads from Anker batteries:** X1: on-grid / off-grid status, internal temperature, the alarms the X1 reports (inverter, battery or meter communication failure, EEPROM / flash error) and its software version, with an alert if the software changes. An X1 with no panels whose *Solar panels attached* setting is *No*: the solar it reports is ignored (some firmware shows grid power as solar). Solarbanks (E5000 Pro and others): the battery's own charge limit, discharge limit and backup reserve, shown on its card. All read-only.
- **Automatic backup copies:** once a day HomePower writes your batteries, schedules, goals, scenes and settings (no secrets) to `homepower_backups/` in the Home Assistant config folder, keeping the newest 7. *Settings > System > Backup & restore* lists them with a *Restore* button each, and *Back up now* makes an extra one. *Download backup* saves a copy you can restore on another Home Assistant. If HomePower's saved file is ever damaged or lost, a notification says so and which copy to restore; a battery it had charging is then handed back.
- **Backup mode:** tops up to the backup reserve and never discharges below it (of the batteries HomePower controls; where it sends none anything, monitor-only, paused or in a test run, the panel says so). Manual, or automatically while a chosen
  entity (a weather alert, for example) is on. If that entity drops out while on (no internet in the storm), backup mode stays
  on until it says otherwise, for 12 hours at most.
- **Away mode:** only schedules marked "away" (or "always") apply. Manual, or from a person / tracker / on-off entity.
  An entity that drops out while away keeps away mode on, for 12 hours at most.
- **Manual override:** force a mode on some or all batteries for a set time, with an optional power and stop level. It beats
  everything else and ends by itself; a restart of Home Assistant in the meantime does not cancel it.
- **Scenes:** saved combinations of backup / away / pause and limits. *Normal*, *Holiday*, *Storm coming* and *Hands off*
  come built in; add your own. One tap in the panel, or the `homepower.apply_scene` service.

## Several batteries

- **Home battery view:** one card on Overview (and the optional dashboard card) shows all batteries as one: total charge,
  stored and usable energy, flow, and how long it will last or take to fill (with what the batteries lose on the way in and
  out, once their round trip has been measured, and up to a battery's own charge limit where it has one). Usable is what is above each battery's minimum, or
  above its own backup reserve where that is higher (read from Anker, EcoFlow STREAM, Tesla, FoxESS, Huawei, Sigenergy, Sungrow, SolarEdge and Victron batteries).
  Paid export, holding for dearer hours, goals that follow your usual use and the overnight charge size leave that reserve out too.
- **Priority:** when a total power limit does not leave enough for every battery, the one with the lower priority number gets
  its power first. With the same number, a schedule or goal comes before what HomePower does by itself (paid export, say, or taking in spare solar). To keep a battery until the others have run down, use the Reserve role:
- **Reserve battery:** give a battery the *Reserve* role and it is held back until the everyday batteries have run down.
  Needs control allowed and a battery that supports Hold; solar still charges it.
- **Zero-import battery:** one battery can be chosen to keep grid import at 0 W whenever nothing else applies to it. (Not a
  Sunsynk / Deye: it does that by itself, and wears its settings memory with every power it is sent, so HomePower leaves it to it. Nor one
  that takes no power, only a mode: an EcoFlow over the cloud, a Powerwall, a HomeWizard battery. It does this on its own control.) Once it
  has reached a goal and nothing cheaper is coming before the goal is due, it holds instead of discharging: the goal would
  only buy the same energy back.
- **No energy round and round:** while one battery charges from the grid, the others are held, or they would feed it with
  their own energy and lose some of it on the way. Not at a dear price with nothing dearer to come: there they run the house.
- **Shared schedule power**, split by capacity and charge level.
- **Wear-aware sharing:** when batteries share a discharge (peak shaving, paid export), the share each takes from its stored
  energy is nudged towards the one with fewer full cycles (from its own lifetime counter where it has one) and better
  measured round-trip efficiency. The nudge is at most half again or half as much, so no battery is left idle.

## Messages and alerts

Alerts appear under **Settings > Repairs** while the problem lasts; heads-ups and summaries appear as Home Assistant
notifications. Both optionally go to a `notify.*` service as well. An alert still standing after Home Assistant restarts
(an update, say) is not sent to the phone again; one that cleared meanwhile is sent the next time it comes. An alert that keeps
coming and going (a battery on a weak Wi-Fi link) is sent to the phone four times in a day at most, the last one saying so; after
that only when it lasts an hour. A power cut, a battery's own alarm or protection, and a trial's messages are always sent.

- **Pushover (optional, Settings > Pushover):** tick *Also send alerts to Pushover*. With Home Assistant's Pushover
  integration set up, messages go through its notify service and its own keys; without it, type your user key and an
  application's API token from pushover.net (kept like the EcoFlow keys: shown only as dots, blanked in a backup unless
  you include secrets, left out of diagnostics and the debug file). Pick the alert sound (*Load sounds from Pushover*
  adds your own), the device(s) and the priority; a "Resolved" message is always quiet. *Send a test* sends one.
- **More buttons on phone alerts (optional, Settings > Alerts):** with the Home Assistant phone app as the notify service,
  an alert also offers *Snooze a day*, *Backup now* and *Hold 2 h* (every battery held for two hours) before *Pause* and
  *Hand back*. Android shows the first three.

- **Alerts:** a battery is offline (a minute after it is shown Offline: see
  *Readings stale* under [Modes, scenes and overrides](#modes-scenes-and-overrides)), a command failed, a battery is not following commands, manufacturer protection is
  active, a battery's round-trip efficiency has dropped well below its usual, a battery holds clearly less than it
  should (its usable capacity, measured from long charges and discharges, is below 80% of the capacity set for it, or it
  reports a state of health below 70%: both are also sensors, and on the Insights tab's Battery health card), HomePower missing a battery's readings (it
  counted clearly less than the battery's own lifetime totals two days running), a battery alarm, a solar string that has
  stopped or weakened, a [smart meter](#smart-meters) with no reading or that reads the wrong way round, two whole-house grid readings that disagree (see
  [Grid reading](#grid-reading)), or the cheap-rate hours no longer match the price
  history. Each clears itself from Repairs when
  resolved; any left from before a restart are cleared at start and raised again if still true. Some can be fixed right
  there: a battery that is not following commands, or not charging (or not holding its charge) when told to, offers *Run Test control now* and
  *Switch this battery to monitor-only*; changed cheap-rate hours offer to use the hours found in the price history.
  **Snooze 1 day** / **Snooze 7 days** on an alert's banner silences it for that long (it comes back by itself), and
  **Suppress** silences that alert for that one battery or meter only, until you bring it back (for example the X1's meter
  communication alarm, while the same alarm on another battery still shows): no banner, notification, Repairs entry or
  phone message. Settings > *Alerts & heads-ups* lists the suppressed ones, with *active now* on any still happening, and
  **Unsuppress** brings one back (shown again at once if it is still happening). Removing the battery or meter forgets its
  suppressed alerts.
- **Monthly report (optional, Settings > Alerts):** on the 1st (or up to a week later, when Home Assistant was off that day), the month before in one message: what the batteries saved
  (and what grid charging cost), energy in and out, full cycles, grid in and out with the share at the cheap rate, and
  solar with the share used at home. Insights shows the same month by month, with a CSV.
- **Firmware changes:** when a battery reports a new firmware version, HomePower says so and what is worth checking again
  (Test control, its registers, or for an EcoFlow battery whether it opened a local control port). The battery's details
  list its firmware changes.
- **Heads-ups (optional):** the home battery is full, the charge has fallen to a level you choose, or the cheap rate starts
  in 30 minutes and the battery is below a level you choose.
- **Evening preview (optional, Settings > Alerts, #412):** at a time you choose, one message with what is planned for
  the next day: the cheap-rate hours, each battery's charging or holding, grid events, the solar forecast and about
  what the planned charging will cost, with what the house usually takes from the batteries before it begins. Monitor-only
  batteries are left out (nothing is sent to them), and it says so when HomePower is paused or in a test run.
- **Who gets which messages (optional, Settings > Alerts, #418):** one line per group, such as
  `urgent: notify.mobile_app_anna, notify.mobile_app_ben` or `reports: pushover`. The groups are *urgent* (offline,
  alarms, a power cut), *headsups* (full, low, cheap rate soon), *reports* (summary, digest, monthly, preview, year),
  *tariff* (tariff and bill check), *weather* (official weather warnings, lightning) and *other*. A group with no line goes where it always did.
- **Daily summary (optional):** one message at a time you choose with the battery level, yesterday's charging and
  discharging, estimated savings, solar self-consumption and cheap-rate share, the alerts happening now (not suppressed
  or snoozed ones), and anything unusual about each battery's day: hard to read (with its dropouts), charged but never
  discharged, or HomePower counting clearly less than the battery itself.

## Advice and extras (optional)

Each of these is **off until you switch it on** (Settings > *Advice and extras*, *Frost protection* and *Backup & away*), so
a house that does not want it sees no change. HomePower records the few figures behind them all the time (they are
small), so a card has something to show the day it is switched on.

- **Battery losses** (Insights): for each battery over the last 7 whole days, the energy lost a day (what went in, less
  what came out, less what it still holds more than at the start of the day), what that loss cost at the price paid for
  the energy put in (solar is free), its share of what went in (not shown when more was lost than went in: the rest was drain from what it
  already held), and the drain while idle (the charge level falling while the battery moves
  less than 15 W). **Use the most efficient battery first** makes a shared discharge (peak shaving, paid export) lean
  hard towards the battery with the best measured round trip (its share weighted by its round trip against the best
  one's, to the fourth power, never below 5 %); without it the usual gentle nudge for wear applies. It changes only
  batteries HomePower controls.
- **Standard-rate import with charge stored** (Insights): each day's grid energy bought outside the cheap hours while
  at least 1 kWh was stored above the batteries' lowest levels, what it cost, from when, how much was stored, and why each
  battery was not covering it: at its lowest allowed charge, already giving all it can, a fixed output below the house's
  use, following the house a few seconds behind, held or charging because HomePower told it to, or not discharging (its own schedule or mode). Optionally a message the first time it passes 0.5 kWh in a day.
- **Overnight charge for the next day** (Insights): the charge level that covers the usual use from the end of the cheap
  rate to its next start, less the solar forecast that reaches the batteries, plus a margin (15 % by default) and what the
  batteries lose giving it back (once their round trip has been measured), on top of their lowest level, against the levels the batteries have really reached lately. With monitor-only batteries it is
  advice for their own app; for batteries HomePower controls, a goal with *Work the target out from my usual use* (and
  *Charge less when the coming solar forecast is good*) charges this way, with the same margin. Charging less does not change the energy cycled each day; it keeps
  less energy sitting in the batteries unused, and fuller cells age faster.
- **Always-on load** (Insights): the house's use from 01:00 to 05:00 over the last 7 nights (median), split into the
  sockets HomePower knows and what no socket measures, each with a cost per year at the day's average price; the sensor
  *Always-on load not on a socket* (there while this is on); and a message when the night load has been at least
  80 W and 20 % above the 14 nights before for 3 nights running (something new staying on).
- **Setup hints** (setup check): what is installed in Home Assistant but not used by HomePower, each with **Use this**,
  which changes that one setting (nothing changes until you press it; Dismiss hides it): a solar forecast integration
  whose forecast HomePower cannot find (its *tomorrow* sensor), a phone or Pushover notify service while messages are
  switched on but go nowhere, the price sensor the Energy dashboard uses when HomePower has no prices, and `zone.home`
  for away mode when people are set up.
- **Backup mode from a number**: besides an on/off entity, a sensor or weather entity and a level: below it (Blitzortung's
  lightning distance: "within 20 km") or above it (a strike counter, or a weather entity's gusts: its current gust and
  the strongest in the next 12 hours of its hourly forecast). Backup mode stays on for an hour after the number last
  crossed the level.
- **Appliance runs and delay start**: the energy and cost of each run of an appliance, priced at the time it ran, from a
  sensor that counts one cycle's energy (a washing machine's, such as hOn's) or from a power sensor (a 3D printer's prints:
  a run is above 30 W, over after 10 minutes below). And on the Plan tab an appliance's own **delay-start number** can be
  picked instead of a switch: HomePower sets it (rounded down to its step, so never later than planned) so the
  appliance starts itself at the cheapest time; then start the programme on the appliance.
- **Frost protection**: on a night whose forecast low (the weather entity in Settings > Cold weather) is below the level
  you set, from midday until 09:00 the batteries keep back what the frost heater used on past nights as cold (from its
  power sensor, or its switch and the power you typed), or its power for 6 hours until a cold night has been recorded.
  As the heater runs, the level comes down by what it has used, a quarter at a time.
  Like the other reserves it applies to batteries HomePower controls; one on its own control is held at the reserve.
- **Planned power cuts** (Settings > Backup & away): pick a calendar whose events are planned power cuts (type in the
  network operator's notice, or use a calendar integration that carries them). From the hours you set (6 by default)
  before each cut until it ends, backup mode is on, so the batteries go into the cut topped up to the backup reserve and
  keep it. The calendar is read every hour, and while it does not answer the cuts last read stand (also over a restart);
  nothing is sent outside Home Assistant.
- **Voice** (Settings > Advice and extras, English): ask Assist "what is the battery level", "how long would the
  batteries last" (the same cautious figure as *If the grid went down now*), "start / stop backup mode" or "pause / resume
  HomePower". Switching it on writes HomePower's sentences to `custom_sentences/en/homepower.yaml` in your configuration
  folder (a file there that HomePower did not write is left alone, and Settings says so); switching it off removes them.
- **Plan calendar** (Settings > Advice and extras): a calendar entity, *HomePower Plan*, with the next two days of the
  Plan tab: the cheap-rate periods, what each battery is planned to do ("Garage: charge", with its power) and grid events.
  It shows in Home Assistant's calendar, and an automation can use a calendar trigger on it (for example, start the
  dishwasher when "Cheap rate" begins). A monitor-only battery's entries say that nothing is sent to it. The
  calendar is there while the setting is on, and removed when it is switched off.
- **Open on the last tab** (Settings > Advice and extras): the panel opens on the tab it was last on instead of Overview.
  The tab is remembered in each browser (a phone and a computer each keep their own); switching it off forgets it.
- **Usual use follows the temperature** (Settings > Cold weather): a goal that works its target out from your usual use
  moves that use by tomorrow's forecast temperature against the last week's, up on a colder day and down on a warmer one
  (never below half), from what HomePower has learned of your use against the temperature. The overnight charge sized to
  the next day uses it too. For those goals it takes the place of the cold-weather raise, so the cold is not counted twice.
- **Efficiency by power level** (Insights): each battery's one-way efficiency while charging and while discharging, in
  power bands (below 1 kW, 1-2, 2-3, above 3 kW), from the energy in or out against the change in its charge level over
  the last 30 days, with the round trip for each pair. A stretch counts once the battery has worked at that power for a few
  minutes, as some batteries report their charge level late. Optionally a shared discharge leans towards the battery that is
  most efficient at the power each would give (the house's use shared evenly), once two batteries have a figure there.
- **Spread grid charging** (Settings > Advice and extras): a goal charging from the grid spreads the charge over all the
  half-hours of one price at the lowest power that still gets there (10 % to spare, so it ends a little early), rather than
  flat out in the first ones and then sitting full. The cheapest half-hours are still used first and the cost is the same;
  lower power means less heat and conversion loss. A battery whose charge power cannot be set still takes whole half-hours.
- **Warranty** (Settings > Warranty): one battery per line, `X1: from 15-01-2026, 10 years, 6000 cycles, 30 MWh` (any
  of the three). Dates are day-month-year (`15-01-2026`, `15/01/2026` or `15.1.2026`, the year in full); it may be written
  loosely (`6,000 cycles` or `6.000 cycles`, `10 yrs`, `10-year warranty`, `30000 kWh`, a `70%` capacity, commas or none), and a line for a
  name none of your batteries has is refused when saved. Each battery gets a sample line, starting `#` so nothing is
  tracked, with the day it was added and common terms (`# X1: from 05-06-2025, 10 years, 6000 cycles`): put its date and
  terms right from your warranty and take the `#` away. A rename moves its lines to the new name; removing the battery
  takes its sample away. Dates saved year first by older releases are rewritten day first when HomePower starts (here and
  in Bad data). Insights shows how much of each limit is used and the date each would be reached: the years from the
  start date, the cycles (energy out over the usable capacity) and the energy at the last 30 days' rate. Energy comes from
  the battery's own lifetime counter where it reports one, else HomePower's count since it first saw the battery.
- **Bad data** (Settings > Bad data): a battery that was faulty or misread for a while, one period per line, as
  `X1: 20-11-2026 to 03-12-2026 13:00 # faulty` (the battery's name or id, or a word of its name only one battery has, such as `X1` for `Anker X1`; dates day-month-year, `20/11/2026` and
  `20.11.2026` too; a date without a time is the whole day; a name none of your batteries has is refused when saved; a renamed battery's
  periods follow its new name). Its
  weekly round-trip efficiency (and its round-trip efficiency sensor), measured capacity and daily losses leave out the weeks and days the period touches, and
  Insights says how many. Nothing is deleted: taking the line away brings them back.
- **Batteries charging from each other** (Settings > Advice and extras): energy one battery gives out while another takes
  it in, beyond what the other solar and any import covers (a battery charging from its own panels is not counted). Insights
  shows each day's energy moved and the cost of the share lost doing it (about 15 %: out of one battery and into the
  other); a message on a day it passes 0.5 kWh. It usually means a battery's own app has a fixed output or schedule
  running while another charges. It needs a grid reading: without one (or with one gone stale) nothing is counted, as a
  battery charging from the grid while another runs the house would look the same.
- **Full-charge reminder** (Settings > Advice and extras): a message when a battery has not reached 100 % for the days you
  set (LFP batteries' charge readings drift unless they are full now and then), and in Insights the day each was last
  full. A battery capped below 100 % in its own app (a Solarbank's or an EcoFlow's charge limit) counts as full at its cap. It is not asked to charge beyond it either, and its share of the spare solar, of a schedule's total or of the import limit goes to the other batteries. In the same way one that is down at the discharge limit or reserve set in its own app leaves its share of a discharge to the others. So does one that is offline (for longer than Settings > Limits > "Show a battery offline after") or protecting itself (calibrating, a fault). Optionally the room kept for solar is let off an overdue battery until it gets there.
- **Charge an overdue battery to 100 % once** (needs the reminder's number of days): its next goal or charge schedule goes to
  100 % instead of the level you set, then back to normal, so a battery kept at 90 % day to day still gets its full charge every
  so many days. With no goal or schedule to charge it from the grid, HomePower charges it in the cheapest hours before the cheap
  rate ends (or before 07:00). One battery at a time. If a battery takes no more below 100 %, you are told to look for a charge
  limit in its own app, which HomePower cannot go past; it is tried again a week later. The same goes for one that does not
  get there in three days because its charging hours are too few, so it never keeps the other batteries waiting.
- **Empty it to 0 % first** (not advised, off by default): a full charge alone is usually enough to put the charge reading
  right. Emptying goes below the minimum you set, adds wear and leaves nothing for a power cut. It runs the house from that
  battery outside cheap hours (with half-hourly prices: whenever the price is not clearly below the day's average), giving no
  more than the house uses, for up to two days, with no charging meanwhile, so it can cost a cheap night's charge. It waits in backup mode, during a grid event, and while a reserve is kept for a dull or frosty day. Once empty, the
  battery is taken straight back up to its minimum (5 % if none is set), then to 100 % at its next charge. If that did not fill
  it within three days, the next try a week later charges it without emptying it first. It needs a grid meter
  and a battery whose discharge power can be set.
- **Idle drain** (with Battery losses on): the drain while idle as a cost per year at what charging that battery costs, and
  optionally a message when a battery's drain per hour idle over the last 3 days is half as much again as the days before
  (and 5 W more). Per hour idle, so a battery that simply sat idle longer (held full for a few days) is not flagged.
- **Payback** (Settings > Advice and extras): type what the batteries and panels cost (and any savings from before
  HomePower). Insights shows what they have saved so far against it (HomePower's *Battery savings*), and the date they
  would be paid back at the last 30 days' rate, once a week of savings is recorded.
- **CO2 avoided** (Settings > Advice and extras, with a carbon intensity forecast in Settings > Lowest carbon): each
  half-hour, (house use, backup sockets included - grid import) x the grid's intensity then: solar used at home and battery energy used instead
  of import count, charging from the grid counts against. Insights shows the days, the month and the year; the monthly
  report and the month-by-month table carry each month's figure.
- **Quiet hours** (Settings > Alerts): phone messages that are not urgent are held from the start to the end you set,
  then sent together. A problem raised and resolved meanwhile is never sent, and the "cheap rate starts soon" heads-up is
  dropped rather than held (it would be out of date by then). A battery offline, failing, stuck, in alarm
  or protection, the grid down, a red weather warning and a trial handing back still go at once; Home Assistant's own notifications are shown as
  usual. Messages worked out from whole days (the full-charge reminder, a risen idle drain or always-on load, efficiency,
  capacity, another tariff being cheaper) reach the phone from 08:00 even without quiet hours, never at midnight.
- **Grid voltage watch** (Settings > Advice and extras): pick a voltage sensor (a smart meter, Glow, Shelly). Insights
  shows each day's highest and lowest voltage, the minutes at or above the level you set (253 V, the UK's upper limit, by
  default) and how many times the solar dropped out (fell by more than half within a minute, from 500 W or more) while
  it was that high or just after (the solar stopping brings the voltage down), each also in the log: the evidence a network operator asks for.
- **Diverter power** (Settings > Solar surplus): besides switching the load on, a number entity (a diverter's or a
  dimmer's power) can follow the spare solar while it is on: raised by what is being exported, lowered when importing,
  within the entity's own range and step, at most every 10 seconds; back to its lowest when the load goes off. While the
  load runs for the cheap rate or paid import (not for spare solar), the number is set to the top of its range.
- **Bill check** (Settings > Advice and extras, #410): pick your supplier's daily import sensor (an Octopus, Glow or
  n3rgy one, in kWh or Wh) and optionally its daily cost sensor. HomePower adds up what it counts and what the sensor
  rises by each day (a total starting again at midnight counts from 0), and Insights shows the last days side by side.
  Over 7 whole days (at least 5; a day HomePower was not running all through is left out) it says how far apart they
  are, and when that is further than the limit you set (10 % by default) sends one message a day (from 08:00), taken down when
  they agree again. Add your standing charge so the cost comparison includes it.
- **Dirty or shaded panels** (Settings > Advice and extras, #415): with a solar forecast, the solar each day against
  what was forecast that morning. When the good days of the last two weeks give at least 15 % less of the forecast than
  the six weeks before, and clearly more than the days differ among themselves, Insights says so and one message is sent
  (taken down when it recovers). Dull days (under 2 kWh
  forecast) are left out; it needs a few weeks first.
- **Charge readings that jump or stick** (Settings > Advice and extras, #416): a battery's charge level that changes
  by 8 % or more while far less energy flowed than that change stands for, or stays the same while 20 % of its capacity flowed
  in or out (not at the top, where batteries balance), is listed on Insights and messaged once a day: a sign its gauge
  needs a full charge to recalibrate.
- **Alarms in plain words** (Settings > Advice and extras, #417): an Anker X1 system alarm comes with what it means and what to
  do, in the message and on the battery's card, and a battery whose own status is *Fault* raises an alert of its own.
  Only the X1's system alarms and the Fault status are documented by Anker; EcoFlow publishes no alarm codes, so those
  stay as the battery gives them.
- **Year in review** (Settings > Advice and extras, #419): HomePower keeps each month's totals (saved, energy in and out, solar,
  grid, CO2) for three years, Insights shows each year, and on 1 January one message sums up the year before (up to two weeks later when
  Home Assistant was off that day).
- **Heating and hot water as storage** (Settings > Heating and hot water as storage, #413): pick water heaters and
  thermostats (water_heater or climate entities). In cheap or paid hours HomePower raises their target by the degrees
  you set (5 by default), in the dearest hours of a day with varying prices and in the peak-rate hours you set it lowers
  it (2 by default), and otherwise puts back your own. A target you change yourself while it is raised is left as you set
  it until the next period, and every target is put back when HomePower stops, is paused or is in a test run (one a heater
does not take in time is tried again: the next minute, or at the next start). Within each
  entity's own range and step; one switched off is left alone (what HomePower changed is put back once it is on), and so is a thermostat while it cools (or is in auto).
- **Limit plug-in solar output** (Settings > Paid export, #498): turns a plug-in solar inverter's
  output limit down while exporting costs money or goes over the export limit, and back afterwards. See
  [Plug-in solar](#plug-in-solar) and [docs/solar/limiting-output.md](docs/solar/limiting-output.md).
- **Good time to use power** (Settings > Advice and extras, #414): three binary sensors, *Good time to use power: cheap*,
  *Good time to use power: greener grid* (the lowest third of the coming day, with a carbon intensity forecast) and *Good time to use power: spare solar* (exporting
  at least 300 W more than the batteries are discharging, so their paid export is not counted, or solar at least 300 W above what the house uses: with batteries holding the grid at 0, the spare
  solar goes into them rather than out), and a *Next cheap period* timestamp sensor, for your own automations (a dishwasher, an EV charger).
  They are there while the setting is on, and removed when it is switched off.

## The panel

**Sidebar > HomePower** (administrators only):

| Tab | What is there |
|---|---|
| Overview | Live state of every battery with its *Why*, the home battery card, grid power, today's solar forecast, scenes, quick overrides, tariff notice, setup check, and a live power chart of each battery and the grid (dashed: + importing, − exporting) with a time scale you can change (15 minutes to 24 hours), and a chart of each battery's charge level (%) over the last hour to 3 days. Click the Home battery figures or any tile from Battery flow to Price now for a popup chart of it over the last 6 hours to 7 days |
| Flow | A live diagram of the house, the grid, solar and each battery, joined by lines whose dots move the way the power is flowing (faster for more), with the live figure on each line and a summary of where the house's power is coming from. A battery's own solar panels are part of that battery: shown in its circle, and in its line into the house, which carries what the battery actually puts out on its AC side (so weak solar its inverter cannot start on is not shown reaching the house). The Solar circle is solar from other inverters. The House figure is what flows in: the grid, plus what each battery puts out, plus other inverters' solar, less what a battery's backup sockets supply. With [sockets](#sockets), a row of them above the house (each by its name, its location under it), those on a battery's backup sockets below that battery, and **Unallocated**, the house's use they do not measure. Click the grid, solar or a battery for its history |
| Plan | Goals, the price chart with planned charging, planned export, energy kept for dearer hours and grid events, the next 24 hours per battery (as a timeline and *In words*: each instruction with its time and why, and the room left for solar), schedule clashes, and the [schedules set in the Anker app](#schedules-set-in-the-anker-app) |
| Schedules | Add, edit, enable and delete schedules; today's timeline, a row per battery and, with more than one, an *All charging* line with the charging power planned across them all (HomePower's schedules, else the maker's app's; a charging slot with no power or limit set counts as the battery's most; solar-only charging has no set power and is left out). The Overview's timeline has it too |
| Inverters | **With a battery**: add, edit and delete batteries; allow control; its own [backup reserve](#modes-scenes-and-overrides), shown and changed on its card; role, priority, solar panels, whether its meter measures the whole house. **Solar only**: plug-in solar (*Add plug-in solar*, *Look for plug-in solar*), each one's live output and the limit HomePower holds. See [Plug-in solar](#plug-in-solar) |
| Meters | Smart meters on the grid connection, the house or circuits (a meter of solar alone is on the Inverters tab): add, test, edit and remove them, the ones found by themselves (*Look for meters* also scans the network), and each one's live readings. See [Smart meters](#smart-meters) |
| IHD | **Tariff**: the rate levels the price sensor's last week shows (the Glow display's or the DCC's unit rate), each with its times, price and when it last began, e.g. cheap 23:30–07:30 and peak otherwise, or three or more levels; a price that follows the market is said to have no set times. Your smart meter's in-home display account (Hildebrand Glow) and HomeWizard P1 meters: each meter's usage, cost, export and tariff today, a Glow display's power and register, meter points and displays, Catch up and Clear cache, and taking over from the Hildebrand Glow (DCC) integration. See [In-home displays](#in-home-displays-ihd) |
| Sockets | Sensors that measure power used inside the house (smart plugs, sub-meters): add, edit and remove them, each one's power now, energy, share of the house and cost today, and the last week. See [Sockets](#sockets) |
| Power cuts | Only with a network operator set (UK only): the cuts, planned or not, the operator lists for your postcode, and others in the same district, or every one it lists. See [Power cuts in your area](#power-cuts-in-your-area-uk-only) |
| Lightning | Only when switched on: recent lightning on a map around your home. See [Lightning](#lightning) |
| Weather | Only with a country set: the official weather warnings for your home, and every one in the country if you ask for them. See [Weather warnings](#weather-warnings) |
| Insights | Savings today and this month, energy totals, solar forecast against measured solar (by day and by hour), solar self-consumption and cheap-rate share, what exporting pays now, solar strings (Anker X1, EcoFlow), battery health (weekly round-trip efficiency), **Energy check** (each battery's own lifetime counters against what HomePower counted, day by day, and its own round-trip figure: X1, Solarbank, most EcoFlow models over the cloud; a battery that reports no totals of its own, such as the STREAM 5000 series, is listed with HomePower's count only), **Readings** (how much of each day each battery could be read, its dropouts and the longest), **Energy dashboard** (which HomePower sensor goes in each slot of Home Assistant's Energy dashboard, whether it is there, and a warning when the same energy is in it twice), long-term history charts. On any chart with a clickable legend, click an item to hide that series and again to show it (also on the Overview power chart). Hover over (or touch) a line chart to see the time and each line's value there; a bar shows its own value |
| Settings | Everything in the [settings reference](#settings-reference) |
| Diagnostics | Setup check, **Which grid reading is right?** (every reading that should be your house's grid power, side by side over the last hour, against the Glow display when there is one, with what to change for one that is off), per-battery status and last command, Test control, the raw readings received, event log, copy debug info, hardware report, **Report an issue** (opens GitHub with your HomePower and Home Assistant versions and battery types filled in, for you to complete and send) |
| Help (**?**) | What has changed since the last main release, each with a link to its issue; common questions and their answers, with a search box and a button to the tab where each is acted on; the **?** beside an offline battery, the paused banner and *Why idle* opens the matching one |

**Settings > Devices & Services > HomePower > Configure** offers the essentials as native Home Assistant forms, with no
panel needed: add and remove batteries, allow control, add / change / remove schedules, add and remove goals, the
common settings, and *Prices, export and grid events* (paid export, battery wear, keeping energy for dearer hours, saving
sessions).

**Backup & restore** (panel > Settings) saves batteries, schedules, goals, scenes and settings to a file and restores them.
EcoFlow keys are only included if you tick the box.

**Setup copy** (panel > Settings, #420): a file with your schedules, goals, scenes and settings but no addresses, keys,
Pushover details, postcode, weather warning location or Octopus region, to set up another house or start again. Restored on another Home Assistant, its batteries are
matched to that one's by name (else by model, where it has only one of that model); schedules and goals for batteries
not found there are left out and listed, and so are settings naming an entity or notify service that Home Assistant does
not have (its own choice is kept). Batteries, meters and sockets are not copied.

## Power cuts in your area (UK only)

Optional and off by default (#886). In **Settings > Backup & loads > Power cuts**, type your **postcode** and pick your
**network operator** (DNO: the company that runs the wires, not your supplier), then Save. A **Power cuts** tab then shows the cuts,
planned or not, that the operator lists for your postcode, with the expected time back, and others in the same district.
Pick the right operator ([find yours](https://www.powercut105.com/) with your postcode): another one's list never has your postcode in it.

![Settings, Power cuts: postcode, network operator, the option to show every cut and in which part of its area, when a list was last received, and Refresh now](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/powercuts-settings.png)

**UK only**, and only the six regional operators: Scottish and Southern (SSEN), SP Energy Networks, UK Power Networks,
National Grid Electricity Distribution, Northern Powergrid and Electricity North West. **Not covered:** independent (micro)
network operators (IDNOs), which run the wires on some newer estates, the **Isle of Man**, Northern Ireland and the Channel
Islands.

- The postcode can be typed with or without its space, in capitals or not.
- **Show every live fault and planned cut** (#887, off by default) lists all of the operator's cuts on the tab, live faults and
  planned ones apart, each with its districts; your own postcode's stay at the top. No postcode is needed with it on.
- **Which part of its area to list** (#1366), for the two operators that each run two networks far apart: SSEN's north Scotland or
  central southern England, and SP Energy Networks' central and southern Scotland or Merseyside, Cheshire, north and mid Wales. The
  list of every cut then holds that part only, and the number of cuts shown is that part's too. A cut for your own postcode always shows, and so
  does one the operator gives no postcode for.
- **A map** (#1430) shows the cuts of the page: a pin for each, faults red and planned work blue, with the **postcode areas** they are in
  (such as EH14 2) shaded. **Show all of the operator's cuts** puts its whole list on the map, whatever your postcode and the part
  chosen. Drag the map to move it, and zoom with the mouse wheel, two fingers or the buttons (#1431); with the keyboard on it, the
  arrows, + and - do the same. The Lightning map moves in the same way (#1432). Choose a pin to see that cut. Pins are where the operator says the cut is; SP Energy Networks gives
  postcodes only, so its pins are in the middle of them. A shaded area has at least one listed postcode in it: not every home there is
  off, and its edges are about right, not exact. The map is drawn by HomePower from files it brings: no map service is asked, unless
  you switch on the satellite picture (below).

![The Power cuts map zoomed in on the home: a pin, the shaded postcode areas with a cut, and the details of the cut chosen](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/powercuts-map.png)

- The list comes straight from the operator, with no service in between. Its whole list is read and searched here, so your
  postcode is not sent; it is also left out of the debug file, the diagnostics download and a setup copy.
- It is read at most **once an hour**. **Refresh now**, on the tab and in Settings, reads it at once, at most **once a minute**.
  Both show when a list was last received, and why the last look failed if it did. A list more than two hours old is marked as such and never shown as "no power cuts".
- Being listed does not always mean your home is off, and small cuts may not be listed. No power and nothing listed: call **105**.
- **Tell me about power cuts listed for my postcode** (#1439, off by default) sends a message when a fault or planned work is listed for
  your postcode, when its times change by half an hour or more, and when it is no longer listed. The list is read once an hour, so a message
  can be that late. In [*Who gets which messages*](#messages-and-alerts) they belong to the group `weather`.
- **Get the batteries ready for planned work** (#1440, off by default) switches backup mode on by itself before planned work listed for your
  postcode, as many hours ahead as set under Backup & away, and off again when it is over. The batteries are charged to the **backup reserve**
  set there (50% unless you change it) and kept at it. Without an end in the list, work is taken to last 8 hours (given as a day only, that day).
  A fault that has begun does not switch it on. With both options off, the tab informs only: no battery is charged or held because of it.

### When the grid is down

In **Settings > Backup & loads > When the grid is down**, both off by default. They need a battery that reports the grid being down, such as the
Anker X1.

![Settings, When the grid is down: the switches to turn off, and the reminder of compensation after a long power cut](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/grid-down-settings.png)

- **Switch these off** (#1443): switches (`switch.*`, `input_boolean.*`) for what you can do without, so that the batteries last longer. They go
  off once the grid has been down for about 15 seconds. Those that were on are switched on again a minute after it is back, also when Home
  Assistant was restarted meanwhile. One you switch on yourself during the power cut is left on. Not the socket a battery is plugged into, nor
  your router's.
- **Remind me of compensation** (#1444): a message with the times after a power cut of 12 hours or more, which your network operator normally
  has to pay for (24 hours where 5,000 or more homes were off or in a severe storm, 48 in the very worst). That payment should come by itself;
  the one for more than four power cuts of 3 hours or more in a year to 31 March has to be asked for, and the message says so when you get there.
  England, Scotland and Wales only, by [Ofgem's rules](https://www.ofgem.gov.uk/power-cuts) as they stood in January 2027.

UK Power Networks' list is its [Live Faults](https://ukpowernetworks.opendatasoft.com/explore/dataset/ukpn-live-faults/) open data (CC BY 4.0). The postcode areas are made from
Ordnance Survey's [Code-Point Open](https://osdatahub.os.uk/downloads/open/CodePointOpen) (Open Government Licence): contains OS data © Crown
copyright and database right 2026, Royal Mail data © Royal Mail copyright and database right 2026, and National Statistics data © Crown
copyright and database right 2026.

**On your phone:** [NaePower](https://play.google.com/store/apps/details?id=net.galcomp.naepower), a free app by the author of HomePower,
shows current and past power cuts across the UK on a map, with the weather and live lightning: on
[Google Play](https://play.google.com/store/apps/details?id=net.galcomp.naepower) and the
[App Store](https://apps.apple.com/gb/app/nae-power/id6445875355). It is a separate app: HomePower gets nothing from it and sends it nothing.

## Weather warnings

Optional and off by default (#1358). In **Settings > Backup & loads > Weather warnings**, pick your **country**, then Save. A
**Weather** tab, just after Power cuts, then shows the official warnings (wind, snow and ice, thunderstorms, fog, heat, cold, coast,
forest fire, avalanches, rain, flooding) that your country's weather service has issued for your home: the Met Office's in the UK.
They come from [MeteoAlarm](https://www.meteoalarm.org/), where Europe's national weather services publish them.

![Settings, Weather warnings: country, location, every warning, messages and their level, when a list was last received, and Refresh now](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/weather-settings.png)

**Countries:** Andorra, Austria, Belgium, Bosnia and Herzegovina, Bulgaria, Croatia, Cyprus, Czechia, Denmark, Estonia, Finland, France,
Germany, Greece, Hungary, Iceland, Ireland, Israel, Italy, Latvia, Lithuania, Luxembourg, Malta, Moldova, Montenegro, the Netherlands,
North Macedonia, Norway, Poland, Portugal, Romania, Serbia, Slovakia, Slovenia, Spain, Sweden, Switzerland, Ukraine and the United Kingdom.

- **Where your home is** comes from Home Assistant (its Settings > System > General), so there is normally nothing to type. For
  another place, type its latitude and longitude, such as `55.92, -3.30`. A postcode or an address is not asked for: it would have to
  be sent to someone to be looked up.
- Some services draw each warning on the map, others name the regions it is for. HomePower handles both, and the tab names the region
  it found for you where there is one. A home within about a kilometre of an edge is given the warnings of both sides.
- The country's whole list is read and searched here, so your location is **not sent**; it is also left out of the debug file, the
  diagnostics download and a setup copy.
- The list is read at most **once an hour**, or **every 30 minutes** with messages on. **Refresh now**, on the tab and in Settings, reads it
  at once, at most **once a minute**. A list more than two hours old is marked as such and never shown as "no warnings".
- For **Germany, Israel, the Netherlands and Switzerland** a warning is listed from the day before it starts: their full lists, 6 to
  40 MB, are too long to read every hour, and MeteoAlarm's short ones leave out the days after tomorrow.
- **Show every warning in the country** (off by default) lists the others too, below your own.

**Messages (off by default).** *Send me a message about warnings for my home* sends them where your other alerts go: on screen, to your
notify service, and by **Pushover** if *Also send alerts to Pushover* is on. To have them by Pushover only, add the line `weather: pushover` to
[*Who gets which messages*](#messages-and-alerts). Choose the level they start at: yellow, orange (amber in the UK) or red.

- A warning that is **updated** is followed as the same one: its new message takes the place of the old one on screen, and is sent again
  only when its level, its type or its hours (by half an hour or more) have changed, with what they were before.
- One **withdrawn** before its time is said too. One that runs its course is taken down without a word, and so is one withdrawn while
  another of its kind, no lower in level, covers the same hours: for your home nothing has changed.
- Quiet hours hold them like other messages, except a **red** warning, which is sent at once.

**Get the batteries ready for an orange or red warning** (#1440, off by default) switches backup mode on by itself before a warning for
wind, snow and ice, thunderstorms, rain, flooding or the coast, as many hours ahead as set under Backup & away, and off when it ends. Heat,
cold, fog, forest fire and avalanche warnings do not. Without it, no battery is charged or held because of a warning. Backup mode can also
follow any entity of yours: see the storm entity under [Modes, scenes and overrides](#modes-scenes-and-overrides).

Source: EUMETNET – MeteoAlarm and the national weather services named on each warning (terms equivalent to CC BY 4.0). Time delays between
HomePower and www.meteoalarm.org are possible. For the most up-to-date information as published by the participating National
Meteorological and Hydrological Services, please refer to [www.meteoalarm.org](https://www.meteoalarm.org/).

## Lightning

Optional and off by default (#1429). In **Settings > Backup & loads > Lightning**, switch on **Show the Lightning tab**, then Save. A
**Lightning** tab then shows the last two hours of lightning up to 300 km around your home (where Home Assistant has it on the map),
coloured by age, with the nearest and its direction. It has two sources, kept apart:

- **Single strikes** (bolts on the map) from the [Blitzortung integration](https://github.com/mrk-its/homeassistant-blitzortung), which
  you install in Home Assistant yourself. They are there within seconds. The integration keeps them only within the radius, and for the
  time, set in it.
- **Flashes seen by satellite** (squares) from EUMETSAT's Lightning Imager on Meteosat, with no account and nothing to install. It covers
  Europe, Africa, the Middle East and the Atlantic. There is a picture every 5 minutes, which arrives 7 to 15 minutes after the lightning,
  and it shows the clouds that were lit up, good to several km. A button hides them.

**Messages (off by default).** *Send me a message when lightning is close* sends one when the **satellite** sees lightning within the
distance you set (30 km unless you change it), another only if it comes at least twice as close, and one when there has been none within it
for 30 minutes. They go where your other alerts go, as *weather* in
[*Who gets which messages*](#messages-and-alerts), and wait in quiet hours. Blitzortung's strikes never cause one: Blitzortung
[does not allow](https://www.blitzortung.org/en/contact.php) its data to be used for storm warnings.

**This is not a safety warning.** Lightning can strike before any is shown or told. If you hear thunder, go indoors.

Your location is not sent: the satellite's picture is asked for by whole squares of 5 degrees, and the map is drawn by HomePower itself, so no
map service is asked unless you switch on the satellite picture (below). No battery is charged or held because of lightning shown here.

**A satellite picture under the maps (off by default, #1459).** *Settings > Maps* puts one under this map and the
[Power cuts](#power-cuts-in-your-area-uk-only) map: EOX's *Sentinel-2 cloudless* of 2016, good for towns, fields and woods (about 10 m) and too
coarse for single streets. Your browser asks EOX's server for the squares you look at, so that server can tell roughly where your home is; it
is not told the address of your Home Assistant. If it cannot be reached, the map works as it does without.

![The Power cuts map with the satellite picture under it](https://raw.githubusercontent.com/raymondjstone/HomePower/develop/docs/images/satellite-map.png)

Satellite picture: [EOxCloudless](https://cloudless.eox.at) by EOX IT Services GmbH (contains modified Copernicus Sentinel data 2016 & 2017), CC BY 4.0.

Lightning strikes by Blitzortung.org and contributors (CC BY-SA 4.0). Satellite flashes: EUMETSAT. Coast, borders and towns:
[Natural Earth](https://www.naturalearthdata.com/).

## Settings reference

The Settings tab is split into sub-tabs: **Grid & limits** (grid meter, limits, zero-import battery, Anker X1 limits), **Prices & tariffs** (tariff & prices, paid export, grid events, compare tariffs, lowest carbon), **Solar & weather** (solar forecast, solar surplus, cold weather, frost protection, heat storage), **Backup & loads** (backup & away, power cuts, weather warnings, protect loads), **Alerts** (alerts & heads-ups, Pushover), **Insights & extras** (advice and extras, warranty, bad data) and **System** (EcoFlow, Anker app, finding batteries, updates, Home Assistant's database, backup & restore, default dashboard, test run, removing HomePower). Each sub-tab has its own Save button, which saves only that sub-tab's settings; what is typed in another sub-tab and not saved yet stays there.

| Section | Settings |
|---|---|
| Grid meter | Import sensor, export sensor, positive-when-exporting, order of grid reading sources |
| Limits | House import limit, peak shaving, export limit, max total charge, max total discharge, re-apply cooldown, show a battery offline after (minutes, 5 by default) |
| Zero-import battery | Which battery keeps import at 0 W |
| Anker X1 limits | Mirror the import and export limit into the X1's own registers (experimental) |
| Tariff & prices | Quick-fill presets, rates sensor, rates unit, standard rate, cheap rate, export price, export prices in the peak and cheap hours, count stored solar at the export price, estimate the cheap period from history, cheap-rate start and end, more cheap periods, peak rate and peak hours, save the battery for peak hours, keep stored energy for dearer hours, but not what the sun brings back first, battery wear per kWh, currency symbol (at first that of Home Assistant's own currency) |
| Paid export | Export price sensor, discharge to the grid while exporting pays, the lowest charge to export down to |
| Grid events | Entities that say when a saving session runs (binary sensor, calendar, the Octopus event entity, input_boolean), charge up before the next one |
| Free electricity sessions | Entities that show when electricity is free: room is left before, and the batteries charge during. See [Free electricity sessions](#free-electricity-sessions) |
| Money settings check | Show *Which settings would save me money?* on the Insights tab |
| Compare tariffs | Other tariffs, one per line, priced on your recorded use; your region for today's Octopus prices |
| Lowest carbon | How much the grid's carbon intensity counts beside the price when goals pick half-hours, the carbon forecast sensor, or National Grid ESO's forecast |
| Solar forecast | Leave room for the solar forecast, house base load, how much of the forecast to use (or learn it from your panels), tomorrow's forecast sensor (optional), share that reaches the battery (goals) |
| Cold weather | Charge more before a cold day, goals that follow the forecast temperature, the weather entity, the temperature sensors, the weather forecast from the internet |
| Backup & away | Backup reserve, reserve by solar forecast, entity that turns backup mode on, or a number that does (lightning distance or strikes, a weather entity's gusts: a level below or above), away entity (a binary sensor, a person, or `zone.home`: away while nobody is home), rest level while away |
| Frost protection | Keep a reserve on nights forecast below a temperature, the frost heater (its power sensor or its switch), its power while switched on. See [Advice and extras](#advice-and-extras-optional) |
| Heating and hot water as storage | The thermostats and water heaters, how much warmer at the cheap rate, how much cooler in the dearest hours |
| Advice and extras | Each off until ticked: battery losses, the most efficient battery first, standard-rate import with charge stored (and its message), the overnight charge sized to the next day (and its margin), the always-on load, setup hints, appliance runs and delay start (and the appliance sensors), batteries charging from each other, the full-charge reminder (and charging an overdue battery to 100 %, emptying it first if you choose), idle drain messages, CO2 avoided, payback and the grid voltage watch. See [Advice and extras](#advice-and-extras-optional) |
| Warranty | Each battery's warranty terms, one per line |
| Bad data | Periods when a battery was faulty or misread, left out of its efficiency, capacity and losses |
| Updates | Off until ticked: offer HomePower's updates in the panel (a strip at the top of every tab with the version, its release notes and **Install**, done through HomePower's update entity in the Marketplace (HACS, before Home Assistant 2026.12), then **Restart now**, since Home Assistant needs a restart to use it), whether beta versions are included (whatever the Marketplace's own beta option says), and how often to look (every 15 minutes unless set, 1 to 1440, and whenever the panel is opened; asked "only if changed", which GitHub does not count against its 60 an hour). **Install** looks again first, so a release that has come out since is the one installed (betas only if included). Never offers an older version than the one installed: on a beta with betas off, the next offer is the release that follows it. Without the Marketplace or HACS it says where the update is |
| Home Assistant's database | The change in power that is written to the database (0: every change) |
| Protect loads | Entities that block charging and/or discharging while busy; keep the batteries out of EV chargers and heat pumps found automatically |
| Alerts & heads-ups | Extra notify service, battery full, battery low level, cheap-rate-soon warning and its level, daily summary time, weekly digest, monthly report, clocks about to change, quiet hours for phone messages |
| Pushover | Send alerts by Pushover, its user key and API token (not needed with Home Assistant's own Pushover integration), device, sound and priority |
| Solar surplus | The switch to run, export needed (50 W at least; a cleared box means the usual 500 W), minimum home battery charge, a number that follows the spare solar (a diverter's power) |
| When the grid is down | What to switch off while the batteries run the house, a reminder of compensation after a long power cut. See [When the grid is down](#when-the-grid-is-down) |
| Power cuts (UK only) | Your postcode, your network operator, messages about cuts for your postcode, backup mode before planned work, show every live fault and planned cut, which part of its area to list (SSEN and SP Energy Networks). See [Power cuts in your area](#power-cuts-in-your-area-uk-only) |
| Lightning | Show the tab, messages, and the distance they start at. See [Lightning](#lightning) |
| Maps | A satellite picture under the Lightning and Power cuts maps, from EOX's server. See [Lightning](#lightning) |
| Weather warnings | Your country, where the home is (empty: Home Assistant's home location), show every warning in the country, messages and the level they start at, backup mode before an orange or red one. See [Weather warnings](#weather-warnings) |
| EcoFlow | Live feed (see below) |
| Anker app | Fill blank prices from the rate plan in the app, wait for the battery's own answer when a schedule is saved |
| Finding batteries | Find batteries automatically (on by default: see [Batteries found automatically](#batteries-found-automatically)) |
| Backup & restore | Save to file, restore from file |
| Default dashboard | Add a dashboard that shows this page, to choose as Home Assistant's default |
| Test run | Work the plan out and list each command without sending it |
| If you remove HomePower | Erase everything when HomePower is deleted |

**EcoFlow live feed (opt-in):** makes EcoFlow batteries use EcoFlow's MQTT feed with the same keys, so readings are seconds
old instead of about 30 seconds. It is off by default because it opens a second connection on your EcoFlow account, which
could disturb another EcoFlow integration such as EcoFlow Cloud. If it cannot connect, normal polling continues, and
Settings > EcoFlow says why (and, while it works, how many live updates have arrived); Diagnostics shows the same per
battery. It has not been tested against a live EcoFlow account.

### Configure options

*Settings > Devices & services > HomePower > Configure*. Setting up the integration itself asks nothing.

| Option | Meaning |
|---|---|
| **Add a battery** | Name and model, then how to reach it: an address and port (Anker, EcoFlow local; *Reverse the charge/discharge sign* for a battery whose charge and discharge are the wrong way round), EcoFlow region and developer keys then the battery, a unit ID and register map (generic Modbus), the battery's own connection fields (address, port, unit ID, model, login, MQTT device id: AlphaESS, APsystems, FoxESS, HomeWizard, Hoymiles, Huawei, Indevolt, Marstek, Sessy, Sigenergy, SolarEdge, Solis, SolaX, Sungrow, Sunsynk / Deye, Victron, Zendure), or the Home Assistant entities to use (Tesla Powerwall, GoodWe, Anker Solarbank 2 / 3, Zendure through Zendure-HA, EcoFlow through EcoFlow-Cloud, or any other). Then capacity, highest charge and discharge power, lowest charge, and whether HomePower may control it |
| **Allow / stop control** | Whether HomePower sends commands to a battery |
| **Add / change / remove a schedule** | Name, batteries, mode, start and end time, power, stop level, days, a condition entity (with the times, or instead of them), where charging comes from (grid, solar, both), and enabled |
| **Add / remove a goal** | Name, batteries, the charge level and time to reach it, days, and whether to use less grid energy when solar is forecast |

**Settings (limits, tariff, forecast, backup)**

| Field | Meaning |
|---|---|
| House import limit (W) | HomePower keeps charging within it (0 = no limit) |
| Peak shaving | Discharge to stay under the import limit |
| Export limit (W) | Charge, or trim discharging, to stay under it (0 = no limit; where no export is allowed at all, enter 1) |
| Grid import / export sensor | Your meter, if the batteries' own reading is not to be used |
| Rates entity | A sensor or event with your prices (every entity box takes an entity's id, such as sensor.grid_power, picked from the list: other text is refused when saving, naming the box) |
| Find cheap hours automatically | Work them out from the price history |
| Standard and cheap price, cheap start and end | Your own two-rate tariff, without a rates entity |
| Peak rate; peak hours | The third, dearest price of a tariff such as Flux, and when it applies (16:00-19:00) |
| Solar forecast sensor; share of it to use (%) | What goals may count on (100 = as forecast) |
| Backup reserve (%) | The charge kept for power cuts in backup mode |
| Storm entity | While it is on, backup mode is on |
| Away entity | While it shows you are away, away mode is on |
| Notify service | Where alerts are sent, for example `notify.mobile_app_your_phone`; a notify entity (`notify.…` in the list of entities) works too |

**Prices, export and grid events**

| Field | Meaning |
|---|---|
| Export price; in the peak hours; in the cheap hours; export price sensor | What exporting pays: one price, others for those hours, or a sensor with prices |
| Discharge to export | Export stored energy when it pays more than buying it back |
| Keep at least (%) | Charge never exported |
| Hold for dearer hours | Keep stored energy for dearer half-hours later |
| Wear cost per kWh | Counted against trading |
| Grid event entities | Saving sessions or similar |
| Charge before an event (%) | The level to reach before one starts |
| Below-zero prices | Charge every battery to full while you are paid to import, and soak up spare solar while exporting would cost money |
| Intelligent Octopus: dispatching sensor | The Octopus Energy integration's: its extra slots count as cheap, and the batteries are held while one runs |
| Carbon (%); carbon forecast sensor; ask the National Grid ESO | How far goals choose their half-hours by the grid's carbon rather than by price, and where its forecast comes from |

## Entities, services and card

**Devices:** one *HomePower* device for the whole-system sensors and switches, and one per battery (*HomePower
<name>*, connected via it). Deleting a battery removes its device. Put a battery's device in an area if you want its
sensors there.

**Sensors:**

- Whole system: battery power, stored energy, grid power, house power (what the house uses now), always-on load not on a
  socket (with Settings > Advice and extras > always-on load on), electricity price now (in Home Assistant's own currency, e.g.
  GBP/kWh, so the Energy dashboard can use it as the current price), savings today and savings this month (in that currency too), home
  battery (all batteries as one, with totals in its attributes), solar self-consumption today (the share of the solar the
  inverters passed on that was not exported: clipped solar is left out), cheap-rate share of grid import today.
- For the Energy dashboard's optional **power sensors**: HomePower's *grid power* as **Standard**, each battery's *power* as
  **Inverted** (it is positive while charging). Insights > *Energy dashboard* lists them and warns when one is in it the
  wrong way round, or when an energy sensor is in another's place (a battery's *in* and *out* swapped, say).
- Energy counters for the **Energy dashboard** (Insights > *Energy dashboard* lists which goes where): grid energy
  imported and exported (while a Glow display's local feed is live, what the supplier's meter itself counts; else the
  grid reading added up), solar energy, and **house
  energy used** (what the house consumed: the grid reading plus what each battery puts out plus other inverters' solar,
  less what a battery's backup sockets supply; a battery's own load figure only with no grid reading). Solar energy
  is all the solar HomePower measures: the batteries' own panels and solar from another inverter that a
  [smart meter](#smart-meters) (or an Anker battery's paired meter) measures. **Solar energy used** is the part of it that
  is actually used: what a battery's inverter loses, and weak solar it cannot start on (its panels report it, but it is
  clipped), are left out. Put one of the two in the Energy dashboard, never both. Insights shows both (solar energy used
  against what the panels gave since it began being counted); a battery's circle on the Flow chart shows its panels'
  figure and, when it is less, how much of it is used. If the Energy dashboard already has that
  other inverter as a solar source of its own, do not add HomePower's solar energy as well, or that solar counts twice.
- Per meter: each [smart meter](#smart-meters) is a device with its grid power and/or solar power; on the HomePower device,
  *Solar power (other inverter)*.
- Money totals Home Assistant keeps long-term statistics of, in Home Assistant's own currency: **Export earnings** (every
  kWh sent to the grid at the export price then; pick it as the export's *entity tracking the total compensation* in the
  Energy dashboard) and **Battery savings** (the running total of the estimate below).
- Per battery: charge, power, solar power (the battery's own reading, the same figure as the side panel's *Solar* chip;
  a Solarbank's PV power; on an X1 the total of its PV inputs, the same as *PV input power*), target (what HomePower wants it to do, with the reason in its attributes), energy charged,
  energy discharged, round-trip efficiency (over the weeks the Health card keeps, about six months, leaving out weeks marked as bad data; until a week has been judged, over this week so far, what the battery still holds counted; unknown for its first few kWh. HomePower's counting on the battery's AC side; the battery's own lifetime counters count at its cells and read near 100 %, so they are used only while HomePower's counting misses energy, as the Energy check shows) and cycles (from the battery's own lifetime discharge counter where it reports one). In the Energy dashboard, add each battery under *Battery systems* with
  its *Energy charged* as "energy going in" and *Energy discharged* as "energy coming out". While a battery's readings
  are only stale (see *Readings stale*), its sensors keep their last good value and its target sensor's `stale` attribute
  is true; once it is shown Offline its charge, power, solar and PV sensors
  become unavailable (its energy totals and cycles stay).
- Anker X1: total PV input power, and each PV string's voltage, current and power (strings 5-8 are off until you enable them).
- Every battery: its state of health where it reports one (X1, Solarbank, EcoFlow) and the usable capacity HomePower measures
  (from long charges and discharges; with only one of the two to go by, the losses are taken from its round trip).
- Anker batteries, from Anker's published registers (the readings the Anker SOLIX Extras integration adds): battery
  temperature, operating status (on grid, off grid, standby, fault), and the charging and discharging power it can take
  now (lower when it is cold; not on an X1 HomePower is controlling, which then reports its command there instead). The
  E5000 Pro and the X1: what the off-grid (backup) port gives now. Solarbanks also: battery
  heating power (while it takes power in: what goes in, its own solar included, beyond what charges the battery; its
  backup port is fed past it then), and, on the models Anker publishes them for (Solarbank Max, Max AC, XE, XE AC), the system's own
  lifetime totals: charged, discharged, house use, grid import and export.

**Binary sensors (optional, #414):** Good time to use power: cheap, greener grid and spare solar (three sensors), with the
*Next cheap period* sensor, while Settings > Advice and extras > *Good time to use power* is on.

**Switches:** Pause control, Backup mode, Away mode. Each switch is your own setting; a storm warning or a planned power
cut can hold backup mode on, and the away entity in Settings can hold away mode on, while the switch is off. Their
attributes say what is really in force: `active` (on now), and for Backup mode `held_on_by` (`storm`, `outage`, `warning`, or none).

**The IHD tab's Glow account:** a device per smart meter with Usage (today), Cost (today), Export (today), Rate, Standing
charge, Power (now), Meter reading, Tariff, Last reading and its meter point; a **Connectivity** binary sensor per Glow
display. See [In-home displays](#in-home-displays-ihd).

**Services:**

| Service | What it does |
|---|---|
| `homepower.override` | Force a mode (`auto`, `charge`, `discharge`, `hold`) on some or all batteries for a number of minutes, with optional power and stop level |
| `homepower.clear_override` | Go back to schedules |
| `homepower.pause` / `homepower.resume` | Stop / resume sending commands |
| `homepower.backup` | Backup mode on or off |
| `homepower.away` | Away mode on or off |
| `homepower.apply_scene` | Switch to a saved scene by name |
| `homepower.set_schedule` / `homepower.set_goal` | Switch a schedule or a goal on or off by name |
| `homepower.plan_appliance` | Plan one run of an appliance at the cheapest time before a deadline (as on the Plan tab); answers with its start, average price and note |
| `homepower.cancel_appliance` | Cancel what is planned for an appliance, by its switch |
| `homepower.test_control` | Run the control test on a battery and return the result |
| `homepower.glow_catchup` | The IHD tab's Glow account: ask Hildebrand to fetch the newest DCC readings, then read them |
| `homepower.glow_clear_cache` | The IHD tab's Glow account: make Hildebrand drop its cached data, then read it again |

Batteries are picked from Home Assistant's list of devices, or named by their ID, shown as *Battery ID (for actions)* in each battery's
details in the panel; `device_ids` takes one or a list, and left out or empty it means every battery: if a template picks the batteries, put a condition before
the action for when it finds none. A mistyped ID is refused with a message rather than ignored, and so is an override that no battery
could carry out (each one monitor-only, or unable to take that mode).

**Dashboard card (optional):** `type: custom:homepower-card` shows the home battery. Home Assistant also
offers it when you add one of HomePower's battery sensors to a dashboard *by entity*. It finds the sensor by itself;
`entity:`, `title:` and `show_batteries:` are optional (all but `entity:` can be set in the dashboard editor's form). `battery: <name or id>` shows one battery instead (for a wall
tablet beside it): its charge, power, mode, whether it is monitor-only, and what it is doing and why.

**Home Power as the default dashboard:** Home Assistant lets only a dashboard be the default, not an integration's
sidebar page. In HomePower, *Settings > System > Default dashboard > Add Home Power as a dashboard* adds a dashboard that
shows the page; then in *Settings > Dashboards* open its menu and choose *Set as default*. (By hand: a dashboard with one view of type *Panel* holding the card
`type: custom:homepower-page-card`; the strategy `strategy: {type: custom:homepower}` works too, but can fail to load
right after a restart.) The dashboard is not admin-only, as Home Assistant will not make an admin-only dashboard the default;
the page in it still shows only to administrators, as the sidebar page does.

**Diagnostics download** on the integration page, with keys, addresses and serial numbers removed.

### Automation examples

**Blueprints** (import one, then make automations from it in *Settings > Automations*):

- *Battery low as a dear period starts*: a notification when the price rises above a level you choose while the home
  battery is low. [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fraymondjstone%2FHomePower%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fhomepower%2Flow_before_dear.yaml)
- *Paid to import*: a notification when the price goes below zero, and switch loads on until it is back above.
  [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fraymondjstone%2FHomePower%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fhomepower%2Fpaid_to_import.yaml)
- *Pause control while something is on*: pause HomePower while a helper or sensor is on, resume when it is off.
  [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fraymondjstone%2FHomePower%2Fblob%2Fmaster%2Fblueprints%2Fautomation%2Fhomepower%2Fpause_while_on.yaml)

Change the entity names to yours (*Developer tools > States*, search for `homepower`).

Charge to full before a storm warning, using backup mode:

```yaml
alias: Backup mode while a weather warning is on
triggers:
  - trigger: state
    entity_id: binary_sensor.weather_warning
    to: ["on", "off"]          # not "unavailable": a sensor that drops out in a storm must not end backup mode
actions:
  - action: homepower.backup
    data:
      enabled: "{{ trigger.to_state.state == 'on' }}"
```

Stop the batteries feeding a car charger (hold them for an hour when it starts):

```yaml
alias: Hold the batteries while the car charges
triggers:
  - trigger: numeric_state
    entity_id: sensor.car_charger_power
    above: 1000
actions:
  - action: homepower.override
    data:
      mode: hold
      minutes: 60
```

Tell your phone when the batteries run low:

```yaml
alias: Home battery low
triggers:
  - trigger: numeric_state
    entity_id: sensor.homepower_home_battery
    below: 20
actions:
  - action: notify.mobile_app_your_phone
    data:
      message: "The home battery is at {{ trigger.to_state.state }}%"
```

(A [load rule](#limits-and-protection) in Settings does the car-charger job without an automation.)

## Troubleshooting

| Problem | What to try |
|---|---|
| Home Assistant asks to **re-authenticate** HomePower | EcoFlow refused the saved developer keys: enter the current ones |
| A battery shows **Offline** or **Readings stale** | Check its address has not changed (give it a fixed one in your router). Another app or integration may be holding its Modbus connection: stale readings usually clear by themselves. For a Solarbank 4 or Max AC that keeps dropping, see the note under [Modes, scenes and overrides](#modes-scenes-and-overrides) |
| HomePower reads a battery but **never controls it** | Allow control on the battery, check Pause control and Safe mode are off, and run **Test control** (Diagnostics). The battery card's *Why idle* says what is in the way |
| A battery **does not do what it was told** | Run Test control, check *Plan versus actual* (Insights), and look for a schedule or time-of-use setting in the vendor app that overrides it |
| An entity was **renamed** in Home Assistant | Nothing: HomePower takes its new id over wherever it was picked (a line in the activity log says so). Renamed while HomePower was not running, it is listed in the setup check: pick it again |
| **No grid reading** | Pick the meter in Settings; see [Grid reading](#grid-reading). Solar-only charging, peak shaving and the export limit need it |
| **Goals never charge** | HomePower needs prices: a rates sensor or your own rates and cheap hours. See [Tariff and prices](#tariff-and-prices) |
| The panel is **blank or old** after an update | Restart Home Assistant, then refresh the browser |

The panel's **Help** tab (the **?** at the end of the tab bar) answers the questions asked most often.

Still stuck? **Diagnostics > Report an issue** opens a GitHub issue with your versions and battery types filled in, and
**Download debug file** gives a file to attach to it.

## EcoFlow protocol notes

Reference notes on how EcoFlow STREAM batteries are controlled, gathered from EcoFlow's official Home Assistant integration
([EcoFlow-oasis-official/ha-EcoFlow-official](https://github.com/EcoFlow-oasis-official/ha-EcoFlow-official), MIT) and from
reading the EcoFlow Android app (version 6.18.0.136, package `com.ecoflow`, a React Native app whose STREAM screens are the
"EnergyStorage3" bundle) for interoperability with batteries the author owns. No EcoFlow code is included in HomePower. Everything
here is read from those sources and is **not yet confirmed on a real ES5000** unless it says so.

**Three ways to talk to a STREAM 5000 series battery**

| Route | What it needs | What it gives |
|---|---|---|
| Cloud developer API (what HomePower uses for Ultra / Ultra X, and optionally the ES5000) | Access Key + Secret Key from developer.ecoflow.com | Settings and readings through EcoFlow's servers; no power setpoint; rate limited |
| **Local Modbus TCP** (HomePower's "local Modbus" ES5000 profile) | Firmware 1.1.7.28 or later; Modbus TCP switched on in the app | Readings and a real power setpoint on your own network |
| Local LAN channel (the app's own) | A token fetched from EcoFlow's cloud for each session | Not used by HomePower: see below |

**Firmware 1.1.8.15 of the STREAM 5000 may ignore control.** An owner reports (ha-EcoFlow-official issue 27, December 2026) that since that
update the battery keeps what is written over Modbus but does not act on it; reading works, and 1.1.7.34 did follow. EcoFlow has not answered
yet. HomePower says so when a battery does not do as it is told; **Test control** on its card shows it straight away.

**Switching Modbus TCP on.** In the EcoFlow app: STREAM system > **Energy management** > section **Device integration** >
**Third-party control** (id `third_party_control`) > turn on **Modbus TCP** and choose the access permission (read/write or
read-only). It is off by default.
- The combined **System settings** page hides this entry on purpose (it is built with `restrictLocalModeEntries`), so look on the Energy management page.
- The entry is greyed out unless EcoFlow's cloud (`GET /thunder/compat/setting`) lists `MODBUS_TCP` as supported for the unit's firmware; otherwise the app says the firmware does not support it. What that check requires is not in the app.
- Supported models named in the app: **STREAM 5000** and **STREAM AC 5000** (serial prefixes ES21 and ES22).
- In the device message set the switch is `OpenApiConfig` (field 49 of the property command: `modbusTcpOnoff`, `localIpv4Addr`, `localPort`, `accessPermission` 0 = read/write, 1 = read only). Its current state, IP and port come back in the live readings (field 75).
- Do not change the same setting in the app and over Modbus at the same time; turning third-party control off in the app takes Home Assistant's access away.
- The app also has a separate **Local mode** ("cloud / local connection mode", `LocalModeConfig`, field 58). It cuts the device off from the cloud, allows Self-powered mode only, needs a meter or smart plug and disables firmware updates. It is **not** the Modbus switch and HomePower does not need it.

**Modbus connection.** Port 502, unit id 1. Wire address = register offset + 40001 (so offset 0x0206 is read at 40519 and the
system group id at 0x1004 is 44101). Function 03 for reads (at most 125 words) and 06 or 16 for writes. 32-bit values and
floats put the **high word first**; floats are IEEE-754 single precision. The device wants a write to the **heartbeat register
0x025F** at least once a minute while a client is connected (the official integration writes 1 every 20 s, HomePower does the
same). Units that form one STREAM system share a group id (0x1004); with several units the system is controlled through its
master unit (0x1001 is the master flag). The unit also advertises itself by mDNS as `_ecoflow._tcp.local.` with TXT fields
`model` and `serial`.

**Registers HomePower uses** (offset, type, access; the full map has about 200 points and is in the official integration)

| Offset | Meaning | Type / unit | Access |
|---|---|---|---|
| 0x0003 | Serial number | 8 words of text | R |
| 0x000B | Firmware version (e.g. 1.1.7.28 as four bytes) | UINT32 | R |
| 0x0206 | System consumption (house load) | FLOAT W | R |
| 0x0208 | System grid power | FLOAT W | R |
| 0x020A | System PV power | FLOAT W | R |
| 0x020C | System battery power (+ charging assumed) | FLOAT W | R |
| 0x020E | System state of charge | UINT16 % | R |
| 0x0217 | Backup reserve ratio | UINT16 % | RW |
| 0x0221 / 0x0223 | Max active output / input power | UINT32 W | R |
| 0x0227 | Battery full capacity | UINT32 Wh | R |
| 0x025F | Heartbeat (keep-alive) | UINT16 | W |
| 0x1400 / 0x1401 | Battery charge / discharge capability | UINT16 W | R |
| 0x1600 / 0x1602 | Battery charge / discharge power limit | UINT32 W | RW |
| 0x1604 - 0x160E | Meter point, inverter and grid port power limits (in / out) | UINT32 W | RW |
| **0x1610** | **Control point**: 0 none (the device's own energy management), 1 battery, 2 meter, 3 inverter, 4 grid port | UINT16 | RW |
| **0x1611** | **Battery target power** (used when the control point is battery) | INT16 W | RW |
| 0x1612 - 0x1614 | Meter / inverter / grid port target power | INT16 W | RW |
| 0x2200 / 0x2201 | SOC lower / upper limit | UINT16 % | RW |
| 0x0820 - 0x0823, 0x2300 - 0x2302 | Online battery count, per-pack SOC and SOH | UINT16 | R |
| 0x0800 - 0x080A, 0x2010 - 0x201A | System and device fault counts and codes | UINT16 | R |
| 0x0870 / 0x0880 / 0x08B0 / 0x08C0 / 0x08D0 | Grid import / export, battery charge / discharge, solar energy totals | FLOAT kWh | R |

When no control point is set, EcoFlow's own energy management runs the system and the limits above work together with the
app's own controls. Regulation-related settings (power unlocking, permission to export to the grid) can only be changed in the
app. All Modbus control stays inside the system's safety limits.

**What is not known yet:** the sign convention of the target power registers (HomePower assumes + charging, like the power
readings, and has a "Reverse the charge/discharge sign" option); whether the power limit registers must be raised before a
target is followed; and what firmware 1.1.7.28 does when the heartbeat stops. Test control on the first real run answers these.

**Cloud / app message format (the route HomePower already uses for the cloud).** Commands are protobuf messages with command
set 254 (source 32 for the cloud, 33 for the app, destination 2) and these command ids: 17 configuration write (Ultra / Ultra X,
for example `cfgBackupReverseSoc`), 37 action, **38 property command** (STREAM 5000 series), 39 live display upload, 40 runtime
upload, 43 property read. The property command's action id selects one sub-message (the field number equals the action id):

| Action id | Sub-message | Fields |
|---|---|---|
| 25 | `workMode` | SELF_CONSUMPTION 0, AI_MODE 1, TIMER_TASK 2, POU_MODE 3, EMERGENCY_STOP 4 |
| 29 | `BpSocConfig` | `chargeSocUpperLimit`, `dischargeSocLowerLimit` |
| 30 | `BpBackupConfig` | `backupSocOnOff`, `backupSoc` (the backup reserve HomePower raises on the cloud route) |
| 10 | `BkwPowerParameterConfig` | `onGridFeedPowerLimit`, `onGridTakePowerLimit`, `feedToGridLimitOnOff`, `ratedPower`, `homeMainLoadBalanceSet` ... |
| 24 | `CfgTimeScheduleTask` | schedules; task types AC_CHG 0, AC_DSG 1 ... |
| 19 | `DevSwitch` | `acSocketOnoff` |
| 49 | `OpenApiConfig` | Modbus TCP switch, address, port, access permission |
| 58 | `LocalModeConfig` | `localModeEnable` |

The app's cloud endpoints: `https://api-e.ecoflow.com` (Europe), `api-a` (Americas), `api` (elsewhere); live data comes from
the MQTT broker whose credentials `GET /iot-auth/app/certification` returns, on topics `/app/<userId>/<sn>/thing/property/set`,
`/set_reply`, `/get` and `/get_reply`. This matches what HomePower's cloud driver already sends.

**The app's local LAN channel (not used).** The app can also reach a unit directly over UDP, port 51011: it broadcasts a
`DISCOVER_REQ` and the unit answers with its serial, product type and port. Frames are little-endian: `0x5A5A`, version, encryption
(0 none, 1 AES-128-CBC, 2 AES-128-GCM), packet type, service id, length, payload and a CRC-16. A session starts with a random
number from each side; the key is HMAC-SHA256 based and needs a **token that EcoFlow's cloud issues**
(`POST /iot-auth/local-lan/auth`) for each session, so it is not a cloud-free path. Bluetooth uses the same framing. HomePower
uses neither; Modbus TCP is the supported local route.

**Checking the switch took effect.** Use the Diagnostics port scan on the battery before and after turning Modbus TCP on:
port 502 should open.

## Generic Modbus register map

```json
{
  "soc":   {"addr": 843, "type": "u16", "fc": 3},
  "power": {"addr": 842, "type": "i16", "fc": 3, "positive_is": "charging"},
  "grid":  {"addrs": [820, 821, 822], "type": "i16", "fc": 3, "positive_is": "import"},
  "setpoint": {"addr": 10071, "type": "i32", "positive_is": "discharge"},
  "mode":     {"addr": 10064, "control_value": 3, "auto_value": 0}
}
```
`soc` and `power` are required. `setpoint` + `mode` are optional and must come together; without them the device is
read-only. Types: `u16 i16 u32 i32`; `scale` multiplies the raw value; `word_order` is `big` (default) or `little`.

## How savings are estimated

Savings are counted when the stored energy is **used**, not when it is stored:

- Each battery keeps the average cost of the energy in it. Grid charging adds its price; solar charging adds nothing; the
  energy lost going in and out raises the average. When a battery runs flat by itself, what that energy had cost is counted
  as a cost that day: no energy is left to carry it.
- Each kWh discharged saves the price of the grid energy it replaced (or earns your export price, if it went out to the
  grid) **minus** what that kWh cost to store.
- With paid export, solar put in a battery is solar not sold. Switch on **Savings: count stored solar at what exporting it
  would have earned** (Settings > Tariff & prices, off by default) and it costs the export price of that moment instead of nothing.

So a night of cheap charging does not show as a loss the next morning; it shows as savings during the day as the charge is
used. Today's figure goes negative only when what was used (or lost) had cost more than what it replaced: batteries
discharged at a cheaper rate than they were charged at, or left to run flat.

What a battery takes from its own panels is never counted as bought. Of the rest, which charging came from the grid: all of
it for a battery told to charge from the grid (schedule, goal, override, backup) and really sent that (not while monitor-only,
paused or in a test run); for other batteries, the grid import beyond that, shared between them; with no grid reading, it is
counted as solar. A
battery first seen part-full is assumed to hold energy bought at the cheapest rate around. It is an estimate, not a bill.

## Removing HomePower

Deleting HomePower in Settings > Devices & services hands any battery it is controlling back to its own control. Your
batteries, EcoFlow keys, schedules, goals, scenes, history and settings stay saved, so adding HomePower again restores everything.
Removing HomePower also takes any import/export limits it wrote into an X1 back off (this needs the X1 to be reachable at
that moment). Afterwards, check each battery's settings in the vendor app (work mode, backup reserve, operating mode, and
on an X1 the limits and watchdog): see [What to check in the vendor app afterwards](#what-to-check-in-the-vendor-app-afterwards).
To erase all of it instead, tick **Erase everything when HomePower is deleted** (HomePower panel > Settings > If you remove
HomePower) before deleting; that also deletes its daily backup copies in `homepower_backups` (other files there are left alone). Home Assistant cannot ask at the moment of deleting, so the choice is made there.

## Known limits

- For most models, sending commands has only been run against simulators, not real hardware (the local EcoFlow Modbus driver is built from EcoFlow's published register map and the app, and has never touched a real battery). New batteries are monitor-only until you allow
  control; run Test control before relying on it. **Help prove it:** after Test control and a day or two of control,
  press **Diagnostics > Hardware report** and send the file (an issue on the project's tracker is ideal). It holds only
  the model, software version, limits, Test control steps, how many commands worked (for a battery that picks its own rate), the measured charge rate and how
  closely the battery followed the plan: no names, keys, serial numbers or addresses. A model is listed as proven once a
  report shows Test control passed and at least 80% of the plan followed (the report says `"proven": true`). Proven so
  far: **Anker SOLIX X1** (#769). HomePower asks by itself: once a battery type has passed Test control and followed the plan for a few
  days, the Overview offers **Share report** (downloads the file and opens a prefilled issue to attach it to), **No thanks**
  (not for that type) or **Don't ask again** (for any); each type is asked about once.
- Over the cloud, EcoFlow STREAM batteries can be set to Auto, Hold or Charge (no set power, no discharge); Charge has not been tried on a real battery. The ES5000's local Modbus profile does set watts, but has not been run on real hardware either.
- **ES5000:** controlled through the same backup-reserve idea as the Ultra X, using EcoFlow's "STREAM 5000 Series" commands (reserve switch + level, operating mode). While HomePower holds or charges it, the unit is put in Self-consumption, and its own reserve and operating mode (for example Timer tasks) are put back on Auto. Untested on hardware: keep control off until Test control passes. An ES22 may be refused by EcoFlow's API. The reserve and mode HomePower replaced are saved, so a Home Assistant restart while a battery is held does not lose them.
- **EcoFlow checks:** Test control on an EcoFlow battery waits for the cloud and then reports whether it really started charging (an info line, not a pass/fail). Diagnostics lists the settings that changed between readings (`recent_setting_changes`), which shows what the EcoFlow app changed. After error 1006 (a model that refuses the commands) or a rate limit, HomePower backs off for five minutes and says so. An alert is raised if a battery told to charge does not for 20 minutes, and another if an EcoFlow battery's grid reading has the opposite sign to your grid meter.
- **Self-calibrating EcoFlow:** HomePower measures the power an EcoFlow battery really charges at (the median of recent readings while it was told to charge) and plans with that instead of the per-model estimate. A cloud battery gets one cycle to show a command's effect before it counts as unconfirmed, and at most 150 commands a day are sent to each, counted across restarts (handing it back to Auto is never blocked, and is what happens when it should stop charging and no command is left). Each battery card can show "Why idle", the main thing in the way, and "Settings changed" with what the EcoFlow app changed. Where HomePower's own choice to hold such a battery comes and goes (a hob going on and off while another battery sells, say), it stays held for a while once many of those commands are used (two minutes, ten when few are left, and up to an hour for the last ones); the zero-import battery stays on its own control instead. Your own orders, a peak over the import limit and a power cut do not wait for that. A charge that has room under your power limits only now and then waits as long before it goes on, whoever asked for it.
- **Plan versus actual:** the Overview shows, per battery, what HomePower told it to do over the last 24 hours (dashed) against what it really did (solid), with a "followed the plan" percentage. A low figure means the battery is not following commands or something else is overriding them. The last 8 days are kept.
- **Proving EcoFlow control:** every Hold or Charge sent to an EcoFlow battery is watched for ten minutes and logged ("Command results" on its card, `command_traces` in Diagnostics): did it react, how fast, the most power seen. After three Charge commands in a row with no effect, HomePower stops sending that battery Charge (a schedule that asks for it leaves the battery on its own control, and the plan notes it) and says so; a Test control that sees it charge turns Charge back on. Test control now checks Hold first, then Charge. Until a battery has passed Test control, its first command waits for you to press "Allow first command" on its card. Each last command shows the inputs behind it (reason, charge level, price, grid). Alert notifications on a phone (a `notify.mobile_app_...` service) carry "Pause HomePower" and "Hand back to Auto" buttons.
- **Safe mode** (header button): hands every battery back to its own control, then sends nothing until you leave it. Pause only stops new commands and leaves batteries as they are (an X1 returns to its own control through its watchdog after 10 minutes).
- **Battery control report** (Insights): per battery that picks its own charge rate (EcoFlow over the cloud, for example; batteries that take an exact power, such as Anker, are not listed), how many commands worked, the average reaction time, the real charge rate, how well it followed the plan, and a plain verdict. The wait before a slow battery counts as "not following commands" adapts to how long it has really taken to react (up to four retries).
- **Warnings on save:** saving a schedule or goal still works, but you are told if it cannot do anything (a battery that cannot discharge), if its one-off date has passed, if its power setting is ignored (EcoFlow picks its own rate), or if its target is not above the battery's minimum charge.
- **Price changes:** if the cheap hours in the price history differ clearly from the ones in Settings for six hours, you get an alert to update them. **Keep stored energy for dearer hours** (Settings, off by default) holds a battery while the day plan (see [Paid export](#paid-export)) keeps its energy for dearer half-hours later, up to when buying it back is cheapest, but not while solar is charging it (a battery with its own panels is held too on a dull day, when the house uses all of their sun as it comes). On 200 days of real Agile prices it saved about 5 % for a 5 kWh battery without panels, and nothing (or cost a little) where panels fill the batteries most days, as the energy kept takes the room the next sun needs. **...but not what the sun brings back first** (the setting below it, off by default, #1188) counts the solar forecast in: energy is only kept when the sun is not expected to bring it back before it is needed. In simulated homes with panels on real Agile prices, keeping energy without it cost about 2p a day more than not keeping any, and with it saved about 3p a day (still a little with a forecast that was often half or nearly twice what came). It needs a solar forecast, uses the share of it you set under Solar forecast, does nothing without one, and leaves paid export as it is. Without prices for the coming hours it holds when a clearly dearer price is coming within six hours. When several batteries compete for a limited import, the one with the better measured efficiency gets the cheapest slots.
- **EcoFlow STREAM 5000 over local Modbus:** pick "EcoFlow STREAM 5000 / AC 5000 (ES5000) - local Modbus" when adding a battery. First switch it on in the EcoFlow app: STREAM system > **Energy management** (not the combined System settings page, which hides it) > Device integration > **Third-party control** > Modbus TCP. It is off by default and greyed out until EcoFlow's cloud accepts the firmware. HomePower then reads the battery every few seconds and sets its battery power in watts (control point 0x1610 = battery, target 0x1611), so Charge and Discharge work like the Anker batteries instead of the cloud reserve trick, with no rate limit. It writes EcoFlow's keep-alive register every 20 s and hands the battery back to its own energy management (control point 0) on Auto. The register map is from EcoFlow's official integration (EcoFlow-oasis-official/ha-EcoFlow-official, MIT); wire addresses are the register offset + 40001, unit id 1. **Not yet verified on hardware:** the sign of the power setpoint is assumed to be + charging; if Test control does the opposite, tick "Reverse the charge/discharge sign". Do not change the same setting in the app and in HomePower at once, and keep control off until Test control passes.
- **Find local control ports** (Diagnostics): type a device's IP address and press Scan. It checks a short fixed list of ports local control usually uses (502 Modbus TCP, 1883 MQTT, 8883 MQTT over TLS, 80/443/8080 web, 4840 OPC UA and a few others) and shows which are open. Scan again after a firmware update, or after switching something on in the vendor app, and it shows what changed. The **Wide scan** button checks every port from 1 to 10,000 on that one device (a minute or two; it gives up and says "incomplete" after 90 seconds, only one runs at a time) and lists just the open ones with a count of the rest, in case local control uses an unusual port. Both only connect and listen for a few bytes: they send nothing, try no login, and refuse any address outside your own network (192.168.x.x, 10.x.x.x, 172.16-31.x.x, link-local and loopback). Meant for batteries that may have gained a local connection, for example an EcoFlow ES5000 after firmware 1.1.7.28, which adds third-party control. That local connection is Modbus TCP on port 502 (see the previous item and [EcoFlow protocol notes](#ecoflow-protocol-notes)): after switching it on in the EcoFlow app, a scan should show 502 open.
- **Debug file:** Diagnostics > Download debug file saves readings, command results, plan against actual and recent events in one file with no keys, serial numbers or addresses. The same scrubbing covers error messages and the event log, where addresses and serials otherwise end up, and "Copy debug info" gives the same text. The on-screen Diagnostics keep your own address and serial but never show keys. After each restart the Events list and Diagnostics show what was restored and which batteries could not be reached. The Setup check lists "first command allowed" for EcoFlow batteries.
- **Cold-weather target** (Settings > Cold weather, off by default): when the coming day (today until midday, then tomorrow) is forecast to be colder than the last week, goal targets are raised by the extra energy the house is expected to use, at most 25 points (an auto-target goal stays within the target you set). The plan says why, for example "target raised to 90% for the cold (-3 °C forecast vs about 6 °C lately: about 2.1 kWh more use)". It needs two things. Tomorrow's temperature comes from the first of: your weather entity (any weather integration, daily or hourly forecast), a sensor holding tomorrow's temperature, or, only if you switch it on, Open-Meteo, which is sent your home's location rounded to about 10 km. How much more your house uses per degree of cold is learned from its own recorded days (a week at least, with a spread of temperatures, and longer where the link is less plain: chance and a few odd days must not look like one; today's outdoor temperature comes from your sensor or the weather entity). Days everybody was away are left out. Until a clear link is found nothing changes, and the Settings note says how many usable days it has.
- **Planning with EcoFlow batteries:** a battery whose charge power cannot be set is planned in whole slots at its own rate, never at a made-up fraction. The Health card shows whether cycling each battery is worth it over the next 24 hours, using its measured round-trip efficiency.
- If Home Assistant is hard-killed (power cut) while a battery is being forced, it stays in that mode until HomePower
  next starts and hands it back (X1 also has its own watchdog).
- Goals plan with the prices known at the time; they re-plan every cycle as prices and charge level change.
- Solar-only charging is only as good as the grid reading: a slow or late reading makes it track the surplus poorly.

## Languages

The panel and the card show their text in the language set in your Home Assistant profile when HomePower ships a
translation for it, and in English otherwise (or for any text a translation does not have yet). Only English ships so
far: translations are welcome, see [the translators' guide](custom_components/homepower/frontend/i18n/README.md). The
setup and Configure forms, entity names and Repairs follow Home Assistant's own translation files. The messages HomePower
itself writes (each battery's reason, plan notes, alert texts) are still in English.

## Disclaimer

HomePower is a free, independent project, provided **"as is", without warranty of any kind**, express or implied,
including fitness for a particular purpose. You use it entirely at your own risk. To the fullest extent the law allows, no
liability is accepted by the author or contributors for any loss or damage of any kind arising from its use or from not
being able to use it, including damage to batteries, inverters, smart meters or other equipment, voided warranties, fire
or electrical faults, higher energy bills or tariff charges, lost savings or export income, power cuts or lost backup
power, and lost or wrong data. Figures it shows (savings, efficiency, capacity, forecasts, tariff comparisons) are
estimates, not advice.

HomePower talks to your devices over interfaces their makers may change or not support, and it can command batteries to
charge, discharge or hold. It is not made, endorsed or supported by Anker, EcoFlow, AlphaESS, APsystems, FoxESS, GoodWe,
HomeWizard, Hoymiles, Huawei, Indevolt, Marstek, Sessy, Sigenergy, SolarEdge, Solis, Zonneplan, SolaX, Sungrow, Sunsynk, Deye, Tesla,
Victron, Zendure, Hildebrand, Octopus, Tibber, geo, n3rgy or any other manufacturer or supplier named here; their names and trademarks belong to their owners.
Keep your equipment within its own limits and its maker's instructions, follow your electrician's and supplier's advice,
and do not rely on HomePower for anything safety-critical. The [LICENSE](LICENSE) (MIT) applies in full.

## License

MIT, see [LICENSE](LICENSE). The IHD tab's Glow code is ported from the Hildebrand Glow (DCC) integration (MIT, Copyright
(c) 2019 Harley Watson); its notice is kept in `drivers/glow_api.py`.

<!-- ha-marketplace:exclude-start -->
## Releases

- Work goes to the **`develop`** branch. Every push there runs the tests and publishes a **pre-release** named
  `v<version>-beta.<n>` (to install one from the Marketplace, formerly HACS: *Redownload > Show beta versions*). Only the newest five pre-releases are kept.
  No pre-release is made while the integration on `develop` is the same as on `master` apart from its version number, as it is
  right after a release.
- Merging `develop` into **`master`** (a pull request) publishes the real release `v<version>` and removes that version's
  pre-releases.
- `<version>` is `"version"` in `custom_components/homepower/manifest.json`. After each release the workflow moves `develop`
  on by one patch number by itself (pull before you carry on working); edit the number yourself for a bigger jump. A
  pre-release build fails with a clear message if the version is not newer than the latest release.

- What has changed since the last main release is listed on the panel's Help tab and in the release notes: the title of each
  issue named (`#123`) in the subject of a commit, with a link to it. `tools/changes.py` writes both; the release workflow
  runs it for every build, and the list starts again after a main release. A pre-release's notes say first what is new in it.

## Contributing

Pull requests are welcome: bug fixes, support for more batteries and meters, translations, clearer wording.

- **Target `develop`, not `master`.** `master` only ever receives releases (see Releases above). A pull request made against
  `master` is out of date the moment it is opened: please retarget it to `develop`.
- **Check that it is not already fixed.** `develop` usually runs ahead of the latest release. Before you start, look at the
  newest [pre-release](https://github.com/raymondjstone/HomePower/releases) (and the `develop` branch, and the closed issues):
  if a beta already contains the change, a pull request for it is not needed. The exception is a solution that is better than
  the one in the beta; then say in the pull request what the beta's version gets wrong or what yours does better, and it will
  be judged on that. DO NOT RAISE A PR FOR ANYTHING MARKED AS IN PROGRESS.
- **Keep the checks passing:** the tests under Development below, run on each push. A change comes with the tests that cover
  it (combined coverage is kept at 100%), and text shown in the panel goes through `_t()` (see the translators' guide).

## Development

```
python -m pip install pytest
python -m pytest
```
`custom_components/homepower/core/` must stay free of `homeassistant` imports so it tests without HA. The decision logic
is in `core/engine.py` (one pure function, fuzz-tested against safety invariants); where stored energy is worth most is
`core/dayplan.py`. The coordinator (`coordinator.py`: the control loop, applying and verifying commands, Test control) is
split by concern: `coord_prices.py` (rates, export, wear, the day plan, grid events), `coord_alerts.py` (alerts, Repairs,
notifications), `coord_forecast.py` (solar forecast, room for solar, weather), `coord_inputs.py` (grid and other readings
from Home Assistant), `coord_accounting.py` (energy, savings and money totals, learning), `coord_reports.py` (the panel's
views, setup check, debug file and hardware report), `coord_meters.py` (smart meters: reading them, their energy, alerts
and views), `coord_trial.py` (the guided trial of control), `coord_appliance.py` (appliances run at the cheapest time) and
`coord_base.py` (what they share). The manager likewise: `manager.py`, `manager_details.py` (registers,
battery settings, the details sheet), `manager_meters.py` (adding, testing, finding and following smart meters) and
`manager_backup.py`; a loaded
HomePower keeps them on its config entry (`runtime.py`). Checks against
the real Home Assistant classes are in `tests/ha_harness/` (see its README; `python tests/ha_harness/run_all.py` runs them
all, and GitHub Actions runs them on each push; a release is published only when the whole suite, these included, passes).
**`python tools/replay.py <debug file>`** replays a real day through the control loop: the debug file (Diagnostics >
Download debug file) holds the last day of readings, each battery's limits, the settings, schedules and goals, and the
replay shows what HomePower decides at each 5-minute step; `--save` / `--check` turn a real setup into a regression check.
Every day in `tests/replay_days/` is replayed on each push (`tests/ha_harness/e2e_replay_days.py`) and must give the decisions
saved with it, each within the batteries' limits; `python tools/make_replay_day.py` makes the made-up day there, and
`--expected` records the decisions again after a deliberate change (a day of your own: save its debug file there first).
**`python tools/test_ha.py`** runs what CI runs against both ends of the supported range (the oldest Home Assistant
release and the newest) on your own machine: it needs [uv](https://docs.astral.sh/uv/), sets up the two environments in
`.ha-venvs/` the first time (with the versions CI uses, read from its workflow), and runs the real-Home-Assistant checks
and pytest on each, and mypy on the oldest. `--only oldest|newest`, `--fast` (the real-Home-Assistant checks only) and
`--upgrade` (pick up a new Home Assistant release) narrow it down.
See [docs/DESIGN.md](docs/DESIGN.md).
Other checks: `tests/*.mjs` and `tests/panel_dom/*.mjs` run the panel in jsdom (`node tests/panel_features_smoke.mjs`; GitHub
Actions runs them on each push too), `tests/panel_dom/panel_browser.mjs` runs it in real headless Chromium (needs
`npm install playwright`), and `tests/test_ecoflow_modbus.py` runs the local EcoFlow driver against a
fake register space that follows EcoFlow's published map.
<!-- ha-marketplace:exclude-end -->
