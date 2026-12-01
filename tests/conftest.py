"""Pure protocol tests also run without Home Assistant on Windows."""
import importlib.util
from pathlib import Path
import sys
import types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if importlib.util.find_spec("homeassistant") is None:
    package = types.ModuleType("custom_components.iptime_cam")
    package.__path__ = [str(ROOT / "custom_components" / "iptime_cam")]
    sys.modules[package.__name__] = package
