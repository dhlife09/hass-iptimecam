"""Remove the old example YAML camera setup, preserving unrelated text.

Run inside HA's Python environment (PyYAML required). Defaults to preview.
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil

import yaml


def clean(text):
    root = yaml.compose(text, Loader=yaml.BaseLoader)
    ranges = []

    def content_end(node):
        # Collection end marks may point at the next sibling's indented key.
        # Only scalar content defines the final line belonging to this node.
        if isinstance(node, yaml.MappingNode):
            return max((content_end(child) for pair in node.value for child in pair), default=node.start_mark.line + 1)
        if isinstance(node, yaml.SequenceNode):
            return max((content_end(child) for child in node.value), default=node.start_mark.line + 1)
        return node.end_mark.line + bool(node.end_mark.column)

    def remove(key, value):
        ranges.append((key.start_mark.line, content_end(value)))

    for key, value in root.value:
        if key.value in ("rest_command", "input_text"):
            names = ({"iptime_cam_get_token", "iptime_cam_set_pos"} if key.value == "rest_command"
                     else {"iptime_cam_login_url", "iptime_cam_ptz_url", "iptime_cam_session_id"})
            selected = [(k, v) for k, v in value.value if k.value in names]
            if selected and len(selected) == len(value.value):
                remove(key, value)
            else:
                for k, v in selected:
                    remove(k, v)
        elif key.value == "template":
            # Only remove the whole block when it is exactly the legacy six buttons.
            groups = value.value
            if len(groups) != 1 or len(groups[0].value) != 1:
                raise ValueError("Mixed template definitions: manual review required")
            kind, buttons = groups[0].value[0]
            ids = [{k.value: v.value for k, v in b.value}.get("unique_id") for b in buttons.value]
            if kind.value != "button" or set(ids) != {f"iptime_cam_preset_{i}" for i in range(1, 7)} or len(ids) != 6:
                raise ValueError("Template block differs from legacy six presets")
            remove(key, value)
        elif key.value == "go2rtc":
            settings = {k.value: v.value for k, v in value.value}
            if settings != {"url": "http://127.0.0.1:1984"}:
                raise ValueError("Unexpected go2rtc configuration: manual review required")
            remove(key, value)
    lines = text.splitlines(keepends=True)
    result = ''.join(line for i, line in enumerate(lines) if not any(a <= i < b for a, b in ranges))
    yaml.compose(result, Loader=yaml.BaseLoader)
    return result, ranges


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    text = args.path.read_text(encoding="utf-8")
    result, ranges = clean(text)
    print("Removal line ranges:", [(a + 1, b) for a, b in ranges])
    if args.apply and result != text:
        backup = args.path.with_name(args.path.name + '.bak-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        shutil.copy2(args.path, backup)
        args.path.write_text(result, encoding="utf-8")
        print("Backup:", backup)
        print("Saved. Run HA configuration check before restarting.")
