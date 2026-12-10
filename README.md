# Outreach Agent

Researches a company, writes a personalised email, waits for **your approval**, then sends it and drafts follow-ups.
Runs on **Groq** (OpenAI-compatible API) with the model `openai/gpt-oss-120b`.

## Run it on your computer
    python -m pip install -r requirements.txt
    cp .env.example .env          # Windows: copy .env.example .env
    # edit .env: set GROQ_API_KEY, and either APP_PASSWORD (10+ characters) or HOST=127.0.0.1
    python web.py                 # open http://localhost:8000

Open **Settings** in the app to fill in your details and email account. Emails are never sent while **Test mode** is on.

## Settings (environment variables)
| Variable | Purpose | Default |
|---|---|---|
| `GROQ_API_KEY` | Your Groq key | required |
| `BASE_URL` | Groq endpoint | `https://api.groq.com/openai/v1` |
| `MODEL` | Chat model with tool calling | `openai/gpt-oss-120b` |
| `APP_PASSWORD` | Login password (10+ characters). **Required** unless `HOST=127.0.0.1` | none |
| `HOST` / `PORT` | Network address / port | `0.0.0.0` / `8000` |
| `TRUST_PROXY` | `true` when behind an AWS load balancer | `false` |
| `DATA_DIR` | Where the database, `profile.json` and `settings.json` live | app folder |
| `SMTP_*`, `FROM_NAME`, `SEND_LIVE` | Email login (or set them in the app) | test mode |

## Security
- The whole dashboard and every `/api` endpoint need a login. Sessions last 12 hours; 5 wrong passwords lock that address for 5 minutes.
- The server refuses to start on `0.0.0.0` without `APP_PASSWORD`.
- Company websites are only fetched if they resolve to public addresses, so the AI cannot be steered to AWS metadata or internal services.
- `.env`, `*.db`, `settings.json` and `__pycache__` are excluded from Git and Docker (`.gitignore`, `.dockerignore`).
- Keep `GROQ_API_KEY`, `APP_PASSWORD` and `SMTP_PASSWORD` in AWS Secrets Manager or SSM Parameter Store, not in files.

## Deploy on AWS (Docker on EC2 or ECS)
1. Build: `docker build -t outreach-agent .`
2. Run with a persistent folder for your data:

       docker run -d --restart unless-stopped -p 8000:8000 -v /srv/outreach:/data \
         -e GROQ_API_KEY=... -e APP_PASSWORD=... -e TRUST_PROXY=true outreach-agent

3. Put an Application Load Balancer (or CloudFront) with an HTTPS certificate in front. Health check path: `/health`.
4. Security group: allow inbound 443 from the internet, and port 8000 **only from the load balancer**.
5. On EC2, require IMDSv2 (`HttpTokens=required`).
6. Use a persistent volume (EBS or EFS) for `/data`. Containers without one lose the database on restart (this includes App Runner).

## Command line (optional)
    python cli.py add --company "Name" --website https://site.com --email info@site.com
    python cli.py research 1 && python cli.py draft 1 && python cli.py review
    python cli.py approve 1 && python cli.py send      # test mode unless live sending is on
    python cli.py followups

## Files
`web.py` server and page · `agent.py` AI research and writing · `tools.py` web search and safe page fetching · `auth.py` login · `db.py` storage · `mailer.py` email · `settings.py` email settings · `config.py` configuration


## Public recruiter demo (isolated mode)

This mode is intended for a **separate demo container** with its own persistent directory.
It is not a way to make an existing private workspace public.

1. Create a dedicated host directory for demo data (for example `/var/lib/ai-outreach-agent/demo-data`).
2. Mount that directory as `/demo-data` in the demo container. Do **not** mount the private `/data` directory.
3. Set the variables in `.env.demo.example`, including a dedicated Groq API key. Do not pass `APP_PASSWORD`, SMTP credentials, or a real sender profile.
4. Initialize the fictional sample records once with `python demo_setup.py` inside the demo image/container.
5. Run the demo container on a loopback-only host port `127.0.0.1:8001` and add the location block from `nginx-recruiter-location.conf.example` inside the existing Nginx `server` block. The public path is `/recruiter/`; the existing private app remains at `/`.
6. The demo UI hides Settings and disables sending. The server also rejects send, profile and email-settings API actions. It includes per-IP request limits, a 25-company cap, and AI-action limits.

The demo database and profile are shared by public visitors and should contain only fictional information. Back up or reset the demo directory independently of the private workspace. Use HTTPS before sharing the public link with recruiters.
