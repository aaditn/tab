# tab

**AI agents work in your real Chrome while you keep using it.**

`tab` gives Claude Code, Codex, Cursor or any MCP client your own Chrome:
your logins, any of your profiles, in **background tabs that never take
focus**. You keep typing, scrolling and switching windows; the agent works
beside you, then closes what it opened.

<!-- demo GIF goes here: docs/demo.gif (see store/record-demo.md) -->

- **Never steals focus.** Agent tabs open in the background and stay there.
  Clicks, typing and drags work in them anyway.
- **Many agents at once.** Each session's tabs are its own, and close when the
  session ends, even if the agent crashes.
- **Every profile at once.** Work, personal, a client's account: the agent
  picks the profile, each with its own logins.
- **No debugging port, no prompt.** A small extension talks to a local helper
  over Chrome native messaging. Nothing listens on the network.
- **Guarded actions.** Send, pay and delete clicks need an explicit
  `confirmed`; every click names the label it expects, so a stale index can't
  hit the wrong button.
- macOS, Linux and Windows. No dependencies beyond Python 3.8+.

## Install

```sh
git clone https://github.com/aaditn/tab ~/.agents/skills/tab
python3 ~/.agents/skills/tab/install
```

Windows: `py %USERPROFILE%\.agents\skills\tab\install`.

The installer sets up everything it can, then opens `chrome://extensions` with
the folder path on your clipboard. Chrome lets only a person add an unpacked
extension, so:

1. turn on **Developer mode** (top right)
2. **Load unpacked**, paste the path
3. the installer sees the profile connect and prints **Ready**, with the
   exact MCP setup line for your machine

Use a Chrome profile that is signed in to a Google account (tab tells profiles
apart by that email). Running the installer again is always safe;
`python3 install check` only reports.

### Connect your agent

| Client | How |
|---|---|
| Claude Code | works as a skill at once (`/tab`); or as MCP: `claude mcp add tab -- python3 ~/.agents/skills/tab/mcp/server.py` |
| Codex | skill at once; or `codex mcp add tab -- python3 ~/.agents/skills/tab/mcp/server.py` |
| Claude Desktop, Cursor, others | add `{"mcpServers": {"tab": {"command": "python3", "args": ["<path>/mcp/server.py"]}}}` |

The installer prints these with full paths filled in.

## Use

Just ask: *"use tab to check my calendar for Friday"*, *"open the invoice in
my work profile and download it"*.

MCP tools: `tab_profiles`, `tab_start`, `tab_state`, `tab_click`,
`tab_input`, `tab_text`, `tab_wait`, `tab_look` (screenshot), `tab_done`, and
more (`tools/list`). The same commands from a shell:

```sh
T=~/.agents/skills/tab/scripts/tab
$T profiles                            # your profiles and their accounts
$T start Default https://example.com   # background tab in that profile
$T state                               # url, title, numbered elements
$T click 3 "Learn more"                # index plus the label it must have
$T done                                # close what this session opened
```

`$T help` lists everything; `SKILL.md` is what agents read.

## How it compares

How each tool reaches a logged-in browser, from each project's own docs
(December 2026):

| | Your everyday logged-in Chrome | How it connects |
|---|---|---|
| **tab** | yes, any number of profiles at once | extension + native messaging; no port, no prompt |
| [Playwright MCP](https://playwright.dev/mcp/configuration/browser-extension) | with `--extension` (default mode launches its own browser) | extension with the debugger permission; you pick which tabs it may use |
| [Chrome DevTools MCP](https://developer.chrome.com/blog/chrome-devtools-mcp-debug-your-browser-session) | not with a debugging port (Chrome requires a separate data folder); `--autoConnect` on Chrome 144+ asks permission in a dialog | remote debugging protocol |
| [Browser MCP](https://github.com/browsermcp/mcp) | yes | extension over a WebSocket; drives one connected tab |

## How it works

```
agent ─► mcp/server.py or scripts/tab ─► local socket ─► native/tab_host.py ─► extension ─► tab
                                         (Windows: localhost   (Chrome starts it;   (chrome.debugger,
                                          + per-run secret)     one per profile)     only its own tabs
                                                                                     or ones you attach)
```

- `scripts/tabplat.py` holds everything that differs per OS.
- The extension never acts on its own and sends nothing anywhere.
- Helper log: `~/.cache/claude-tab/hosts/host.log`.

## Tests

```sh
python3 tests/test_transport.py   # helper + fake extension: unix socket and Windows-style links
python3 tests/test_mcp.py         # MCP server end to end against a fake extension
```

Both run on any OS in about ten seconds and never touch your real Chrome.

## Troubleshooting

| You see | Do |
|---|---|
| `Access to the specified native messaging host is forbidden` | `python3 install` (allows the extension's id) |
| `isn't signed in to a Google account` | sign that Chrome profile in, or pick another |
| a profile shows "not connected" | `python3 install check`; reload the extension on `chrome://extensions` |
| anything else | `python3 install`, then read `host.log` |

## License

MIT
