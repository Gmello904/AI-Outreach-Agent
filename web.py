import json, re, os, time, uuid, threading
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import db, mailer, settings, auth
from config import PROFILE, PROFILE_PATH, FOLLOWUP_DAYS, MODEL, API_KEY, HOST, PORT, DEMO_MODE, PUBLIC_BASE_PATH

MIN_FIT = 4
HERE = os.path.dirname(os.path.abspath(__file__))
JOBS = {}   # lead_id -> background job

# Lightweight in-memory limits for the public demo. These reset on container restart.
_DEMO_LOCK = threading.Lock()
_DEMO_REQUESTS = {}
_DEMO_AI_REQUESTS = {}
_DEMO_GLOBAL_AI = []

def _demo_rate_ok(ip, path):
    if not DEMO_MODE:
        return True
    now = time.time()
    is_ai = bool(re.match(r"^/api/lead/\d+/(research|draft)$", path)) or path == "/api/followups"
    with _DEMO_LOCK:
        recent = [t for t in _DEMO_REQUESTS.get(ip, []) if now - t < 60]
        if len(recent) >= 180:
            return False
        recent.append(now)
        _DEMO_REQUESTS[ip] = recent
        if is_ai:
            per_ip = [t for t in _DEMO_AI_REQUESTS.get(ip, []) if now - t < 3600]
            global_recent = [t for t in _DEMO_GLOBAL_AI if now - t < 3600]
            if len(per_ip) >= 6 or len(global_recent) >= 40:
                return False
            per_ip.append(now)
            global_recent.append(now)
            _DEMO_AI_REQUESTS[ip] = per_ip
            _DEMO_GLOBAL_AI[:] = global_recent
    return True

def jobview(j):
    return {"kind": j["kind"], "status": j["status"], "error": j["error"],
            "elapsed": int(time.time() - j["t0"]), "log": j["log"][-5:]}

def start_job(lid, kind, fn):
    cur = JOBS.get(lid)
    if cur and cur["status"] == "running":
        raise ValueError("Already working on this lead.")
    job = {"kind": kind, "status": "running", "log": [], "error": None, "t0": time.time()}
    JOBS[lid] = job
    def run():
        try:
            import agent
            agent._tl.cb = job["log"].append
            fn()
            job["status"] = "done"
        except (Exception, SystemExit) as e:
            job["status"], job["error"] = "error", str(e)
    threading.Thread(target=run, daemon=True).start()
    return {"started": True}

def lead_view(l):
    brief = fit = None
    if l["research"]:
        try:
            brief = json.loads(l["research"]); fit = brief.get("fit_score")
        except Exception:
            pass
    j = JOBS.get(l["id"])
    return {**{k: l[k] for k in ("id", "name", "company", "website", "email", "status")},
            "fit": fit, "brief": brief, "emails": [dict(e) for e in db.emails_for(l["id"])],
            "job": jobview(j) if j and j["status"] != "done" else None}

PLACEHOLDERS = ("Your Name", "Your Company", "Your business address")

def profile_ok():
    p = PROFILE
    return bool(p.get("sender_name") not in ("Your Name", "", None) and p.get("company") not in ("Your Company", "", None)
                and p.get("mailing_address") and "Your business address" not in p["mailing_address"])

def state():
    if DEMO_MODE:
        st = {"live": False, "daily_limit": 0, "has_password": False}
    else:
        st = settings.public()
    return {"leads": [lead_view(l) for l in db.list_leads()], "model": MODEL, "live": False if DEMO_MODE else st["live"],
            "profile": PROFILE, "profile_ok": True if DEMO_MODE else profile_ok(), "key_ok": bool(API_KEY),
            "settings": st, "sent_today": db.sent_today(), "auth": auth.ENABLED,
            "demo_mode": DEMO_MODE}

def save_settings(b):
    new = dict(settings.get())
    for k in ("smtp_host", "smtp_user", "from_name"):
        if k in b: new[k] = str(b[k]).strip()
    new["smtp_port"] = int(b.get("smtp_port") or 587)
    if b.get("smtp_password"): new["smtp_password"] = b["smtp_password"]
    new["bcc_self"] = bool(b.get("bcc_self"))
    new["daily_limit"] = max(1, int(b.get("daily_limit") or 20))
    new["live"] = bool(b.get("live"))
    if new["live"]:
        if not settings.complete(new):
            raise ValueError("Fill in your email address and password below before turning on live sending.")
        if not profile_ok():
            raise ValueError("Fill in Your details (including your real business address) before turning on live sending.")
    settings.save(new)
    db.log("settings", None, "Live sending ON" if new["live"] else "Test mode")
    return {"ok": True}

def test_email(_b):
    s = settings.get()
    if not settings.complete(s):
        raise ValueError("Fill in your email address and password, press Save, then try again.")
    try:
        mailer.send_email(s["smtp_user"], "Outreach Agent: test email",
                          "Good news: your email setup works. This message was sent by Outreach Agent.", force=True)
    except Exception as e:
        raise ValueError(mailer.friendly(e))
    db.log("test_email", None, f"Test email sent to {s['smtp_user']}")
    return {"to": s["smtp_user"]}

def save_profile(b):
    new = {k: (b.get(k) or "").strip() for k in
           ("sender_name", "company", "what_we_do", "call_to_action", "mailing_address")}
    pp = b.get("proof_points", [])
    new["proof_points"] = [x.strip() for x in pp.splitlines() if x.strip()] if isinstance(pp, str) else pp
    PROFILE.clear(); PROFILE.update(new)
    with open(PROFILE_PATH, "w") as f:
        json.dump(new, f, indent=2)
    return {"ok": True}

def add_lead(b):
    if DEMO_MODE and len(db.list_leads()) >= 25:
        raise ValueError("This shared demo is limited to 25 sample companies.")
    if not (b.get("company") or "").strip():
        raise ValueError("Please enter the company name.")
    lid = db.add_lead(b.get("name"), b["company"].strip(), b.get("website"), b.get("email"))
    db.log("lead_added", lid, "Company added")
    return {"id": lid}

