import json, re, time, threading
from openai import OpenAI, RateLimitError, BadRequestError
from config import API_KEY, BASE_URL, MODEL, PROFILE
from tools import RESEARCH_TOOLS, SUBMIT_RESEARCH, WRITE_EMAIL, run_client_tool

if not API_KEY:
    raise SystemExit("GROQ_API_KEY is missing. Add it to your .env file.")

client = OpenAI(api_key=API_KEY, base_url=BASE_URL, timeout=60, max_retries=1)

_tl = threading.local()          # lets the web page watch progress

def say(msg):
    print("  " + msg)
    cb = getattr(_tl, "cb", None)
    if cb:
        cb(msg)

def _friendly(name, args):
    v = next(iter(args.values()), "")
    if name == "web_search": return f"Searching the web: {v}"
    if name == "fetch_page": return f"Reading {v}"
    return name

def chat(**kwargs):
    """Call the API, waiting and retrying if the free tier rate-limits us."""
    for attempt in range(5):
        try:
            return client.chat.completions.create(model=MODEL, **kwargs)
        except RateLimitError:
            wait = 15 * (attempt + 1)
            say(f"The free AI plan is busy. Waiting {wait}s, then trying again...")
            time.sleep(wait)
    raise RuntimeError("Still rate limited after retries")

RESEARCH_SYSTEM = """You are a B2B sales researcher. Given a lead, find out what the company does,
any recent verifiable developments, and what needs they plausibly have that the sender can help with.
Your ONLY tools are web_search, fetch_page and submit_research. Try the lead's own website first.
Rules: only report facts you actually found; cite URLs; never invent news or numbers.
If evidence is thin, say so and give a low fit_score. Finish by calling submit_research."""

def research_lead(lead, max_turns=8) -> dict:
    prompt = (f"Lead: {lead['name'] or 'unknown contact'} at {lead['company']}\n"
              f"Website: {lead['website'] or 'unknown'}\n\n"
              f"What the sender offers: {PROFILE['what_we_do']}\n"
              "Research this company using at most 5 tool calls, then submit a brief. "
              "If you can't confidently identify the right company, say so in the brief and give fit_score 1.")
    messages = [{"role": "system", "content": RESEARCH_SYSTEM},
                {"role": "user", "content": prompt}]
    turn, errors, nudged = 0, 0, False
    t0 = time.time()
    say("Starting research...")
    while turn < max_turns:
        final = turn >= max_turns - 2 or time.time() - t0 > 90          # last turns: only allow the submit tool
        if final and not nudged:
            nudged = True
            messages.append({"role": "user", "content":
                "Research budget is used up. Call submit_research now with what you have found."})
        try:
            resp = chat(messages=messages,
                        tools=[SUBMIT_RESEARCH] if final else RESEARCH_TOOLS,
                        **({"tool_choice": "required"} if final else {}))
        except BadRequestError:
            errors += 1
            if errors > 4:
                raise
            say("Double-checking a step...")
            messages.append({"role": "user", "content":
                "That tool does not exist. The ONLY tools are: web_search, fetch_page, submit_research."})
            continue                            # retry without using up a turn
        turn += 1
        msg = resp.choices[0].message
        clean = {"role": "assistant", "content": msg.content}
        if msg.tool_calls:
            clean["tool_calls"] = [tc.model_dump(exclude_none=True) for tc in msg.tool_calls]
        messages.append(clean)
        if not msg.tool_calls:
            messages.append({"role": "user", "content": "Finish by calling submit_research."})
            continue
        for tc in msg.tool_calls:
            args = json.loads(tc.function.arguments or "{}")
            if tc.function.name == "submit_research":
                return args
            say(_friendly(tc.function.name, args))
            messages.append({"role": "tool", "tool_call_id": tc.id,
                             "content": run_client_tool(tc.function.name, args)})
    raise RuntimeError("Research did not finish")

def _real_proof_points():
    pts = PROFILE.get("proof_points", [])
    return [p for p in pts if p and not p.lower().startswith("replace")]

def _email_system():
    return f"""You write short, honest, human cold emails for {PROFILE['sender_name']} at {PROFILE['company']}.
What we do: {PROFILE['what_we_do']}
Proof points you may use (and nothing else): {_real_proof_points() or 'NONE - make no claims about past results'}
Rules:
- Under 100 words. Plain text. No hype, no flattery, no fake familiarity.
- Open with one specific, true, positive observation taken from the research brief. Never invent facts, numbers or results.
- Never mention that a website was down, slow or missing.
- Connect it to one likely need, then a single low-pressure call to action: "{PROFILE['call_to_action']}"
- Do NOT write a sign-off, opt-out line or address. They are added automatically.
Call write_email with the result."""

def _footer():
    return (f"\n\n{PROFILE['sender_name']}\n{PROFILE['company']}\n\n"
            f"Not relevant? Just reply and I won't follow up.\n{PROFILE['mailing_address']}")

def _warn_unbacked_numbers(body, brief):
    allowed = " ".join(_real_proof_points()) + " " + brief + " " + PROFILE["call_to_action"]
    for n in set(re.findall(r"\d[\d,.]*%?", body)):
        if n not in allowed:
            print(f"  WARNING: email contains '{n}' which is not in your proof points or research. Check it!")

def _write(prompt, brief="") -> tuple[str, str]:
    resp = chat(
        messages=[{"role": "system", "content": _email_system()}, {"role": "user", "content": prompt}],
        tools=[WRITE_EMAIL],
        tool_choice={"type": "function", "function": {"name": "write_email"}})
    msg = resp.choices[0].message
    if msg.tool_calls:
        out = json.loads(msg.tool_calls[0].function.arguments)
    else:  # fallback: try to find JSON in plain text
        m = re.search(r"\{.*\}", msg.content or "", re.S)
        out = json.loads(m.group(0))
    body = out["body"].strip()
    _warn_unbacked_numbers(body, brief)
    return out["subject"], body + _footer()

def draft_initial(lead) -> tuple[str, str]:
    return _write(f"Contact: {lead['name']} at {lead['company']}\n"
                  f"Research brief:\n{lead['research']}\n\nWrite the first outreach email.",
                  lead["research"])

def draft_followup(lead, previous_emails, step) -> tuple[str, str]:
    history = "\n\n".join(f"[step {e['step']}] {e['subject']}\n{e['body']}" for e in previous_emails)
    return _write(f"Contact: {lead['name']} at {lead['company']}\n"
                  f"Research brief:\n{lead['research']}\n\nPrevious emails (no reply yet):\n{history}\n\n"
                  f"Write follow-up #{step}. Add something new (a different angle or a useful insight), "
                  "do not just 'bump' the thread. Keep it shorter than the last email.",
                  lead["research"])
