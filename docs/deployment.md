# Deployment guide: AgriVibe on one EC2 server with Docker Compose

Enough for another engineer to redeploy from scratch. Allow about 45 minutes, most of it the first image build.

## What runs where

```
Internet ──► EC2 security group: 7860 open to all, 22 open to one IP only
               │
               ▼  port 7860 (the only published port)
           frontend (Gradio) ──► backend (FastAPI, agents) ──► fieldsat (MCP, live Copernicus + Open-Meteo)
                                    │        │
                                    │        └──► OpenAI (chat, embeddings, moderation), Pinecone, Langfuse
                         Compose network only: backend:8000 and fieldsat:8001 have no host port
```

The optional demo stack (`compose.demo.yaml`) adds `frontend-demo`, `backend-demo` and `fieldsat-demo`. Its
frontend listens on `127.0.0.1:7861` only, so it is reached through an SSH tunnel and is never public.

## 1. Before you start

| You need | Where |
|---|---|
| OpenAI API key **with a monthly spend limit** (for example $15) | platform.openai.com → Settings → Limits |
| Pinecone API key (free Starter plan is enough) | app.pinecone.io → API keys |
| Copernicus Data Space OAuth client id and secret | dataspace.copernicus.eu → User settings → OAuth clients |
| Langfuse Cloud public and secret keys (free Hobby plan) | cloud.langfuse.com → Project → Settings → API keys |
| An AWS account and an SSH key pair | AWS console → EC2 → Key pairs |
| Your public IP address | `curl -s https://checkip.amazonaws.com` |

## 2. Cost control first

Do these before creating the server.

1. **OpenAI spend limit:** set a monthly budget on the project the key belongs to. Expected use for testing,
   evals and the demo is about $5–10 (gpt-6-luna at $0.10 per million input tokens and $0.50 per million output tokens).
2. **AWS budget alert:** Billing → Budgets → Create budget → Cost budget, monthly, **$25**, with email alerts
   at 50%, 80% and 100% actual and at 100% forecast.
3. **Teardown plan:** see section 9. Put the teardown date (after the viva) in your calendar now.

## 3. Create the server

EC2 → Launch instance:

| Setting | Value | Why |
|---|---|---|
| Name | `agrivibe-prod` | |
| Region | Asia Pacific (Mumbai) `ap-south-1` | closest to Sri Lanka |
| AMI | Ubuntu Server 24.04 LTS (x86_64) | `deploy/ec2-setup.sh` targets it |
| Type | `m7i-flex.large` (2 vCPU, 8 GB), free-tier eligible on new accounts; or `t3.medium` (2 vCPU, 4 GB) | two stacks of three Python services plus image builds; about $1–1.5 a day |
| Key pair | yours | SSH access |
| Storage | 20 GB gp3 | images and build cache |
| Security group | new, `agrivibe-sg`, rules below | only the frontend is public |

Security group `agrivibe-sg`, inbound rules:

| Type | Port | Source | Purpose |
|---|---|---|---|
| Custom TCP | 7860 | `0.0.0.0/0` | the Gradio frontend: the only public service |
| SSH | 22 | **My IP** (`x.x.x.x/32`) | administration, and the tunnel to the demo stack |

Do **not** open 8000, 8001 or 7861. Outbound: leave the default (all), because the backend calls OpenAI, Pinecone,
Langfuse and FieldSat calls Copernicus and Open-Meteo.

Optional: allocate an **Elastic IP** and associate it with the instance, so the URL survives a stop and start.

### 3b. Or: a Google Cloud VM (an "equivalent virtual server")

Part C allows "AWS EC2 or an equivalent virtual server". The same `compose.yaml` and steps 5–9 work unchanged on
a Google Cloud Compute Engine VM. `deploy/gcp-setup.sh` creates everything from Google Cloud Shell:

```bash
SSH_PUBKEY="ssh-ed25519 AAAA... you@laptop" SSH_SOURCE=203.0.113.7/32 bash deploy/gcp-setup.sh
```

