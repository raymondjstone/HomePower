// The changes since the last main release, for the Help tab. Written by tools/changes.py: do not edit by hand.
export default { since: "0.3.40", items: [
  [1229, "A goal or schedule with a damaged list of batteries or weekdays stops the whole live view", "fixed"],
  [1228, "Tariff comparison: a cheap period starting between 01:00 and 02:00 reads as nearly all day when the clocks go back", "fixed"],
  [1227, "Cheap hours learnt from the price history can be 21 hours a day on Flux and other tariffs with three rates", "fixed"],
  [1226, "After the system clock is put back, solar curtailing, the solar diverter and heat storage stand still", "fixed"],
  [1225, "After the system clock was wrong for a moment, the battery pack warning is silent until that date comes", "fixed"],
  [1224, "Prices typed in pence beside a price sensor in pounds are read as pounds (and the other way round)", "fixed"],
  [1223, "A voice command with no on or off is taken as off", "fixed"],
  [1222, "Saving, and the live view, work out again what cannot have changed", "new"],
  [1221, "Price lists are read again every cycle and for every live view", "new"],
] };
