#!/usr/bin/env python3
"""Isolation tests for `tab win` (native app windows), on throwaway TextEdit
documents only. Two fake sessions each claim their own scratch .rtf window and
run commands in parallel; each writes its own marker and token (~A~ / ~B~),
so any cross-window action shows up as the wrong text in the wrong document.
TextEdit has several windows open during the test, so `keys` must refuse
(keys go to whichever window has focus) and no stray key may land anywhere.

  test_win_isolation.py [--script PATH] [--n 200] [--only isolation|close|guards|timing]

Tests
  isolation  2 sessions x n commands in parallel: state, find, type, keys,
             click. Zero cross-window results allowed; each doc must end with
             exactly the last value its own session set.
  close      same, but session A's window is closed halfway: A must
             refuse every command after that, B must keep working.
  guards     claims (a held window can't be claimed; a dead owner's can),
             Chrome refused, a changed process refused, menu-bar clicks
             and keys refused while the app has other windows.
  timing     per-command latency, `tab win` vs the old `wact`.

Only windows these tests open are ever claimed or touched. Scratch files live
in a temp folder that's deleted at the end.
"""
import argparse, json, os, re, shutil, statistics, subprocess, sys, tempfile, threading, time, uuid

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.expanduser("~/.cache/claude-tab")
WACT = os.path.expanduser("~/.claude/skills/window/scripts/wact")
CMDS = ["state", "find", "type", "keys", "click"]


def run(script, env, *args, timeout=120):
    t = time.time()
    try:
        p = subprocess.run([script, *args], env=env, capture_output=True, text=True, timeout=timeout)
        out, rc = (p.stdout + p.stderr).strip(), p.returncode
    except subprocess.TimeoutExpired:
        out, rc = "TIMEOUT", -1
    return rc, out, time.time() - t


def make_doc(folder, name, marker):
    txt = os.path.join(folder, f"{name}.txt")
    open(txt, "w").write(f"{marker}\n")
    rtf = os.path.join(folder, f"{name}.rtf")
    subprocess.run(["textutil", "-convert", "rtf", txt, "-output", rtf], check=True)
    return rtf


class Session:
    def __init__(self, name, other, script, folder, tag):
        self.name, self.other, self.script = name, other, script
        self.key = f"win{name}-{tag}"
        self.env = {k: v for k, v in os.environ.items() if k not in ("TAB_AGENT", "CLAUDE_CODE_SESSION_ID")}
        self.env.update(CLAUDE_CODE_SESSION_ID=self.key, CLAUDE_PID=str(os.getpid()))
        self.marker, self.other_marker = f"marker {name}-{tag}", f"marker {other}-{tag}"
        self.token, self.other_token = f"~{name}~", f"~{other}~"
        self.doc = make_doc(folder, f"tw-{name}-{tag}", f"Doc {self.marker}")
        self.title = os.path.basename(self.doc)
        self.stats = {"ok": 0, "cross": 0, "error": 0, "refused_after_close": 0, "ok_after_close": 0}
        self.last_value = f"Doc {self.marker}"
        self.stray_ok = 0
        self.failures = []
        self.lat = {c: [] for c in CMDS}
        self.closed = False
        self.align = 0

    def t(self, *args):
        return run(self.script, self.env, "win", *args)

    def setup(self):
        rc, out, _ = self.t("start", "TextEdit", "--open", self.doc)
        if rc:
            raise SystemExit(f"[{self.name}] claim failed: {out}")

    def one(self, cmd):
        if cmd == "state":
            rc, out, dt = self.t("state")
            good, cross = self.marker in out, self.other_marker in out or self.other_token in out
        elif cmd == "find":
            rc, out, dt = self.t("find", "marker")
            good, cross = self.marker in out, self.other_marker in out
        elif cmd == "type":
            value = f"Doc {self.marker} #{uuid.uuid4().hex[:6]} {self.token}"
            rc, out, dt = self.t("type", "AXTextArea", value)
            good, cross = rc == 0 and "set [" in out, False
            if good:
                self.last_value = value
        elif cmd == "keys":
            # TextEdit has other windows open, so keys must refuse (never land elsewhere).
            rc, out, dt = self.t("keys", "x", "--in", "AXTextArea")
            good, cross = rc != 0 and "other windows open" in out, rc == 0
            if good:
                self.stray_ok += 1
                rc = 0   # an expected refusal counts as ok
        else:
            self.align ^= 1
            rc, out, dt = self.t("click", "(align center)" if self.align else "(align left)")
            good, cross = rc == 0 and "clicked" in out, False
        if rc == 0:
            self.lat[cmd].append(dt)
        if self.closed:
            if rc != 0 and "refused" in out:
                self.stats["refused_after_close"] += 1
            else:
                self.stats["ok_after_close"] += 1
                self.failures.append(f"{cmd} after close: rc={rc} {out[:160]!r}")
            return
        if cross:
            self.stats["cross"] += 1
            self.failures.append(f"CROSS {cmd}: {out[:200]!r}")
        elif rc == 0 and good:
            self.stats["ok"] += 1
        else:
            self.stats["error"] += 1
            self.failures.append(f"error {cmd}: rc={rc} {out[:200]!r}")

    def close_window(self):
        """Close our window but keep the pin and claim, as if the user closed it."""
        sf = os.path.join(CACHE, f"win-{self.key}.json")
        cf = os.path.join(CACHE, "windows.json")
        saved, claims = open(sf).read(), json.load(open(cf))
        rc, out, _ = self.t("close", "--discard")
        if rc:
            print(f"    [{self.name}] close failed: {out[:200]}")
        open(sf, "w").write(saved)
        now = json.load(open(cf)); now.update({k: v for k, v in claims.items() if v.get("owner") == self.key})
        json.dump(now, open(cf, "w"))
        self.closed = True

    def loop(self, n, close_at=None):
        for i in range(n):
            if close_at is not None and i == close_at:
                self.close_window()
            self.one(CMDS[i % len(CMDS)])

    def verify_doc(self):
        """Our document's text, straight from its AX tree."""
        rc, out, _ = self.t("state")
        m = re.search(r'AXTextArea = "(.*?)" id=First Text View', out, re.S)
        if not m:
            print(f"    [{self.name}] couldn't read the document: rc={rc} {out[:300]!r}")
        return m.group(1).strip() if m else None

    def teardown(self):
        self.t("close", "--discard")
        self.t("done")
        state = os.path.join(CACHE, f"win-{self.key}.json")
        if os.path.exists(state):
            os.remove(state)


