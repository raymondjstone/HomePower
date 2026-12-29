import calendar  # noqa: F401 - Python's own, loaded before the integration's folder (with its calendar.py platform) is on the path
import importlib
import pkgutil
import sys
import types
from pathlib import Path

PKG_DIR = Path(__file__).parent.parent / "custom_components" / "homepower"

# Import the HA-free core without triggering the integration's __init__ (needs homeassistant).
sys.path.insert(0, str(PKG_DIR))

# Also expose the package as "hp" (without running its __init__) so modules that use
# package-relative imports (drivers/*) load, sharing the very same core module objects.
hp = types.ModuleType("hp")
hp.__path__ = [str(PKG_DIR)]
sys.modules["hp"] = hp
core = importlib.import_module("core")
sys.modules["hp.core"] = core
for m in pkgutil.iter_modules(core.__path__):
    sys.modules[f"hp.core.{m.name}"] = importlib.import_module(f"core.{m.name}")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_shared_links_left():
    """Modbus connections are shared by address and port (#1006), and a test's server may be given the port of an earlier test's:
    it would go on with what that one left behind."""
    modbus = sys.modules.get("hp.drivers.modbus")
    if modbus is not None:
        modbus._LINKS.clear()
    yield
