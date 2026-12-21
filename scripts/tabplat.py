"""Everything that differs between macOS, Linux and Windows, in one place.

The CLI (scripts/tab), the native helper (native/tab_host.py) and ./install
all import this, so a platform fix lands everywhere at once. Anything here that
a platform can't do returns a harmless default (None, 0, False) instead of
raising: /tab works without it, only less polished.
"""
import glob, hashlib, json, os, platform, shutil, socket, subprocess, sys, time

OS = {"Darwin": "mac", "Windows": "windows"}.get(platform.system(), "linux")
HOST_NAME = "com.claude.tab"
# The Chrome Web Store copy's id, once it is listed: always allowed, on every OS.
STORE_ID = ""
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "claude-tab")
HOSTS = os.path.join(CACHE, "hosts")
# Windows has no unix sockets in Python; TAB_TCP=1 forces that same path elsewhere (tests).
TCP = OS == "windows" or os.environ.get("TAB_TCP") == "1"


# ---------- where Chrome lives ----------

def _home(*p):
    return os.path.join(os.path.expanduser("~"), *p)


def _env(name, *p):
    base = os.environ.get(name)
    return os.path.join(base, *p) if base else None


# Each browser: (name, user data dir, executable candidates, native-host target).
# Native-host target: a folder for the manifest file (mac/linux), or a registry
# key (windows). Chrome first: it's what the CLI drives; the rest only get the
# helper registered, so the extension also works there if someone loads it.
def browsers():
    if OS == "mac":
        sup = _home("Library", "Application Support")
        rows = [
            ("Google Chrome", "Google/Chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ("Chromium", "Chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
            ("Brave", "BraveSoftware/Brave-Browser", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            ("Microsoft Edge", "Microsoft Edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ]
        return [(n, os.path.join(sup, d), [x, _home(x.lstrip("/"))], os.path.join(sup, d, "NativeMessagingHosts"))
                for n, d, x in rows]
    if OS == "linux":
        cfg = os.environ.get("XDG_CONFIG_HOME") or _home(".config")
        rows = [
            ("Google Chrome", "google-chrome", ["google-chrome", "google-chrome-stable"]),
            ("Chromium", "chromium", ["chromium", "chromium-browser"]),
            ("Brave", "BraveSoftware/Brave-Browser", ["brave-browser", "brave"]),
            ("Microsoft Edge", "microsoft-edge", ["microsoft-edge", "microsoft-edge-stable"]),
        ]
        return [(n, os.path.join(cfg, d), [shutil.which(x) or "" for x in xs], os.path.join(cfg, d, "NativeMessagingHosts"))
                for n, d, xs in rows]
    rows = [
        ("Google Chrome", ("Google", "Chrome"), r"Google\Chrome\Application\chrome.exe", r"Software\Google\Chrome"),
        ("Chromium", ("Chromium",), r"Chromium\Application\chrome.exe", r"Software\Chromium"),
        ("Brave", ("BraveSoftware", "Brave-Browser"), r"BraveSoftware\Brave-Browser\Application\brave.exe",
         r"Software\BraveSoftware\Brave-Browser"),
        ("Microsoft Edge", ("Microsoft", "Edge"), r"Microsoft\Edge\Application\msedge.exe", r"Software\Microsoft\Edge"),
    ]
    out = []
    for n, d, exe, reg in rows:
        exes = [p for p in (_env("ProgramFiles", exe), _env("ProgramFiles(x86)", exe), _env("LOCALAPPDATA", exe)) if p]
        out.append((n, _env("LOCALAPPDATA", *d, "User Data") or "", exes, reg + r"\NativeMessagingHosts"))
    return out


def chrome():
    """(executable, user data dir) of the browser the CLI drives: Google Chrome,
    else Chromium (common on Linux). Override with TAB_CHROME / TAB_CHROME_DATA."""
    if os.environ.get("TAB_CHROME"):
        return os.environ["TAB_CHROME"], os.environ.get("TAB_CHROME_DATA") or browsers()[0][1]
    for name, data, exes, _ in browsers()[:2]:
        for x in exes:
            if x and os.path.exists(x):
                return x, data
    return None, browsers()[0][1]


def local_state():
    return os.path.join(chrome()[1], "Local State")


# ---------- the link between CLI and helper ----------
# macOS/Linux: a unix socket at <hosts>/<email>.sock, readable only by the user.
# Windows: Python has no unix sockets there, so the helper listens on 127.0.0.1
# on a free port and writes "port secret" into that same .sock file (inside the
# user's own folder); the CLI sends the secret first, and the helper drops any
# connection that doesn't.

def _unix_addr(path):
    """Unix socket paths are capped at ~104 bytes. A longer one (long home
    folder or email) gets a short stand-in in a private temp folder, named by
    a hash of the long path, so both sides find it."""
    if len(path.encode()) < 100:
        return path
    d = os.path.join("/tmp", f"claude-tab-{os.getuid()}")
    os.makedirs(d, mode=0o700, exist_ok=True)
    if os.stat(d).st_uid != os.getuid():
        raise PermissionError(f"{d} belongs to someone else")
    return os.path.join(d, hashlib.sha1(path.encode()).hexdigest()[:16] + ".sock")


def listen(path):
    if not TCP:
        addr = _unix_addr(path)
        if addr != path:
            if os.path.exists(addr):
                os.unlink(addr)
            open(path, "w").close()        # marker, so the CLI can list this profile
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(addr)
        os.chmod(addr, 0o600)
        srv.listen(16)
        return srv, None
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)
    secret = os.urandom(16).hex()
    with open(path, "w") as f:
        f.write(f"{srv.getsockname()[1]} {secret}")
    return srv, secret


def accept_ok(conn, secret):
    """On Windows, read and check the secret line; elsewhere nothing to check."""
    if secret is None:
        return True
    conn.settimeout(5)
    got = b""
    try:
        while not got.endswith(b"\n") and len(got) < 100:
            c = conn.recv(1)
            if not c:
                break
            got += c
    except OSError:
        return False
    conn.settimeout(None)
    return got.strip().decode(errors="replace") == secret


def connect(path, timeout):
    if not TCP:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(_unix_addr(path))
        except OSError:
            s.close()
            raise
        return s
    port, secret = open(path).read().split()
    s = socket.create_connection(("127.0.0.1", int(port)), timeout=timeout)
    s.sendall((secret + "\n").encode())
    return s


# ---------- locks ----------

def lock(f, wait):
    """Exclusive lock on an open file; the OS drops it when the process exits.
    Returns False if wait is False and someone else holds it."""
    if OS != "windows":
        import fcntl
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            return True
        except OSError:
            return False
    import msvcrt
    while True:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            if not wait:
                return False
            time.sleep(0.5)


# ---------- processes ----------

def processes():
    """[(pid, command line)] for every process we can see."""
    try:
        if OS != "windows":
            out = subprocess.run(["ps", "-axww", "-o", "pid=,command="] if OS == "mac"
                                 else ["ps", "-eww", "-o", "pid=,args="],
                                 capture_output=True, text=True, timeout=10).stdout
            rows = [l.strip().split(None, 1) for l in out.splitlines()]
            return [(int(r[0]), r[1]) for r in rows if len(r) == 2]
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-CimInstance Win32_Process | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"],
                             capture_output=True, text=True, timeout=20).stdout
        rows = json.loads(out or "[]")
        return [(r["ProcessId"], r.get("CommandLine") or "") for r in (rows if isinstance(rows, list) else [rows])]
    except Exception:
        return []


def _win_table():
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name | ConvertTo-Json -Compress"],
                         capture_output=True, text=True, timeout=20).stdout
    rows = json.loads(out or "[]")
    rows = rows if isinstance(rows, list) else [rows]
    return {r["ProcessId"]: (r["ParentProcessId"], os.path.splitext(r.get("Name") or "")[0].lower()) for r in rows}


def parent_and_name(pid):
    """(parent pid, short name) of a running process, or None if it's gone."""
    try:
        if OS == "windows":
            return _win_table().get(pid)
        out = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=10).stdout.split(None, 1)
        return (int(out[0]), os.path.basename(out[1].strip())) if len(out) == 2 else None
    except Exception:
        return None


