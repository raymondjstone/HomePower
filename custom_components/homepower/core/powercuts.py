"""Power cuts the UK's electricity network operators (DNOs) publish (#886). HA-free.

UK only, the six regional operators: not the independent ("micro") DNOs that run the wires of some newer estates, the Isle of
Man, the Channel Islands or Northern Ireland.

Each operator puts its whole list of current cuts, planned and not, on its own public address: that list is read as it is
and the home's postcode is looked for in it here, so the postcode is never sent. Every list is turned into the same rows:

    ref, planned, state ("fault" | "planned" | "on_way" | "on_site"), where, reported / start / fix (UTC, ISO), customers,
    message, postcodes (whole ones, "EH142BN"), areas (the outward codes of all of them, "EH14"),
    sectors (those with their next digit too, "EH14 2") and at ([latitude, longitude]; None:
    not said, which is every cut of Scottish Power's. Its postcodes say about where: middles, #1430)

A list that is not what the operator usually sends raises ValueError: read as "no cuts" it would say all is well."""
from __future__ import annotations

import csv
import html
import io
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

type Cut = dict[str, Any]

AUTO_S = 3600          # by itself: at most once an hour
MANUAL_S = 60          # the Refresh button: at most once a minute, however the last list was asked for
OLD_S = 2 * AUTO_S + 600      # a list older than this has missed two looks: not to be trusted to say there is no cut
MAX_PAGES = 50
MAX_BYTES = 40_000_000          # a list (or a page of one) longer than this is not read on a small computer
NEAR_SHOWN = 20
MESSAGE_LEN = 600

# what Scottish Power's page is asked with (the same as the Naepower app sends; the others need nothing)
_HEADERS = {"Referrer": "", "User-Agent": "PostmanRuntime/7.37.0", "Accept": "*/*", "Connection": "keep-alive"}


@dataclass(frozen=True)
class Dno:
    name: str
    area: str
    url: str
    site: str                                                        # its power cut page, for people
    headers: dict[str, str] = field(default_factory=dict)
    body: str = ""                                                   # posted, {PAGE} = 1, 2... until a page is empty


DNOS: dict[str, Dno] = {
    "SSEN": Dno("Scottish and Southern Electricity Networks (SSEN)", "north Scotland, central southern England",
                "https://ssen-powertrack-api.opcld.com/gridiview/reporter/info", "https://powertrack.ssen.co.uk/"),
    "SP": Dno("SP Energy Networks", "central and southern Scotland, Merseyside, Cheshire, north and mid Wales",
              "https://powercuts.spenergynetworks.co.uk/webruntime/api/apex/execute?language=en-US&asGuest=true&htmlEncode=false",
              "https://powercuts.spenergynetworks.co.uk/", {**_HEADERS, "Content-Type": "application/json; charset=utf-8"},
              '{"namespace":"","classname":"@udd/01pSr000002yGTp","method":"getImpactData","isContinuation":false,"params":'
              '{"paramsJson":"{\\"postcode\\":\\"\\",\\"pageNumber\\":{PAGE},\\"pageSize\\":200,\\"statuses\\":[]}"},"cacheable":false}'),
    "UKPN": Dno("UK Power Networks", "London, south east and east of England",
                # its open data (CC BY 4.0), made to be read by programs: its website's own list refuses Home Assistant ("Access Denied")
                "https://ukpowernetworks.opendatasoft.com/api/explore/v2.1/catalog/datasets/ukpn-live-faults/exports/json",
                "https://www.ukpowernetworks.co.uk/power-cut"),
    "NG": Dno("National Grid Electricity Distribution", "Midlands, south west England, south Wales",
              "https://connecteddata.nationalgrid.co.uk/dataset/d6672e1e-c684-4cea-bb78-c7e5248b62a2/resource/"
              "292f788f-4339-455b-8cc0-153e14509d4d/download/power_outage_ext.csv", "https://powercuts.nationalgrid.co.uk/"),
    "NPG": Dno("Northern Powergrid", "north east England, Yorkshire, north Lincolnshire",
               "https://power.northernpowergrid.com/Powercut_API/rest/powercuts/getall", "https://www.northernpowergrid.com/power-cuts"),
    "ENW": Dno("Electricity North West", "Manchester, Lancashire, Cumbria",
               "https://www.enwl.co.uk/api/power-outages/search?pageSize=2000&pageNumber=1&includeCurrent=true&includeResolved=false"
               "&includeTodaysPlanned=true&includeFuturePlanned=true&includeCancelledPlanned=false", "https://www.enwl.co.uk/power-cuts/"),
}

