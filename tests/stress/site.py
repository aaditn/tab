"""Local stress-test site for /tab. Serves on 127.0.0.1:8765 and localhost:8766
(two origins, for cross-origin iframes)."""
import http.server, threading, time, base64, sys
from urllib.parse import urlparse, parse_qs

BASIC = """<!doctype html><html><head><meta charset=utf-8><title>Stress Basic</title>
<style>#menu .sub{display:none} #menu:hover .sub{display:block} .moving{transition:none}</style></head><body>
<h1>Stress Basic</h1>
<input id=q placeholder="Search box">
<textarea id=ta aria-label="Notes area"></textarea>
<select id=sel aria-label="Fruit picker"><option value="">--</option><option value=apple>Apple</option><option value=banana>Banana</option></select>
<label><input type=checkbox id=cb> Agree terms</label>
<button id=go onclick="document.title='GO:'+q.value">Go button</button>
<div id=ce contenteditable aria-label="Rich editor">start</div>
<input id=react placeholder="Controlled field">
<button id=trusted>Trusted only</button>
<div id=menu><a href="#menu">Hover menu</a><div class=sub><button id=subitem onclick="document.title='SUB'">Hidden item</button></div></div>
<div id=host></div>
<iframe id=same src="/frame.html" width=300 height=80></iframe>
<iframe id=cross src="http://localhost:8766/frame.html" width=300 height=80></iframe>
<a id=blank href="/basic.html#child" target=_blank>Open child tab</a>
<button id=popup onclick="window.open('/frame.html','_blank')">Open popup</button>
<button id=alert onclick="alert('hello alert'); document.title='ALERTED'">Show alert</button>
<button id=confirm onclick="document.title='CONFIRM:'+confirm('sure?')">Show confirm</button>
<button id=prompt onclick="document.title='PROMPT:'+prompt('name?','x')">Show prompt</button>
<button id=unload onclick="window.onbeforeunload=e=>{e.preventDefault();e.returnValue='x'};document.title='GUARDED'">Guard unload</button>
<input type=file id=file aria-label="Upload file">
<a id=dl href="/download">Download file</a>
<button id=spa onclick="history.pushState({},'','/spa/page2');document.body.insertAdjacentHTML('beforeend','<p id=p2>Page two</p>')">SPA route</button>
<button id=hang onclick="const t=Date.now();while(Date.now()-t<120000){}">Hang page</button>
<button id=selfclose onclick="window.close()">Close myself</button>
<button disabled id=dis>Disabled action</button>
<button id=hid style="display:none">Invisible button</button>
<div id=dups><button onclick="document.title='SAVE1'">Save</button><button onclick="document.title='SAVE2'">Save</button></div>
<button id=send onclick="document.title='SENT'">Send message</button>
<div id=later></div>
<script>
document.getElementById('trusted').addEventListener('click', e => { document.title = e.isTrusted ? 'TRUSTED' : 'UNTRUSTED'; });
const r = document.getElementById('react'); let model = '';
r.addEventListener('input', e => { model = e.target.value.toUpperCase(); e.target.value = model; document.title = 'REACT:' + model; });
const h = document.getElementById('host').attachShadow({mode: 'open'});
h.innerHTML = '<input id=shadowin placeholder="Shadow input"><button onclick="document.title=\\'SHADOW:\\'+this.previousElementSibling.value">Shadow go</button>';
document.getElementById('file').addEventListener('change', e => { document.title = 'FILE:' + [...e.target.files].map(f=>f.name+':'+f.size).join(','); });
setTimeout(() => { document.getElementById('later').innerHTML = '<button id=late onclick="document.title=\\'LATE\\'">Late button</button>'; }, 1500);
</script></body></html>"""

FRAME = """<!doctype html><html><body><button onclick="document.body.dataset.hit='1';parent.postMessage('framehit','*')">Frame button</button>
<input placeholder="Frame input"></body></html>"""

MOVING = """<!doctype html><html><head><title>Moving</title></head><body><div id=list></div><script>
const names=['Alpha','Bravo','Charlie','Delta','Echo'];let i=0;
function draw(){const n=names.slice(i%5).concat(names.slice(0,i%5));document.getElementById('list').innerHTML=n.map(x=>`<button onclick="document.title='${x}'">${x}</button>`).join('');i++}
draw();setInterval(draw,700);</script></body></html>"""

def big(n):
    items = "".join(f'<li><button onclick="document.title=\'ITEM{i}\'">Item {i}</button></li>' for i in range(n))
    return f"<!doctype html><html><head><title>Big {n}</title></head><body><ul>{items}</ul></body></html>"

