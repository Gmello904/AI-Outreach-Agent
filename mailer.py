import smtplib, socket
from email.message import EmailMessage
from email.utils import formataddr
import settings

def friendly(e):
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return ("Login failed. Gmail needs an App Password (Google Account > Security > App passwords), "
                "not your normal password.")
    if isinstance(e, (socket.gaierror, ConnectionRefusedError, TimeoutError, smtplib.SMTPConnectError, socket.timeout)):
        return "Could not reach the mail server. Check the server address, port and your internet connection."
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return "The mail server rejected the recipient address."
    return f"{type(e).__name__}: {e}"

def send_email(to: str, subject: str, body: str, force: bool = False) -> bool:
    """Returns True if really sent, False in test mode (unless force=True)."""
    s = settings.get()
    if not s["live"] and not force:
        print(f"[TEST MODE] would send to {to}\nSubject: {subject}\n{body}\n")
        return False
    msg = EmailMessage()
    msg["From"] = formataddr((s["from_name"] or "", s["smtp_user"]))
    msg["To"], msg["Subject"] = to, subject
    if s.get("bcc_self") and s["smtp_user"].lower() != to.lower():
        msg["Bcc"] = s["smtp_user"]          # your own copy = your confirmation
    msg.set_content(body)
    port = int(s["smtp_port"])
    if port == 465:
        server = smtplib.SMTP_SSL(s["smtp_host"], port, timeout=20)
    else:
        server = smtplib.SMTP(s["smtp_host"], port, timeout=20); server.starttls()
    with server:
        server.login(s["smtp_user"], s["smtp_password"])
        server.send_message(msg)
    return True
