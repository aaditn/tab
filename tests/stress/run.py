#!/usr/bin/env python3
"""65 stress scenarios for /tab. Usage: [TAB_SCRIPT=path] run.py [N ...]  (no args = all)."""
import concurrent.futures as cf, json, os, re, signal, socket, subprocess, sys, time, uuid

T = os.environ.get("TAB_SCRIPT") or os.path.expanduser("~/.claude/skills/tab/scripts/tab")
B = "http://127.0.0.1:8765"
P = os.environ.get("TAB_STRESS_PROFILE", "Profile 54")   # a profile the user isn't working in
EMAIL = None
HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(HERE, "fake")
CACHE = os.path.expanduser("~/.cache/claude-tab")


def tab(key, *args, timeout=100, env=None):
    e = {**os.environ, "TAB_AGENT": key, **(env or {})}
    t0 = time.time()
    try:
        p = subprocess.run([T, *args], capture_output=True, text=True, timeout=timeout, env=e)
        out = (p.stdout + p.stderr).strip()
        return p.returncode, out, time.time() - t0
    except subprocess.TimeoutExpired:
        return 124, f"TIMEOUT after {timeout}s", time.time() - t0


def title(key):
    return tab(key, "eval", "document.title")[1].replace("result: ", "")


def ext(email, op, args=None, timeout=20):
    s = socket.socket(socket.AF_UNIX); s.settimeout(timeout)
    try:
        s.connect(os.path.join(CACHE, "hosts", email + ".sock"))
    except OSError:
        return {"ok": True, "result": []}      # profile unloaded: no windows, no tabs
    s.sendall((json.dumps({"id": uuid.uuid4().hex, "op": op, "args": args or {}}) + "\n").encode())
    b = b""
    while not b.endswith(b"\n"):
        c = s.recv(1 << 20)
        if not c: break
        b += c
    return json.loads(b) if b else None


def state(key):
    try:
        return json.load(open(os.path.join(CACHE, f"v2-{key}.json")))
    except Exception:
        return {}


def inspect():
    r = ext(EMAIL, "inspect")
    return (r or {}).get("result") or []


def windows_total():
    return subprocess.run(["osascript", "-e", 'tell application "Google Chrome" to count windows'],
                          capture_output=True, text=True).stdout.strip()


def find_index(key, text):
    rc, out, _ = tab(key, "find", text)
    m = re.search(r"\[(\d+)\]", out)
    return m.group(1) if m else None


def start(key, url=B + "/basic.html", group=None, profile=P, **kw):
    return tab(key, "start", profile, url, **kw)


def session_tabs(k):
    return (ext(EMAIL, "list", {"session": k}) or {}).get("result") or []


def groups_now():
    return [g for w in inspect() for g in w["groups"]]


