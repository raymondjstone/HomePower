"""An entity renamed in Home Assistant is swapped wherever it is kept (#778)."""
from hp.core.renames import swap


def test_swap_whole_ids_only_at_any_depth():
    was = {"a": "sensor.grid", "b": ["sensor.grid_2", "x sensor.grid", {"c": "calendar.x, sensor.grid,sensor.grid"}], "n": 3, "t": True,
           "d": "sensor.grid.x", "e": "binary_sensor.grid", "f": "my_sensor.grid"}
    kept = repr(was)
    got = swap(was, "sensor.grid", "sensor.mains")
    assert got == {"a": "sensor.mains", "b": ["sensor.grid_2", "x sensor.mains", {"c": "calendar.x, sensor.mains,sensor.mains"}], "n": 3, "t": True,
                   "d": "sensor.grid.x", "e": "binary_sensor.grid", "f": "my_sensor.grid"}
    assert repr(was) == kept
