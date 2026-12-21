#!/usr/bin/env python3
"""Feed sample tool calls to window-guard.py and check allow/deny.

  test_window_guard.py [path-to-hook]   (default ~/.claude/hooks/window-guard.py)
"""
import json, os, subprocess, sys

HOOK = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else "~/.claude/hooks/window-guard.py")
T = "~/.claude/skills/tab/scripts/tab"
CD = "cua" + "-driver call"
MY_PID = os.getpid()   # a non-messaging process


def bash(c):
    return {"tool_name": "Bash", "tool_input": {"command": c}}


def mcp(tool, args):
    return {"tool_name": f"mcp__cua-driver__{tool}", "tool_input": args}


CASES = [  # (event, should be denied, label)
    (bash(f"{CD} press_key '{{\"pid\":{MY_PID},\"key\":\"x\"}}'"), True, "raw press_key"),
    (bash(f"{CD} hotkey '{{\"pid\":{MY_PID},\"keys\":[\"cmd\",\"s\"]}}'"), True, "raw hotkey"),
    (bash(f"{CD} type_text '{{\"pid\":{MY_PID},\"text\":\"hi\"}}'"), True, "raw type_text"),
    (bash(f"{CD} scroll '{{\"pid\":{MY_PID},\"direction\":\"down\"}}'"), True, "raw scroll"),
    (bash(f"{CD} click '{{\"pid\":{MY_PID},\"window_id\":1,\"element_index\":3}}'"), True, "raw click by index"),
    (mcp("press_key", {"pid": MY_PID, "key": "return"}), True, "MCP press_key"),
    (mcp("hotkey", {"pid": MY_PID, "keys": ["cmd", "v"]}), True, "MCP cmd+v"),
    (bash("open -a TextEdit"), True, "open without -g"),
    # 2026-09-27: /tab is the only way to drive apps, so raw cua-driver is denied outright.
    (bash(f"{CD} get_window_state '{{\"pid\":{MY_PID},\"window_id\":1}}'"), True, "raw snapshot"),
    (bash(f"{CD} list_windows '{{\"pid\":{MY_PID}}}'"), True, "raw list_windows"),
    (bash(f"{CD} click '{{\"pid\":{MY_PID},\"window_id\":1,\"x\":10,\"y\":10}}'"), True, "raw pixel click"),
    (bash("grep -n 'foo\\|osascript' file"), False, "grep mentioning osascript"),
    (bash("osascript -e 'tell application \"System Events\" to keystroke \"a\"'"), True, "AppleScript keystroke"),
    (bash("open https://example.com"), True, "open URL"),
    (bash(f"{T} win click Save"), False, "tab win click"),
    (bash(f"{T} win keys cmd+s"), False, "tab win keys"),
    (bash("~/.claude/skills/window/scripts/start"), False, "daemon start script"),
]

bad = 0
for ev, want, label in CASES:
    out = subprocess.run(["python3", HOOK], input=json.dumps(ev), capture_output=True, text=True).stdout
    denied = '"deny"' in out
    bad += denied != want
    print(f"{'ok ' if denied == want else 'BAD'} {'DENY ' if denied else 'allow'} {label}")
print("PASS" if not bad else f"FAIL ({bad})")
sys.exit(1 if bad else 0)