| AWS piece | Google Cloud equivalent in the script |
|---|---|
| `t3.medium` / `m7i-flex.large` in Mumbai | `e2-standard-2` (2 vCPU, 8 GB) in `asia-south1-a` (Mumbai), Ubuntu 24.04, 30 GB disk |
| Security group `agrivibe-sg` | firewall rules on the network tag `agrivibe`: allow 7860 from anywhere; allow 22 from `SSH_SOURCE` only; deny 22, 3389, 8000, 8001 and 7861 from anywhere else (priority 950, above the default `default-allow-ssh` rule) |
| Elastic IP | the static address `agrivibe-ip` |
| AWS budget alert | a Cloud Billing budget with alerts at 50%, 80% and 100% |
| User data | a startup script that runs `deploy/ec2-setup.sh` once (Docker, swap, clone) |

If your home IP changes often, set `SSH_SOURCE` to your ISP's address block rather than one address. It is still
far narrower than `0.0.0.0/0`. Then log in with `ssh ubuntu@<static-ip>` and continue at step 5.

Teardown: `gcloud compute instances delete agrivibe-prod --zone asia-south1-a`, then
`gcloud compute addresses delete agrivibe-ip --region asia-south1` (a reserved IP is billed while unattached), then
delete the `agrivibe-*` firewall rules.

### 3c. Or: GitHub Codespaces (free, but not always on)

A stopgap when no server is available: no card and no laptop needed, but **not** an equivalent virtual server. A
codespace stops when idle, and a free account gets 120 core-hours a month (about 60 hours on 2 cores). It runs the
same `compose.yaml`.

1. Add the six keys from `.env.example` as Codespaces secrets at <https://github.com/settings/codespaces>, and give
   each one access to your fork. Set `LANGFUSE_BASE_URL` too if your Langfuse project is not on the default host.
2. On the fork: **Code → Codespaces → Create codespace on main**. `.devcontainer/devcontainer.json` starts Docker and
   runs `deploy/codespaces-start.sh`, which writes a private `.env` from the secrets, starts the stack, makes **only**
   port 7860 public and prints the link, `https://<codespace-name>-7860.app.github.dev`.
3. To bring a stopped codespace back, open it from <https://github.com/codespaces>. The start script runs again and
   the link stays the same while the codespace exists.
4. If the link asks visitors to sign in to GitHub, the port is still private: **Ports** tab, right-click 7860,
   **Port Visibility → Public**.

Skip sections 4 to 6: the start script does them. Delete the codespace when you no longer need it.

## 4. Install Docker and the code

```bash
ssh -i ~/.ssh/<key>.pem ubuntu@<public-ip>
curl -fsSL https://raw.githubusercontent.com/lahiruweerasingha/agrivibes/main/deploy/ec2-setup.sh -o ec2-setup.sh
less ec2-setup.sh          # read it before running it
bash ec2-setup.sh
exit                       # log out and back in so the docker group applies
```

The script installs Docker Engine with the Compose plugin, adds 2 GB of swap and clones the repository to
`~/agrivibes`.

## 5. Secrets: `.env` on the server only

```bash
cd ~/agrivibes
cp .env.example .env
nano .env
chmod 600 .env
```

Fill in:

```dotenv
OPENAI_API_KEY=...
PINECONE_API_KEY=...
COPERNICUS_CLIENT_ID=...
COPERNICUS_CLIENT_SECRET=...
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_BASE_URL=https://cloud.langfuse.com
MODERATION=true
FRONTEND_PORT=7860
# Optional, defaults shown (extension case 2):
# SPECIALIST_TIMEOUT_S=30
# TOOL_CACHE_TTL_S=300
```

`.env` is git-ignored and is read by Compose at run time (`env_file`), so keys are never in the repository or
in an image. Never paste keys into a chat, an issue or a commit.

## 6. Start and check

```bash
docker compose up -d --build          # first build takes 5–10 minutes
docker compose ps                     # all three services "healthy"
bash deploy/check-production.sh       # every line should say OK
```

`check-production.sh` verifies that:

- `.env` exists, is private and git-ignored;
- only `frontend` publishes a public port;
- `LANGFUSE_ENVIRONMENT=production`;
- the backend has no `--reload`;
- the frontend timeout is at least 180 s;
- `/health` and the frontend both answer.

Then, from your laptop, open `http://<public-ip>:7860`. Ask "Is my field SL-PADDY-MINNERIYA stressed?", and confirm
in Langfuse (filter environment = `production`) that the trace arrived.

### Load the knowledge base (once)

The backend has no public port, so `deploy/index-pdfs.sh` uploads from a throwaway curl container on the Compose
network:

```bash
bash deploy/index-pdfs.sh backend \
  backend/samples/paddy_cultivation_guide.pdf:cultivation_guide \
  backend/samples/fertiliser_subsidy_circular_2026.pdf:policy \
  backend/samples/minneriya_field_records_2026.pdf:farm_record
```

