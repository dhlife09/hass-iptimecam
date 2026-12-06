import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("yaml")
spec = importlib.util.spec_from_file_location("cleanup", Path(__file__).parents[1] / "tools/remove_legacy_ha_config.py")
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)


def test_preserve_unrelated_text_and_secret_tags():
    prefix = 'rest_command:\n  pc_remote:\n    payload: !secret keep_me\n'
    old = '  iptime_cam_get_token:\n    payload: !secret old_token\n'
    buttons = 'template:\n  - button:\n' + ''.join(f'      - unique_id: iptime_cam_preset_{i}\n        name: preset\n' for i in range(1, 7))
    suffix = 'input_text:\n  unrelated:\n    name: Keep this\n'
    result, _ = cleanup.clean(prefix + old + buttons + suffix)
    assert result == prefix + suffix


def test_refuse_mixed_templates():
    with pytest.raises(ValueError):
        cleanup.clean('template:\n  - sensor:\n      - name: Keep this\n')
