# The 15-second demo (README GIF + store screenshot)

The pitch in one shot: the agent works in your Chrome while you keep using it.

1. Split screen: terminal with Claude Code on the left, Chrome on the right,
   showing a page you are reading.
2. Type: "use /tab to find the cheapest flight SFO to JFK next Friday on Google Flights".
3. While it runs, keep scrolling your own page in Chrome. A new tab with the
   cursor icon appears in the tab strip and fills in on its own; your page never moves.
4. Click the agent tab for 2 seconds to show the filled-in search, then back.
5. Claude Code prints the answer; the agent tab closes itself.

Record: macOS ⌘⇧5 (Record Selected Portion), or OBS on Windows/Linux.
GIF: `ffmpeg -i demo.mov -vf "fps=12,scale=1200:-1" demo.gif`, keep under 10 MB,
save as `docs/demo.gif` (the README already points there).
Still for the store: one 1280x800 frame from step 3.