def lead_action(lid, action, b):
    lid = int(lid)
    if action == "research":
        def go():
            import agent
            brief = agent.research_lead(db.get_lead(lid)); db.save_research(lid, brief)
            db.log("researched", lid, f"Research finished. Match {brief.get('fit_score')}/10")
        return start_job(lid, "research", go)
    if action == "draft":
        lead = db.get_lead(lid)
        if not lead["research"]:
            raise ValueError("Research this company first.")
        fit = json.loads(lead["research"]).get("fit_score", 0)
        if fit < MIN_FIT and not b.get("force"):
            raise ValueError(f"Low match ({fit}/10): the AI found very little about this company.")
        def go():
            import agent
            s, body = agent.draft_initial(db.get_lead(lid)); db.save_email(lid, 0, s, body)
            db.log("drafted", lid, "Email written, waiting for your approval")
        return start_job(lid, "draft", go)
    if action == "delete":
        db.delete_lead(lid); JOBS.pop(lid, None)
    elif action == "reopen":
        db.reopen_lead(lid)
    else:
        db.set_status(lid, "replied" if action == "replied" else "do_not_contact")
    return {"ok": True}

def job_get(lid):
    j = JOBS.get(int(lid))
    if not j:
        return {"status": "none"}
    v = jobview(j)
    if j["status"] == "done":
        JOBS.pop(int(lid), None)
    return v

def job_dismiss(lid):
    JOBS.pop(int(lid), None); return {"ok": True}

def email_action(eid, action, b):
    eid = int(eid)
    if action == "edit":
        db.update_email(eid, b["subject"], b["body"])
    else:
        db.set_email_status(eid, "approved" if action == "approve" else "rejected")
        db.log("approved" if action == "approve" else "discarded", db.get_email(eid)["lead_id"],
               "You approved the email" if action == "approve" else "You discarded the email")
    return {"ok": True}

def send_all(_b):
    s = settings.get(); live = s["live"]
    if live and not settings.complete(s):
        raise ValueError("Add your email login in Settings first.")
    with db.conn() as c:
        approved = c.execute("SELECT * FROM emails WHERE status='approved'").fetchall()
    res = {"approved": len(approved), "sent": 0, "to": [], "skipped": [], "errors": [], "live": live}
    left = s["daily_limit"] - db.sent_today()
    for e in approved:
        lead = db.get_lead(e["lead_id"]); name = lead["company"]
        if lead["status"] in ("replied", "do_not_contact", "closed") or not lead["email"]:
            res["skipped"].append(f"{name}: no email address, or marked replied / do-not-contact"); continue
        if any(p in (e["body"] or "") + (e["subject"] or "") for p in PLACEHOLDERS):
            res["skipped"].append(f"{name}: the email still has placeholder text (update Settings, then discard and rewrite it)"); continue
        if live and left <= 0:
            res["skipped"].append(f"{name}: daily limit of {s['daily_limit']} reached"); continue
        try:
            sent = mailer.send_email(lead["email"], e["subject"], e["body"])
        except Exception as ex:
            msg = mailer.friendly(ex); res["errors"].append(f"{name}: {msg}")
            db.log("error", lead["id"], f"Could not send: {msg}"); continue
        if sent:
            db.set_email_status(e["id"], "sent"); db.mark_contacted(lead["id"]); left -= 1
            res["sent"] += 1; res["to"].append(lead["email"]); db.log("sent", lead["id"], f"Sent to {lead['email']}")
        else:
            db.log("test_run", lead["id"], f"Test mode: would have sent to {lead['email']}")
    return res

def followups(_b):
    import agent
    n = 0
    for lead, step in db.due_followups(FOLLOWUP_DAYS):
        s, body = agent.draft_followup(lead, db.emails_for(lead["id"]), step)
        db.save_email(lead["id"], step, s, body); n += 1
    return {"drafted": n}

ROUTES = [
    ("GET",  r"^/api/state$", lambda m, b: state()),
    ("POST", r"^/api/leads$", lambda m, b: add_lead(b)),
    ("POST", r"^/api/profile$", lambda m, b: save_profile(b)),
    ("POST", r"^/api/lead/(\d+)/(research|draft|replied|dnc|reopen|delete)$", lambda m, b: lead_action(m[0], m[1], b)),
    ("GET",  r"^/api/job/(\d+)$", lambda m, b: job_get(m[0])),
    ("POST", r"^/api/job/(\d+)/dismiss$", lambda m, b: job_dismiss(m[0])),
    ("POST", r"^/api/email/(\d+)/(approve|reject|edit)$", lambda m, b: email_action(m[0], m[1], b)),
    ("POST", r"^/api/send$", lambda m, b: send_all(b)),
    ("POST", r"^/api/settings$", lambda m, b: save_settings(b)),
    ("POST", r"^/api/settings/test$", lambda m, b: test_email(b)),
    ("GET",  r"^/api/activity$", lambda m, b: db.recent_activity()),
    ("POST", r"^/api/followups$", lambda m, b: followups(b)),
]

TRUST_PROXY = os.getenv("TRUST_PROXY", "").lower() in ("1", "true", "yes")   # set when behind an AWS load balancer
MAX_BODY = 1_000_000
SEC_HEADERS = {
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                               "img-src 'self' data:; frame-ancestors 'none'; form-action 'self'",
}

