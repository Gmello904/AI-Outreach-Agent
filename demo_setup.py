"""Initialize an isolated, fictional recruiter-demo workspace."""
import json
import os
import shutil

from config import DATA_DIR, PROFILE_PATH, DEMO_MODE
import db

if not DEMO_MODE:
    raise SystemExit("Set DEMO_MODE=true before running demo_setup.py.")

demo_profile = os.path.join(os.path.dirname(__file__), "demo_profile.json")
shutil.copyfile(demo_profile, PROFILE_PATH)

# Always start with safe, non-deliverable email settings.
with open(os.path.join(DATA_DIR, "settings.json"), "w") as f:
    json.dump({
        "live": False, "smtp_host": "", "smtp_port": 587, "smtp_user": "",
        "smtp_password": "", "from_name": "Northstar Demo Studio",
        "bcc_self": False, "daily_limit": 0
    }, f, indent=2)

if not db.list_leads():
    samples = [
        {
            "name": "Taylor Example",
            "company": "BrightPath Solar (Sample)",
            "website": "https://example.com",
            "email": "partnerships@brightpath.example",
            "research": {
                "fit_score": 8,
                "company_summary": "Fictional solar-energy business used only to demonstrate the research and drafting workflow.",
                "best_angle": "Offer a simple way to automate inbound enquiries and follow-up with prospective customers.",
                "likely_needs": ["Lead qualification", "Faster enquiry response", "Customer follow-up"],
                "recent_signals": ["No real company news — this is fictional sample data."],
                "evidence_urls": []
            }
        },
        {
            "name": "Morgan Demo",
            "company": "Cedarline Logistics (Sample)",
            "website": "https://example.com",
            "email": "hello@cedarline.example",
            "research": {
                "fit_score": 7,
                "company_summary": "Fictional logistics company used to demonstrate how a lead record can contain a research brief.",
                "best_angle": "Explore automation for quote requests, customer updates and routine reporting.",
                "likely_needs": ["Quote-request handling", "Customer communication", "Operations reporting"],
                "recent_signals": ["No real company news — this is fictional sample data."],
                "evidence_urls": []
            }
        },
        {
            "name": "Casey Sample",
            "company": "Greenleaf Learning (Sample)",
            "website": "https://example.com",
            "email": "contact@greenleaf.example",
            "research": {
                "fit_score": 9,
                "company_summary": "Fictional education provider used as a sample record in the public recruiter demo.",
                "best_angle": "Demonstrate how a personalised introduction could discuss automating learner enquiries and administrative follow-up.",
                "likely_needs": ["Learner enquiry management", "Administrative automation", "Reporting"],
                "recent_signals": ["No real company news — this is fictional sample data."],
                "evidence_urls": []
            }
        }
    ]
    for sample in samples:
        lid = db.add_lead(sample["name"], sample["company"], sample["website"], sample["email"])
        db.save_research(lid, sample["research"])
        db.log("demo_seeded", lid, "Fictional recruiter-demo sample record")

    # A sample draft lets recruiters inspect editing, approval and copy features immediately.
    first = db.list_leads()[0]
    db.save_email(
        first["id"], 0,
        "A simple way to streamline customer enquiries",
        "Hi Taylor,\\n\\nI’m reaching out from Northstar Demo Studio. We help growing businesses explore practical automation for handling enquiries and following up with prospective customers.\\n\\nFor a solar business such as BrightPath Solar, a more organised enquiry workflow could help the team respond consistently and keep opportunities visible.\\n\\nWould you be open to a short 15-minute introductory call?\\n\\nKind regards,\\nJordan Lee\\nNorthstar Demo Studio\\n\\nDEMO DRAFT — fictional company and contact details; do not send."
    )
print("Recruiter demo workspace initialized at:", DATA_DIR)
print("Sample companies:", len(db.list_leads()))
