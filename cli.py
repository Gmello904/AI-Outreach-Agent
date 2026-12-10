import argparse, json
import db, mailer
from config import FOLLOWUP_DAYS
import settings
SEND_LIVE = settings.get()["live"]
MIN_FIT = 4

def cmd_add(a):
    print("Lead id:", db.add_lead(a.name, a.company, a.website, a.email))

def cmd_list(_):
    for l in db.list_leads():
        print(f"#{l['id']:<3} {l['status']:<14} {l['company']} ({l['email'] or 'no email'})")

def cmd_research(a):
    import agent
    lead = db.get_lead(a.lead_id)
    brief = agent.research_lead(lead)
    db.save_research(a.lead_id, brief)
    print(json.dumps(brief, indent=2))

def cmd_draft(a):
    import agent
    lead = db.get_lead(a.lead_id)
    if not lead["research"]:
        return print("Run research first.")
    try:
        fit = json.loads(lead["research"]).get("fit_score", 0)
    except Exception:
        fit = 0
    if fit < MIN_FIT and not a.force:
        return print(f"Fit score is {fit} (minimum {MIN_FIT}). Research found too little to personalise an "
                     "email honestly. Pick a better lead, or run `draft <id> --force` to override.")
    subject, body = agent.draft_initial(lead)
    eid = db.save_email(a.lead_id, 0, subject, body)
    print(f"Draft email #{eid}\nSubject: {subject}\n\n{body}")

def cmd_review(_):
    import sqlite3
    with db.conn() as c:
        for e in c.execute("SELECT * FROM emails WHERE status='draft'"):
            print(f"--- email #{e['id']} (lead #{e['lead_id']}, step {e['step']}) ---\n"
                  f"Subject: {e['subject']}\n\n{e['body']}\n")

def cmd_approve(a):
    db.set_email_status(a.email_id, "approved"); print("Approved.")

def cmd_reject(a):
    db.set_email_status(a.email_id, "rejected"); print("Rejected.")

def cmd_send(_):
    with db.conn() as c:
        approved = c.execute("SELECT * FROM emails WHERE status='approved'").fetchall()
    for e in approved:
        lead = db.get_lead(e["lead_id"])
        if lead["status"] in ("replied", "do_not_contact", "closed") or not lead["email"]:
            print(f"Skipping email #{e['id']} (lead status/email)"); continue
        if mailer.send_email(lead["email"], e["subject"], e["body"]):
            db.set_email_status(e["id"], "sent"); db.mark_contacted(lead["id"])
    if not SEND_LIVE:
        print("Dry run only. Set SEND_LIVE=true in .env to really send.")

def cmd_followups(_):
    import agent
    for lead, step in db.due_followups(FOLLOWUP_DAYS):
        subject, body = agent.draft_followup(lead, db.emails_for(lead["id"]), step)
        eid = db.save_email(lead["id"], step, subject, body)
        print(f"Drafted follow-up #{step} (email #{eid}) for {lead['company']}. Review it with `review`.")

def cmd_replied(a):
    db.set_status(a.lead_id, "replied"); print("Marked replied; follow-ups stopped.")

def cmd_dnc(a):
    db.set_status(a.lead_id, "do_not_contact"); print("Marked do-not-contact.")

p = argparse.ArgumentParser(description="AI Outreach Agent")
s = p.add_subparsers(required=True)
x = s.add_parser("add"); x.add_argument("--name"); x.add_argument("--company", required=True)
x.add_argument("--website"); x.add_argument("--email"); x.set_defaults(f=cmd_add)
s.add_parser("list").set_defaults(f=cmd_list)
x = s.add_parser("draft"); x.add_argument("lead_id", type=int); x.add_argument("--force", action="store_true"); x.set_defaults(f=cmd_draft)
for n, f in [("research", cmd_research), ("replied", cmd_replied), ("dnc", cmd_dnc)]:
    x = s.add_parser(n); x.add_argument("lead_id", type=int); x.set_defaults(f=f)
s.add_parser("review").set_defaults(f=cmd_review)
for n, f in [("approve", cmd_approve), ("reject", cmd_reject)]:
    x = s.add_parser(n); x.add_argument("email_id", type=int); x.set_defaults(f=f)
s.add_parser("send").set_defaults(f=cmd_send)
s.add_parser("followups").set_defaults(f=cmd_followups)

if __name__ == "__main__":
    a = p.parse_args(); a.f(a)