class H(BaseHTTPRequestHandler):
    def _ip(self):
        xf = self.headers.get("X-Forwarded-For")
        return xf.split(",")[-1].strip() if (TRUST_PROXY and xf) else self.client_address[0]

    def _https(self):
        return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def _authed(self):
        if DEMO_MODE or not auth.ENABLED:
            return True
        c = SimpleCookie(self.headers.get("Cookie") or "")
        return "session" in c and auth.valid_token(c["session"].value)

    def _send(self, code, body, ctype="application/json", headers=None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code); self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in {**SEC_HEADERS, **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(data)

    def _redirect(self, to):
        self.send_response(302); self.send_header("Location", to); self.send_header("Content-Length", "0")
        for k, v in SEC_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("Request too large")
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _cookie(self, value, max_age):
        return f"session={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}" + ("; Secure" if self._https() else "")

    def _login(self):
        ip = self._ip()
        if auth.locked(ip):
            return self._send(429, json.dumps({"error": "Too many attempts. Please wait a few minutes."}))
        try:
            pw = str(self._body().get("password", ""))
        except Exception:
            return self._send(400, json.dumps({"error": "Bad request"}))
        if auth.check_password(pw):
            auth.clear(ip)
            return self._send(200, json.dumps({"ok": True}), headers={"Set-Cookie": self._cookie(auth.make_token(), auth.TTL)})
        auth.fail(ip); print(f"[auth] failed login from {ip}", flush=True); time.sleep(0.5)
        self._send(401, json.dumps({"error": "Wrong password"}))

    def _handle(self, method):
        path = self.path.split("?")[0]
        if path == "/health" and method == "GET":                     # for AWS load-balancer health checks
            return self._send(200, "ok", "text/plain")
        if path == "/login":
            if DEMO_MODE:
                return self._redirect((PUBLIC_BASE_PATH or "") + "/")
            if method == "GET":
                return self._redirect("/") if (auth.ENABLED and self._authed()) else self._send(200, LOGIN, "text/html")
            return self._login()
        if path == "/logout" and method == "POST":
            return self._send(200, json.dumps({"ok": True}), headers={"Set-Cookie": self._cookie("", 0)})
        if not self._authed():
            if path.startswith("/api/"):
                return self._send(401, json.dumps({"error": "Please log in"}))
            return self._redirect("/login")
        if DEMO_MODE and method == "POST" and path in (
            "/api/send", "/api/settings", "/api/settings/test", "/api/profile"
        ):
            return self._send(403, json.dumps({"error": "This action is disabled in the public recruiter demo."}))
        if DEMO_MODE and path.startswith("/api/") and not _demo_rate_ok(self._ip(), path):
            return self._send(429, json.dumps({"error": "Demo usage limit reached. Please try again later."}))
        if method == "GET" and path == "/":
            return self._send(200, PAGE.replace("__BASE_PATH__", json.dumps(PUBLIC_BASE_PATH)), "text/html")
        if method == "POST" and "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._send(415, json.dumps({"error": "JSON required"}))
        for m, pat, fn in ROUTES:
            mt = re.match(pat, path)
            if m == method and mt:
                try:
                    return self._send(200, json.dumps(fn(mt.groups(), self._body()), default=str))
                except (Exception, SystemExit) as e:
                    return self._send(400, json.dumps({"error": str(e)}))
        self._send(404, json.dumps({"error": "not found"}))

    def do_GET(self): self._handle("GET")
    def do_POST(self): self._handle("POST")
    def log_message(self, *a): pass

LOGIN = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Log in · Outreach Agent</title><style>
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:#f3f5fb;color:#172036;font:15px/1.5 system-ui,"Segoe UI",sans-serif}
.c{width:min(380px,92vw);background:#fff;border:1px solid #e3e7f2;border-radius:18px;padding:26px;box-shadow:0 6px 24px rgba(30,40,100,.08)}
.l{width:44px;height:44px;border-radius:13px;background:linear-gradient(135deg,#4f5bf5,#22a6ff);display:grid;place-items:center;color:#fff;margin-bottom:12px}
h1{font-size:20px;margin:0 0 4px}p{margin:0 0 16px;color:#66708a;font-size:13px}label{font-size:13px;font-weight:600}
input{width:100%;font:inherit;margin:6px 0 14px;padding:10px 12px;border:1px solid #e3e7f2;border-radius:10px;background:#f3f5fb}input:focus{outline:2px solid #4f5bf5;outline-offset:-1px}
button{width:100%;font:inherit;font-weight:600;border:0;border-radius:10px;padding:11px;color:#fff;background:linear-gradient(135deg,#4f5bf5,#22a6ff);cursor:pointer}button:disabled{opacity:.5}
#e{color:#d03a31;font-size:13px;min-height:20px;margin-bottom:8px}
</style></head><body><form class="c" id="f"><div class="l"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="18" height="11" x="3" y="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg></div>
<h1>Outreach Agent</h1><p>Enter the password to continue.</p><label for="p">Password</label><input id="p" type="password" autocomplete="current-password" autofocus required><div id="e"></div><button id="b">Log in</button></form>
<script>
document.getElementById("f").onsubmit=async ev=>{ev.preventDefault();const b=document.getElementById("b"),e=document.getElementById("e");b.disabled=true;e.textContent="";
try{const r=await fetch("/login",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({password:document.getElementById("p").value})});
if(r.ok){location.href="/";return}const j=await r.json();e.textContent=j.error||"Could not log in"}catch(x){e.textContent="Could not reach the server"}b.disabled=false};
</script></body></html>'''

PAGE = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Outreach Agent</title><style>
:root{--bg:#f3f5fb;--card:#fff;--tx:#172036;--mut:#66708a;--bd:#e3e7f2;--ac:#4f5bf5;--ac2:#22a6ff;--ok:#0f8a5f;--okb:#e1f6ec;--bad:#d03a31;--badb:#fdeceb;--warn:#a65f00;--warnb:#fff2dc;--sh:0 6px 24px rgba(30,40,100,.08)}
:root[data-theme=dark]{--bg:#0e1018;--card:#171a26;--tx:#eef0fb;--mut:#9ba2bd;--bd:#2a2e42;--ac:#8d97ff;--ac2:#5ab4ff;--ok:#4cd6a0;--okb:#123628;--bad:#ff8a80;--badb:#3a1b1a;--warn:#f0b955;--warnb:#3a2d12;--sh:0 6px 24px rgba(0,0,0,.4)}
*{box-sizing:border-box}body{margin:0;font:15px/1.55 system-ui,"Segoe UI",sans-serif;background:var(--bg);color:var(--tx)}
.bar{position:sticky;top:0;z-index:20;background:var(--card);border-bottom:1px solid var(--bd);box-shadow:var(--sh)}
.bar>div{max-width:920px;margin:0 auto;padding:10px 16px;display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.logo{width:40px;height:40px;border-radius:12px;background:linear-gradient(135deg,var(--ac),var(--ac2));display:grid;place-items:center;color:#fff}
h1{font-size:19px;margin:0;line-height:1.1}.sub{color:var(--mut);font-size:12px}.sp{flex:1}
nav{display:flex;gap:4px}nav button{border:0;background:none;color:var(--mut);padding:8px 13px;border-radius:10px}nav button.on{background:var(--bg);color:var(--ac)}
main{max-width:920px;margin:0 auto;padding:18px 16px 90px}
.ic{display:inline-grid;place-items:center;flex:none}.ic svg{width:18px;height:18px}
button{font:inherit;font-weight:600;display:inline-flex;align-items:center;gap:7px;cursor:pointer;border:1px solid var(--bd);background:var(--card);color:var(--tx);border-radius:10px;padding:8px 14px}
button:hover{border-color:var(--ac)}button:disabled{opacity:.45;cursor:not-allowed}
button.p{background:linear-gradient(135deg,var(--ac),var(--ac2));border:0;color:#fff}button.ok{color:var(--ok);border-color:var(--ok)}button.no{color:var(--bad);border-color:var(--bad)}
.card{background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:16px;margin-bottom:14px;box-shadow:var(--sh)}
.chip{display:inline-flex;align-items:center;gap:5px;font-size:12px;font-weight:600;padding:3px 10px;border-radius:99px;background:var(--bg);border:1px solid var(--bd);color:var(--mut);white-space:nowrap}.chip .ic svg{width:13px;height:13px}
.c-ok{background:var(--okb);color:var(--ok);border-color:transparent}.c-bad{background:var(--badb);color:var(--bad);border-color:transparent}.c-warn{background:var(--warnb);color:var(--warn);border-color:transparent}
label{display:block;font-size:13px;font-weight:600;margin:0 0 4px}.help{font-size:12px;color:var(--mut);margin:3px 0 0}
input,textarea,select{width:100%;font:inherit;color:var(--tx);background:var(--bg);border:1px solid var(--bd);border-radius:10px;padding:9px 11px}
input:focus,textarea:focus{outline:2px solid var(--ac);outline-offset:-1px}textarea{min-height:130px;resize:vertical}input[type=checkbox]{width:auto}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:12px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:14px}
.tile{background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:14px;box-shadow:var(--sh);display:flex;gap:12px;align-items:center}
.tile .ic{width:40px;height:40px;border-radius:12px;background:var(--bg);color:var(--ac)}.tile .ic svg{width:20px;height:20px}.tile b{font-size:24px;line-height:1;display:block}.tile span{font-size:12px;color:var(--mut)}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:4px 0 14px}.toolbar input{max-width:230px}
.pill{border-radius:99px;padding:6px 13px;font-size:13px}.pill.on{background:var(--ac);color:#fff;border-color:var(--ac)}
.ttl{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:center}.nm{font-size:17px;font-weight:700}.mut{color:var(--mut);font-size:13px}
.steps{display:flex;gap:6px;margin:12px 0 4px}.st{flex:1;text-align:center;font-size:12px;color:var(--mut);padding-top:7px;border-top:4px solid var(--bd);border-radius:2px}
.st.done{border-color:var(--ok);color:var(--ok)}.st.cur{border-color:var(--ac);color:var(--ac);font-weight:700}
.next{margin-top:12px;padding:12px;border-radius:12px;background:var(--bg)}.next p{margin:0 0 8px}
.job{margin-top:12px;padding:12px;border-radius:12px;background:var(--bg);border:1px dashed var(--ac)}.job.err{border-color:var(--bad);background:var(--badb)}
.spin{display:inline-block;width:14px;height:14px;border:3px solid var(--bd);border-top-color:var(--ac);border-radius:50%;animation:r .8s linear infinite;vertical-align:-2px;margin-right:8px}@keyframes r{to{transform:rotate(360deg)}}
.log{font-size:12px;color:var(--mut);margin:6px 0 0;word-break:break-all}
.em{margin-top:12px;border:1px solid var(--bd);border-radius:12px;padding:12px}
details{margin-top:10px}summary{cursor:pointer;color:var(--mut);font-size:13px}ul{margin:4px 0 8px 18px;padding:0}a{color:var(--ac)}
.more{position:relative;display:inline-block;margin:0}.more>summary{list-style:none;display:inline-flex;border:1px solid var(--bd);border-radius:10px;padding:6px 9px;color:var(--tx)}
.more>summary::-webkit-details-marker{display:none}.menu{position:absolute;right:0;top:112%;z-index:5;background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:6px;min-width:215px;box-shadow:var(--sh)}
.menu button{width:100%;border:0;background:none}.menu button:hover{background:var(--bg)}
.alert{display:flex;gap:12px;align-items:flex-start;border-radius:14px;padding:14px;margin-bottom:14px}.alert.warn{background:var(--warnb);color:var(--warn)}.alert.bad{background:var(--badb);color:var(--bad)}.alert.ok{background:var(--okb);color:var(--ok)}.alert.info{background:var(--card);border:1px solid var(--bd)}
.alert ul{margin:6px 0 0 18px}.alert .sp{min-width:0}
.how{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-top:10px}.how div{background:var(--bg);border-radius:12px;padding:10px 12px;font-size:13px}.how b{display:block;font-size:14px}
.seg{display:flex;gap:8px;flex-wrap:wrap}.seg button.on{border-color:var(--ac);background:var(--bg);color:var(--ac)}.seg button.on.live{border-color:var(--bad);color:var(--bad)}
.tl{display:flex;gap:12px;padding:11px 0;border-bottom:1px solid var(--bd)}.tl:last-child{border:0}.tl .ic{width:34px;height:34px;border-radius:10px;background:var(--bg);color:var(--ac)}
.tl.sent .ic,.tl.test_email .ic{background:var(--okb);color:var(--ok)}.tl.error .ic{background:var(--badb);color:var(--bad)}.tl.test_run .ic{background:var(--warnb);color:var(--warn)}
.empty{text-align:center;padding:34px 10px;color:var(--mut)}.empty .ic{width:56px;height:56px;border-radius:18px;background:var(--bg);color:var(--ac);margin-bottom:8px}.empty .ic svg{width:28px;height:28px}
#toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:var(--tx);color:var(--bg);padding:10px 18px;border-radius:12px;display:none;max-width:90vw;z-index:30}
</style></head><body>
<header class="bar"><div><div class="logo" id="logo"></div><div><h1>Outreach Agent</h1><div class="sub" id="subtitle">Research, write, approve, send.</div></div>
<nav id="tabs"></nav><span class="sp"></span><span id="mode"></span><button id="themebtn" title="Light / dark"></button><button id="outbtn" title="Log out" style="display:none"></button></div></header>
<main><div id="view"></div></main><div id="toast"></div>
<script>
const BASE_PATH=__BASE_PATH__;
const $=s=>document.querySelector(s),sleep=ms=>new Promise(r=>setTimeout(r,ms));
const I={logout:'<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',spark:'<path d="m12 3 1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9Z"/><path d="M19 15v4M17 17h4"/>',
search:'<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',pen:'<path d="M12 20h9"/><path d="M16.4 3.6a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
check:'<path d="M20 6 9 17l-5-5"/>',send:'<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
mail:'<rect width="20" height="16" x="2" y="4" rx="2"/><path d="m22 7-10 6L2 7"/>',
bld:'<rect width="16" height="20" x="4" y="2" rx="2"/><path d="M9 22v-4h6v4M8 6h.01M12 6h.01M16 6h.01M8 10h.01M12 10h.01M16 10h.01M8 14h.01M12 14h.01M16 14h.01"/>',
sliders:'<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
moon:'<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',trash:'<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/>',
more:'<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>',
refresh:'<path d="M3 12a9 9 0 0 1 15-6.7L21 8M21 3v5h-5M21 12a9 9 0 0 1-15 6.7L3 16M3 21v-5h5"/>',
globe:'<circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2a15 15 0 0 1 0 20M12 2a15 15 0 0 0 0 20"/>',
alert:'<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4M12 17h.01"/>',
clock:'<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',copy:'<rect width="14" height="14" x="8" y="8" rx="2"/><path d="M4 16V6a2 2 0 0 1 2-2h10"/>',
pulse:'<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',plus:'<path d="M12 5v14M5 12h14"/>',x:'<path d="M18 6 6 18M6 6l12 12"/>',
reply:'<path d="M9 14 4 9l5-5"/><path d="M20 20v-7a4 4 0 0 0-4-4H4"/>',ban:'<circle cx="12" cy="12" r="10"/><path d="m4.9 4.9 14.2 14.2"/>',
user:'<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',shield:'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/>',
list:'<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',inbox:'<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.7 4H7.3a2 2 0 0 0-1.8 1.1Z"/>',
key:'<circle cx="7.5" cy="15.5" r="4.5"/><path d="m10.7 12.3 9.8-9.8M16 7l3 3"/>',eye:'<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>'};
function ic(n){const s=document.createElement("span");s.className="ic";s.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'+I[n]+"</svg>";return s}
function h(t,a,...k){const e=document.createElement(t);for(const[x,v]of Object.entries(a||{})){if(v===false||v==null)continue;if(x.startsWith("on"))e[x]=v;else if(x==="class")e.className=v;else e.setAttribute(x,v===true?"":v)}
for(const c of k.flat(9))if(c!=null&&c!==false)e.append(c.nodeType?c:document.createTextNode(c));return e}
const B=(icon,label,cls,fn,x)=>h("button",{class:cls||"",onclick:fn,...(x||{})},icon&&ic(icon),label);
async function api(p,m="GET",b){const r=await fetch(BASE_PATH+p,{method:m,headers:{"Content-Type":"application/json"},body:b?JSON.stringify(b):undefined});
if(r.status===401){location.href="/login";throw new Error("Please log in")}
const j=await r.json();if(!r.ok)throw new Error(j.error||"Something went wrong");return j}
let tt;function toast(m,err){const t=$("#toast");t.textContent=m;t.style.background=err?"var(--bad)":"";t.style.color=err?"#fff":"";t.style.display="block";clearTimeout(tt);tt=setTimeout(()=>t.style.display="none",err?8000:3500)}
function theme(t){document.documentElement.dataset.theme=t;$("#themebtn").replaceChildren(ic(t==="dark"?"sun":"moon"));try{localStorage.setItem("theme",t)}catch(e){}}
let saved=null;try{saved=localStorage.getItem("theme")}catch(e){}
theme(saved||"light");$("#themebtn").onclick=()=>theme(document.documentElement.dataset.theme==="dark"?"light":"dark");$("#logo").append(ic("spark"));$("#outbtn").replaceChildren(ic("logout"),"Log out");$("#outbtn").onclick=async()=>{await fetch("/logout",{method:"POST",headers:{"Content-Type":"application/json"}});location.href="/login"};
let S=null,tab="leads",filter="all",query="",RESULT=null;
const fmt=t=>{try{return new Date(t.replace(" ","T")+(/[zZ]|\+/.test(t)?"":"Z")).toLocaleString([],{dateStyle:"medium",timeStyle:"short"})}catch(e){return t}};
function setTab(t){if(S&&S.demo_mode&&t==="settings")return;tab=t;paintTabs();({leads:leadsShell,activity:activityView,settings:settingsView})[t]()}
function paintTabs(){const a=[["leads","bld","Companies"],["activity","pulse","Activity"],["settings","sliders","Settings"]].filter(x=>!(S&&S.demo_mode&&x[0]==="settings"));$("#tabs").replaceChildren(...a.map(([k,i,l])=>B(i,l,tab===k?"on":"",()=>setTab(k))))}
function paintMode(){if(S.demo_mode){$("#mode").replaceChildren(h("span",{class:"chip c-ok",title:"Fictional sample data. Sending and account settings are disabled."},ic("shield"),"Recruiter demo"));$("#subtitle").textContent="Explore company research and AI email drafting — demo data only."}else{$("#mode").replaceChildren(h("span",{class:"chip "+(S.live?"c-bad":"c-ok"),title:S.live?"Emails are really sent":"Nothing is sent"},ic(S.live?"send":"shield"),S.live?"Live sending":"Test mode"))}}
async function load(){S=await api("/api/state");paintMode();paintTabs();$("#outbtn").style.display=S.auth?"":"none";if(tab==="leads")leadsData();else if(tab==="activity")activityView()}
async function run(btn,p,b,msg){if(btn)btn.disabled=true;try{const r=await api(p,"POST",b);if(msg)toast(msg);await load();return r}
catch(e){if(!e.message.startsWith("Low match"))toast(e.message,true);await load();return{error:e.message}}}
const LBL={new:"New",researched:"Researched",drafted:"Draft ready",contacted:"Contacted",replied:"Replied",do_not_contact:"Do not contact",closed:"Closed"};
const stage=l=>{const e=l.emails.filter(x=>x.step===0&&x.status!=="rejected");return e.some(x=>x.status==="sent")?4:e.some(x=>x.status==="approved")?3:e.length?2:l.brief?1:0};
const polling=new Set();
async function poll(id){if(polling.has(id))return;polling.add(id);try{for(;;){const j=await api("/api/job/"+id),el=$("#job-"+id);if(el)paintJob(el,j);if(j.status!=="running")break;await sleep(1000)}}catch(e){}finally{polling.delete(id);await load()}}
function paintJob(el,j){el.replaceChildren(h("div",{},h("span",{class:"spin"}),h("b",{},(j.kind==="research"?"Researching the company":"Writing the email")+"… "+j.elapsed+"s")),h("div",{class:"mut"},"Usually 30–90 seconds. You can keep using the page."),...j.log.map(x=>h("div",{class:"log"},"• "+x)))}
function jobBox(l){const j=l.job;if(!j)return null;if(j.status==="error")return h("div",{class:"job err"},h("b",{},"That didn’t work"),h("div",{},j.error),h("div",{class:"row"},B("x","Dismiss","",e=>run(e.currentTarget,"/api/job/"+l.id+"/dismiss"))));
const el=h("div",{class:"job",id:"job-"+l.id});paintJob(el,j);setTimeout(()=>poll(l.id),0);return el}
const PH=["Your Name","Your Company","Your business address"];
function emailBox(e,l){const s=h("input",{value:e.subject||"",disabled:e.status==="sent"}),b=h("textarea",{disabled:e.status==="sent"});b.value=e.body||"";const sent=e.status==="sent",ph=()=>PH.some(p=>(s.value+b.value).includes(p));
const save=()=>api("/api/email/"+e.id+"/edit","POST",{subject:s.value,body:b.value});const words=(e.body||"").split(/\s+/).filter(Boolean).length;
return h("div",{class:"em"},h("div",{class:"ttl"},h("b",{},e.step===0?"Your email":"Follow-up "+e.step),h("span",{},h("span",{class:"chip"},words+" words")," ",
sent?h("span",{class:"chip c-ok"},ic("check"),"Sent "+fmt(e.sent_at)):h("span",{class:"chip "+(e.status==="approved"?"c-ok":"c-warn")},e.status==="approved"?(S.demo_mode?"Reviewed":"Approved"):"Needs your approval"))),
ph()&&h("div",{class:"alert bad",style:"margin:10px 0 0"},ic("alert"),h("div",{},"This email still has placeholder text (like “Your Name”). Fill in Settings, then discard it and write a new one.")),
l.fit!=null&&l.fit<4&&!sent&&h("div",{class:"alert warn",style:"margin:10px 0 0"},ic("alert"),h("div",{},"Low match: the AI found little about this company, so the email may be generic. Read it carefully.")),
h("label",{style:"margin-top:10px"},"Subject"),s,h("label",{style:"margin-top:10px"},"Message"),b,
!sent&&h("div",{class:"row"},e.status==="draft"&&B("check",S.demo_mode?"Mark reviewed":"Approve","p",async ev=>{const t=ev.currentTarget;if(ph())return toast("Fix the placeholder text first.",true);t.disabled=true;try{await save()}catch(x){}run(t,"/api/email/"+e.id+"/approve",{},S.demo_mode?"Marked reviewed. No email will be sent.":"Approved. Now press Send approved emails.")}),
B("pen","Save changes","",async ev=>{const t=ev.currentTarget;t.disabled=true;try{await save();toast("Saved")}catch(x){toast(x.message,true)}t.disabled=false}),
B("copy","Copy","",()=>{navigator.clipboard.writeText(s.value+"\n\n"+b.value).then(()=>toast("Copied"))}),
B("trash","Discard","no",ev=>run(ev.currentTarget,"/api/email/"+e.id+"/reject",{},"Email discarded"))))}
function briefBox(br){if(!br)return null;const L=(t,a)=>a&&a.length?[h("b",{},t),h("ul",{},a.map(x=>h("li",{},x)))]:null;
return h("details",{},h("summary",{},"What the AI found out"),h("p",{},br.company_summary),h("p",{},h("b",{},"Best reason to reach out: "),br.best_angle),L("What they might need",br.likely_needs),L("Recent news",br.recent_signals),
(br.evidence_urls||[]).length?h("div",{class:"mut"},"Sources: ",br.evidence_urls.map(u=>/^https?:\/\//.test(u)?[h("a",{href:u,target:"_blank",rel:"noopener"},u)," "]:null)):null)}
async function draft(btn,l){const r=await run(btn,"/api/lead/"+l.id+"/draft",{});if(r.error&&r.error.startsWith("Low match")&&confirm(r.error+"\n\nThe email may be generic. Write it anyway?"))await run(null,"/api/lead/"+l.id+"/draft",{force:true})}
function nextStep(l,st){const low=l.fit!=null&&l.fit<4;
if(st===0)return h("div",{class:"next"},h("p",{},"The AI will browse their website and search the web to learn what they do."),B("search","Step 1: Research this company","p",e=>run(e.currentTarget,"/api/lead/"+l.id+"/research",{})));
if(st===1)return h("div",{class:"next"},h("p",{},low?"Very little was found, so this may not be a good lead. Check the website address, or try another company.":"Research done. The AI can now write a personal email from what it found."),B("pen","Step 2: Write the email",low?"":"p",e=>draft(e.currentTarget,l)));
if(st===2)return h("div",{class:"next"},h("p",{},S.demo_mode?"Review, edit and copy the draft. Mark it reviewed to explore the approval step; sending is disabled.":"Read the email below. Edit anything you like, then press Approve."));
if(st===3)return h("div",{class:"next"},h("p",{},S.demo_mode?"Marked reviewed in the demo. No email has been sent.":"Approved. Press “Send approved emails” at the top of the Companies page when you are ready."));
return h("div",{class:"next"},h("p",{},S.demo_mode?"Demo only — email sending is disabled.":"Sent. If they do not reply, press “Suggest follow-ups” in a few days."))}
function menu(l){const b=(i,t,fn,c)=>B(i,t,c,e=>{const d=e.currentTarget.closest("details");d.open=false;fn(e)});
return h("details",{class:"more"},h("summary",{},ic("more")),h("div",{class:"menu"},b("reply","They replied",e=>run(null,"/api/lead/"+l.id+"/replied",{},"Marked as replied. No more follow-ups.")),
b("ban","Do not contact again",e=>run(null,"/api/lead/"+l.id+"/dnc",{},"Won’t contact them again"),"no"),b("refresh","Start over",e=>run(null,"/api/lead/"+l.id+"/reopen",{},"Reset")),
b("trash","Remove this company",e=>confirm("Remove "+l.company+" and its emails?")&&run(null,"/api/lead/"+l.id+"/delete",{},"Removed"),"no")))}
function leadCard(l){const st=stage(l),fc=l.fit==null?"":l.fit>=7?"c-ok":l.fit>=4?"c-warn":"c-bad";
return h("div",{class:"card"},h("div",{class:"ttl"},h("div",{},h("div",{class:"nm"},l.company),h("div",{class:"mut"},[l.name,l.website,l.email].filter(Boolean).join(" · ")||"No contact details")),
h("div",{style:"display:flex;gap:6px;align-items:center;flex-wrap:wrap"},l.fit!=null&&h("span",{class:"chip "+fc},"Match "+l.fit+"/10"),h("span",{class:"chip"},LBL[l.status]||l.status),menu(l))),
h("div",{class:"steps"},["Research","Write","Review",S.demo_mode?"Demo":"Send"].map((t,i)=>h("div",{class:"st "+(i<st?"done":i===st?"cur":"")},(i<st?"✓ ":"")+t))),
jobBox(l)||(["replied","do_not_contact"].includes(l.status)?h("div",{class:"next"},"Marked “"+LBL[l.status]+"”. Use the ⋯ menu → Start over to reopen."):nextStep(l,st)),
briefBox(l.brief),l.emails.filter(e=>e.status!=="rejected").map(e=>emailBox(e,l)))}
const FIL=[["all","All",l=>1],["todo","To do",l=>stage(l)<2&&!["replied","do_not_contact"].includes(l.status)],["review","Needs approval",l=>stage(l)===2],["ready","Ready to send",l=>stage(l)===3],["sent","Sent",l=>stage(l)===4]];
function leadsShell(){const g=(id,l,ph)=>h("div",{},h("label",{for:id},l),h("input",{id,placeholder:ph}));
$("#view").replaceChildren(h("div",{id:"alerts"}),h("div",{id:"result"}),h("div",{id:"tiles",class:"tiles"}),
h("div",{class:"card"},h("b",{},"Add a company"),h("div",{class:"grid",style:"margin-top:10px"},g("company","Company name *","e.g. Bright Dental"),g("name","Contact person","e.g. Sarah"),g("website","Website","https://brightdental.co.za"),g("email","Their email","info@brightdental.co.za")),
h("div",{class:"row"},B("plus","Add company","p",async e=>{const r=await run(e.currentTarget,"/api/leads",{company:$("#company").value,name:$("#name").value,website:$("#website").value,email:$("#email").value},"Company added. Now press Research.");if(!r.error)["company","name","website","email"].forEach(i=>$("#"+i).value="")}))),
h("div",{class:"toolbar",id:"toolbar"}),h("div",{id:"list"}));if(S)leadsData()}
function showResult(r){RESULT=r;const el=$("#result");if(!el)return;const x=B("x","Close","",()=>{RESULT=null;el.replaceChildren()});
const L=(t,a)=>a.length?[h("b",{},t),h("ul",{},a.map(i=>h("li",{},i)))]:null;
el.replaceChildren(h("div",{class:"alert "+(!r.live?"warn":r.sent&&!r.errors.length?"ok":"info")},ic(!r.live?"alert":"send"),h("div",{class:"sp",style:"flex:1"},
!r.live?[h("b",{},"Test mode is ON, so nothing was sent."),h("div",{},r.approved+" approved email(s) were checked only. To really send, open Settings → Email delivery and switch to Live sending."),L("Skipped",r.skipped),h("div",{class:"row"},B("sliders","Open Settings","",()=>setTab("settings")))]
:[h("b",{},r.sent+" email(s) sent"),r.to.length?h("div",{},"Sent to: "+r.to.join(", ")):null,S.settings.bcc_self?h("div",{},"A copy of each email also went to your own inbox as confirmation."):h("div",{},"Check the Sent folder of your email account. You can turn on copies to yourself in Settings."),L("Skipped",r.skipped),L("Problems",r.errors)]),x))}
function leadsData(){const L=S.leads,ready=L.reduce((n,l)=>n+l.emails.filter(e=>e.status==="approved").length,0),sent=L.reduce((n,l)=>n+l.emails.filter(e=>e.status==="sent").length,0);
const al=[];if(!S.key_ok)al.push(h("div",{class:"alert bad"},ic("key"),h("div",{},h("b",{},S.demo_mode?"AI is temporarily unavailable.":"The AI key is missing."),h("div",{},S.demo_mode?"The demo administrator needs to restore the AI service. Please try again later.":"Open the .env file, add your GROQ_API_KEY, then restart this program."))));
if(!S.profile_ok&&!S.demo_mode)al.push(h("div",{class:"alert warn"},ic("user"),h("div",{class:"sp",style:"flex:1"},h("b",{},"Finish your details"),h("div",{},"Your name, company and real business address appear in every email. Until they are filled in, emails cannot be sent."),h("div",{class:"row"},B("sliders","Open Settings","",()=>setTab("settings"))))));
 if(S.demo_mode)al.push(h("div",{class:"alert info"},ic("shield"),h("div",{} ,h("b",{},"Public recruiter demo"),h("div",{},"Use fictional sample data only. This workspace is shared. AI usage is limited. Email sending, email-account settings and profile changes are disabled."))));
let hide=null;try{hide=localStorage.getItem("hideHelp")}catch(e){}
if(!hide)al.push(h("div",{class:"card"},h("div",{class:"ttl"},h("b",{},"How it works"),B("x","Hide","",()=>{try{localStorage.setItem("hideHelp","1")}catch(e){}leadsData()})),
h("div",{class:"how"},h("div",{},h("b",{},"1. Add a company"),"Name and website."),h("div",{},h("b",{},"2. Research"),"The AI learns what they do."),h("div",{},h("b",{},"3. Review"),"Edit the email, then approve."),h("div",{},h("b",{},S.demo_mode?"4. Review & copy":"4. Send"),S.demo_mode?"Explore the approval step. Nothing can be sent.":"Nothing goes out without your OK."))));
$("#alerts").replaceChildren(...al);if(RESULT)showResult(RESULT);
const T=(i,n,l)=>h("div",{class:"tile"},ic(i),h("div",{},h("b",{},n),h("span",{},l)));
$("#tiles").replaceChildren(T("bld",L.length,"Companies"),T("pen",L.filter(l=>stage(l)===2).length,"Need approval"),T("check",ready,S.demo_mode?"Reviewed drafts":"Ready to send"),T("send",sent,"Emails sent"),T("reply",L.filter(l=>l.status==="replied").length,"Replies"));
const q=$("#q"),keep=q?q.value:query;
$("#toolbar").replaceChildren(h("div",{style:"position:relative;flex:1;min-width:170px;max-width:240px"},h("input",{id:"q",placeholder:"Search companies",value:keep,oninput:e=>{query=e.target.value;paintList()}})),
...FIL.map(([k,t,f])=>B("",(S.demo_mode&&k==="ready"?"Reviewed":t)+" ("+L.filter(f).length+")","pill "+(filter===k?"on":""),()=>{filter=k;leadsData()})),h("span",{class:"sp"}),
S.demo_mode?B("shield","Email sending disabled in demo","",()=>{}, {disabled:true}):B("send","Send approved emails ("+ready+")","p",e=>run(e.currentTarget,"/api/send",{}).then(r=>r&&!r.error&&showResult(r)),{disabled:ready===0}),
B("refresh","Suggest follow-ups","",e=>run(e.currentTarget,"/api/followups",{}).then(r=>r&&!r.error&&toast(r.drafted+" follow-up(s) written"))));paintList()}
function paintList(){const f=FIL.find(x=>x[0]===filter)[2],q=query.toLowerCase(),rows=S.leads.filter(l=>f(l)&&(!q||(l.company+" "+(l.name||"")).toLowerCase().includes(q))).reverse();
$("#list").replaceChildren(...(rows.length?rows.map(leadCard):[h("div",{class:"card empty"},ic("bld"),h("div",{},h("b",{},S.leads.length?"Nothing matches this filter":"No companies yet")),h("div",{},S.leads.length?"Try another filter.":"Add your first company above to get started."))]))}
const AI={lead_added:"plus",researched:"search",drafted:"pen",approved:"check",discarded:"trash",sent:"send",test_run:"eye",error:"alert",test_email:"mail",settings:"sliders"};
async function activityView(){const rows=await api("/api/activity");if(tab!=="activity")return;
$("#view").replaceChildren(h("div",{class:"card"},h("div",{class:"ttl"},h("b",{},"Activity log"),h("span",{class:"mut"},"Every send is recorded here, with the time and address.")),
rows.length?rows.map(r=>h("div",{class:"tl "+r.kind},ic(AI[r.kind]||"clock"),h("div",{style:"flex:1"},h("div",{},h("b",{},r.company||"General"),"  ",r.detail),h("div",{class:"mut"},fmt(r.ts))))):h("div",{class:"empty"},ic("pulse"),h("div",{},"Nothing yet. Actions will show up here."))))}
function field(id,label,help,val,area,type){const i=h(area?"textarea":"input",{id,type:type||"text"});i.value=val||"";if(area)i.style.minHeight="80px";return h("div",{},h("label",{for:id},label),i,help&&h("div",{class:"help"},help))}
function settingsView(){const p=S.profile,e=S.settings;let live=e.live;
const seg=h("div",{class:"seg"}),paintSeg=()=>seg.replaceChildren(B("shield","Test mode (safe: nothing is sent)",live?"":"on",()=>{live=false;paintSeg()}),B("send","Live sending",live?"on live":"",()=>{live=true;paintSeg()}));paintSeg();
$("#view").replaceChildren(
h("div",{class:"card"},h("div",{class:"ttl"},h("b",{},"Your details")),h("div",{class:"help"},"These go into every email. The AI only uses what you write here and never invents facts."),
h("div",{class:"grid",style:"margin-top:12px"},field("p_name","Your name","",p.sender_name),field("p_co","Your company","",p.company)),
h("div",{style:"margin-top:12px"},field("p_what","What do you offer?","One or two sentences, in plain words.",p.what_we_do,1)),
h("div",{style:"margin-top:12px"},field("p_proof","Real results you can prove (optional)","One per line. Leave empty if you have none yet. Never invent these.",(p.proof_points||[]).filter(x=>!x.toLowerCase().startsWith("replace")).join("\n"),1)),
h("div",{class:"grid",style:"margin-top:12px"},field("p_cta","What should they do next?","Example: Open to a 15-minute call next week?",p.call_to_action),field("p_addr","Your business address","Required in the footer of business emails in many countries.",PH.some(x=>(p.mailing_address||"").includes(x))?"":p.mailing_address)),
h("div",{class:"row"},B("check","Save details","p",async()=>{try{await api("/api/profile","POST",{sender_name:$("#p_name").value,company:$("#p_co").value,what_we_do:$("#p_what").value,proof_points:$("#p_proof").value,call_to_action:$("#p_cta").value,mailing_address:$("#p_addr").value});toast("Saved");await load()}catch(x){toast(x.message,true)}}))),
h("div",{class:"card"},h("b",{},"Email delivery"),h("div",{class:"help"},"Connect the email account your messages are sent from. Gmail users: create an App Password (Google Account → Security → App passwords)."),
h("div",{style:"margin:12px 0"},seg),
h("div",{class:"grid"},field("s_host","Mail server","Gmail: smtp.gmail.com",e.smtp_host),field("s_port","Port","Usually 587",e.smtp_port,0,"number"),field("s_user","Your email address","",e.smtp_user),field("s_pass","Password / App password",e.has_password?"A password is saved. Leave empty to keep it.":"Stored only on this computer.","",0,"password"),field("s_from","Sender name shown to people","",e.from_name),field("s_lim","Daily send limit","Protects your email reputation.",e.daily_limit,0,"number")),
h("label",{style:"display:flex;gap:8px;align-items:center;margin-top:14px"},h("input",{type:"checkbox",id:"s_bcc",checked:e.bcc_self}),"Send me a copy of every email (this is your confirmation)"),
h("div",{class:"row"},B("check","Save email settings","p",async()=>{try{await api("/api/settings","POST",{live,smtp_host:$("#s_host").value,smtp_port:$("#s_port").value,smtp_user:$("#s_user").value,smtp_password:$("#s_pass").value,from_name:$("#s_from").value,daily_limit:$("#s_lim").value,bcc_self:$("#s_bcc").checked});toast(live?"Saved. Live sending is ON":"Saved. Test mode");await load();settingsView()}catch(x){toast(x.message,true)}}),
B("mail","Send a test email to myself","",async ev=>{const t=ev.currentTarget;t.disabled=true;try{const r=await api("/api/settings/test","POST",{});toast("Test email sent to "+r.to+". Check your inbox.")}catch(x){toast(x.message,true)}t.disabled=false})),
h("div",{class:"help",style:"margin-top:10px"},"Sent today: "+S.sent_today+" of "+e.daily_limit)))}
paintTabs();load().then(()=>setTab("leads")).catch(e=>toast(e.message,true));
</script></body></html>
'''

if __name__ == "__main__":
    if DEMO_MODE and auth.ENABLED:
        raise SystemExit("Do not set APP_PASSWORD in the public demo environment.")
    if not DEMO_MODE and not auth.ENABLED and HOST not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("APP_PASSWORD is required when HOST is not 127.0.0.1.\n"
                         "Add APP_PASSWORD=<at least 10 characters> to your .env, or set HOST=127.0.0.1 for local-only use.")
    if auth.ENABLED and len(auth.PASSWORD) < 10:
        raise SystemExit("APP_PASSWORD must be at least 10 characters.")
    print(f"Outreach Agent listening on {HOST}:{PORT}  mode {'PUBLIC DEMO' if DEMO_MODE else ('login ON' if auth.ENABLED else 'OFF (local only)')}", flush=True)
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
