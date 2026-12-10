import json, os

from config import DATA_DIR
PATH = os.path.join(DATA_DIR, "settings.json")

def _defaults():
    return {"live": os.getenv("SEND_LIVE", "false").lower() == "true",
            "smtp_host": os.getenv("SMTP_HOST", "smtp.gmail.com"),
            "smtp_port": int(os.getenv("SMTP_PORT", 587)),
            "smtp_user": os.getenv("SMTP_USER", ""),
            "smtp_password": os.getenv("SMTP_PASSWORD", ""),
            "from_name": os.getenv("FROM_NAME", ""),
            "bcc_self": True, "daily_limit": 20}

def get():
    s = _defaults()
    try:
        with open(PATH) as f:
            s.update(json.load(f))
    except Exception:
        pass
    return s

def save(s):
    with open(PATH, "w") as f:
        json.dump(s, f, indent=2)

def complete(s=None):
    s = s or get()
    return bool(s["smtp_host"] and s["smtp_user"] and s["smtp_password"])

def public():
    s = get()
    return {**{k: v for k, v in s.items() if k != "smtp_password"}, "has_password": bool(s["smtp_password"])}