DNO_NAMES = {k: f"{d.name}: {d.area}" for k, d in DNOS.items()}        # as Settings lists them

# two of them run two networks far apart: the list of every cut can be kept to one (#1366). Which of the two a cut is in is told by its
# postcodes, one network being in Scotland and the other not (checked with what the operators' own lists say: SSEN's networkId, the
# last letter of Scottish Power's references)
@dataclass(frozen=True)
class Part:
    dno: str
    name: str
    scotland: bool


PARTS: dict[str, Part] = {
    "SHEPD": Part("SSEN", "north Scotland", True),
    "SEPD": Part("SSEN", "central southern England", False),
    "SPD": Part("SP", "central and southern Scotland", True),
    "SPM": Part("SP", "Merseyside, Cheshire, north and mid Wales", False),
}
PART_NAMES = {k: f"{'SSEN' if p.dno == 'SSEN' else DNOS[p.dno].name}: {p.name}" for k, p in PARTS.items()}      # as Settings lists them
# (CA and NE: the few English homes by the border that are on Scottish Power's Scottish network)
_SCOTLAND = frozenset("AB DD DG EH FK G HS IV KA KW KY ML PA PH TD ZE CA NE".split())

# postcodes these operators do not serve: said when one is typed, rather than shown "no power cuts" for ever
ELSEWHERE = {"IM": "the Isle of Man", "BT": "Northern Ireland", "JE": "Jersey", "GY": "Guernsey"}

_FULL = re.compile(r"[A-Z]{1,2}\d[A-Z\d]?\d[A-Z]{2}", re.ASCII)
_OUT = re.compile(r"[A-Z]{1,2}\d[A-Z\d]?", re.ASCII)
_SECTOR = re.compile(r"[A-Z]{1,2}\d[A-Z\d]? \d", re.ASCII)
_OVER = "There was a fault in your area which has now been resolved"


# ---------------------------------------------------------------- postcodes
def postcode(v: Any) -> str:
    """'eh14 2bn' -> 'EH14 2BN'. ValueError for anything but a whole UK postcode."""
    p = re.sub(r"\s", "", str(v or "")).upper()
    if not _FULL.fullmatch(p):
        raise ValueError(f"'{str(v)[:20]}' is not a whole UK postcode (they look like EH14 2BN)")
    if (where := ELSEWHERE.get(p[:2])) is not None:
        raise ValueError(f"power cuts cannot be looked up for {where}: none of the network operators in the list covers it")
    return f"{p[:-3]} {p[-3:]}"


def sector(whole: str) -> str:
    """'EH142BN' or 'EH14 2BN' -> 'EH14 2'."""
    p = whole.replace(" ", "")
    return f"{p[:-3]} {p[-3:-2]}"


def _places(raw: Any) -> tuple[list[str], list[str], list[str]]:
    """An operator's postcodes: (the whole ones, every outward code among them, every sector). Lists hold parts too: 'SY13', 'PE34 3'."""
    whole: set[str] = set()
    areas: set[str] = set()
    sectors: set[str] = set()
    for one in raw.split(",") if isinstance(raw, str) else raw if isinstance(raw, list) else []:
        text = str(one or "").strip().upper()
        p = re.sub(r"\s", "", text)
        if _FULL.fullmatch(p):
            whole.add(p)
            areas.add(p[:-3])
            sectors.add(sector(p))
        elif _OUT.fullmatch(out := (text.split() or [""])[0]):
            areas.add(out)
            if _SECTOR.fullmatch(part := " ".join(text.split())):
                sectors.add(part)
    return sorted(whole), sorted(areas), sorted(sectors)


# ---------------------------------------------------------------- reading the lists
_UK = "Europe/London"
_WRITTEN = ("%d/%m/%Y, %H:%M", "%d/%m/%Y, %I:%M %p")
_WRITTEN_US = ("%m/%d/%Y, %I:%M %p", "%m/%d/%Y, %H:%M")


def _when(v: Any, day_first: bool = False) -> str | None:
    """A time as UTC in ISO form; one with no offset is UK time. None for none (some send the year 1, 1900 or 9999 for that)."""
    text = str(v or "").replace("\u202f", " ").strip()
    at: datetime | None = None
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        # Scottish Power writes unplanned cuts month first and planned ones day first
        for form in (*_WRITTEN, *_WRITTEN_US) if day_first else (*_WRITTEN_US, *_WRITTEN):
            try:
                at = datetime.strptime(text, form)
                break
            except ValueError:
                continue
    if at is None or not 2000 <= at.year < 2100:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=ZoneInfo(_UK))).astimezone(timezone.utc).isoformat(timespec="minutes")