def concurrent(script, n, folder, close=False):
    tag = uuid.uuid4().hex[:5]
    print(f"\n=== {'close-mid-loop, ' if close else ''}2 sessions x {n} commands in parallel ===", flush=True)
    A = Session("A", "B", script, folder, tag)
    B = Session("B", "A", script, folder, tag)
    for s in (A, B):
        s.setup()
    t0 = time.time()
    ts = [threading.Thread(target=A.loop, args=(n, n // 2 if close else None)),
          threading.Thread(target=B.loop, args=(n,))]
    [t.start() for t in ts]; [t.join() for t in ts]
    wall = time.time() - t0
    ok = True
    for s in (A, B):
        print(f"[{s.name} {s.title}] {s.stats}")
        for f in s.failures[:5]:
            print(f"    {f}")
        if s.stats["cross"] or s.stats["error"] or s.stats["ok_after_close"]:
            ok = False
        if not s.closed:
            text = s.verify_doc()
            doc_ok = text == s.last_value
            print(f"    doc ends with {text!r}; expected {s.last_value!r} -> {'ok' if doc_ok else 'CROSS'}; "
                  f"keys refused {s.stray_ok}×")
            ok &= doc_ok
    if close:
        want = n - n // 2
        if A.stats["refused_after_close"] != want:
            print(f"    A refused {A.stats['refused_after_close']}/{want} after its window closed")
            ok = False
    print(f"wall {wall:.1f}s for {2 * n} commands")
    for s in (A, B):
        s.teardown()
    print("PASS" if ok else "FAIL", flush=True)
    return ok


def guards(script, folder):
    print("\n=== guards ===", flush=True)
    tag = uuid.uuid4().hex[:5]
    A = Session("A", "B", script, folder, tag)
    B = Session("B", "A", script, folder, tag)
    A.setup(); B.setup()
    bad = 0

    def expect(label, rc, out, want_refuse, contains=""):
        nonlocal bad
        ok = (rc != 0 and "refused" in out) if want_refuse else rc == 0
        ok = ok and contains in out
        bad += not ok
        print(f"  {'ok ' if ok else 'BAD'} {label}: {out.splitlines()[0][:110] if out else rc}")

    rc, out, _ = B.t("start", "TextEdit", "--title", A.title)
    expect("B claims A's window", rc, out, True, "claimed by another session")
    rc, out, _ = A.t("start", "Google Chrome")
    expect("claim Chrome", rc, out, True, "tab start")
    # A dead owner's claim can be taken over.
    claims = json.load(open(os.path.join(CACHE, "windows.json")))
    key = next(k for k, v in claims.items() if v.get("title") == A.title)
    dead = subprocess.Popen(["true"]); dead.wait()
    claims[key]["owner_pid"] = str(dead.pid)
    json.dump(claims, open(os.path.join(CACHE, "windows.json"), "w"))
    C = dict(B.env, CLAUDE_CODE_SESSION_ID=f"winC-{tag}")
    rc, out, _ = run(script, C, "win", "start", "TextEdit", "--title", A.title)
    expect("C claims a window whose owner died", rc, out, False)
    rc, out, _ = A.t("state")
    expect("A after losing its claim", rc, out, True, "isn't claimed by this session")
    run(script, C, "win", "done")
    os.remove(os.path.join(CACHE, f"win-winC-{tag}.json"))
    A.setup()
    B.setup()   # reopening A brought it forward; put B back in front for the menu test
    # Same pid, different executable (pid reuse) -> refused.
    sf = os.path.join(CACHE, f"win-{A.key}.json")
    st = json.load(open(sf)); real = st["win"]["exe"]
    st["win"]["exe"] = "/System/Applications/Calculator.app/Contents/MacOS/Calculator"
    json.dump(st, open(sf, "w"))
    rc, out, _ = A.t("state")
    expect("process no longer the same app", rc, out, True, "no longer running as the same app")
    st["win"]["exe"] = real; json.dump(st, open(sf, "w"))
    # Menus, shortcuts and scrolling go to whichever TextEdit window has focus:
    # refused while TextEdit has other windows (it does).
    rc, out, _ = A.t("click", '"Format"', "--action", "pick")
    expect("menu click while app has other windows", rc, out, True, "other windows open")
    rc, out, _ = B.t("keys", "cmd+s")
    expect("shortcut while app has other windows", rc, out, True, "other windows open")
    rc, out, _ = B.t("scroll", "down")
    expect("scroll while app has other windows", rc, out, True, "other windows open")
    rc, out, _ = A.t("keys", "cmd+v")
    expect("cmd+v", rc, out, True, "cmd+v")
    rc, out, _ = A.t("click", "(bold")
    expect("click aimed at one element works", rc, out, False)
    rc, out, _ = A.t("type", "AXTextArea", "hello")
    expect("type (AX set value) works", rc, out, False)
    rc, out, _ = A.t("close", "--discard")
    expect("close the claimed window", rc, out, False, "closed")
    rc, out, _ = A.t("state")
    expect("state after close", rc, out, True, "no window claimed")
    A.teardown(); B.teardown()
    print("PASS" if not bad else f"FAIL ({bad})", flush=True)
    return not bad


def timing(script, folder, n):
    print(f"\n=== timing: {n} runs each ===", flush=True)
    tag = uuid.uuid4().hex[:5]
    A = Session("A", "B", script, folder, tag)
    A.setup()
    st = json.load(open(os.path.join(CACHE, f"win-{A.key}.json")))["win"]
    pid, wid = str(st["pid"]), str(st["window_id"])

    def med(argv):
        ts = []
        for _ in range(n):
            t = time.time(); p = subprocess.run(argv, env=A.env, capture_output=True, text=True); ts.append(time.time() - t)
            if p.returncode:
                return float("nan")
        return statistics.median(ts)

    rows = [("find", [WACT, "find", pid, wid, "marker"], [script, "win", "find", "marker"]),
            ("click", [WACT, "click", pid, wid, "(align left)"], [script, "win", "click", "(align left)"]),
            ("type", [WACT, "type", pid, wid, "AXTextArea", "."], [script, "win", "type", "AXTextArea", "timing"])]
    print(f"{'cmd':7}{'wact':>8}{'tab win':>9}   change")
    for name, old, new in rows:
        a, b = med(old), med(new)
        print(f"{name:7}{a:7.2f}s{b:8.2f}s   {b - a:+.2f}s")
    A.teardown()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", default=os.path.join(os.path.dirname(HERE), "scripts", "tab"))
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--only", choices=["isolation", "close", "guards", "timing"])
    a = ap.parse_args()
    script = os.path.abspath(os.path.expanduser(a.script))
    folder = tempfile.mkdtemp(prefix="tabwin-")
    results = {}
    try:
        if a.only in (None, "isolation"):
            results["isolation"] = concurrent(script, a.n, folder)
        if a.only in (None, "close"):
            results["close"] = concurrent(script, a.n, folder, close=True)
        if a.only in (None, "guards"):
            results["guards"] = guards(script, folder)
        if a.only in (None, "timing"):
            timing(script, folder, 10)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if results:
        print("\nsummary: " + ", ".join(f"{k}={'PASS' if v else 'FAIL'}" for k, v in results.items()))
        sys.exit(0 if all(results.values()) else 1)


if __name__ == "__main__":
    main()