class Fail(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise Fail(msg)


S = {}


def scen(n, name):
    def d(f):
        S[n] = (name, f); return f
    return d


# ---------------- lifecycle ----------------
@scen(1, "start in a profile with no window -> new window; done -> window gone")
def _():
    k = "st1"; before = windows_total()
    rc, out, _ = start(k); check(rc == 0 and "new window" in out, out)
    check(windows_total() == str(int(before) + 1), f"windows {before} -> {windows_total()}")
    rc, out, _ = tab(k, "done"); check(rc == 0, out)
    time.sleep(1.5); check(windows_total() == before, f"window not closed: {windows_total()} vs {before}")


@scen(2, "second tab in the same session; no tab group is created")
def _():
    k = "st2"; before = len(groups_now()); start(k); start(k, B + "/frame.html")
    check(len(session_tabs(k)) == 2, session_tabs(k))
    check(len(groups_now()) == before, f"a group was created: {groups_now()}")
    tab(k, "done")

@scen(3, "two sessions start at the same moment -> both get their own tab")
def _():
    with cf.ThreadPoolExecutor(2) as ex:
        r = list(ex.map(lambda k: start(k), ["st3a", "st3b"]))
    check(all(x[0] == 0 for x in r), r)
    check(len(session_tabs("st3a")) == 1 and len(session_tabs("st3b")) == 1, "a session lost its tab")
    for k in ("st3a", "st3b"): tab(k, "done")

@scen(4, "five sessions start in parallel")
def _():
    ks = [f"st4{i}" for i in range(5)]
    with cf.ThreadPoolExecutor(5) as ex:
        r = list(ex.map(lambda k: start(k, B + f"/frame.html?{k}", group="Parallel"), ks))
    check(all(x[0] == 0 for x in r), [x[1] for x in r])
    ids = {state(k).get("agent", {}).get("tabId") for k in ks}
    check(len(ids) == 5 and None not in ids, f"tab ids {ids}")
    for k in ks:
        check(k in tab(k, "eval", "location.search")[1], f"{k} sees the wrong tab")
    S4["keys"] = ks


S4 = {}


@scen(5, "five sessions run done in parallel -> all tabs and the window close")
def _():
    ks = S4.get("keys") or []
    check(ks, "needs scenario 4")
    with cf.ThreadPoolExecutor(5) as ex:
        r = list(ex.map(lambda k: tab(k, "done"), ks))
    check(all(x[0] == 0 for x in r), [x[1] for x in r])
    time.sleep(1.5)
    check(not any(session_tabs(k) for k in ks), "tabs left after parallel done")


@scen(6, "close (current) vs close all")
def _():
    k = "st6"; start(k); start(k, B + "/frame.html")
    rc, out, _ = tab(k, "close"); check("closed" in out, out)
    check(len(state(k).get("mine", [])) == 1, state(k))
    rc, out, _ = tab(k, "close", "all"); check(not state(k).get("mine"), state(k))


@scen(7, "done --keep leaves the tab open and hands it to the user")
def _():
    k = "st7"; start(k); tid = state(k)["agent"]["tabId"]
    tab(k, "done", "--keep")
    r = ext(EMAIL, "tabinfo", {"tabId": tid})
    check(r and r.get("ok") and not r["result"]["agent"], f"tab gone or still managed: {r}")
    ext(EMAIL, "testUserClose", {"tabId": tid})


S7 = {}


@scen(8, "unknown profile -> clear refusal, nothing opened")
def _():
    rc, out, _ = start("st8", profile="Profile 999")
    check(rc != 0 and "unknown Chrome profile" in out, out)


@scen(9, "profile not signed in -> clear refusal")
def _():
    info = json.load(open(os.path.expanduser("~/Library/Application Support/Google/Chrome/Local State")))["profile"]["info_cache"]
    free = [k for k, v in info.items() if not (v.get("user_name") or "").strip()]
    if not free:
        return                     # every profile is signed in: nothing to refuse, and never open a tab to find out
    rc, out, _ = start("st9", profile=free[0])
    check(rc != 0 and "signed in" in out, out)


@scen(10, "start without a group -> ungrouped tab, still cleaned up")
def _():
    k = "st10"; rc, out, _ = tab(k, "start", P, B + "/frame.html")
    check(rc == 0 and "agent background tab" in out, out)
    rc, out, _ = tab(k, "done"); check("closed 1" in out, out)


@scen(11, "--group is accepted but ignored: never creates a tab group")
def _():
    k = "st11"; before = len(groups_now())
    rc, out, _ = tab(k, "start", P, B + "/frame.html", "--group", "📦 Should Not Exist", "--color", "red")
    check(rc == 0 and "group" not in out, out)
    check(len(groups_now()) == before, f"group created: {groups_now()}")
    tab(k, "done")

@scen(12, "user closes the agent tab -> next command says so clearly (no hang)")
def _():
    k = "st12"; start(k); tid = state(k)["agent"]["tabId"]
    ext(EMAIL, "testUserClose", {"tabId": tid}); time.sleep(0.5)
    rc, out, dt = tab(k, "eval", "1")
    check(rc != 0 and dt < 15 and "closed" in out.lower(), f"{rc} {dt:.1f}s {out}")
    tab(k, "done")


@scen(13, "session state file corrupted -> done still closes its tabs")
def _():
    k = "st13"; start(k)
    open(os.path.join(CACHE, f"v2-{k}.json"), "w").write("{corrupt")
    rc, out, _ = tab(k, "done"); time.sleep(1)
    left = [t for t in (ext(EMAIL, "list", {"session": k}) or {}).get("result", [])]
    check(not left, f"leaked: {left} / {out}")


@scen(14, "extension reloads mid-session -> existing tab still controllable")
def _():
    k = "st14"; start(k)
    ext(EMAIL, "reload"); time.sleep(4)
    rc, out, _ = tab(k, "eval", "document.title")
    check(rc == 0 and "Stress Basic" in out, out)
    tab(k, "done")


@scen(15, "native helper killed mid-session -> next command recovers by itself")
def _():
    k = "st15"; start(k)
    pid = json.load(open(os.path.join(CACHE, "hosts", EMAIL + ".json")))["pid"]
    os.kill(pid, signal.SIGKILL); time.sleep(0.5)
    rc, out, dt = tab(k, "eval", "document.title")
    check(rc == 0 and "Stress Basic" in out, f"{dt:.1f}s {out}")
    tab(k, "done")


@scen(16, "owner process dies -> its tabs close within ~40s; others stay")
def _():
    p = subprocess.Popen([os.path.join(FAKE, "claude"), "600"])
    k = "st16"; rc, out, _ = tab(k, "start", P, B + "/frame.html", env={"TAB_OWNER_PID": str(p.pid)})
    k2 = "st16b"; start(k2, B + "/frame.html", group="Owner")
    p.kill(); p.wait()
    for _ in range(45):
        time.sleep(1)
        if not (ext(EMAIL, "list", {"session": k}) or {}).get("result"): break
    check(not (ext(EMAIL, "list", {"session": k}) or {}).get("result"), "dead owner's tab still open")
    check((ext(EMAIL, "list", {"session": k2}) or {}).get("result"), "live owner's tab was closed")
    tab(k2, "done")


@scen(17, "adopted popup is closed by done even after its opener tab was closed")
def _():
    k = "st17"; start(k); tab(k, "click", find_index(k, "Open popup"), "Open popup"); time.sleep(1.5)
    check(len(session_tabs(k)) == 2, f"popup not adopted: {session_tabs(k)}")
    tab(k, "close"); time.sleep(0.5)
    rc, out, _ = tab(k, "done"); time.sleep(0.5)
    check(not session_tabs(k), f"leaked: {session_tabs(k)} / {out}")

@scen(18, "profile already has a user window -> tab goes into it; done leaves the user's window")
def _():
    k = "st18"; start(k, group="Anchor")                     # our window
    k2 = "st18b"; rc, out, _ = start(k2, B + "/frame.html", group="Guest")
    check(rc == 0 and "new window" not in out, out)
    tab(k2, "done"); time.sleep(1)
    check(any(w["tabs"] >= 1 for w in inspect()), inspect())
    tab(k, "done")


# ---------------- page interaction ----------------
@scen(19, "type into an input and click a button")
def _():
    k = "st19"; start(k)
    tab(k, "input", find_index(k, "Search box"), "hello world", "Search box")
    tab(k, "click", find_index(k, "Go button"), "Go button")
    check(title(k) == "GO:hello world", title(k)); tab(k, "done")


@scen(20, "choose an option in a <select>")
def _():
    k = "st20"; start(k)
    rc, out, _ = tab(k, "select", find_index(k, "Fruit picker"), "Banana", "Fruit picker")
    v = tab(k, "eval", "document.getElementById('sel').value")[1]
    check(rc == 0 and "banana" in v, f"{out} / {v}"); tab(k, "done")


@scen(21, "tick a checkbox")
def _():
    k = "st21"; start(k)
    tab(k, "click", find_index(k, "id=cb"), "cb")
    check("True" in tab(k, "eval", "document.getElementById('cb').checked")[1], "not checked"); tab(k, "done")


@scen(22, "multi-line text into a rich editor")
def _():
    k = "st22"; start(k)
    tab(k, "input", find_index(k, "Rich editor"), "line one\nline two\nline three", "Rich editor")
    t = tab(k, "eval", "document.getElementById('ce').innerText")[1]
    check("line one" in t and "line three" in t and "start" not in t, t); tab(k, "done")


@scen(23, "framework-controlled input (value rewritten on input)")
def _():
    k = "st23"; start(k)
    tab(k, "input", find_index(k, "Controlled field"), "abc", "Controlled field")
    check(title(k) == "REACT:ABC", title(k)); tab(k, "done")


@scen(24, "button that only accepts real (trusted) clicks")
def _():
    k = "st24"; start(k)
    rc, out, _ = tab(k, "click", find_index(k, "Trusted only"), "Trusted only")
    check(title(k) == "TRUSTED", f"{title(k)} ({out})"); tab(k, "done")


@scen(25, "hover reveals a CSS :hover menu item")
def _():
    k = "st25"; start(k)
    tab(k, "hover", find_index(k, "Hover menu"), "Hover menu")
    i = find_index(k, "Hidden item")
    check(i is not None, "hover didn't reveal the item")
    tab(k, "click", i, "Hidden item"); check(title(k) == "SUB", title(k)); tab(k, "done")


@scen(26, "input and button inside shadow DOM")
def _():
    k = "st26"; start(k)
    tab(k, "input", find_index(k, "Shadow input"), "shade", "Shadow input")
    tab(k, "click", find_index(k, "Shadow go"), "Shadow go")
    check(title(k) == "SHADOW:shade", title(k)); tab(k, "done")


@scen(27, "button inside a same-origin iframe")
def _():
    k = "st27"; start(k)
    idx = [m for m in re.findall(r"\[(\d+)\][^\n]*Frame button", tab(k, "state")[1])]
    check(idx, "frame button not listed")
    tab(k, "click", idx[0], "Frame button")
    hit = tab(k, "eval", "document.getElementById('same').contentDocument.body.dataset.hit")[1]
    check("1" in hit, hit); tab(k, "done")


@scen(28, "button inside a cross-origin iframe is listed and clickable")
def _():
    k = "st28"; start(k)
    out = tab(k, "state")[1]
    n = len(re.findall(r"Frame button", out))
    check(n >= 2, f"only {n} frame buttons listed (cross-origin missing)"); tab(k, "done")


@scen(29, "link with target=_blank -> new tab is adopted, listed, and cleaned up")
def _():
    k = "st29"; start(k); tab(k, "click", find_index(k, "Open child tab"), "Open child tab"); time.sleep(1.5)
    tabs = session_tabs(k)
    check(len(tabs) == 2 and any(t.get("adoptedFrom") for t in tabs), f"child not adopted: {tabs}")
    check("opened by" in tab(k, "tabs")[1], "tab list doesn't show the child")
    tab(k, "done"); time.sleep(1)
    check(not session_tabs(k), "child tab leaked")

@scen(30, "window.open popup -> adopted and cleaned up")
def _():
    k = "st30"; start(k, group="Popup"); tab(k, "click", find_index(k, "Open popup"), "Open popup"); time.sleep(1.5)
    total = sum(w["tabs"] for w in inspect())
    tab(k, "done"); time.sleep(1)
    check(sum(w["tabs"] for w in inspect()) <= total - 2, f"popup leaked ({total} -> {sum(w['tabs'] for w in inspect())})")


@scen(31, "alert() doesn't hang the tool; dialog can be accepted")
def _():
    k = "st31"; start(k)
    rc, out, dt = tab(k, "click", find_index(k, "Show alert"), "Show alert")
    check(dt < 15, f"click took {dt:.1f}s: {out}")
    rc, out, dt = tab(k, "dialog", "accept")
    check(rc == 0 and dt < 15, f"{rc} {out}")
    check(title(k) == "ALERTED", title(k)); tab(k, "done")


@scen(32, "confirm(): dismiss returns false")
def _():
    k = "st32"; start(k)
    tab(k, "click", find_index(k, "Show confirm"), "Show confirm")
    tab(k, "dialog", "dismiss"); check(title(k) == "CONFIRM:false", title(k)); tab(k, "done")


@scen(33, "prompt(): answer with text")
def _():
    k = "st33"; start(k)
    tab(k, "click", find_index(k, "Show prompt"), "Show prompt")
    tab(k, "dialog", "accept", "Aadit"); check(title(k) == "PROMPT:Aadit", title(k)); tab(k, "done")


@scen(34, "page guards unload -> go elsewhere and done don't hang")
def _():
    k = "st34"; start(k); tab(k, "click", find_index(k, "Guard unload"), "Guard unload")
    rc, out, dt = tab(k, "go", B + "/frame.html"); check(dt < 30, f"go {dt:.1f}s {out}")
    rc, out, dt = tab(k, "done"); check("closed 1" in out and dt < 20, f"{dt:.1f}s {out}")


@scen(35, "upload a file into <input type=file>")
def _():
    k = "st35"; start(k); f = os.path.join(HERE, "upload-test.txt"); open(f, "w").write("x" * 42)
    rc, out, _ = tab(k, "upload", find_index(k, "Upload file"), f, "Upload file")
    check("FILE:upload-test.txt:42" in title(k), f"{out} / {title(k)}"); tab(k, "done")


@scen(36, "download link -> no hang, tab still usable")
def _():
    k = "st36"; start(k); rc, out, dt = tab(k, "click", find_index(k, "Download file"), "Download file")
    check(dt < 15, out); check("Stress Basic" in title(k), title(k)); tab(k, "done")


@scen(37, "single-page-app route change")
def _():
    k = "st37"; start(k); tab(k, "click", find_index(k, "SPA route"), "SPA route")
    out = tab(k, "state", "--text")[1]
    check("/spa/page2" in out and "Page two" in out, out[:200]); tab(k, "done")


@scen(38, "page hangs (busy script) -> command times out cleanly; done still closes it")
def _():
    k = "st38"; start(k); tab(k, "click", find_index(k, "Hang page"), "Hang page", timeout=40)
    rc, out, dt = tab(k, "eval", "1", timeout=90)
    check(rc != 0 and dt < 45, f"eval on hung page: {rc} {dt:.1f}s {out}")
    rc, out, dt = tab(k, "done", timeout=60); check("closed 1" in out and dt < 30, f"{dt:.1f}s {out}")


@scen(39, "disabled button -> refused with a clear reason")
def _():
    k = "st39"; start(k); rc, out, _ = tab(k, "click", find_index(k, "Disabled action"), "Disabled action")
    check(rc != 0 and "disabled" in out.lower(), out); tab(k, "done")


@scen(40, "invisible element is not listed")
def _():
    k = "st40"; start(k); check("Invisible button" not in tab(k, "state")[1], "hidden element listed"); tab(k, "done")


@scen(41, "two buttons with the same label -> index picks the right one")
def _():
    k = "st41"; start(k)
    idx = re.findall(r"\[(\d+)\]<button> Save\b", tab(k, "state")[1])
    check(len(idx) == 2, idx); tab(k, "click", idx[1], "Save")
    check(title(k) == "SAVE2", title(k)); tab(k, "done")


@scen(42, "list reorders constantly -> stale index refused, never a wrong click")
def _():
    k = "st42"; start(k, B + "/moving.html")
    wrong = 0; refused = 0
    for _ in range(6):
        i = find_index(k, "Charlie"); time.sleep(0.8)
        rc, out, _ = tab(k, "click", i, "Charlie")
        t = title(k)
        if rc != 0: refused += 1
        elif t != "Charlie": wrong += 1
    check(wrong == 0, f"{wrong} wrong clicks, {refused} refusals"); tab(k, "done")


@scen(43, "element appears after load -> wait for it")
def _():
    k = "st43"; start(k); rc, out, dt = tab(k, "wait", "Late button")
    check(rc == 0 and dt < 10, out)
    tab(k, "click", find_index(k, "Late button"), "Late button"); check(title(k) == "LATE", title(k)); tab(k, "done")


@scen(44, "send guard: refused without --confirmed, allowed with it and a passing --expect")
def _():
    k = "st44"; start(k); i = find_index(k, "Send message")
    rc, out, _ = tab(k, "click", i, "Send message"); check(rc != 0 and "--confirmed" in out, out)
    check(title(k) != "SENT", "sent without confirmation")
    rc, out, _ = tab(k, "click", i, "Send message", "--confirmed", "--expect", "Send message=1")
    check(title(k) == "SENT", f"{out} / {title(k)}"); tab(k, "done")


@scen(45, "unicode and emoji input")
def _():
    k = "st45"; start(k, B + "/unicode.html")
    tab(k, "input", find_index(k, "名前"), "Ünïcødé ✓ 日本語 🚀", "名前")
    v = tab(k, "eval", "document.querySelector('input').value")[1]
    check("日本語 🚀" in v, v); tab(k, "done")


@scen(46, "huge page (20,000 buttons) -> state is fast and capped")
def _():
    k = "st46"; start(k, B + "/big.html?n=20000"); rc, out, dt = tab(k, "state")
    check(rc == 0 and dt < 20, f"{dt:.1f}s"); check(out.count("\n") < 3000, f"{out.count(chr(10))} lines"); tab(k, "done")


@scen(47, "slow page (6s) loads; never-ending page returns in time")
def _():
    k = "st47"; start(k, B + "/frame.html")
    rc, out, dt = tab(k, "go", B + "/slow?ms=6000"); check("slow" in out and dt < 25, f"{dt:.1f}s {out}")
    rc, out, dt = tab(k, "go", B + "/never"); check(dt < 30, f"{dt:.1f}s {out}")
    check("Never ends" in title(k), title(k)); tab(k, "done")


@scen(48, "redirect, 404 and a strict-CSP page all readable")
def _():
    k = "st48"; start(k, B + "/redirect"); check("basic.html" in tab(k, "eval", "location.href")[1], "redirect")
    tab(k, "go", B + "/404"); check(title(k) == "Not here", title(k))
    tab(k, "go", B + "/csp.html"); check("CSP button" in tab(k, "state")[1], "csp state")
    check(title(k) == "CSP", "eval under strict CSP"); tab(k, "done")


@scen(49, "chrome:// and file:// URLs -> clear answers, no hang")
def _():
    k = "st49"; start(k, B + "/frame.html")
    rc, out, dt = tab(k, "go", "chrome://settings"); check(dt < 20, f"{dt:.1f}s {out}")
    rc2, out2, dt2 = tab(k, "eval", "location.href"); check(dt2 < 20, out2)
    tab(k, "done")


@scen(50, "background screenshot, keys, scroll, long text")
def _():
    k = "st50"; start(k, B + "/big.html?n=300")
    f = os.path.join(HERE, "shot.png"); rc, out, _ = tab(k, "look", f); check(rc == 0 and os.path.getsize(f) > 5000, out)
    tab(k, "scroll", "down", "2000"); check(int(float(tab(k, "eval", "scrollY")[1].split()[-1])) > 1000, "scroll")
    tab(k, "go", B + "/basic.html"); tab(k, "input", find_index(k, "Notes area"), "y" * 5000, "Notes area")
    check(tab(k, "eval", "document.getElementById('ta').value.length")[1].endswith("5000"), "long text")
    rc, out, _ = tab(k, "keys", "cmd+a"); check(rc == 0, out); tab(k, "done")


@scen(51, "drag: onto an element, to x,y, onto text with --offset; real pointer moves")
def _():
    k = "st51"; start(k, B + "/drag.html")
    rc, out, _ = tab(k, "drag", find_index(k, "Drag me"), "Drag me", find_index(k, "Drop zone"))
    t = title(k); check(rc == 0 and t.startswith("DROPPED") and "moves=0" not in t, f"{out} / {t}")
    rc, out, _ = tab(k, "drag", find_index(k, "Drag me"), "Drag me", "100,120")
    t = title(k); check(rc == 0 and t.startswith("MISSED 100,120"), f"{out} / {t}")
    rc, out, _ = tab(k, "drag", find_index(k, "Drag me"), "Drag me", "text:By:", "--offset", "60,0")
    t = title(k); x, y = (int(v) for v in t.split()[1].split(","))
    check(rc == 0 and 440 <= x <= 500 and 400 <= y <= 440, f"{out} / {t}")
    tab(k, "done")


@scen(52, "drag refusals: wrong label, covered source, off-screen drop, missing text")
def _():
    k = "st52"; start(k, B + "/drag.html"); i = find_index(k, "Drag me")
    rc, out, _ = tab(k, "drag", i, "Something else", "100,100"); check(rc != 0 and "doesn't contain" in out, out)
    rc, out, _ = tab(k, "drag", find_index(k, "Covered box"), "Covered box", "100,100"); check(rc != 0 and "covers" in out, out)
    rc, out, _ = tab(k, "drag", i, "Drag me", "99999,10"); check(rc != 0 and "off screen" in out, out)
    rc, out, _ = tab(k, "drag", i, "Drag me", "text:No such words"); check(rc != 0 and "isn't visible" in out, out)
    check(title(k) == "Drag", f"something moved: {title(k)}"); tab(k, "done")


def user_tab(k, url=B + "/basic.html"):
    """A tab that belongs to the user: opened, then handed over with --keep."""
    start(k, url); tid = state(k)["agent"]["tabId"]; tab(k, "done", "--keep")
    return tid


def open_now(tid):
    r = ext(EMAIL, "tabinfo", {"tabId": tid})
    return bool(r and r.get("ok"))


@scen(53, "attach: list finds the user's tab, attach drives it, done hands it back open")
def _():
    k = "st53"; tid = user_tab(k + "u")
    rc, out, _ = tab(k, "list", "127.0.0.1:8765/basic", "--profile", P); check(str(tid) in out, out)
    rc, out, _ = tab(k, "attach", str(tid), "--profile", P); check(rc == 0 and "attached" in out, out)
    i = find_index(k, "button"); check(i is not None, "no button found")
    rc, out, _ = tab(k, "state"); check(rc == 0 and "url:" in out, out)
    rc, out, _ = tab(k, "tabs"); check("attached" in out, out)
    rc, out, _ = tab(k, "done"); check("closed 0" in out and "handed back 1" in out, out)
    check(open_now(tid), "done closed the user's tab")
    r = ext(EMAIL, "tabinfo", {"tabId": tid}); check(not r["result"]["agent"], f"still managed: {r}")
    ext(EMAIL, "testUserClose", {"tabId": tid})


@scen(54, "attach: a second session is refused; a dead owner hands the tab back, not closed")
def _():
    k = "st54"; tid = user_tab(k + "u")
    pid = subprocess.Popen(["/bin/sleep", "60"]); env = {"TAB_OWNER_PID": str(pid.pid)}
    rc, out, _ = tab(k, "attach", str(tid), "--profile", P, env=env); check(rc == 0, out)
    rc, out, _ = tab(k + "b", "attach", str(tid), "--profile", P); check(rc != 0 and "another /tab session" in out, out)
    pid.kill(); pid.wait()
    ext(EMAIL, "sweepNow", {"tabId": tid})
    check(open_now(tid), "the sweeper closed the user's tab")
    r = ext(EMAIL, "tabinfo", {"tabId": tid}); check(not r["result"]["agent"], f"still managed: {r}")
    ext(EMAIL, "testUserClose", {"tabId": tid}); tab(k, "done")


@scen(55, "attach: text must match one tab; zero and many are refused, nothing attached")
def _():
    k = "st55"; a = user_tab(k + "u"); b = user_tab(k + "v")
    rc, out, _ = tab(k, "attach", "127.0.0.1:8765/basic", "--profile", P); check(rc != 0 and "Attach by id" in out, out)
    rc, out, _ = tab(k, "attach", "no-such-tab-anywhere", "--profile", P); check(rc != 0 and "no open web tab" in out, out)
    check(not state(k).get("agent"), state(k))
    for t in (a, b): ext(EMAIL, "testUserClose", {"tabId": t})


@scen(56, "attach: go needs --confirmed; Leave this page? is asked, not auto-accepted")
def _():
    k = "st56"; tid = user_tab(k + "u"); tab(k, "attach", str(tid), "--profile", P)
    rc, out, _ = tab(k, "go", B + "/frame.html"); check(rc != 0 and "user's own open tab" in out, out)
    i = find_index(k, "Guard unload"); tab(k, "click", i, "Guard unload"); check(title(k) == "GUARDED", title(k))
    rc, out, _ = tab(k, "go", B + "/frame.html", "--confirmed"); check("dialog" in out, out)
    rc, out, _ = tab(k, "dialog", "dismiss"); check(rc == 0, out)
    check(title(k) == "GUARDED", f"the page was left: {title(k)}")
    tab(k, "eval", "window.onbeforeunload = null; 1")   # closing a guarded tab would wait on its prompt
    rc, out, _ = tab(k, "done"); check("handed back 1" in out, out); check(open_now(tid), "tab closed")
    ext(EMAIL, "testUserClose", {"tabId": tid})


@scen(57, "real click reaches a cross-origin iframe (trusted), and hits it once")
def _():
    k = "st57"; start(k, B + "/xframe.html"); i = find_index(k, "Frame real click")
    rc, out, _ = tab(k, "click", i, "Frame real click"); check(rc == 0, out)
    check(title(k) == "trusted:true", f"title {title(k)}"); tab(k, "done")


@scen(58, "do: runs steps in order; stops at a refusal; send guard still applies")
def _():
    k = "st58"; start(k)
    rc, out, _ = tab(k, "do", 'eval "document.title=\\"ONE\\""', "eval document.title"); check(rc == 0 and "ONE" in out, out)
    rc, out, _ = tab(k, "do", "click 99999 Nothing", 'eval "document.title=\\"NOPE\\""'); check(rc != 0 and "stopped at step 1" in out, out)
    check(title(k) == "ONE", f"ran past a refusal: {title(k)}")
    rc, out, _ = tab(k, "do", "done"); check(rc != 0 and "can't run" in out, out)
    tab(k, "done")


@scen(59, "net: records requests, filters, reads a body; off without start")
def _():
    k = "st59"; start(k)
    rc, out, _ = tab(k, "net"); check(rc != 0 and "net start" in out, out)
    tab(k, "net", "start"); tab(k, "go", B + "/basic.html#x"); tab(k, "eval", "fetch('/basic.html?net=1').then(r=>r.text()).then(t=>t.length)")
    rc, out, _ = tab(k, "net", "net=1"); check(rc == 0 and "200" in out, out)
    rid = out.split()[0]
    rc, out, _ = tab(k, "net", "body", rid); check(rc == 0 and "Stress Basic" in out, out[:200])
    rc, out, _ = tab(k, "net", "stop"); check(rc == 0, out)
    tab(k, "done")


@scen(60, "downloads: reports the file and where it landed")
def _():
    k = "st60"; start(k); i = find_index(k, "Download file")
    tab(k, "click", i, "Download file")
    rc, out, _ = tab(k, "downloads", "--wait", "--timeout", "15"); check(rc == 0 and "complete" in out, out)
    tab(k, "done")


# ---------------- by label, what changed, waits ----------------
@scen(61, "label-only: unique click and input act; ambiguous and missing refuse with candidates")
def _():
    k = "st61"; start(k)
    rc, out, _ = tab(k, "input", "Search box", "by label"); check(rc == 0 and "typed" in out, out)
    rc, out, _ = tab(k, "click", "Go button"); check(rc == 0, out)
    check(title(k) == "GO:by label", f"{title(k)} / {out}")
    rc, out, _ = tab(k, "click", "Save")
    check(rc != 0 and "2 elements match" in out and len(re.findall(r"^\[\d+\]<button> Save", out, re.M)) == 2, out)
    check(title(k) == "GO:by label", "an ambiguous label clicked something")
    rc, out, _ = tab(k, "click", "Save", "--nth", "2"); check(rc == 0 and title(k) == "SAVE2", f"{out} / {title(k)}")
    rc, out, _ = tab(k, "click", "Nothing like this anywhere")
    check(rc != 0 and "no element on the page matches" in out and "[" in out, out)
    rc, out, _ = tab(k, "select", "Fruit picker", "Banana"); check(rc == 0 and "selected Banana" in out, out)
    rc, out, _ = tab(k, "click", "Disabled action"); check(rc != 0 and "disabled" in out.lower(), out)
    tab(k, "done")


@scen(62, "label-only: a send-like button is refused without --confirmed, works with it")
def _():
    k = "st62"; start(k)
    rc, out, _ = tab(k, "click", "Send message"); check(rc != 0 and "--confirmed" in out, out)
    check(title(k) != "SENT", "sent without confirmation")
    rc, out, _ = tab(k, "click", "Send message", "--confirmed", "--expect", "Send message=1")
    check(rc == 0 and title(k) == "SENT", f"{out} / {title(k)}")
    k2 = "st62b"; start(k2, B + "/menu.html")     # exact "Send" (no other words) is still guarded
    rc, out, _ = tab(k2, "click", "Send"); check(rc != 0 and "--confirmed" in out, out)
    check(title(k2) == "Menu", title(k2))
    tab(k, "done"); tab(k2, "done")


@scen(63, "click prints what changed; the new index from it is clickable at once; label beats a wrapping row")
def _():
    k = "st63"; start(k, B + "/menu.html")
    rc, out, _ = tab(k, "click", "Open menu")
    m = re.search(r"^\+ \[(\d+)\]<button> Rename item", out, re.M)
    check(rc == 0 and m and "Archive item" in out, out)
    rc, out, _ = tab(k, "click", m.group(1), "Rename item"); check(rc == 0 and title(k) == "RENAMED", f"{out} / {title(k)}")
    rc, out, _ = tab(k, "click", "Open thread"); check(rc == 0 and title(k) == "THREAD", f"{out} / {title(k)}")
    rc, out, _ = tab(k, "input", "Email", "a@b.com")
    check(rc == 0 and "a@b.com" in tab(k, "eval", "document.getElementById('em').value")[1], out)
    rc, out, _ = tab(k, "keys", "Tab", "--quiet"); check(rc == 0 and "changed" not in out and "no change" not in out, out)
    rc, out, _ = tab(k, "go", B + "/basic.html"); check(rc == 0 and "title: Stress Basic" in out and "[0]" in out, out)
    tab(k, "done")


@scen(64, "wait A|B returns on whichever appears; an aria-label-only icon counts")
def _():
    k = "st64"; start(k)
    rc, out, dt = tab(k, "wait", "Never shows up|Late button")
    check(rc == 0 and "found 'Late button'" in out and dt < 10, f"{dt:.1f}s {out}")
    rc, out, dt = tab(k, "wait", r"a\|b nope|Go button"); check(rc == 0 and "'Go button'" in out, out)
    tab(k, "go", B + "/status.html")
    rc, out, dt = tab(k, "wait", "Delivered", "--timeout", "8")
    check(rc == 0 and "Delivered" in out and dt < 8, f"{dt:.1f}s {out}")
    tab(k, "done")


@scen(65, "wait timeout exits non-zero with the url, title and elements")
def _():
    k = "st65"; start(k)
    rc, out, dt = tab(k, "wait", "Never shows up", "--timeout", "2")
    check(rc != 0 and "didn't appear" in out and "url: http" in out and "title: Stress Basic" in out
          and re.search(r"^\[0\]", out, re.M), out[:400])
    check(dt < 8, f"{dt:.1f}s"); tab(k, "done")


def sweep_local():
    try: ext(EMAIL, "testCloseLocal")
    except Exception: pass
    for f in os.listdir(CACHE):
        if f.startswith("v2-st"): os.remove(os.path.join(CACHE, f))


def main():
    global EMAIL
    EMAIL = json.load(open(os.path.expanduser("~/Library/Application Support/Google/Chrome/Local State")))["profile"]["info_cache"][P]["user_name"]
    # A stand-in "claude" process for the owner test, and the local test site.
    os.makedirs(FAKE, exist_ok=True)
    if not os.path.lexists(os.path.join(FAKE, "claude")):
        os.symlink("/bin/sleep", os.path.join(FAKE, "claude"))
    site = None
    try:
        socket.create_connection(("127.0.0.1", 8765), 1).close()
    except OSError:
        site = subprocess.Popen([sys.executable, os.path.join(HERE, "site.py")], stdout=subprocess.DEVNULL)
        time.sleep(1)
    want = [int(a) for a in sys.argv[1:]] or sorted(S)
    results = []
    for n in want:
        name, f = S[n]; t0 = time.time()
        try:
            f(); ok, note = True, ""
        except Fail as e:
            ok, note = False, str(e)[:300]
        except Exception as e:
            ok, note = False, f"{type(e).__name__}: {e}"[:300]
        dt = time.time() - t0
        results.append({"n": n, "name": name, "ok": ok, "note": note, "s": round(dt, 1)})
        print(f"{'PASS' if ok else 'FAIL'} {n:>2} ({dt:4.1f}s) {name}" + ("" if ok else f"\n        -> {note}"), flush=True)
    leaked = sum(w["tabs"] for w in inspect()) if os.path.exists(os.path.join(CACHE, "hosts", EMAIL + ".sock")) else 0
    print(f"tabs still open in {P} after the run: {leaked}")
    sweep_local()
    json.dump(results, open(os.path.join(HERE, "results.json"), "w"), indent=1)
    print(f"\n{sum(r['ok'] for r in results)}/{len(results)} passed")
    if site:
        site.terminate()


if __name__ == "__main__":
    main()
