import sqlite3, json
from datetime import datetime, timedelta
from config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, company TEXT NOT NULL, website TEXT, email TEXT,
  status TEXT DEFAULT 'new',  -- new, researched, drafted, contacted, replied, closed, do_not_contact
  research TEXT,              -- JSON brief
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS emails (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lead_id INTEGER NOT NULL REFERENCES leads(id),
  step INTEGER NOT NULL,      -- 0 = initial, 1+ = follow-ups
  subject TEXT, body TEXT,
  status TEXT DEFAULT 'draft', -- draft, approved, sent, rejected
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  sent_at TEXT
);
CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT DEFAULT CURRENT_TIMESTAMP,
  kind TEXT, lead_id INTEGER, detail TEXT
);
"""

def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c

def add_lead(name, company, website, email):
    with conn() as c:
        cur = c.execute("INSERT INTO leads(name,company,website,email) VALUES(?,?,?,?)",
                        (name, company, website, email))
        return cur.lastrowid

def get_lead(lead_id):
    with conn() as c:
        return c.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()

def list_leads():
    with conn() as c:
        return c.execute("SELECT * FROM leads ORDER BY id").fetchall()

def set_status(lead_id, status):
    with conn() as c:
        c.execute("UPDATE leads SET status=? WHERE id=?", (status, lead_id))

def save_research(lead_id, brief: dict):
    with conn() as c:
        c.execute("UPDATE leads SET research=?, status='researched' WHERE id=?",
                  (json.dumps(brief), lead_id))

def save_email(lead_id, step, subject, body):
    with conn() as c:
        cur = c.execute("INSERT INTO emails(lead_id,step,subject,body) VALUES(?,?,?,?)",
                        (lead_id, step, subject, body))
        if step == 0:
            c.execute("UPDATE leads SET status='drafted' WHERE id=?", (lead_id,))
        return cur.lastrowid

def emails_for(lead_id):
    with conn() as c:
        return c.execute("SELECT * FROM emails WHERE lead_id=? ORDER BY step, id", (lead_id,)).fetchall()

def get_email(email_id):
    with conn() as c:
        return c.execute("SELECT * FROM emails WHERE id=?", (email_id,)).fetchone()

def set_email_status(email_id, status):
    with conn() as c:
        if status == "sent":
            c.execute("UPDATE emails SET status='sent', sent_at=? WHERE id=?",
                      (datetime.utcnow().isoformat(), email_id))
        else:
            c.execute("UPDATE emails SET status=? WHERE id=?", (status, email_id))

def mark_contacted(lead_id):
    set_status(lead_id, "contacted")

def due_followups(followup_days, now=None):
    """Leads that were contacted, haven't replied, and are due their next follow-up."""
    now = now or datetime.utcnow()
    due = []
    with conn() as c:
        leads = c.execute("SELECT * FROM leads WHERE status='contacted'").fetchall()
        for lead in leads:
            sent = c.execute("SELECT * FROM emails WHERE lead_id=? AND status='sent' ORDER BY step",
                             (lead["id"],)).fetchall()
            pending = c.execute("SELECT 1 FROM emails WHERE lead_id=? AND status IN ('draft','approved')",
                                (lead["id"],)).fetchone()
            if not sent or pending:
                continue
            next_step = max(e["step"] for e in sent) + 1
            if next_step > len(followup_days):
                continue
            first_sent = datetime.fromisoformat(sent[0]["sent_at"])
            if now >= first_sent + timedelta(days=followup_days[next_step - 1]):
                due.append((lead, next_step))
    return due

def update_email(email_id, subject, body):
    with conn() as c:
        c.execute("UPDATE emails SET subject=?, body=? WHERE id=? AND status!='sent'",
                  (subject, body, email_id))

def delete_lead(lead_id):
    with conn() as c:
        c.execute("DELETE FROM emails WHERE lead_id=?", (lead_id,))
        c.execute("DELETE FROM leads WHERE id=?", (lead_id,))

def reopen_lead(lead_id):
    with conn() as c:
        c.execute("UPDATE leads SET status=CASE WHEN research IS NULL THEN 'new' ELSE 'researched' END WHERE id=?",
                  (lead_id,))

def log(kind, lead_id=None, detail=""):
    with conn() as c:
        c.execute("INSERT INTO activity(kind,lead_id,detail) VALUES(?,?,?)", (kind, lead_id, detail))

def recent_activity(limit=100):
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT a.ts,a.kind,a.detail,l.company FROM activity a LEFT JOIN leads l ON l.id=a.lead_id "
            "ORDER BY a.id DESC LIMIT ?", (limit,))]

def sent_today():
    with conn() as c:
        return c.execute("SELECT COUNT(*) FROM emails WHERE status='sent' AND date(sent_at)=date('now')").fetchone()[0]
