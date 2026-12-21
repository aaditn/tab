#!/usr/bin/env python3
"""Feed sample shell commands to chrome-guard.py and check allow/deny.

  test_chrome_guard.py [path-to-hook]   (default ~/.claude/hooks/chrome-guard.py)
"""
import json, os, subprocess, sys

HOOK = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else "~/.claude/hooks/chrome-guard.py")
T = "~/.claude/skills/tab/scripts/tab"
KILL = "pk" + "ill -f 'Google Chr" + "ome'"   # split so this file's own text isn't a kill command

CASES = [  # (command, should be denied)
    ("browser-use state", True),
    ("browser-use screenshot /tmp/a.png", True),
    ("browser-use get title", True),
    ("browser-use --headless open https://x.com", True),
    ("browser-use --profile Default state", True),
    ("browser-use --cdp-url ws://127.0.0.1:9/x state", True),
    ("python3 -m browser_use.skill_cli.daemon --session default", True),
    ("python3 -c 'from browser_use import BrowserSession; BrowserSession()'", True),
    (KILL, True),
    ("browser-use --json sessions", False),
    ("browser-use connect", False),
    ("browser-use close", True),   # denied since 2026-09-28: it dropped approved connections
    ("browser-use --session sandbox state", False),
    ("browser-use --session sandbox --headless open about:blank", False),
    (f"{T} state", False),
    (f"TAB_SESSION=sandbox {T} eval 1", False),
    ("ls ~/.cache/claude-tab", False),
]

bad = 0
for c, want in CASES:
    out = subprocess.run(["python3", HOOK], input=json.dumps({"tool_input": {"command": c}}),
                         capture_output=True, text=True).stdout
    denied = '"deny"' in out
    bad += denied != want
    print(f"{'ok ' if denied == want else 'BAD'} {'DENY ' if denied else 'allow'} {c}")
print("PASS" if not bad else f"FAIL ({bad})")
sys.exit(1 if bad else 0)
