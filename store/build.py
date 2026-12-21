#!/usr/bin/env python3
"""Build the Chrome Web Store zip: store/dist/agent-tabs-<version>.zip

The store copy is named "Agent Tabs": a third-party listing must not look like
an Anthropic product. The unpacked copy people load from this repo is unchanged.
"""
import json, os, zipfile

HERE = os.path.dirname(os.path.realpath(__file__))
EXT = os.path.join(os.path.dirname(HERE), "extension")
FILES = ["manifest.json", "sw.js", "content.js"]          # nothing else ships

m = json.load(open(os.path.join(EXT, "manifest.json")))
m["name"] = "Agent Tabs"
m["icons"] = {"128": "icon128.png"}
m["description"] = "Lets AI agents on your computer work in background tabs of your own Chrome, without taking focus."
os.makedirs(os.path.join(HERE, "dist"), exist_ok=True)
out = os.path.join(HERE, "dist", f"agent-tabs-{m['version']}.zip")
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("manifest.json", json.dumps(m, indent=2))
    for f in FILES[1:]:
        z.write(os.path.join(EXT, f), f)
    z.write(os.path.join(HERE, "icon128.png"), "icon128.png")
print(out)