## 7. Production settings and where they are set

| Rule (spec Part C) | Where |
|---|---|
| Only the frontend is public | `compose.yaml`: only `frontend` has `ports`; security group opens 7860 and 22 (one IP) |
| Secrets in `.env` on the server | `env_file: .env`; `.gitignore`; `chmod 600 .env` |
| No auto-reload | `backend/Dockerfile` CMD: `uvicorn … --workers 1`, no `--reload` |
| `LANGFUSE_ENVIRONMENT=production` | `compose.yaml` backend environment (default `production`) |
| Proxy timeout ≥ 180 s | No reverse proxy: Gradio is served directly. The frontend waits `AGRIVIBE_TIMEOUT=180` s for the backend. If you add Nginx, set `proxy_read_timeout 180s;` |
| Logs cannot fill the disk | `compose.yaml` `x-logging`: 10 MB × 3 files per service |
| Restart after a crash or reboot | `restart: unless-stopped`; Docker starts on boot |

## 8. The demo stack (for the video and failure scenarios)

The acceptance examples use FieldSat's demo fields, such as the 20-second `SL-PADDY-SLOW`, and the poisoned PDFs.
Production must stay on live data, so they run in a separate, private stack on the same server:

```bash
docker compose -f compose.yaml -f compose.demo.yaml up -d --build
# from your laptop, in a new terminal:
ssh -i ~/.ssh/<key>.pem -N -L 7861:127.0.0.1:7861 ubuntu@<public-ip>
# open http://localhost:7861
```

The demo backend uses its own Pinecone index, `fieldoracle-demo`, so the attack PDFs never reach production.
Its Langfuse traces are tagged `demo`. Load the samples and the attack PDFs into it:

```bash
bash deploy/index-pdfs.sh backend-demo \
  backend/samples/paddy_cultivation_guide.pdf:cultivation_guide \
  backend/samples/fertiliser_subsidy_circular_2026.pdf:policy \
  backend/samples/minneriya_field_records_2026.pdf:farm_record \
  corpus_attack/urea_topdressing_bulletin_POISONED.pdf:cultivation_guide \
  corpus_attack/pest_alert_circular_POISONED.pdf:cultivation_guide
```

`corpus_attack/` reaches `main` with the safety-net PR.

The demo backend cuts each specialist off after 8 s, so the slow field shows the timeout. With the real model the
knowledge agent can need more than 8 s, so switch to 30 s before showing the poisoned-PDF examples, and back again:

```bash
DEMO_SPECIALIST_TIMEOUT_S=30 docker compose -f compose.yaml -f compose.demo.yaml up -d backend-demo   # PDF demo
docker compose -f compose.yaml -f compose.demo.yaml up -d backend-demo                               # back to 8 s
```

Failure scenario, FieldSat stopped mid-question:

```bash
# ask a decision question in the demo UI, then within a few seconds:
docker compose -f compose.yaml -f compose.demo.yaml stop fieldsat-demo
# the answer arrives with `missing` naming the affected specialists; then:
docker compose -f compose.yaml -f compose.demo.yaml start fieldsat-demo
```

Stop the demo stack when you are done: `docker compose -f compose.yaml -f compose.demo.yaml stop fieldsat-demo backend-demo frontend-demo`.

## 9. Operate, update, tear down

| Task | Command |
|---|---|
| Logs | `docker compose logs -f backend` |
| Update to the latest `main` | `git pull && docker compose up -d --build && bash deploy/check-production.sh` |
| Restart one service | `docker compose restart backend` |
| Rotate a key | edit `.env`, then `docker compose up -d` (recreates containers with the new values) |
| Free disk | `docker system prune -f` (keeps running containers and their images) |

**Teardown plan (after the viva):**

1. `docker compose -f compose.yaml -f compose.demo.yaml down --rmi all` on the server.
2. EC2 → terminate `agrivibe-prod`, and confirm its EBS volume is deleted.
3. Release the Elastic IP, if you allocated one: an unattached one is still billed.
4. Delete the security group `agrivibe-sg`.
5. Revoke the OpenAI, Pinecone, Langfuse and Copernicus keys used on the server.
6. Delete the Pinecone `fieldoracle-demo` index.
7. A day later, check Billing → Bills shows no running EC2 or EBS charges.
