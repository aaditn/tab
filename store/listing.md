# Chrome Web Store listing

Paste these into the developer dashboard. Zip: `python3 store/build.py`.

**Name:** Agent Tabs

**Summary (132 chars max):**
Let AI agents on your computer work in background tabs of your own Chrome, with your logins, while you keep working.

**Category:** Developer Tools

**Description:**

Agent Tabs connects AI coding agents that run on your computer (Claude Code,
Codex, any MCP client) to your own Chrome, through the open-source `tab` tool
(github.com/aaditn/tab).

- Agents open background tabs that never take focus: you keep typing, clicking
  and switching windows while they work.
- They use the profile you pick, with your existing logins. No separate browser,
  no copied cookies.
- Several agents can work at once; each one's tabs are its own and close when it
  finishes.
- No remote-debugging port and no "Allow remote debugging?" prompt.

The extension does nothing on its own. It only acts when the `tab` program on
your computer asks it to, and only on tabs that program opened or that you
attached it to. Agent-driven tabs show a cursor icon. Nothing is sent anywhere:
the extension talks only to the local program, through Chrome native messaging.

Requires the free `tab` program: see the GitHub page for the one-line install.

**Privacy policy URL:** host `store/privacy.html` (e.g. GitHub Pages:
`https://aaditn.github.io/tab/store/privacy.html`).

**Screenshots (1280x800, at least 1):** see `record-demo.md`; take a still from
the recording, e.g. a Chrome window with an agent tab (cursor icon) next to a
terminal running the agent.

**Single purpose:** Lets local AI agents open, read and operate background tabs
in the user's Chrome at the user's request.
