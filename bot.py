#!/usr/bin/env python3
"""Baurdih Village Bot — FREE, no budget, stdlib only.
Run: python3 bot.py [port]   (default 8766)
Chat UI: naam (Hindi/Roman) / plot / khata likho -> jawab.
Village lock: sirf Baurdih-190520, Rudrapur, Deoria (API se inherited).
Live fresh data: user khud official Bhulekh par CAPTCHA bharta hai.
"""
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs, unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import api  # existing verified API logic + village lock + corrections overlay

PAGE = """<!doctype html><html lang="hi"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Baurdih Gaon Bot</title>
<style>body{font-family:sans-serif;max-width:720px;margin:0 auto;padding:16px;background:#f6f7f4}
h2{margin:8px 0}.sub{color:#444}#chat{background:#fff;border:1px solid #ccc;border-radius:12px;
height:55vh;overflow:auto;padding:12px}.me{text-align:right}.me span{background:#dcf8c6}
.bot span{background:#eef}.me span,.bot span{display:inline-block;padding:8px 12px;border-radius:12px;
margin:4px 0;white-space:pre-wrap;text-align:left;max-width:92%}
.row{display:flex;gap:8px;margin-top:10px}input{flex:1;padding:12px;font-size:16px}
button{padding:12px 16px;font-size:16px;cursor:pointer}.hint{font-size:14px;color:#555}</style>
<h2>🌾 Baurdih Gaon Bot</h2>
<p class="sub"><b>Sirf Baurdih (बौरडीह)-190520, Rudrapur, Deoria.</b> Dusre gaon ka data nahi dikhega.</p>
<div id="chat"><div class="bot"><span>Namaste bhai 🙏
Apna naam, family ka naam, plot number ya khata number likho.
Example: jagrosan | जगरोसन | plot 25 | khata 00004</span></div></div>
<div class="row"><input id="q" placeholder="Naam / plot / khata likho..."
 onkeydown="if(event.key=='Enter')ask()"><button onclick="ask()">Bhejo</button></div>
<p class="hint">Jawab turant apne data se aata hai (source+date ke saath).
Fresh live data chahiye to jawab ke neeche wala <b>Live CAPTCHA</b> button dabao —
official Bhulekh site khulegi, CAPTCHA tum khud bharoge.</p>
<script>
const chat=document.getElementById('chat');
function add(t,who){let d=document.createElement('div');d.className=who;
 let s=document.createElement('span');s.textContent=t;d.appendChild(s);
 chat.appendChild(d);chat.scrollTop=chat.scrollHeight;return d;}
async function ask(){let q=document.getElementById('q').value.trim();if(!q)return;
 add(q,'me');document.getElementById('q').value='';
 let r=await fetch('/api/chat?q='+encodeURIComponent(q));let d=await r.json();
 let div=add(d.answer,'bot');
 if(d.live){let b=document.createElement('button');b.textContent='🔴 Live CAPTCHA se fresh data dekho';
  b.onclick=()=>live(q);div.appendChild(document.createElement('br'));div.appendChild(b);}}
async function live(q){let s=await (await fetch('/api/live?q='+encodeURIComponent(q))).json();
 add(s.steps_hinglish.join('\\n'),'bot');window.open(s.official_url,'_blank');}
</script></html>"""

def fmt(v):
    owners = "\n".join(
        f"  • {o['name']} / {o['father_or_guardian']} — share {o['share']}, area {o['area_ha']} ha"
        for o in v["owners"]) or "  • (malik list Not Available)"
    return (f"📍 Plot {v['plot']} | Khata {v['khata']} | Area {v['area_ha']} hectare\n"
            f"Category: {v['category']}\nMalik:\n{owners}\n"
            f"Map/padosi/road: {v['map']['nearby_plots']} / {v['map']['road_connectivity']}\n"
            f"Source: {v['source']} | Date: {v['date_checked']} | {v['verification_status']}")

