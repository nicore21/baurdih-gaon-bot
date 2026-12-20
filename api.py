#!/usr/bin/env python3
"""
Baurdih Live Search API (cache-first, official-source, human-in-the-loop).

Why cache-first and not pure live-scrape on every search:
  UP Bhulekh asks a CAPTCHA to stop automated scraping. Bypassing it is
  prohibited (Abhi's rule + portal terms). So:
    1. Instant answer from the locally verified cache (Supabase/CSV export).
    2. Every answer carries source + date_checked + verification_status.
    3. A "live refresh" request only QUEUES the plot/khata for a human-paced
       official re-check (browser, CAPTCHA solved by a person if shown).
       The API itself never solves/bypasses CAPTCHA, login or cert warnings.
    4. Verified live corrections land in corrections_overlay.json and are
       applied on top of the preserved original export (never overwriting it),
       exactly like plot 25 on 2026-12-20.

Run:  python3 api.py [port]        (default 8765, stdlib only, no pip)
Try:  /search?q=जगरोसन   /search?q=jagrosan   /plot/25   /khata/00004
      /family?q=रामप्रसाद   /refresh?plot=25   /health
"""
import csv, json, os, re, sys, secrets, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs, unquote

BASE = os.path.dirname(os.path.abspath(__file__))
EXPORT = os.path.join(BASE, "data")
OVERLAY = os.path.join(BASE, "corrections_overlay.json")
QUEUE = os.path.join(BASE, "refresh_queue.jsonl")

VILLAGE = {"district": "Deoria (देवरिया)", "tehsil": "Rudrapur (रुद्रपुर)",
           "village": "Baurdih (बौरडीह)-190520 (सिलहट)", "village_code": "190520"}
BHULEKH = "https://upbhulekh.gov.in/#/khatauni_rtk"
BHUNAKSHA = "https://upbhunaksha.gov.in/home"

# --- rough Devanagari -> Roman so "jagrosan" finds जगरोसन -------------------
_CONS = {'क':'k','ख':'kh','ग':'g','घ':'gh','ङ':'ng','च':'ch','छ':'chh','ज':'j','झ':'jh',
 'ञ':'ny','ट':'t','ठ':'th','ड':'d','ढ':'dh','ण':'n','त':'t','थ':'th','द':'d','ध':'dh',
 'न':'n','प':'p','फ':'ph','ब':'b','भ':'bh','म':'m','य':'y','र':'r','ल':'l','व':'v',
 'श':'sh','ष':'sh','स':'s','ह':'h','क्ष':'ksh','त्र':'tr','ज्ञ':'gy'}
_MATRA = {'ा':'a','ि':'i','ी':'i','ु':'u','ू':'u','ृ':'ri','े':'e','ै':'ai','ो':'o','ौ':'au','ं':'n','ँ':'n','ः':'h'}
_VOWEL = {'अ':'a','आ':'a','इ':'i','ई':'i','उ':'u','ऊ':'u','ऋ':'ri','ए':'e','ऐ':'ai','ओ':'o','औ':'au'}

def roman(s):
    s = (s or "").strip()
    out, i = [], 0
    while i < len(s):
        two = s[i:i+2]
        if two in _CONS:
            out.append(_CONS[two]); i += 2; continue
        c = s[i]
        if c in _CONS:
            nxt = s[i+1] if i + 1 < len(s) else ''
            if nxt == '्':            # halant: no inherent a
                out.append(_CONS[c]); i += 2; continue
            if nxt in _MATRA:
                out.append(_CONS[c] + _MATRA[nxt]); i += 2; continue
            out.append(_CONS[c] + 'a'); i += 1; continue
        if c in _VOWEL: out.append(_VOWEL[c])
        elif c in _MATRA: out.append(_MATRA[c])
        elif c.isascii(): out.append(c.lower())
        i += 1
    return re.sub(r'[^a-z0-9]', '', ''.join(out).lower())

def skeleton(s):
    """Vowel-light key so spelling variants still match (jagrosan~jagorosan)."""
    r = roman(s) if re.search(r'[\u0900-\u097F]', s or '') else re.sub(r'[^a-z0-9]', '', (s or '').lower())
    return re.sub(r'[aeiou]', '', r).replace('ph', 'f').replace('v', 'w')

