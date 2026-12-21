"""The MCP server end to end, with a fake extension, on any OS.

MCP client (this test) -> mcp/server.py -> scripts/tab -> native helper -> fake
extension. Checks the handshake, tools/list, and a tab_start / tab_state /
tab_done round trip, all in a throwaway HOME (no real Chrome involved).

  python3 tests/test_mcp.py
"""
import json, os, re, shutil, struct, subprocess, sys, tempfile, threading, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
EMAIL = "test@example.com"


def frame(msg):
    data = json.dumps(msg).encode()
    return struct.pack("<I", len(data)) + data


def unframe(stream):
    raw = stream.read(4)
    if len(raw) < 4:
        return None
    return json.loads(stream.read(struct.unpack("<I", raw)[0]))


def ext_script():
    src = open(os.path.join(ROOT, "extension", "sw.js")).read()
    return re.search(r"const SCRIPT = '([^']+)'", src).group(1)


PAGE = "url: https://example.com/\ntitle: Example Domain\n[0]<a href=https://iana.org/help/example-domains> Learn more"


class FakeExtension:
    """Plays the extension: starts the real helper the way Chrome does and
    answers the calls the CLI makes."""

    def __init__(self, env):
        code = "import sys; sys.path.insert(0, sys.argv[1]); import tabplat; print(tabplat.write_launcher(sys.argv[2]))"
        launcher = subprocess.run([sys.executable, "-c", code, SCRIPTS, os.path.join(ROOT, "native")],
                                  env=env, capture_output=True, text=True, check=True).stdout.strip()
        code = "import sys; sys.path.insert(0, sys.argv[1]); import tabplat; print(tabplat.unpacked_ids(sys.argv[2])[0])"
        eid = subprocess.run([sys.executable, "-c", code, SCRIPTS, os.path.join(ROOT, "extension")],
                             env=env, capture_output=True, text=True, check=True).stdout.strip()
        self.host = subprocess.Popen([launcher, f"chrome-extension://{eid}/"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, env=env)
        self.calls, self.tabs = [], set()
        self.send({"op": "hello", "email": EMAIL, "version": "test"})
        threading.Thread(target=self.loop, daemon=True).start()

    def send(self, msg):
        self.host.stdin.write(frame(msg))
        self.host.stdin.flush()

    def answer(self, op, a):
        if op == "ping":
            return {"script": ext_script(), "version": "test"}
        if op == "open":
            self.tabs.add(7)
            return {"tabId": 7}
        if op == "list":
            return [{"tabId": t} for t in sorted(self.tabs)]
        if op == "close":
            n = len(self.tabs & set(a.get("tabIds", [])))
            self.tabs -= set(a.get("tabIds", []))
            return {"closed": n, "released": 0}
        if op == "frames":
            return []
        if op == "cdp":
            expr = (a.get("params") or {}).get("expression", "")
            value = {"document.readyState": "complete", "location.href": "https://example.com/"}.get(expr.strip(), PAGE)
            return {"result": {"value": value}}
        return {}

    def loop(self):
        while True:
            req = unframe(self.host.stdout)
            if req is None:
                return
            self.calls.append(req["op"])
            self.send({"id": req["id"], "ok": True, "result": self.answer(req["op"], req.get("args") or {})})

    def close(self):
        try:
            self.host.stdin.close()
            self.host.wait(timeout=10)
        except Exception:
            self.host.kill()


class MCP(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="tab-mcp-")
        self.env = dict(os.environ, HOME=self.home, USERPROFILE=self.home, LOCALAPPDATA=os.path.join(self.home, "AppData"),
                        XDG_CONFIG_HOME=os.path.join(self.home, ".config"), TAB_AGENT="", TAB_OWNER_PID="")
        self.env.pop("TAB_AGENT")
        self.env.pop("TAB_OWNER_PID")
        code = "import sys; sys.path.insert(0, sys.argv[1]); import tabplat; print(tabplat.local_state())"
        ls = subprocess.run([sys.executable, "-c", code, SCRIPTS], env=self.env, capture_output=True, text=True,
                            check=True).stdout.strip()
        os.makedirs(os.path.dirname(ls), exist_ok=True)
        with open(ls, "w") as f:
            json.dump({"profile": {"info_cache": {"Default": {"name": "Test", "user_name": EMAIL}}}}, f)
        # never touch the real browser: a dummy executable that doesn't exist
        self.env["TAB_CHROME"] = os.path.join(self.home, "no-chrome")
        self.env["TAB_CHROME_DATA"] = os.path.dirname(ls)
        self.ext = FakeExtension(self.env)
        ready = os.path.join(self.home, ".cache", "claude-tab", "hosts", EMAIL + ".json")
        for _ in range(100):
            if os.path.exists(ready):
                break
            time.sleep(0.1)
        self.assertTrue(os.path.exists(ready), "helper never came up")
        self.server = subprocess.Popen([sys.executable, os.path.join(ROOT, "mcp", "server.py")], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, text=True, env=self.env)
        self.n = 0

    def tearDown(self):
        try:
            self.server.stdin.close()
            self.server.wait(timeout=30)
        except Exception:
            self.server.kill()
        self.ext.close()
        shutil.rmtree(self.home, ignore_errors=True)

    def rpc(self, method, params=None):
        self.n += 1
        self.server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method,
                                            "params": params or {}}) + "\n")
        self.server.stdin.flush()
        msg = json.loads(self.server.stdout.readline())
        self.assertEqual(msg["id"], self.n)
        return msg

    def tool(self, name, **args):
        r = self.rpc("tools/call", {"name": name, "arguments": args})["result"]
        return r["content"][0].get("text", ""), r["isError"]

    def test_handshake_and_list(self):
        r = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "test", "version": "0"}})["result"]
        self.assertEqual(r["serverInfo"]["name"], "tab")
        self.assertIn("tools", r["capabilities"])
        self.server.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        tools = {t["name"]: t for t in self.rpc("tools/list")["result"]["tools"]}
        for name in ("tab_profiles", "tab_start", "tab_state", "tab_click", "tab_input", "tab_look", "tab_done"):
            self.assertIn(name, tools)
            self.assertEqual(tools[name]["inputSchema"]["type"], "object")
        self.assertIn("error", self.rpc("no/such/method"))

    def test_start_state_done(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
        text, err = self.tool("tab_profiles")
        self.assertFalse(err, text)
        self.assertIn(EMAIL, text)
        text, err = self.tool("tab_start", profile="Default", url="https://example.com")
        self.assertFalse(err, text)
        self.assertIn("example.com", text)
        text, err = self.tool("tab_state")
        self.assertFalse(err, text)
        self.assertIn("Example Domain", text)
        self.assertIn("Learn more", text)
        text, err = self.tool("tab_done")
        self.assertFalse(err, text)
        self.assertEqual(self.ext.tabs, set(), "tab_done should close the tab")
        text, err = self.tool("tab_start")          # missing arguments: an error, not a crash
        self.assertTrue(err)

    def test_tabs_closed_when_client_leaves(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
        self.tool("tab_start", profile="Default", url="https://example.com")
        self.assertEqual(self.ext.tabs, {7})
        self.server.stdin.close()
        self.server.wait(timeout=30)
        self.assertEqual(self.ext.tabs, set(), "tabs must not outlive the MCP client")


if __name__ == "__main__":
    unittest.main(verbosity=2)