def answer(q):
    q = q.strip()
    low = q.lower()
    for p in ("plot ", "khata ", "gata "):
        if low.startswith(p): q = q[len(p):].strip(); break
    if not q:
        return "Naam, plot number ya khata number likho bhai.", []
    # plot number -> sab hisse ek saath
    if q.isdigit():
        rows = [r for r in api.PLOTS if api.base_no(r['khasra_gata_plot_no']) == q]
        if rows:
            res = [api.plot_view(r) for r in rows]
            return (f"Bhai, plot {q} ke {len(res)} hisse mile (sirf Baurdih):\n\n"
                    + "\n\n".join(fmt(v) for v in res)), res
    hits = api.search(q)
    if not hits:
        return (f"'{q}' Baurdih data me nahi mila bhai.\n"
                "Spelling Hindi/Roman dono try karo, ya family ke kisi aur ka naam / plot number dalo.\n"
                "Live fresh dekhna hai to neeche CAPTCHA wala button dabao."), []
    hits = hits[:10]
    return (f"Bhai, '{q}' se {len(hits)} plot mile (sirf Baurdih):\n\n"
            + "\n\n".join(fmt(v) for v in hits)), hits

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, body, ctype, code=200):
        b = body.encode('utf-8') if isinstance(body, str) else body
        self.send_response(code); self.send_header('Content-Type', ctype)
        self.send_header('Access-Control-Allow-Origin', '*'); self.end_headers()
        self.wfile.write(b)
    def do_GET(self):
        u = urlparse(self.path); qs = parse_qs(u.query); path = unquote(u.path)
        bad = api.village_guard(qs)
        if bad: return self.send(json.dumps(bad, ensure_ascii=False),
                                   'application/json; charset=utf-8', 403)
        if path == '/':
            return self.send(PAGE, 'text/html; charset=utf-8')
        if path == '/api/chat':
            q = (qs.get('q') or [''])[0]
            text, res = answer(q)
            return self.send(json.dumps({"query": q, "count": len(res),
                "answer": text, "results": res, "live": True,
                "locked_village": api.VILLAGE}, ensure_ascii=False),
                'application/json; charset=utf-8')
        if path == '/api/live':
            q = (qs.get('q') or [''])[0]
            return self.send(json.dumps(api.live_session(q), ensure_ascii=False),
                             'application/json; charset=utf-8')
        if path == '/health':
            return self.send(json.dumps({"ok": True, "bot": "Baurdih Gaon Bot (free)",
                "village": api.VILLAGE, "plots_cached": len(api.PLOTS)}, ensure_ascii=False),
                'application/json; charset=utf-8')
        return self.send('{"error":"/ par bot kholo"}', 'application/json', 404)
    def do_POST(self):
        # Live submit API wale hi rules se (village lock + CAPTCHA user ne bhara)
        if os.environ.get('ALLOW_LIVE_SUBMIT') != '1':
            return self.send('{"error":"Public deploy par live submit band hai; sirf search + official CAPTCHA link"}', 'application/json', 403)
        if urlparse(self.path).path != '/live/submit':
            return self.send('{"error":"POST sirf /live/submit"}', 'application/json', 404)
        data = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
        sess = api.SESSIONS.get(data.get("session_id") or "")
        if not sess or sess["used"]:
            return self.send('{"error":"Session nahi mila ya use ho gaya"}', 'application/json', 400)
        if data.get("captcha_solved_by_user") is not True:
            return self.send('{"error":"Pehle official site par khud CAPTCHA bharo"}', 'application/json', 400)
        if str(data.get("village_code")) != "190520" or not str(data.get("unique_code") or "").startswith("190520"):
            return self.send(json.dumps({"error": "Village lock: sirf Baurdih 190520",
                "locked_village": api.VILLAGE}, ensure_ascii=False), 'application/json', 403)
        owners = data.get("owners") or []
        if not owners or any(not o.get("name") for o in owners):
            return self.send('{"error":"owners me naam zaroori hai"}', 'application/json', 400)
        import datetime
        sess["used"] = True; today = datetime.date.today().isoformat()
        api.CORRECTIONS[str(data["unique_code"])] = {
            "owners": owners, "khata": data.get("khata"), "area_ha": data.get("area_ha"),
            "date_checked": today,
            "source": "UP Bhulekh live extract (user ne CAPTCHA bhar ke dekha)",
            "verification_status": "Live-verified by user CAPTCHA session; Baurdih-190520 only",
            "note": f"Plot {data.get('plot')} bot se live submit {today}; original preserved."}
        with open(api.OVERLAY, 'w', encoding='utf-8') as f:
            json.dump(api.CORRECTIONS, f, ensure_ascii=False, indent=1)
        return self.send('{"ok":true,"message":"Data save, search me turant milega"}',
                         'application/json; charset=utf-8')

if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get('PORT','8766'))
    print(f"Baurdih Gaon Bot FREE: http://0.0.0.0:{port}  plots={len(api.PLOTS)}")
    HTTPServer(('0.0.0.0', port), H).serve_forever()
