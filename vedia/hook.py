#!/usr/bin/env python3
"""The entry of Claude Code's hooks. Even when vedia.py is broken, it lets through what repairs vedia/.

A failing hook refuses the tool call, so if vedia.py were the hook itself, breaking it would also refuse
the edits that fix it. Keep this file small and change it rarely.
"""
import io
import json
import sys
import traceback
from pathlib import Path

VEDIA_DIR = Path(__file__).resolve().parent


def targets_only_vedia(payload):
    if payload["tool_name"] not in {"Read", "Edit", "Write"}:
        return False
    path = Path(payload["tool_input"].get("file_path", "")).expanduser()
    path = (path if path.is_absolute() else VEDIA_DIR.parent / path).resolve()
    return VEDIA_DIR in path.parents


def main():
    event = sys.argv[1]
    raw = sys.stdin.read()
    try:
        sys.path.insert(0, str(VEDIA_DIR))
        import vedia
        sys.stdin = io.StringIO(raw)
        return getattr(vedia, "cmd_" + event.replace("-", "_"))()
    except Exception:
        error = traceback.format_exc(limit=-3)
    message = f"vedia/vedia.py is broken. Read the files in vedia/ and fix it. The error:\n{error}"
    if event != "pre-tool":
        print(message)
        return 0
    if targets_only_vedia(json.loads(raw)):
        return 0
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": message + "\nOnly Read, Edit and Write on files in vedia/ are let through",
    }}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