def process_name(pid):
    """Short name of a running process ('' if it's gone)."""
    r = parent_and_name(pid)
    return r[1] if r else ""


def ancestor_named(pid, names, depth=12):
    """Nearest process at or above pid whose name is in names, or None."""
    table = _win_table() if OS == "windows" else None
    for _ in range(depth):
        r = table.get(pid) if table is not None else parent_and_name(pid)
        if not r:
            return None
        if r[1] in names:
            return pid
        pid = r[0]
        if pid <= 1:
            return None
    return None


def is_main_chrome(cmd):
    """The browser's own process: not a renderer/helper, not a throwaway profile."""
    exe = chrome()[0]
    if not exe:
        return False
    norm = cmd.strip('"').lower() if OS == "windows" else cmd
    want = exe.lower() if OS == "windows" else exe
    return norm.startswith(want) and "--type=" not in cmd and "--user-data-dir" not in cmd


def chrome_pids():
    return {pid for pid, cmd in processes() if is_main_chrome(cmd)}


def launch_chrome(*args):
    """Start the browser with args, in the background where the OS allows it."""
    exe = chrome()[0]
    if not exe:
        raise FileNotFoundError("Google Chrome (or Chromium) not found; set TAB_CHROME to its executable")
    if OS == "mac" and not chrome_pids():
        app = exe.split(".app/")[0] + ".app"
        # -g: launch without bringing it forward
        subprocess.run(["open", "-g", "-a", app, "--args", *args], capture_output=True)
        return
    kw = {"creationflags": 0x00000008 | 0x00000200} if OS == "windows" else {"start_new_session": True}
    subprocess.Popen([exe, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)


def quit_chrome_if_no_windows():
    """Quit Chrome only if it has no window open. macOS only: elsewhere there is
    no safe way to count its windows, so Chrome is left running."""
    if OS != "mac":
        return False
    n = subprocess.run(["osascript", "-e", 'tell application "Google Chrome" to count windows'],
                       capture_output=True, text=True).stdout.strip()
    if n != "0":
        return False
    subprocess.run(["osascript", "-e", 'tell application "Google Chrome" to quit'], capture_output=True)
    return True


# ---------- focus (macOS only; elsewhere these do nothing) ----------

def front_pid():
    if OS != "mac":
        return None
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    info = subprocess.run(["lsappinfo", "info", "-only", "pid", asn], capture_output=True, text=True).stdout
    import re
    m = re.search(r"=(\d+)", info)
    return int(m.group(1)) if m else None


def activate(pid):
    if OS == "mac" and pid:
        subprocess.run(["osascript", "-l", "JavaScript", "-e",
                        f"ObjC.import('AppKit'); $.NSRunningApplication.runningApplicationWithProcessIdentifier({pid}).activateWithOptions(2)"],
                       capture_output=True)


def seconds_since_user_acted(events):
    if OS != "mac":
        return 0.0
    try:
        import ctypes
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        f = cg.CGEventSourceSecondsSinceLastEventType
        f.restype, f.argtypes = ctypes.c_double, [ctypes.c_int, ctypes.c_uint32]
        return min(f(1, t) for t in events)
    except Exception:
        return 0.0


# ---------- the extension's id ----------

def unpacked_ids(folder):
    """Ids Chrome may give an unpacked extension in this folder: sha256 of its
    path, hex digits as a-p. Windows hashes the path as UTF-16; both are listed."""
    folder = os.path.realpath(folder)
    encs = [folder.encode()] + ([folder.encode("utf-16-le")] if OS == "windows" else [])
    return [''.join(chr(97 + int(c, 16)) for c in hashlib.sha256(b).hexdigest()[:32]) for b in encs]


def loaded_ids(folder):
    """Ids Chrome actually gave this folder, read from every profile's
    preferences: the source of truth once someone has loaded it."""
    want = os.path.normcase(os.path.realpath(folder))
    ids = set()
    for _, data, _, _ in browsers():
        for prefs in glob.glob(os.path.join(glob.escape(data), "*", "*Preferences")):
            try:
                exts = json.load(open(prefs, encoding="utf-8")).get("extensions", {}).get("settings", {})
            except Exception:
                continue
            for eid, s in exts.items():
                p = s.get("path") if isinstance(s, dict) else None
                if p and os.path.normcase(os.path.realpath(p)) == want:
                    ids.add(eid)
    return ids


# ---------- registering the helper with the browser ----------

def host_manifest(launcher, ids):
    return {"name": HOST_NAME, "description": "Claude Agent Tabs relay", "path": launcher, "type": "stdio",
            "allowed_origins": sorted(f"chrome-extension://{i}/" for i in ids)}


def registered_ids(target):
    """Ids a browser's registration allows now, and the launcher it points at."""
    path = _manifest_path(target)
    try:
        m = json.load(open(path))
    except Exception:
        return set(), None
    return {o.split("//")[1].strip("/") for o in m.get("allowed_origins", [])}, m.get("path")


def _manifest_path(target):
    if OS != "windows":
        return os.path.join(target, HOST_NAME + ".json")
    return os.path.join(CACHE, "native-host", target.replace("\\", "_") + ".json")


def register(target, launcher, ids):
    """Write the manifest; on Windows also point the registry key at it."""
    path = _manifest_path(target)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(host_manifest(launcher, ids), f, indent=2)
    if OS == "windows":
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, target + "\\" + HOST_NAME) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, path)


def write_launcher(native_dir):
    """A tiny launcher that runs the helper with THIS Python. Browsers start the
    helper with a bare environment, so `python3` on PATH can't be relied on."""
    host = os.path.join(native_dir, "tab_host.py")
    if OS == "windows":
        path = os.path.join(native_dir, "run-host.bat")
        body = f'@echo off\r\n"{sys.executable}" -u "{host}" %*\r\n'
    else:
        path = os.path.join(native_dir, "run-host")
        body = f'#!/bin/sh\nexec "{sys.executable}" -u "{host}" "$@"\n'
    if not os.path.exists(path) or open(path).read() != body:
        with open(path, "w", newline="") as f:
            f.write(body)
    if OS != "windows":
        os.chmod(path, 0o755)
    return path


def copy_to_clipboard(text):
    for cmd in (["pbcopy"], ["clip"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode("utf-16-le" if cmd[0] == "clip" else "utf-8"), timeout=5)
                return True
            except Exception:
                pass
    return False
