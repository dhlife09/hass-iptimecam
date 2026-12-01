"""Coordinate preset ownership and persistence operations, without camera slots."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.iptime_cam.presets import delete_preset_options, move_to_preset, preset_options


def test_add_edit_delete_preserves_other_options_and_stable_id():
    entry = SimpleNamespace(options={"unrelated": "retained"})
    options = preset_options(entry, "Window", 173, 22)
    assert entry.options == {"unrelated": "retained"}
    entry.options = options
    preset_id = options["presets"][0]["id"]
    edited = preset_options(entry, "Window corner", 180, 25, preset_id)
    assert edited["presets"] == [{"id": preset_id, "name": "Window corner", "x": 180, "y": 25}]
    assert edited["unrelated"] == "retained"
    entry.options = edited
    assert delete_preset_options(entry, preset_id) == {"unrelated": "retained", "presets": []}
    with pytest.raises(ValueError):
        preset_options(entry, "Missing", 0, 0, "missing")


async def test_move_resolves_only_the_selected_camera_presets():
    first = SimpleNamespace(has_ptz=True, client=SimpleNamespace(move_to=AsyncMock()),
                            entry=SimpleNamespace(options={"presets": [{"id": "one", "name": "Window", "x": 173, "y": 22}]}))
    second = SimpleNamespace(has_ptz=True, client=SimpleNamespace(move_to=AsyncMock()),
                             entry=SimpleNamespace(options={"presets": []}))
    await move_to_preset(first, "one")
    first.client.move_to.assert_awaited_once_with(173, 22)
    with pytest.raises(ValueError):
        await move_to_preset(second, "one")
    second.client.move_to.assert_not_awaited()
    first.has_ptz = False
    with pytest.raises(ValueError):
        await move_to_preset(first, "one")
    assert first.client.move_to.await_count == 1
