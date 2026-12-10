"""Battery alarms in plain words (#417): what each alarm a battery reports means, and what to do. HA-free.

The alarms are the ones the batteries' makers document: the Anker SOLIX X1's System Alarm 1-8 bits (anker_x1_map.X1_ALARMS,
from Anker's X1 Modbus protocol, "ALARM INFO"), and the system status "Fault" every Anker SOLIX model reports in register
10000 (Anker's X1 and Solarbank Modbus protocols). The X1's PCS and battery alarm registers (10144, 10266) carry no
published meaning, and EcoFlow publishes no alarm codes for its STREAM batteries, so nothing is guessed for them."""
from __future__ import annotations

FAULT = "fault"          # the status Anker batteries report (drivers/anker.STATUS)

# alarm text (as anker_x1_map.X1_ALARMS words it) -> (what it means, what to do)
HELP: dict[str, tuple[str, str]] = {
    "EEPROM read/write error": (
        "the inverter could not read or write its settings memory",
        "restart it from the Anker app (or switch it off and on); if it comes back, contact Anker support"),
    "flash read/write error": (
        "the inverter could not read or write its program memory",
        "restart it; if it comes back, contact Anker support, it may need a firmware repair"),
    "inverter (DC/AC) communication failure": (
        "the control board lost contact with the inverter that turns battery and solar power into mains power",
        "restart the system; if it stays, check the Anker app for a firmware update and contact Anker support"),
    "battery (BMS) communication failure": (
        "the inverter lost contact with the battery packs' management system, so it cannot charge or discharge them safely",
        "check the cables between the inverter and the battery packs are fully home, then restart the system"),
    "meter 1 communication failure": (
        "the X1 cannot read its first grid meter, so it cannot see what the house imports or exports",
        "check the meter's power and its RS485 or network cable to the X1; HomePower's own grid reading keeps working"),
    "meter 2 communication failure": (
        "the X1 cannot read its second meter (often on another inverter's solar)",
        "check that meter's power and cable to the X1"),
    "incorrect meter communication address": (
        "a meter answers at the wrong address, so the X1 may read the wrong meter or none",
        "set the meter's address as the Anker app's installer settings expect"),
    "grid CT failure": (
        "a current clamp on the grid cable reads nothing sensible",
        "check the clamp is closed around the grid cable and its lead is plugged in; the Anker app can test it"),
    "self-check failure": (
        "the inverter's start-up self-test failed, so it may refuse to connect to the grid",
        "restart it; if the fault returns, contact Anker support with the time it happened"),
    "grid L1 CT connection fault": (
        "the clamp on the grid's L1 phase is connected wrongly (often the wrong way round or on the wrong phase)",
        "turn the clamp round so its arrow points the way the Anker app says, or move it to the L1 cable"),
    "grid L2 CT connection fault": (
        "the clamp on the grid's L2 phase is connected wrongly",
        "check its direction and that it is on the L2 cable"),
    "grid L3 CT connection fault": (
        "the clamp on the grid's L3 phase is connected wrongly",
        "check its direction and that it is on the L3 cable"),
    "Modbus communication timeout": (
        "something talking to the X1 over Modbus (HomePower, or another integration) stopped answering in time",
        "usually passes by itself; if it stays, check that only one integration polls the X1 and that its network link is good"),
    FAULT: (
        "the battery reports its own status as Fault",
        "open the Anker app: it says which part failed. Restarting the battery often clears a passing fault"),
}


def explain(text: str) -> str | None:
    """'What it means. What to do.' for an alarm, or None for one without published meaning."""
    h = HELP.get(text)
    if h is None:
        return None
    return f"This means {h[0]}. What to do: {h[1]}."


def with_help(name: str, text: str, on: bool) -> str:
    """The alert's message: '<battery> reports: <alarm>.', with the explanation when alarm help is on."""
    head = f"{name} reports a fault (its own status)." if text == FAULT else f"{name} reports: {text}."
    more = explain(text) if on else None
    return f"{head} {more}" if more else head
