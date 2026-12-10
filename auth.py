import os, hmac, hashlib, time, threading

PASSWORD = os.getenv("APP_PASSWORD", "")
ENABLED = bool(PASSWORD)
SECRET = hashlib.sha256(("outreach-session|" + os.getenv("SECRET_KEY", PASSWORD)).encode()).digest()
TTL = 12 * 3600
MAX_FAILS, WINDOW = 5, 300
_fails, _lock = {}, threading.Lock()

def make_token():
    exp = str(int(time.time()) + TTL)
    return exp + "." + hmac.new(SECRET, exp.encode(), hashlib.sha256).hexdigest()

def valid_token(tok):
    try:
        exp, sig = tok.split(".", 1)
        good = hmac.new(SECRET, exp.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, good) and int(exp) > time.time()
    except Exception:
        return False

def check_password(pw):
    return ENABLED and hmac.compare_digest(pw.encode(), PASSWORD.encode())

def locked(ip):
    with _lock:
        recent = [t for t in _fails.get(ip, []) if time.time() - t < WINDOW]
        _fails[ip] = recent
        return len(recent) >= MAX_FAILS

def fail(ip):
    with _lock:
        _fails.setdefault(ip, []).append(time.time())

def clear(ip):
    with _lock:
        _fails.pop(ip, None)
