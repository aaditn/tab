"""The CLI <-> helper <-> extension link, with a fake extension, on any OS.

Starts the real native helper exactly as Chrome would (through the launcher
./install writes), plays the extension on its stdin/stdout, and sends a request
from the CLI side with tabplat.connect. Runs the unix-socket link, and the
Windows link (TCP + secret) via TAB_TCP=1, in a throwaway HOME.

  python3 tests/test_transport.py
"""
import json, os, shutil, struct, subprocess, sys, tempfile, threading, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def frame(msg):
    data = json.dumps(msg).encode()
    return struct.pack("<I", len(data)) + data


def unframe(stream):
    raw = stream.read(4)
    if len(raw) < 4:
        return None
    return json.loads(stream.read(struct.unpack("<I", raw)[0]))


class Transport(unittest.TestCase):
    def roundtrip(self, tcp):
        home = tempfile.mkdtemp(prefix="tab-test-")
        env = dict(os.environ, HOME=home, USERPROFILE=home, TAB_TCP="1" if tcp else "0")
        try:
            sys.path.insert(0, os.path.join(ROOT, "scripts"))
            code = ("import sys; sys.path.insert(0, sys.argv[1]); import tabplat; "
                    "print(tabplat.write_launcher(sys.argv[2]))")
            launcher = subprocess.run([sys.executable, "-c", code, os.path.join(ROOT, "scripts"),
                                       os.path.join(ROOT, "native")],
                                      env=env, capture_output=True, text=True, check=True).stdout.strip()
            host = subprocess.Popen([launcher, "chrome-extension://test/"], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, env=env)
            host.stdin.write(frame({"op": "hello", "email": "test@example.com", "version": "0"}))
            host.stdin.flush()

            def fake_extension():          # answer every request with its own op
                while True:
                    req = unframe(host.stdout)
                    if req is None:
                        return
                    host.stdin.write(frame({"id": req["id"], "ok": True, "result": {"echo": req["op"]}}))
                    host.stdin.flush()
            threading.Thread(target=fake_extension, daemon=True).start()

            sock = os.path.join(home, ".cache", "claude-tab", "hosts", "test@example.com.sock")
            for _ in range(100):
                if os.path.exists(sock) and os.path.getsize(sock) >= 0:
                    break
                time.sleep(0.1)
            code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import tabplat, time\n"
                    "for _ in range(50):\n"
                    "    try: s = tabplat.connect(sys.argv[2], 5); break\n"
                    "    except (OSError, ValueError): time.sleep(0.1)\n"
                    "s.sendall(json.dumps({'id': 'r1', 'op': 'ping', 'args': {}}).encode() + b'\\n')\n"
                    "buf = b''\n"
                    "while not buf.endswith(b'\\n'): buf += s.recv(65536)\n"
                    "print(buf.decode().strip())")
            out = subprocess.run([sys.executable, "-c", code, os.path.join(ROOT, "scripts"), sock],
                                 env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(json.loads(out.stdout or "{}").get("result"), {"echo": "ping"}, out.stderr)

            if tcp:   # a connection without the secret is dropped
                import socket
                port = int(open(sock).read().split()[0])
                bad = socket.create_connection(("127.0.0.1", port), timeout=5)
                bad.sendall(b"wrong\n" + json.dumps({"id": "r2", "op": "ping"}).encode() + b"\n")
                try:
                    got = bad.recv(100)
                except ConnectionResetError:
                    got = b""
                self.assertEqual(got, b"")
            host.stdin.close()
            host.wait(timeout=10)
        finally:
            shutil.rmtree(home, ignore_errors=True)

    @unittest.skipIf(os.name == "nt", "no unix sockets in Python on Windows")
    def test_unix_socket(self):
        self.roundtrip(tcp=False)

    def test_tcp_with_secret(self):
        self.roundtrip(tcp=True)

    def test_extension_id_formula(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import tabplat
        # Chrome's id for an unpacked extension at this path (checked against a real Chrome)
        # Chrome's rule: sha256 of the folder path, first 32 hex digits mapped 0-f -> a-p
        # (checked against real Chrome installs). On Windows a second, UTF-16 form is listed too.
        import hashlib
        path = os.path.realpath(os.path.join(ROOT, "extension"))
        want = "".join(chr(97 + int(c, 16)) for c in hashlib.sha256(path.encode()).hexdigest()[:32])
        ids = tabplat.unpacked_ids(path)
        self.assertEqual(ids[0], want)
        self.assertRegex(ids[0], r"^[a-p]{32}$")

if __name__ == "__main__":
    unittest.main(verbosity=2)