DRAG = """<!doctype html><title>Drag</title>
<style>body{margin:0;font:16px sans-serif} #box{position:absolute;left:40px;top:40px;width:120px;height:40px;background:#9cf;cursor:grab;z-index:10}
#zone{position:absolute;left:400px;top:200px;width:200px;height:100px;border:2px dashed #888}
#cover{position:absolute;left:40px;top:300px;width:120px;height:40px;background:#fc9} #lid{position:absolute;left:30px;top:290px;width:150px;height:60px;background:#ccc}
#lbl{position:absolute;left:400px;top:400px}</style>
<div id=box role=button>Drag me</div><div id=zone role=button aria-label="Drop zone">Drop zone</div>
<div id=cover role=button>Covered box</div><div id=lid></div><p id=lbl>By: ________</p>
<script>
const b = document.getElementById('box'); let dx = 0, dy = 0, on = false, moves = 0;
b.addEventListener('pointerdown', e => { if (!e.isTrusted) return; on = true; dx = e.clientX - b.offsetLeft; dy = e.clientY - b.offsetTop; b.setPointerCapture(e.pointerId); });
b.addEventListener('pointermove', e => { if (!on) return; moves++; b.style.left = (e.clientX - dx) + 'px'; b.style.top = (e.clientY - dy) + 'px'; });
b.addEventListener('pointerup', e => { if (!on) return; on = false; const r = b.getBoundingClientRect(), z = document.getElementById('zone').getBoundingClientRect();
  const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  document.title = (cx > z.left && cx < z.right && cy > z.top && cy < z.bottom ? 'DROPPED' : 'MISSED') + ' ' + Math.round(cx) + ',' + Math.round(cy) + ' moves=' + moves; });
</script>"""

MENU = """<!doctype html><html><head><meta charset=utf-8><title>Menu</title></head><body>
<button id=open onclick="document.getElementById('m').style.display='block'">Open menu</button>
<div id=m style="display:none"><button onclick="document.title='RENAMED'">Rename item</button>
<button onclick="document.title='ARCHIVED'">Archive item</button></div>
<label>Email <input id=em></label>
<div role=row tabindex=0><span>Thread with Bo</span> <button onclick="document.title='THREAD'">Open thread</button></div>
<button onclick="document.title='SEND'">Send</button>
</body></html>"""

STATUS = """<!doctype html><html><head><meta charset=utf-8><title>Status</title>
<style>span[data-icon]{display:inline-block;width:16px;height:16px;background:#4a4}</style></head><body>
<p>hello there</p><div id=ticks></div>
<script>setTimeout(() => { document.getElementById('ticks').innerHTML =
  '<span data-icon="msg-dblcheck" aria-label=" Delivered "></span>'; }, 1200);</script></body></html>"""


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, body, ctype="text/html; charset=utf-8", code=200, headers=()):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        for k, v in headers: self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query); p = u.path
        if p in ("/", "/basic.html") or p.startswith("/spa"): return self.send(BASIC)
        if p == "/frame.html": return self.send(FRAME)
        if p == "/xframe.html": return self.send("""<!doctype html><title>Waiting</title><body>
<script>addEventListener('message', e => { document.title = String(e.data); });</script>
<iframe src="http://localhost:8766/xbtn.html" width=300 height=80></iframe>""")
        if p == "/xbtn.html": return self.send("""<!doctype html><body>
<button onclick="parent.postMessage('trusted:' + event.isTrusted, '*')">Frame real click</button>""")
        if p == "/drag.html": return self.send(DRAG)
        if p == "/menu.html": return self.send(MENU)
        if p == "/status.html": return self.send(STATUS)
        if p == "/moving.html": return self.send(MOVING)
        if p == "/big.html": return self.send(big(int(q.get("n", ["5000"])[0])))
        if p == "/csp.html": return self.send("<!doctype html><title>CSP</title><button onclick=\"1\">CSP button</button>",
                                              headers=[("Content-Security-Policy", "default-src 'none'; script-src 'none'")])
        if p == "/slow":
            time.sleep(int(q.get("ms", ["5000"])[0]) / 1000)
            return self.send("<!doctype html><title>Slow done</title><p>slow page</p>")
        if p == "/never":
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(b"<!doctype html><title>Never ends</title><p>streaming"); self.wfile.flush()
            try:
                for _ in range(600): time.sleep(1); self.wfile.write(b" ."); self.wfile.flush()
            except Exception: pass
            return
        if p == "/redirect":
            self.send_response(302); self.send_header("Location", "/basic.html"); self.end_headers(); return
        if p == "/auth":
            if self.headers.get("Authorization") == "Basic " + base64.b64encode(b"u:p").decode():
                return self.send("<!doctype html><title>Authed</title>")
            return self.send("need auth", code=401, headers=[("WWW-Authenticate", 'Basic realm="t"')])
        if p == "/download":
            return self.send("file body\n", "application/octet-stream", headers=[("Content-Disposition", "attachment; filename=stress.txt")])
        if p == "/404": return self.send("<!doctype html><title>Not here</title>", code=404)
        if p == "/unicode.html": return self.send("<!doctype html><meta charset=utf-8><title>Ünïcødé ✓ 日本語</title><input placeholder='Name 名前'>")
        return self.send("nope", code=404)

class S(http.server.ThreadingHTTPServer):
    daemon_threads = True

for port in (8765, 8766):
    s = S(("127.0.0.1", port), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
print("serving", flush=True)
while True: time.sleep(3600)
