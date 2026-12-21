# /tab

Lets Claude Code (or Codex) use **your real Chrome**: your logins, your
profiles, in background tabs that never steal focus. No remote-debugging port,
no "Allow remote debugging?" popup. A small extension talks to a local helper
over Chrome's native messaging.

Works on **macOS, Linux and Windows** with Google Chrome (or Chromium).
Driving native desktop apps (`tab win`) is macOS only.

## Install (about a minute)

```sh
git clone https://github.com/aaditn/tab ~/.agents/skills/tab
python3 ~/.agents/skills/tab/install        # Windows: py %USERPROFILE%\.agents\skills\tab\install
```

The installer does everything it can by itself, then opens `chrome://extensions`
with the folder path on your clipboard. Chrome only lets a person add an
unpacked extension, so you do three clicks:

1. turn on **Developer mode** (top right)
2. click **Load unpacked** and paste the path
3. done: the installer sees the profile connect and prints **Ready**

Use a Chrome profile that is **signed in** to a Google account; /tab addresses
profiles by that email. Repeat the three clicks in any other profile you want.

Running it again is always safe. It changes only what is missing or wrong.

```sh
python3 install check    # report only; exit 0 = ready, 1 = something to fix
```

## Use

In Claude Code, just ask: "use /tab to check my calendar". Or by hand:

```sh
T=~/.agents/skills/tab/scripts/tab
$T profiles                                  # your Chrome profiles and emails
$T start Default https://example.com         # background tab in that profile
$T state                                     # numbered elements on the page
$T click 3 ; $T input "Email" "me@x.com"
$T done                                      # closes what this session opened
```

`$T help` lists every command. `SKILL.md` is what the agent reads.
Tell the agent which profile is for what in `profiles.md` (made from
`profiles.example.md`, kept out of git).

## How it works

```
agent ── scripts/tab ──► local socket ──► native/tab_host.py ──► extension ──► tab
                         (unix socket;        (Chrome starts it;    (chrome.debugger,
                          Windows: localhost    one per profile)      only on tabs it
                          + per-run secret)                           opened or attached)
```

- `scripts/tabplat.py` holds everything that differs per OS.
- The extension id comes from the folder path; the installer also reads the id
  Chrome actually assigned and allows it, so the link can't silently mismatch.
- Helper log: `~/.cache/claude-tab/hosts/host.log`.

## Tests

```sh
python3 tests/test_transport.py   # helper + fake extension, unix and TCP links; any OS
```

## Troubleshooting

| You see | Do |
|---|---|
| `Access to the specified native messaging host is forbidden` | `python3 install` (adds the extension's id) |
| `isn't signed in to a Google account` | sign that Chrome profile in, or use another |
| profile shows "not connected" | `python3 install check`; reload the extension on `chrome://extensions` |
| anything else | `python3 install`, then read `host.log` |
