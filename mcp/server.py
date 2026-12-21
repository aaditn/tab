#!/usr/bin/env python3
"""/tab as an MCP server: your real Chrome, in background tabs, for any MCP client
(Claude Code, Claude Desktop, Cursor, Codex...).

Plain stdio JSON-RPC, no dependencies. Every tool runs the `tab` CLI
(../scripts/tab), so behavior and safety checks are identical to the CLI. Each
server process is one session (TAB_AGENT=mcp-<id>): its tabs are its own, and
they are closed when the client disconnects.

  claude mcp add tab -- python3 /path/to/tab/mcp/server.py
"""
import atexit, base64, json, os, signal, subprocess, sys, tempfile, uuid

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
TAB = os.path.join(ROOT, "scripts", "tab")
SESSION = os.environ.get("TAB_AGENT") or f"mcp-{uuid.uuid4().hex[:12]}"
TIMEOUT = int(os.environ.get("TAB_MCP_TIMEOUT", "180"))
VERSION = "1.0.0"


def S(**props):
    """JSON schema for an object; keys ending in '?' are optional."""
    req = [k for k in props if not k.endswith("?")]
    return {"type": "object", "properties": {k.rstrip("?"): v for k, v in props.items()}, "required": req,
            "additionalProperties": False}


STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}
LABEL = {"type": "string", "description": "text the element must contain (from tab_state); guards against stale indexes"}
INDEX = {"type": "integer", "description": "element number [i] from tab_state; omit to match by label alone"}
CONFIRMED = {"type": "boolean", "description": "only after the user approved this exact send/submit/pay/delete"}


def ix(a, *rest):
    """Positional form shared by click/input/select/upload/hover: [i] then label-dependent order."""
    return [str(a["index"])] if a.get("index") is not None else []


# name: (description, schema, argv builder)
TOOLS = {
    "tab_profiles": ("List Chrome profiles (folder name, display name, signed-in email). Pick one for tab_start.",
                     S(), lambda a: ["profiles"]),
    "tab_status": ("Which Chrome profiles are connected to /tab right now.", S(), lambda a: ["status"]),
    "tab_start": ("Open a URL in a background tab of a Chrome profile (the user's logins; never steals focus). "
                  "Starts Chrome or the profile if needed. Call tab_done when finished.",
                  S(profile={"type": "string", "description": "profile folder from tab_profiles, e.g. Default"},
                    url=STR),
                  lambda a: ["start", a["profile"], a["url"]]),
    "tab_list": ("Web tabs already open in connected profiles (the user's too), to attach to.",
                 S(**{"text?": STR, "profile?": STR}),
                 lambda a: ["list"] + ([a["text"]] if a.get("text") else [])
                 + (["--profile", a["profile"]] if a.get("profile") else [])),
    "tab_attach": ("Act in a tab the user already has open (by id or by text matching one tab). "
                   "tab_done hands it back open, never closes it.",
                   S(tab=STR, **{"profile?": STR}),
                   lambda a: ["attach", a["tab"]] + (["--profile", a["profile"]] if a.get("profile") else [])),
    "tab_tabs": ("This session's tabs.", S(), lambda a: ["tabs"]),
    "tab_switch": ("Act in another of this session's tabs.", S(tab_id=INT), lambda a: ["switch", str(a["tab_id"])]),
    "tab_state": ("Current tab: url, title and numbered interactive elements [i] (iframes included). "
                  "Use the numbers and labels with tab_click / tab_input.", S(), lambda a: ["state"]),
    "tab_find": ("Lines of tab_state that contain some text.", S(text=STR), lambda a: ["find", a["text"]]),
    "tab_text": ("Visible text of the page (default 4000 chars); `near` returns lines around each hit.",
                 S(**{"near?": STR, "selector?": {"type": "string", "description": "CSS: only these elements"},
                      "max_chars?": INT}),
                 lambda a: ["text"] + (["near", a["near"]] if a.get("near") else [])
                 + (["--in", a["selector"]] if a.get("selector") else [])
                 + (["--max", str(a["max_chars"])] if a.get("max_chars") else [])),
    "tab_wait": ("Wait until any of the texts appears (use | between alternatives).",
                 S(text=STR, **{"timeout_s?": INT}),
                 lambda a: ["wait", a["text"]] + (["--timeout", str(a["timeout_s"])] if a.get("timeout_s") else [])),
    "tab_click": ("Click an element. Prints what changed on the page. Send-like buttons need confirmed=true "
                  "after the user approved that exact action.",
                  S(label=LABEL, **{"index?": INDEX, "confirmed?": CONFIRMED,
                                    "expect?": {"type": "string", "description": "TEXT=N that must hold before a confirmed click"}}),
                  lambda a: ["click"] + ix(a) + [a["label"]] + (["--confirmed"] if a.get("confirmed") else [])
                  + (["--expect", a["expect"]] if a.get("expect") else [])),
    "tab_input": ("Replace a field's contents with text (newlines press Enter).",
                  S(label=LABEL, text=STR, **{"index?": INDEX}),
                  lambda a: ["input", str(a["index"]), a["text"], a["label"]] if a.get("index") is not None
                  else ["input", a["label"], a["text"]]),
    "tab_select": ("Choose an option (by text or value) in a <select>.",
                   S(label=LABEL, option=STR, **{"index?": INDEX}),
                   lambda a: ["select", str(a["index"]), a["option"], a["label"]] if a.get("index") is not None
                   else ["select", a["label"], a["option"]]),
    "tab_upload": ("Put a local file into an <input type=file>.",
                   S(label=LABEL, path=STR, **{"index?": INDEX}),
                   lambda a: ["upload", str(a["index"]), a["path"], a["label"]] if a.get("index") is not None
                   else ["upload", a["label"], a["path"]]),
    "tab_hover": ("Hover an element.", S(label=LABEL, **{"index?": INDEX}),
                  lambda a: ["hover"] + ix(a) + [a["label"]]),
    "tab_type": ("Type text into the focused element.", S(text=STR), lambda a: ["type", a["text"]]),
    "tab_keys": ("Press a key: Enter, Tab, Escape, Backspace, ArrowDown, cmd+a, ...", S(key=STR),
                 lambda a: ["keys", a["key"]]),
    "tab_scroll": ("Scroll the page.", S(direction={"type": "string", "enum": ["up", "down"]}, **{"pixels?": INT}),
                   lambda a: ["scroll", a["direction"]] + ([str(a["pixels"])] if a.get("pixels") else [])),
    "tab_go": ("Navigate the current tab to a URL.", S(url=STR, **{"confirmed?": CONFIRMED}),
               lambda a: ["go", a["url"]] + (["--confirmed"] if a.get("confirmed") else [])),
    "tab_dialog": ("Answer an alert/confirm/prompt the page opened.",
                   S(action={"type": "string", "enum": ["accept", "dismiss"]}, **{"text?": STR}),
                   lambda a: ["dialog", a["action"]] + ([a["text"]] if a.get("text") else [])),
    "tab_look": ("Screenshot of the current tab (PNG). Prefer tab_state/tab_text; use this when layout matters.",
                 S(), None),
    "tab_done": ("Close this session's tabs (attached tabs are handed back open). keep=true leaves the current "
                 "tab open for the user.", S(**{"keep?": BOOL}),
                 lambda a: ["done"] + (["--keep"] if a.get("keep") else [])),
}


