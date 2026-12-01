"""Named coordinate presets stored in HA config entry options, not in the camera."""
from uuid import uuid4

from .client import validate_position

MAX_PRESETS = 32


def get_presets(entry):
    return [dict(preset) for preset in entry.options.get("presets", [])]


def preset_options(entry, name, x, y, preset_id=None):
    validate_position(x, y)
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 64:
        raise ValueError("Preset name must contain 1 to 64 characters")
    presets = get_presets(entry)
    index = next((i for i, row in enumerate(presets) if row["id"] == preset_id), None)
    if preset_id is not None and index is None:
        raise ValueError("Preset no longer exists")
    if index is None and len(presets) >= MAX_PRESETS:
        raise ValueError("Preset limit reached")
    preset = {"id": preset_id or uuid4().hex, "name": name.strip(), "x": x, "y": y}
    if index is None:
        presets.append(preset)
    else:
        presets[index] = preset
    return {**entry.options, "presets": presets}


def delete_preset_options(entry, preset_id):
    presets = get_presets(entry)
    if not any(row["id"] == preset_id for row in presets):
        raise ValueError("Preset no longer exists")
    return {**entry.options, "presets": [row for row in presets if row["id"] != preset_id]}


async def move_to_preset(coordinator, preset_id):
    if not coordinator.has_ptz:
        raise ValueError("Camera does not support PTZ")
    preset = next((row for row in get_presets(coordinator.entry) if row["id"] == preset_id), None)
    if preset is None:
        raise ValueError("Preset no longer exists")
    await coordinator.client.move_to(preset["x"], preset["y"])
