# AI Outreach Agent

An AI sales-outreach assistant with a **human in the loop**. It researches a company on the live web, writes a short personalised email, **waits for your approval**, then sends it and drafts follow-ups.

Built in Python with a **tool-calling LLM agent** (Groq, OpenAI-compatible API), a self-contained web dashboard, SQLite storage and Docker deployment. No web framework: the server uses only the Python standard library.

> **Nothing is ever sent without your approval, and nothing is sent at all while Test mode is on (the default).**

## Features

- **Autonomous research agent**: searches the web, reads the company's own site and submits a structured brief (summary, recent signals, likely needs, best angle, evidence URLs, fit score 1-10).
- **Honest drafting**: emails under 100 words, grounded only in the research and your real proof points. The agent warns when a number in the draft is not backed by evidence.
- **Approval workflow**: review, edit, approve or discard every email.
- **Follow-up sequences**: automatic drafts at configurable intervals (default day 3 and day 7) that stop when a lead replies or opts out.
- **Safe sending**: Test mode by default, daily send limit, BCC-to-self, and a footer with your address and an opt-out line.
- **Web dashboard and CLI**: password-protected dashboard plus a command-line interface.
- **Isolated public demo mode**: a locked-down, fictional-data build you can share with recruiters.

## Architecture

```mermaid
flowchart LR
    U[User] -->|login| W[web.py<br/>HTTP server + dashboard]
    W --> A[agent.py<br/>LLM tool-calling loop]
    A -->|chat completions| G[(Groq API)]
    A --> T[tools.py<br/>web_search / fetch_page]
    T --> I[(Public internet)]
    W --> D[(SQLite<br/>leads, emails, activity)]
    W --> M[mailer.py<br/>SMTP]
    M --> E[(Mail server)]
    C[cli.py] --> A
    C --> D
```

**Research loop:** the model may call `web_search` and `fetch_page` for a limited number of turns, then must call `submit_research` with a structured brief. A turn and time budget forces it to finish.

## Tech stack

| Area | Technology |
|---|---|
| Language | Python 3.12 |
| LLM | Groq (`openai/gpt-oss-120b`) through the OpenAI SDK, with function/tool calling |
| Web search | DuckDuckGo (`ddgs`) |
| Server and UI | Python standard library `http.server`, single-page vanilla JS dashboard |
| Storage | SQLite |
| Email | SMTP (`smtplib`) |
| Deployment | Docker, AWS (EC2/ECS behind a load balancer), Nginx |

## Quick start

```bash
git clone https://github.com/<your-username>/AI-Outreach-Agent.git
cd AI-Outreach-Agent
python -m pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
# edit .env: set GROQ_API_KEY, and either APP_PASSWORD (10+ chars) or HOST=127.0.0.1
python web.py               # open http://localhost:8000
```

Open **Settings** in the app to enter your details and email account. Get a free API key at [console.groq.com](https://console.groq.com).

## Configuration

| Variable | Purpose | Default |
|---|---|---|
| `GROQ_API_KEY` | Groq API key | required |
| `BASE_URL` | OpenAI-compatible endpoint | `https://api.groq.com/openai/v1` |
| `MODEL` | Chat model with tool calling | `openai/gpt-oss-120b` |
| `APP_PASSWORD` | Login password (10+ chars). **Required** unless `HOST=127.0.0.1` | none |
| `HOST` / `PORT` | Network address / port | `0.0.0.0` / `8000` |
| `TRUST_PROXY` | `true` when behind a load balancer or reverse proxy | `false` |
| `DATA_DIR` | Folder for the database, `profile.json`, `settings.json` | app folder |
| `SEND_LIVE` | Enable real sending (can also be set in the app) | `false` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `FROM_NAME` | Email login (or set in the app) | none |
| `FOLLOWUP_DAYS` | Days after the first email for each follow-up | `3,7` |

## Command line

```bash
python cli.py add --company "Name" --website https://site.com --email info@site.com
python cli.py research 1 && python cli.py draft 1 && python cli.py review
python cli.py approve 1 && python cli.py send      # dry run unless live sending is on
python cli.py followups
```

## Security

- Every page and `/api` endpoint requires login. Sessions are HMAC-signed and last 12 hours. Five wrong passwords lock that address for 5 minutes.
- The server refuses to start on a public interface without `APP_PASSWORD`.
- **SSRF protection:** company websites are fetched only if they resolve to public addresses (re-checked on every redirect), so the agent cannot be steered to cloud metadata (`169.254.169.254`) or internal services.
- Secrets and local data (`.env`, `*.db`, `settings.json`) are excluded by `.gitignore` and `.dockerignore`. **Never commit a real `.env`.**
- On AWS, keep `GROQ_API_KEY`, `APP_PASSWORD` and `SMTP_PASSWORD` in Secrets Manager or SSM Parameter Store.

## Deploy on AWS (Docker on EC2 or ECS)

1. Build: `docker build -t outreach-agent .`
2. Run with a persistent folder for your data:

   ```bash
   docker run -d --restart unless-stopped -p 8000:8000 -v /srv/outreach:/data \
     -e GROQ_API_KEY=... -e APP_PASSWORD=... -e TRUST_PROXY=true outreach-agent
   ```

3. Put an Application Load Balancer (or CloudFront) with an HTTPS certificate in front. Health check path: `/health`.
4. Security group: allow inbound 443 from the internet, and port 8000 **only from the load balancer**.
5. On EC2, require IMDSv2 (`HttpTokens=required`).
6. Use a persistent volume (EBS or EFS) for `/data`. A container without one loses its database on restart.

## Public recruiter demo (isolated mode)

A separate container with its own storage and **fictional data only**. It is not a way to make a private workspace public.

1. Create a dedicated host directory, for example `/var/lib/ai-outreach-agent/demo-data`, and mount it as `/demo-data`. **Never mount the private `/data` volume.**
2. Set the variables from `.env.demo.example`, using a dedicated Groq key with a small spending limit. Do not set `APP_PASSWORD` or any `SMTP_*` variable.
3. Seed the sample records once: `python demo_setup.py`.
4. Run the container on loopback only (`127.0.0.1:8001`) and add the location block from `nginx-recruiter-location.conf.example` to your Nginx `server { }` block. The demo is served at `/recruiter/`; your private app stays at `/`.

Demo guardrails: Settings is hidden; send, profile and email-settings endpoints return `403`; per-IP request limits, a global AI-call cap and a 25-company cap apply. `DEMO_MODE` refuses to start if its data directory overlaps the app folder or `/data`. Serve it over HTTPS.

## Project structure

```
web.py        HTTP server, API routes and dashboard UI
agent.py      LLM research loop and email writing
tools.py      web_search, fetch_page, tool schemas, SSRF guard
auth.py       login, signed sessions, brute-force lockout
db.py         SQLite schema and queries
mailer.py     SMTP sending
settings.py   email settings storage
config.py     environment configuration and demo-mode guards
cli.py        command-line interface
demo_setup.py seeds the fictional recruiter demo
Dockerfile · Procfile · nginx-recruiter-location.conf.example
```

## Limitations

- Research quality depends on what DuckDuckGo and the company's own site return; thin evidence produces a low fit score and the app refuses to draft unless you override it.
- Designed for small-scale, one-to-one outreach with approval, not bulk mailing. Follow the email laws of your region (for example POPIA, CAN-SPAM, GDPR).
- Built-in rate limits for the demo are in memory and reset when the container restarts.
