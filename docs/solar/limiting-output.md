# Limiting plug-in solar output

Optional, **off by default**: Settings > *Limit plug-in solar output*. Code: `core/curtail.py` (the decisions, no Home
Assistant), `coord_meters.CoordMetersMixin._curtail_solar` (every half minute in the control loop).

A plug-in solar inverter has no battery to store what the house does not use: it is exported. HomePower turns it down only
when exporting does harm:

| Reason | Taken from | What may still go out |
|---|---|---|
| Exporting costs money | The export price now is below zero (a negative export rate, from your tariff or a live price) | Nothing |
| Over the export limit | *Export limit* in Settings > Limits | That limit |

With neither, a held limit is put back. The inverters that take part are those whose output limit HomePower can set: an [EZ1](apsystems-ez1.md), an
[OpenDTU](hoymiles-opendtu.md) with its admin password, a [Zendure SolarFlow with no battery pack](zendure-solarflow.md), or any solar inverter (or a meter's solar part) given an output limit
entity.

## How it decides

| Step | Rule |
|---|---|
| What is in excess | The live grid reading (export) beyond what may go out. The batteries have had their turn first: solar they soak up is not exported, so it is never cut. |
| Cut | Only after the excess is seen on **2 checks in a row**, and more than 30 W. Each inverter is turned down by its share of the excess, the one making most first, never below its own lowest limit (and never below 3 % of its size: a microinverter at 0 W may stop and not start again). An inverter with no solar reading is treated as giving its whole limit. |
| Raise | When export is more than 150 W under what may go out (or the house imports), the limit goes up by what is spare, step by step; back to your own limit once there is room for it. A battery on its own control hides the house's use from the grid reading, so what it gives the house counts as spare too; and while it is 5 points or more below full (or below its own charge limit), the limit goes up by up to 500 W more a check for it to store. Not for that in the 10 minutes after a cut. |
| Wear | At most one change per inverter per check (every 30 s), and only a move of at least 25 W or 3 % of its size. |
| Your own change | If the limit is changed while HomePower holds it (in the vendor app, by hand), it is yours: left alone and never put back. |
| Put back | Your own limit (as read before the first cut; its most output if none could be read) is put back when the reason ends, when HomePower is paused, in a test run, with the setting off, when the inverter is edited or removed and when HomePower stops. |
| Kept | What HomePower lowered is saved, so after a restart it still knows your own limit to put back. An inverter that cannot be reached keeps its entry until it can be put back. |

Its card on the Inverters tab shows *Output limited to … W* and why, while a limit is held; each change is in the activity log.

See also: [the list of plug-in solar](README.md).
