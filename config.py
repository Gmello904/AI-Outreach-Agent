import os, json, shutil
from dotenv import load_dotenv

load_dotenv(override=True)   # a local .env wins over machine-wide environment variables

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.getenv("DATA_DIR", HERE)          # on AWS: a persistent volume, e.g. /data
# Public recruiter demo must never point at the private workspace or app directory.
DEMO_MODE = os.getenv("DEMO_MODE", "false").lower() in ("1", "true", "yes")
if DEMO_MODE:
    if not os.getenv("DATA_DIR") or not os.path.isabs(DATA_DIR):
        raise SystemExit("DEMO_MODE requires an explicit absolute DATA_DIR.")
    demo_dir = os.path.realpath(DATA_DIR)
    for protected_dir in (os.path.realpath(HERE), os.path.realpath("/data")):
        overlap = os.path.commonpath([demo_dir, protected_dir])
        if overlap in (demo_dir, protected_dir):
            raise SystemExit("DEMO_MODE must use a directory separate from the app and private /data volume.")
os.makedirs(DATA_DIR, exist_ok=True)

API_KEY = os.getenv("GROQ_API_KEY", "")
BASE_URL = os.getenv("BASE_URL", "https://api.groq.com/openai/v1")
MODEL = os.getenv("MODEL", "openai/gpt-oss-120b")
SEND_LIVE = os.getenv("SEND_LIVE", "false").lower() == "true"
FOLLOWUP_DAYS = [int(x) for x in os.getenv("FOLLOWUP_DAYS", "3,7").split(",")]
DB_PATH = os.getenv("DB_PATH", os.path.join(DATA_DIR, "outreach.db"))

HOST = os.getenv("HOST", "0.0.0.0")             # listen on all interfaces (needed on AWS)
PORT = int(os.getenv("PORT", "8000"))

# Public recruiter demo must use its own persistent directory and database.
PUBLIC_BASE_PATH = os.getenv("PUBLIC_BASE_PATH", "").rstrip("/")
if PUBLIC_BASE_PATH and not PUBLIC_BASE_PATH.startswith("/"):
    raise SystemExit("PUBLIC_BASE_PATH must start with '/'.")
if DEMO_MODE:
    if not os.getenv("DATA_DIR") or not os.path.isabs(DATA_DIR):
        raise SystemExit("DEMO_MODE requires an explicit absolute DATA_DIR.")
    demo_dir = os.path.realpath(DATA_DIR)
    for protected_dir in (os.path.realpath(HERE), os.path.realpath("/data")):
        overlap = os.path.commonpath([demo_dir, protected_dir])
        if overlap in (demo_dir, protected_dir):
            raise SystemExit("DEMO_MODE must use a directory separate from the app and private /data volume.")
    if not os.getenv("DB_PATH") or os.path.commonpath(
        [demo_dir, os.path.realpath(DB_PATH)]
    ) != demo_dir:
        raise SystemExit("DEMO_MODE requires DB_PATH inside its separate DATA_DIR.")

PROFILE_PATH = os.path.join(DATA_DIR, "profile.json")
if not os.path.exists(PROFILE_PATH):             # first run on a fresh volume
    shutil.copy(os.path.join(HERE, "profile.json"), PROFILE_PATH)
with open(PROFILE_PATH) as f:
    PROFILE = json.load(f)