def _text(v: Any) -> str:
    """A message as plain text: tags out, line breaks as spaces, not endless."""
    t = html.unescape(re.sub(r"<[^>]*>", " ", str(v or "")))
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= MESSAGE_LEN:
        return t
    return t[:MESSAGE_LEN - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"      # (never in the middle of a word)


def _count(*vals: Any) -> int | None:
    """The first of the numbers that is above 0 (and a count of people: one too big cannot be saved, #1365)."""
    for v in vals:
        try:
            if 0 < (n := int(float(v))) < 10**9:
                return n
        except (TypeError, ValueError, OverflowError):
            continue
    return None


def in_gb(lat: float, lon: float) -> bool:
    """On a map of Great Britain (roughly)?"""
    return 49.5 <= lat <= 61.5 and -9.0 <= lon <= 2.5


def central(*points: tuple[Any, Any]) -> list[float] | None:
    """The one of a cut's places nearest to the middle of them all (the middle itself may be out at sea); None for none that can be."""
    good = []
    for a, b in points:
        try:
            if in_gb(lat := float(a), lon := float(b)):
                good.append((lat, lon))
        except (TypeError, ValueError, OverflowError):
            continue
    if not good:
        return None
    lat, lon = (sum(p[i] for p in good) / len(good) for i in (0, 1))
    wide = math.cos(math.radians(lat))
    best = min(good, key=lambda p: math.hypot(p[0] - lat, (p[1] - lon) * wide))
    return [round(best[0], 4), round(best[1], 4)]


def _cut(ref: Any, planned: bool, places: Any, state: str = "", where: Any = "", reported: str | None = None, start: str | None = None,
         fix: str | None = None, customers: int | None = None, message: Any = "", at: list[float] | None = None) -> Cut:
    whole, areas, sectors = _places(places)
    return {"ref": str(ref or "")[:60], "planned": planned, "state": state or ("planned" if planned else "fault"), "where": _text(where)[:120],
            "reported": reported, "start": start, "fix": fix, "customers": customers, "message": _text(message), "postcodes": whole, "areas": areas,
            "sectors": sectors, "at": at}


def _decoded(raw: bytes) -> str:
    return raw.decode("utf-8-sig", errors="replace")       # one odd letter in a message must not cost the whole list


def read_json(raw: bytes) -> Any:
    """JSON from a public list. Half of a two-part character (a text cut in the middle of an emoji) becomes "?": Home Assistant can
    neither send one to the panel nor save it (#1365)."""
    text = _decoded(raw)
    doc = json.loads(text)
    return json.loads(json.dumps(doc, ensure_ascii=False).encode(errors="replace")) if re.search(r"\\u[dD][89a-fA-F]", text) else doc


def _no_list(dno: str) -> ValueError:
    return ValueError(f"{DNOS[dno].name} sent something other than its list of power cuts")


def _rows(v: Any) -> list[dict[str, Any]]:
    if not isinstance(v, list):
        raise ValueError("not a list of power cuts")
    return [r for r in v if isinstance(r, dict)]


def _ssen(pages: list[bytes]) -> list[Cut]:
    doc = read_json(pages[0])
    out = []
    for r in _rows(doc.get("Faults") if isinstance(doc, dict) else None):
        if r.get("resolved") is True:
            continue
        planned, at = r.get("type") == "PSI", _when(r.get("loggedAt"))       # (planned work is "logged" at the time it begins)
        out.append(_cut(r.get("reference"), planned, r.get("affectedAreas"), "on_site" if r.get("engineerOnSiteTime") else "", r.get("name"),
                        None if planned else at, at if planned else None, _when(r.get("estimatedRestoration")), _count(r.get("affectedCustomerCount")),
                        r.get("message"), central((r.get("latitude"), r.get("longitude")))))
    return out


def sp_count(page: bytes) -> int:
    """How many cuts one of Scottish Power's pages holds: 0 ends the list."""
    try:
        doc = read_json(page)
        return len(_rows(doc.get("returnValue") if isinstance(doc, dict) else None))
    except ValueError as err:
        raise _no_list("SP") from err


def _sp(pages: list[bytes]) -> list[Cut]:
    out: dict[str, Cut] = {}
    for page in pages:
        for r in _rows(read_json(page).get("returnValue")):
            ref, status, planned = str(r.get("incidentReference") or ""), str(r.get("status") or "").strip().lower(), r.get("isPlanned") is True
            if not ref or ref in out or status in ("restored", "power restored") or _OVER in str(r.get("mainMessage")):
                continue               # (a new cut moves the others along while the pages are read: each once)
            state = "on_site" if r.get("arrivalDate") or status == "in progress" else "on_way" if r.get("dispatchedDate") else ""
            out[ref] = _cut(ref, planned, r.get("postcodeList"), state, str(r.get("ipTown") or "").title(), _when(r.get("createdDate"), planned), None,
                            _when(r.get("estimatedFix"), planned), None, r.get("ivrMessage") or r.get("mainMessage"))
    return list(out.values())


def _ukpn(pages: list[bytes]) -> list[Cut]:
    out = []
    for r in _rows(read_json(pages[0])):
        kind = r.get("powercuttype")
        if kind in ("Multiple", "Restored") or r.get("restoreddatetime"):
            continue                   # ("Multiple" only groups others that are in the list themselves)
        planned = kind == "Planned"
        point = p if isinstance(p := r.get("geopoint"), dict) else {}
        places = ";".join(str(r.get(k) or "") for k in ("fullpostcodedata", "postcodesaffected")).split(";")
        out.append(_cut(r.get("incidentreference"), planned, places, "", "", _when(r.get("creationdatetime")),
                        _when(r.get("planneddate")) if planned else None, _when(r.get("estimatedrestorationdate")),
                        _count(r.get("nocustomeraffected"), r.get("noplannedcustomers")),
                        r.get("plannedincidentreason" if planned else "incidentcategorycustomerfriendlydescription") or r.get("mainmessage"),
                        central((point.get("lat"), point.get("lon")))))
    return out


_NG_STATE = {"ONS": "on_site", "DISP": "on_way", "SENT": "on_way", "ENR": "on_way"}


def _ng(pages: list[bytes]) -> list[Cut]:
    table = csv.DictReader(io.StringIO(_decoded(pages[0])))
    if not {"Incident ID", "Planned", "Postcodes"} <= set(table.fieldnames or []):
        raise ValueError("not a table of power cuts")      # (an empty file too: it is no sign that there are none)
    out = []
    for r in table:
        off = _count(r.get("Confirmed Off"), r.get("Predicted Off"))
        crew = str(r.get("Resource Status") or "").strip()
        if crew == "COMP" and off is None:
            continue                   # the work is done and nobody is off. (Done with some still off: still a cut)
        planned = str(r.get("Planned") or "").strip().lower() == "true"       # (not said: a fault, the one not to play down)
        begun = _when(r.get("Start Time"))
        out.append(_cut(r.get("Incident ID"), planned, r.get("Postcodes"), _NG_STATE.get(crew, ""), r.get("Region"), None if planned else begun,
                        begun if planned else None, _when(r.get("ETR")), off, str(r.get("Category") or "").capitalize().replace("Lv ", "LV ").replace("Hv ", "HV "),
                        central((r.get("Location Latitude"), r.get("Location Longitude")))))
    return out


def _npg(pages: list[bytes]) -> list[Cut]:
    by_ref: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}      # a row for each postcode of a cut
    for r in _rows(read_json(pages[0])):
        by_ref.setdefault(str(r.get("Reference") or r.get("ID") or ""), (r, []))[1].append(r)    # (no reference: each on its own)
    out = []
    for ref, (r, each) in by_ref.items():
        if _OVER in str(r.get("Reason")):
            continue
        planned, stage = "Planned" in str(r.get("NatureOfOutage")), _count(r.get("CustomerStageSequence")) or 0
        state = "" if planned else "on_way" if stage == 3 else "on_site" if 4 <= stage <= 7 else ""
        at = _when(r.get("LoggedTime"))        # planned work is "logged" at the time it begins, which can be still to come
        out.append(_cut(ref, planned, [x.get("Postcode") for x in each], state, r.get("Area"), None if planned else at, at if planned else None, _when(r.get("EstimatedTimeTillResolution")),
                        _count(r.get("TotalConfirmedPowercut"), r.get("TotalPredictedPowercut")),
                        " ".join(str(r[k]) for k in ("Reason", "CustomerStageSequenceMessage") if r.get(k)),
                        central(*((x.get("Lat"), x.get("Lng")) for x in each))))
    return out