def run(argv):
    env = dict(os.environ, TAB_AGENT=SESSION)
    try:
        p = subprocess.run([sys.executable, TAB, *argv], capture_output=True, text=True, timeout=TIMEOUT, env=env,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return f"timed out after {TIMEOUT}s", True
    out = (p.stdout + (("\n" + p.stderr) if p.stderr.strip() else "")).strip()
    return out or ("ok" if p.returncode == 0 else f"failed (exit {p.returncode})"), p.returncode != 0


def call_tool(name, args):
    if name not in TOOLS:
        return [{"type": "text", "text": f"unknown tool {name}"}], True
    if name == "tab_look":
        path = os.path.join(tempfile.gettempdir(), f"tab-{SESSION}.png")
        text, err = run(["look", path])
        if err or not os.path.exists(path):
            return [{"type": "text", "text": text}], True
        data = base64.b64encode(open(path, "rb").read()).decode()
        os.remove(path)
        return [{"type": "image", "data": data, "mimeType": "image/png"}], False
    try:
        argv = TOOLS[name][2](args or {})
    except KeyError as e:
        return [{"type": "text", "text": f"missing argument {e}"}], True
    text, err = run(argv)
    return [{"type": "text", "text": text}], err


opened = False


def cleanup(*_):
    global opened
    if opened:
        opened = False
        run(["done"])
    if _:
        sys.exit(0)


atexit.register(cleanup)
for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None)):
    if sig:
        signal.signal(sig, cleanup)


def reply(rid, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": rid}
    msg["error" if error else "result"] = error or result
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def handle(msg):
    global opened
    method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if rid is None:
        return                                   # a notification
    if method == "initialize":
        reply(rid, {"protocolVersion": params.get("protocolVersion") or "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "tab", "version": VERSION},
                    "instructions": "Drive the user's real Chrome in background tabs. Start with tab_profiles, "
                                    "open with tab_start, read with tab_state, act by [i] and label, and call "
                                    "tab_done when finished. Never click send/submit/pay without the user's yes."})
    elif method == "ping":
        reply(rid, {})
    elif method == "tools/list":
        reply(rid, {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (d, s, _) in TOOLS.items()]})
    elif method == "tools/call":
        name = params.get("name")
        if name in ("tab_start", "tab_attach"):
            opened = True
        content, err = call_tool(name, params.get("arguments"))
        if name == "tab_done":
            opened = False
        reply(rid, {"content": content, "isError": err})
    else:
        reply(rid, error={"code": -32601, "message": f"method not found: {method}"})


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply(None, error={"code": -32700, "message": "parse error"})
            continue
        for m in msg if isinstance(msg, list) else [msg]:
            try:
                handle(m)
            except Exception as e:  # never die on one bad request
                reply(m.get("id"), error={"code": -32603, "message": str(e)})


if __name__ == "__main__":
    main()
