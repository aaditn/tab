# Permission justifications (Web Store "Privacy practices" tab)

| Permission | Why it is needed |
|---|---|
| `debugger` | The core function. The agent reads a page (its elements and text) and clicks, types and scrolls in it through the Chrome DevTools protocol, attached only to tabs the agent opened or that the user explicitly attached. It detaches after 60 s unused. |
| `nativeMessaging` | The only channel to the local `tab` program that sends the agent's commands. Nothing is reached over the network. |
| `tabs` | Open, list, switch and close the agent's own background tabs, and list open tabs when the user asks the agent to work in one. |
| `tabGroups` | Keep older agent-tab groups readable; new tabs are not grouped. |
| `storage` | Remember which tabs belong to which agent session, so they can be closed when the session ends, even after an extension reload. |
| `alarms` | Periodically check that each tab's agent is still running, and close the tabs of agents that exited. |
| `identity`, `identity.email` | Read which Google account the Chrome profile is signed in to (never a token), so the local program can tell profiles apart. |
| `downloads` | Report files the agent downloaded, so it can use them. |
| Content script on http/https pages | Only replaces the tab icon with a cursor on agent-driven tabs, so the user can see which tabs an agent is using. It reads nothing from the page and exposes nothing to it. |

**Remote code:** none. All code ships in the package.

**Data use:** the extension collects and transmits no user data. Page contents
go only to the local program on the user's own computer, at the user's request.