def _enw(pages: list[bytes]) -> list[Cut]:
    doc = read_json(pages[0])
    out = []
    for r in _rows(doc.get("Items") if isinstance(doc, dict) else None):
        if _OVER in str(r.get("AdditionalFaultInfo")):
            continue
        planned, status = r.get("faultType") == "Planned Work", r.get("faultStatus")
        point = p if isinstance(p := r.get("outageCentrePoint"), dict) else {}
        state = "on_site" if status == "We're on site" else "on_way" if status == "Team on their way" and not planned else ""
        # planned work is dated, with no hour (sent as midnight): shown as the day
        at = str(r["date"])[:10] if planned and str(r.get("date")).endswith("T00:00:00") else _when(r.get("date"))
        out.append(_cut(r.get("faultNumber"), planned, r.get("AffectedPostcodes"), state, r.get("region"), None if planned else at, at if planned else None,
                        _when(r.get("estimatedTimeOfRestoration")), _count(r.get("consumersOff")), r.get("AdditionalFaultInfo"),
                        central((point.get("lat"), point.get("lng")))))
    return out


_READ: dict[str, Callable[[list[bytes]], list[Cut]]] = {"SSEN": _ssen, "SP": _sp, "UKPN": _ukpn, "NG": _ng, "NPG": _npg, "ENW": _enw}


