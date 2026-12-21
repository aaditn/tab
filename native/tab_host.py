#!/usr/bin/python3
"""Native messaging host for the Claude Agent Tabs extension.

Chrome starts this process when the extension calls
chrome.runtime.connectNative('com.claude.tab') and keeps it alive while the
port is open. It relays JSON between the extension (stdio, Chrome's 4-byte
length framing) and the `tab` CLI (a unix socket, one JSON object per line).
No network socket, no remote debugging port, so Chrome never shows the
"Allow remote debugging?" popup. One host per Chrome profile; the socket is
named after the profile's signed-in email, which the extension sends first.
"""
import json, os, socket, struct, subprocess, sys, threading, time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "scripts"))
import tabplat   # everything that differs between macOS, Linux and Windows

HOSTS = tabplat.HOSTS
os.makedirs(HOSTS, exist_ok=True)
LOG = os.path.join(HOSTS, "host.log")
HERE = os.path.dirname(os.path.realpath(__file__))


PREFERRED = tabplat.unpacked_ids(os.path.join(os.path.dirname(HERE), "extension"))[0]   # this checkout's own copy

out_lock = threading.Lock()
pending = {}            # request id -> socket connection waiting for the reply
pending_lock = threading.Lock()
sock_path = None


def log(*a):
    try:
        with open(LOG, "a") as f:
            f.write(time.strftime("%F %T ") + f"[{os.getpid()}] " + " ".join(map(str, a)) + "\n")
    except OSError:
        pass   # logging must never take the link down


def send_ext(msg):
    data = json.dumps(msg).encode()
    with out_lock:
        sys.stdout.buffer.write(struct.pack("<I", len(data)) + data)
        sys.stdout.buffer.flush()


def read_ext():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return None
    n = struct.unpack("<I", raw)[0]
    return json.loads(sys.stdin.buffer.read(n))


def serve(path):
    if os.path.exists(path):
        # Another host for this profile may be alive (Chrome restarted the
        # extension). The newest connection wins.
        os.unlink(path)
    srv, secret = tabplat.listen(path)
    while True:
        conn, _ = srv.accept()
        if not tabplat.accept_ok(conn, secret):
            conn.close()
            continue
        threading.Thread(target=client, args=(conn,), daemon=True).start()


def client(conn):
    f = conn.makefile("rb")
    try:
        for line in f:
            req = json.loads(line)
            with pending_lock:
                pending[req["id"]] = conn
            send_ext(req)
    except Exception as e:
        log("client error", e)


def check_chrome():
    """Detached `tab quit-if-ours`: survives this host exiting."""
    subprocess.Popen([os.path.join(os.path.dirname(HERE), "scripts", "tab"), "quit-if-ours"],
                     stdout=open(os.path.join(HOSTS, "quit.log"), "a"), stderr=subprocess.STDOUT,
                     start_new_session=True)
    log("check_chrome")


def claim(key, hello):
    """Serve this profile only while holding its lock. A profile can hold two
    copies of the extension (the folder is reachable by two paths, which gives two
    ids). Both connect; the second waits here silently and takes over if the first
    goes away. Without this they raced for one socket (2026-11-01). The OS drops
    the lock when the process exits, so it can't go stale."""
    global sock_path
    # The real path's copy always wins when both are there, so a reload can't move
    # a profile to the other copy, whose records don't know this session's tabs.
    if PREFERRED not in " ".join(sys.argv):
        time.sleep(3)
    lock = open(os.path.join(HOSTS, key + ".lock"), "w")
    if not tabplat.lock(lock, wait=False):
        log("another copy serves", key, "; waiting")
        tabplat.lock(lock, wait=True)
    globals()["held_lock"] = lock
    path = os.path.join(HOSTS, key + ".sock")
    with open(os.path.join(HOSTS, key + ".json"), "w") as f:
        json.dump({"pid": os.getpid(), "email": hello.get("email"), "version": hello.get("version"),
                   "since": time.time()}, f)
    sock_path = path
    serve(path)


def main():
    global sock_path
    log("started")
    while True:
        msg = read_ext()
        if msg is None:
            # Chrome unloads a profile right after its last window closes, often
            # before a "noWindows" message gets through. So run the same check
            # whenever the link ends: it only acts if /tab started this Chrome
            # and no window is open in any profile.
            log("extension disconnected; exiting")
            check_chrome()
            break
        if msg.get("op") == "hello":
            key = "".join(c for c in (msg.get("email") or msg.get("key") or "unknown") if c.isalnum() or c in "@._-")
            threading.Thread(target=claim, args=(key, msg), daemon=True).start()
            log("hello", key, msg.get("version"))
            continue
        if msg.get("op") == "ownerAlive":
            # The extension asks whether a tab's owning Claude process still
            # runs. Alive = that pid exists AND is still `claude` (pids get reused).
            pid = msg.get("pid")
            send_ext({"reply": msg.get("rid"), "alive": tabplat.process_name(pid) in ("claude", "codex")})
            continue
        if msg.get("op") == "noWindows":
            check_chrome()
            continue
        with pending_lock:
            conn = pending.pop(msg.get("id"), None)
        if conn:
            try:
                conn.sendall((json.dumps(msg) + "\n").encode())
            except Exception as e:
                log("reply failed", e)
    if sock_path and os.path.exists(sock_path):
        os.unlink(sock_path)


if __name__ == "__main__":
    main()
