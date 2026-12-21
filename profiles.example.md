# Chrome profile routing

Which Chrome profile the agent uses for what. `./install` copied this file to
`profiles.md` (kept out of git); edit that copy. Profile folder names come from
`scripts/tab profiles` (e.g. `Default`, `Profile 1`).

Pick the profile BEFORE `tab start <profile-dir> [url]`. First match wins.

## 1. What is it about?

| Topic | Profile |
|---|---|
| Work: company email, Slack, internal tools | `Profile 1` (you@company.com) |
| Personal: personal email, shopping, calendar | `Default` (you@gmail.com) |

## 2. Explicit names override everything

| Says | Profile |
|---|---|
| "school" | `Profile 2` (you@university.edu) |

## If it's still unclear

Ask which account to use. Never guess between two signed-in accounts.

## Chat add-on

Chat sites profile: `Default`
(the profile `tab wa` and `tab slack` use unless told otherwise)

Slack workspace: `T0000000000`
(optional: the workspace id `tab slack` opens by default; it is the `T...` part of app.slack.com/client/T.../...)