def load_csv(name):
    with open(os.path.join(EXPORT, name), encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

PLOTS_ALL = load_csv("02_plot_records.csv")
# VILLAGE LOCK: sirf Baurdih-190520, Rudrapur, Deoria. Dusra gaon kabhi nahi.
def _locked(r):
    return ("190520" in (r.get("village") or "") and "Rudrapur" in (r.get("tehsil") or "")
            and "Deoria" in (r.get("district") or ""))
PLOTS = [r for r in PLOTS_ALL if _locked(r)]
assert PLOTS and len(PLOTS)==len(PLOTS_ALL), "village lock: non-Baurdih rows in export"
SESSIONS = {}  # live CAPTCHA sessions (user solves CAPTCHA on official site)
OWNERS = load_csv("03_owner_wise_records.csv")
try:
    CORRECTIONS = json.load(open(OVERLAY, encoding='utf-8'))
except Exception:
    CORRECTIONS = {}

def unique_code(row):
    m = re.search(r'Unique code\s+(\d+)', row.get('remarks', '') or '')
    return m.group(1) if m else None

def base_no(label):
    m = re.match(r'\s*(\d+)', label or '')
    return m.group(1) if m else (label or '').strip()

def owners_for(plot_label, khata):
    return [o for o in OWNERS
            if o['khasra_gata_no'].strip() == plot_label.strip()
            and o['khata_no'].strip().lstrip('0') == (khata or '').strip().lstrip('0')]

def plot_view(row):
    label, khata, code = row['khasra_gata_plot_no'].strip(), row['khata_no'].strip(), unique_code(row)
    view = {
        "plot": label, "base_plot": base_no(label), "khata": khata,
        "unique_code": code, "area_ha": row['total_area'],
        "category": row['land_type_category'],
        "classification": row['classification_agri_resi_govt'],
        "verification_status": row['verification_status'],
        "date_checked": row['date_checked'], "source": "UP Bhulekh (cached export 2026-12-10)",
        "official_links": {"bhulekh": BHULEKH, "bhu_naksha_map": BHUNAKSHA},
        "map": {"location": row['plot_location_on_map'], "nearby_plots": row['nearby_plot_nos'],
                "road_connectivity": row['road_connectivity']},
        "owners": [{"name": o['owner_khatedar_name'], "father_or_guardian": o['fathers_name'],
                    "share": o['official_share'], "area_ha": o['area'],
                    "joint": o['joint_ownership']} for o in owners_for(label, khata)],
    }
    fix = CORRECTIONS.get(code or '')
    if fix:  # live-verified correction overlay; original export untouched
        view["owners"] = fix["owners"]
        view["verification_status"] = fix["verification_status"]
        view["date_checked"] = fix["date_checked"]
        view["source"] = fix["source"]
        view["correction_note"] = fix["note"]
        if fix.get("orders_note"): view["orders_note"] = fix["orders_note"]
    return view

def name_match(q, name, father):
    q = q.strip()
    if not q: return False
    if q in name or q in father: return True
    qs = skeleton(q)
    return bool(qs) and (qs in skeleton(name) or qs in skeleton(father)
                         or skeleton(name).startswith(qs) or skeleton(father).startswith(qs))

def search(q):
    q = q.strip()
    hits = []
    for row in PLOTS:
        v = plot_view(row)
        reasons = []
        if q == v["plot"] or q == v["base_plot"] and v["plot"] == q: reasons.append("plot")
        if q.lstrip('0') and q.lstrip('0') == v["khata"].lstrip('0') and q.isdigit(): reasons.append("khata")
        if q == (v["unique_code"] or ''): reasons.append("unique_code")
        matched = [o for o in v["owners"] if name_match(q, o["name"], o["father_or_guardian"])]
        if matched: reasons.append("owner/family name")
        if reasons:
            v["match_reasons"] = reasons
            v["matched_owners"] = matched
            hits.append(v)
    return hits



LIVE_PAGE = """<!doctype html><meta charset=utf-8><title>Baurdih Live Search</title>
<body style="font-family:sans-serif;max-width:640px;margin:24px auto;padding:0 16px">
<h2>Baurdih (बौरडीह) Live Plot Search</h2>
<p><b>Sirf Baurdih-190520, Rudrapur, Deoria.</b> Dusre gaon ka data nahi dikhega.</p>
<input id=q placeholder="Naam / plot / khata" style="width:70%;padding:10px">
<button onclick="go()" style="padding:10px">Search</button>
<pre id=out style="white-space:pre-wrap"></pre>
<script>
async function go(){let q=document.getElementById('q').value;
 let r=await fetch('/search?q='+encodeURIComponent(q));let d=await r.json();
 let s=await (await fetch('/live/session?q='+encodeURIComponent(q))).json();
 document.getElementById('out').textContent=
  'Cache result: '+d.count+'\n\nLive fresh data chahiye to:\n'+s.steps_hinglish.join('\n');
 window.open(s.official_url,'_blank');}
</script></body>"""

def village_guard(qs):
    """Reject any attempt to query another village/district/tehsil."""
    for k, ok in (("village_code","190520"),("village","190520"),("tehsil","rudrapur"),("district","deoria")):
        v=(qs.get(k) or [""])[0].strip().lower()
        if v and ok not in v:
            return {"error":"Village lock: sirf Baurdih (190520), Rudrapur, Deoria ka data milega. Dusre gaon ka data band hai.",
                    "locked_village":VILLAGE}
    return None

def live_session(q):
    sid=secrets.token_urlsafe(12)
    SESSIONS[sid]={"query":q,"created":datetime.datetime.now().isoformat(timespec="seconds"),"used":False}
    return {"status":"captcha_required","session_id":sid,"locked_village":VILLAGE,
      "query":q,
      "official_url":BHULEKH,
      "steps_hinglish":[
        "1. Neeche official Bhulekh site kholo (naya tab).",
        "2. District Deoria > Tehsil Rudrapur > Village Baurdih-190520 (सिलहट) hi select karo — dusra gaon select mat karo, system dusre gaon ka data accept nahi karega.",
        "3. CAPTCHA tum khud bharo (jo search kar raha hai wahi bharega), phir naam/plot/khata search karo.",
        "4. Extract me jo naam/khata/area/share dikhe, woh yahan submit karo (POST /live/submit). Data turant search me aa jayega, source+date ke saath."],
      "submit":{"method":"POST","url":"/live/submit",
        "body_example":{"session_id":sid,"captcha_solved_by_user":True,"village_code":"190520",
          "plot":"25","khata":"00004","unique_code":"1905200025000012","area_ha":"0.283",
          "owners":[{"name":"...","father_or_guardian":"...","share":"1/12","area_ha":"0.0235"}]}},
      "note":"API CAPTCHA khud solve/bypass nahi karti; CAPTCHA official site par user bharta hai."}

class H(BaseHTTPRequestHandler):
    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, indent=2).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
    def send_html(self, html, code=200):
        b=html.encode('utf-8'); self.send_response(code)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        u=urlparse(self.path)
        if u.path!='/live/submit': return self.send_json({"error":"POST sirf /live/submit"},404)
        try: data=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or b'{}')
        except Exception: return self.send_json({"error":"JSON galat hai"},400)
        sess=SESSIONS.get(data.get("session_id") or "")
        if not sess or sess["used"]: return self.send_json({"error":"Session nahi mila ya use ho gaya. /live se naya session lo."},400)
        if data.get("captcha_solved_by_user") is not True:
            return self.send_json({"error":"Pehle official site par khud CAPTCHA bhar ke extract dekho."},400)
        if str(data.get("village_code"))!="190520":
            return self.send_json({"error":"Village lock: sirf Baurdih 190520. Dusre gaon ka data accept nahi hoga.","locked_village":VILLAGE},403)
        code=str(data.get("unique_code") or "")
        if not code.startswith("190520"):
            return self.send_json({"error":"Unique code 190520 se shuru hona chahiye (Baurdih). Dusre gaon ka record reject."},403)
        owners=data.get("owners") or []
        if not owners or any(not o.get("name") for o in owners):
            return self.send_json({"error":"owners list me har malik ka naam zaroori hai"},400)
        sess["used"]=True
        today=datetime.date.today().isoformat()
        CORRECTIONS[code]={"owners":owners,"khata":data.get("khata"),"area_ha":data.get("area_ha"),
          "date_checked":today,"source":"UP Bhulekh live extract (user ne CAPTCHA bhar ke dekha)",
          "verification_status":"Live-verified by user CAPTCHA session; Baurdih-190520 only",
          "note":f"Plot {data.get('plot')} live submit {today}; original export preserved."}
        with open(OVERLAY,'w',encoding='utf-8') as f: json.dump(CORRECTIONS,f,ensure_ascii=False,indent=1)
        return self.send_json({"ok":True,"saved_unique_code":code,"locked_village":VILLAGE,
          "message":"Data save ho gaya, ab search me turant milega."})
    def do_GET(self):
        u = urlparse(self.path); qs = parse_qs(u.query)
        path = unquote(u.path)
        bad = village_guard(qs)
        if bad: return self.send_json(bad, 403)
        if path in ('/live','/live/session'):
            q=(qs.get('q') or qs.get('plot') or [''])[0]
            if path=='/live' and 'text/html' in (self.headers.get('Accept') or ''):
                return self.send_html(LIVE_PAGE)
            return self.send_json(live_session(q))
        if path == '/health':
            return self.send_json({"ok": True, "village": VILLAGE, "plots_cached": len(PLOTS),
                                   "owner_entries_cached": len(OWNERS),
                                   "live_corrections_applied": list(CORRECTIONS.keys()),
                                   "note": "Cache-first. Live refresh is human-in-the-loop; CAPTCHA is never bypassed."})
        if path == '/search':
            q = (qs.get('q') or [''])[0]
            if not q: return self.send_json({"error": "use /search?q=<naam|plot|khata>"}, 400)
            hits = search(q)
            return self.send_json({"query": q, "count": len(hits), "results": hits,
                "hint": "Naam Hindi ya Roman dono chalega. Plot ke sab hisse (25, 25मी, 25म, 25मि) ke liye /plot/25"})
        if path.startswith('/plot/'):
            n = path.split('/', 2)[2].strip()
            rows = [r for r in PLOTS if base_no(r['khasra_gata_plot_no']) == base_no(n)
                    and (r['khasra_gata_plot_no'].strip() == n or n.isdigit())]
            if not rows: return self.send_json({"plot": n, "found": False,
                "status": "Missing / Not Found in cached export — queue /refresh?plot=" + n}, 404)
            return self.send_json({"plot": n, "variants": len(rows),
                                   "results": [plot_view(r) for r in rows]})
        if path.startswith('/khata/'):
            k = path.split('/', 2)[2].strip()
            rows = [r for r in PLOTS if r['khata_no'].strip().lstrip('0') == k.lstrip('0')]
            return self.send_json({"khata": k, "count": len(rows),
                                   "results": [plot_view(r) for r in rows]})
        if path == '/family':
            q = (qs.get('q') or [''])[0]
            hits = search(q)
            fams = {}
            for v in hits:
                for o in v["matched_owners"]:
                    key = o["father_or_guardian"]
                    fams.setdefault(key, []).append({"plot": v["plot"], "khata": v["khata"],
                        "area_ha": v["area_ha"], "owner": o["name"], "share": o["share"]})
            return self.send_json({"query": q, "family_groups_by_guardian": fams,
                                   "note": "Same guardian/khata = probable family; confirm on official extract, spelling variants are not merged."})
        if path == '/refresh':
            item = {"plot": (qs.get('plot') or [''])[0], "khata": (qs.get('khata') or [''])[0],
                    "q": (qs.get('q') or [''])[0], "status": "queued_human_live_check",
                    "instructions": "Open official Bhulekh, verify Deoria>Rudrapur>Baurdih-190520, "
                                    "search gata/khata/name, solve CAPTCHA by hand if shown, "
                                    "transcribe extract, diff vs cache, save correction overlay."}
            with open(QUEUE, 'a', encoding='utf-8') as f:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
            return self.send_json(item, 202)
        return self.send_json({"error": "routes: /health /search?q= /plot/<n> /khata/<n> /family?q= /refresh?plot="}, 404)

if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"Baurdih API on http://127.0.0.1:{port}  plots={len(PLOTS)} owners={len(OWNERS)}")
    HTTPServer(('127.0.0.1', port), H).serve_forever()