def parse(dno: str, pages: list[bytes]) -> list[Cut]:
    """The operator's answer (its pages, for Scottish Power) as rows; ValueError when it is not a list of power cuts."""
    try:
        return _READ[dno](pages)
    except (ValueError, RecursionError, csv.Error) as err:      # (bad JSON and bad text are ValueErrors too; nested without end)
        raise _no_list(dno) from err


# ---------------------------------------------------------------- what it means for the home
def in_order(cuts: list[Cut]) -> list[Cut]:
    """The faults first, the newest first; then planned work, the soonest first (with no time given: last)."""
    def at(c: Cut) -> str:
        return str(c["start"] or c["reported"] or "")
    return sorted((c for c in cuts if not c["planned"]), key=at, reverse=True) + sorted((c for c in cuts if c["planned"]), key=lambda c: at(c) or "~")


def part_of(part: str, dno: str) -> str:
    """The part, when it is one of this operator's area, else ""."""
    return part if part in PARTS and PARTS[part].dno == dno else ""


def in_part(cuts: list[Cut], part: str) -> list[Cut]:
    """The cuts in one part of the operator's area ("": all of them). One that says no postcode could be in either: it stays."""
    if part not in PARTS:
        return cuts
    sides = [{re.split(r"\d", a)[0] in _SCOTLAND for a in c["areas"]} for c in cuts]
    return [c for c, s in zip(cuts, sides, strict=True) if not s or PARTS[part].scotland in s]


def match(cuts: list[Cut], home: str) -> tuple[list[Cut], list[Cut]]:
    """(the cuts listed for the postcode, the others in its district), as in_order puts them."""
    p = home.replace(" ", "")
    mine = [c for c in cuts if p in c["postcodes"]]
    near = [c for c in cuts if p not in c["postcodes"] and p[:-3] in c["areas"]]
    return in_order(mine), in_order(near)


def status(mine: list[Cut], near: list[Cut]) -> str:
    if mine:
        return "planned" if all(c["planned"] for c in mine) else "cut"
    return "near" if near else "clear"


def wait_s(last: float | None, now: float, gap: float) -> float:
    """Seconds until the list may be asked for again, `gap` after the last time. A time still to come (the clock was put
    back) holds nothing up."""
    return 0.0 if last is None or last > now else max(0.0, last + gap - now)


def stored(raw: Any) -> dict[str, dict[str, Any]]:
    """What was kept over a restart, {operator: {asked, received, error, cuts}}: anything damaged is left out."""
    out: dict[str, dict[str, Any]] = {}
    keys = {"ref", "planned", "state", "where", "reported", "start", "fix", "customers", "message", "postcodes", "areas"}
    for dno, r in raw.items() if isinstance(raw, dict) else []:
        if dno not in DNOS or not isinstance(r, dict) or not isinstance(r.get("asked"), (int, float)):
            continue
        cuts = r.get("cuts")
        ok = isinstance(r.get("received"), (int, float)) and isinstance(cuts, list) and all(isinstance(c, dict) and keys <= set(c) for c in cuts)
        for c in cuts if ok and isinstance(cuts, list) else []:
            at = c.get("at")                 # (none: kept by a version from before the map)
            c["at"] = at if isinstance(at, list) and len(at) == 2 and all(isinstance(v, (int, float)) for v in at) else None
            c.setdefault("sectors", sorted({sector(str(p)) for p in c["postcodes"]}))
        out[dno] = {"asked": float(r["asked"]), "received": float(r["received"]) if ok else None, "error": str(r.get("error") or ""),
                    "cuts": cuts if ok else []}
    return out
