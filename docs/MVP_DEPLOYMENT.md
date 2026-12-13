# MeetMind: free MVP to production

How to put MeetMind in front of the whole company at (almost) zero cost, what production will cost,
and how Microsoft Teams capture fits in. Written 2026-12-13 against the `dev` branch. Prices and
free-tier rules were checked on official pages that day (sources at the end); they change often,
so re-check before you buy anything.

Labels used below: **works now** = verified on the dev stack; **unverified** = implemented but never
run against the real service; **needs development** = not built yet.

## 1. Recommendation in one paragraph

Run the existing production Compose stack, unchanged, on **one Oracle Cloud "Always Free" ARM VM**
(2 cores, 12 GB RAM, 200 GB disk) with the new CPU-only override (`infra/compose/compose.cpu.yml`).
Caddy, already in the stack, gives a public HTTPS URL with a free Let's Encrypt certificate. Meeting
notes come from the Gemini API. Teams meetings enter the MVP as **uploaded Teams recordings**; the
bot comes later. The only thing free hosting cannot give you is a GPU: transcription stays fast on
CPU, but speaker diarization takes roughly 3x the meeting length, so notes for a 1-hour meeting
arrive after a few hours. That is fine for a pilot with a handful of meetings a day, and it is the
one number to watch before paying for production.

## 2. Zero-cost MVP

### 2.1 Architecture

```
 Browser ──HTTPS──> Oracle A1 VM (Ubuntu 24.04 ARM, 2 OCPU / 12 GB / 200 GB)
                     └─ docker compose: compose.prod.yml + compose.cpu.yml
                        caddy (Let's Encrypt) -> api (FastAPI + built React app)
                        worker (CPU: ASR, diarization, notes)   postgres+pgvector
                        redis   seaweedfs (S3, recordings on the VM disk)
                                    │
                                    └──HTTPS──> Gemini API (meeting notes)
```

Nothing is rewritten. The CPU override only swaps the CUDA worker image for the API image (which
already contains CPU torch, pyannote and ONNX Runtime), drops the GPU reservations and leaves out
Ollama. Memory budget on 12 GB: Postgres, Redis, SeaweedFS, API and Caddy together use about 1.5 GB;
the worker peaks at about 3 GB during ASR or diarization (measured on the dev PC, docs/BENCHMARKS.md).

What the MVP covers, all **works now** on the dev stack: invite-only sign-in with roles and teams,
uploads up to 4 GB, ASR, speaker diarization, rename/merge speakers, summaries with evidence-checked
action items and decisions (verified 2026-12-13 with Gemini on a real 15-minute company standup),
Ask with cited timestamps, audio playback synced to the transcript, meeting history, full-text
search, exports, share links, glossary, browser recorder.

### 2.2 Why these services (and not the others)

| Need | Choice | Why not the alternatives |
|---|---|---|
| Whole app incl. worker | Oracle Always Free A1 | Only free option with enough RAM for the worker (4-6 GB). Render, Railway, Fly.io and Koyeb free tiers give 0.5 GB or less and sleep. Hugging Face Docker Spaces now need PRO ($9/mo) and wipe the disk on restart. |
| Database, Redis, object storage | On the same VM (already in the stack) | Neon/Supabase free tiers suspend or pause and cap at 0.5-1 GB; R2/B2 free is 10 GB. Splitting adds moving parts for no gain at this size. |
| Public URL + HTTPS | Caddy on the VM + a DNS name | **Do not proxy through Cloudflare**: its free plan caps proxied request bodies at 100 MB and MeetMind uploads a recording in one request, so hour-long Teams MP4s would fail. Use Cloudflare (or any registrar) for DNS only. |
| GPU | None (CPU worker) | Free GPUs are not usable for a server: Colab's terms forbid web services and remote access on free runtimes, Kaggle is notebook-only with a weekly quota, Hugging Face ZeroGPU is Gradio-only with 5 minutes/day on a free account. |
| LLM | Gemini API | Free tier works today with our `openai_compat` provider. See the data warning below. |

**DNS name.** Either a free subdomain (DuckDNS works with Caddy's HTTP challenge; not re-checked
today) or a real `.com` for about $10-11 a year at Cloudflare Registrar (about ₹1,000), with a
plain DNS "A" record pointing at the VM (grey cloud, not proxied). A real domain is worth it if 80
people will bookmark it.

**LLM and privacy.** Google uses free-tier Gemini prompts to improve its products and lets human
reviewers read them. That is acceptable for the first demo meetings, not for real company meetings.
Turning on billing for the same key (paid tier, data not used for training) costs about $4 a month
at our volume with Gemini 3.8 Flash. This is the one cost worth paying even in the MVP.

### 2.3 Free-tier limits you will hit

| Limit | Effect | What to do |
|---|---|---|
| No GPU | Diarization ~3x real time on the dev PC; a 2-core ARM VM may be slower (not measured yet). One job at a time. | Fine for a pilot. Measure the first real meeting (Admin -> Usage shows seconds per stage). Optional free speed-up in 2.5. |
| Oracle A1 cut to 2 OCPU / 12 GB (mid-2026) | Enough for the stack; no room for a local LLM. | Use Gemini. |
| Oracle reclaims idle Always Free VMs (CPU, network and memory all below 20% for 7 days) | An idle week could stop the VM. | Upgrade the account to Pay As You Go; Always Free resources stay free. Set a $1 budget alert. Oracle's wording on whether upgraded accounts are exempt should be confirmed on the Always Free page. |
| "Out of host capacity" when creating A1 VMs in busy regions | Can block day one. | Pick the home region carefully at sign-up (it cannot change); retry; Mumbai and Hyderabad are both options. |
| 200 GB disk | Each meeting hour stores the original plus a 16 kHz WAV: ~150 MB (audio) to ~600 MB (Teams MP4 with video). 3-6 h/day fills 200 GB in roughly 2-6 months. | Set Admin -> Data retention (e.g. 90 days); upload audio-only where possible. |
| Gemini free rate limits | Fine for one meeting at a time. | Paid key removes the concern. |
| Single VM, no redundancy | A VM failure means downtime until restore. | Nightly `make backup`, database dump copied off the VM (Backblaze B2 or Cloudflare R2, 10 GB free each). |

**Can 80 people use it?** Yes for browsing, search, playback and Ask: those are light. The limit is
processing throughput, one meeting at a time on CPU. At the target volume (3-6 audio hours a day)
CPU alone will fall behind; at pilot volume it keeps up.

### 2.4 Deployment steps (about 2 hours)

1. **Oracle account**: sign up at cloud.oracle.com (card for verification, not charged), choose the
   home region, then upgrade to Pay As You Go and set a budget alert.
2. **VM**: Compute -> Instances -> Create: shape `VM.Standard.A1.Flex`, 2 OCPU, 12 GB, image
   Ubuntu 24.04 (aarch64), boot volume 200 GB, add your SSH key.
3. **Firewall**: in the VCN security list allow TCP 22, 80, 443 and UDP 443. Oracle's Ubuntu
   images also ship iptables rules that drop everything else; open 80/443 there too:
   ```bash
   sudo iptables -I INPUT 6 -p tcp -m multiport --dports 80,443 -m state --state NEW -j ACCEPT
   sudo iptables -I INPUT 6 -p udp --dport 443 -j ACCEPT
   sudo netfilter-persistent save
   ```
4. **DNS**: create an A record `meetmind.<your-domain>` -> the VM's public IP (DNS only).
5. **Docker** (Docker's installer includes the Compose and buildx plugins the build needs), swap,
   make:
   ```bash
   curl -fsSL https://get.docker.com | sudo sh && sudo usermod -aG docker $USER && newgrp docker
   sudo apt install -y make git
   sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile \
     && sudo swapon /swapfile && echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   ```
6. **Code and config**:
   ```bash
   sudo mkdir -p /opt/meetmind && sudo chown $USER /opt/meetmind
   git clone -b dev https://github.com/Sivakgpian/AI_Meeting_Assistant /opt/meetmind && cd /opt/meetmind
   cp .env.example .env && chmod 600 .env
   ```
   In `.env` set (generate each secret with `openssl rand -hex 32`):
   ```env
   MM_DOMAIN=meetmind.<your-domain>
   MM_ACME_EMAIL=<admin email for certificate notices>
   MM_SECRET_KEY=<secret>
   POSTGRES_PASSWORD=<secret>
   MM_S3_ACCESS_KEY=<secret>
   MM_S3_SECRET_KEY=<secret>
   MM_METRICS_TOKEN=<secret>
   GRAFANA_ADMIN_PASSWORD=<secret>
   HF_TOKEN=<Hugging Face token with access to pyannote/speaker-diarization-community-1>
   MM_LLM_PROVIDER=openai_compat
   MM_LLM_BASE_URL_PROD=https://generativelanguage.googleapis.com/v1beta/openai
   MM_LLM_MODEL=gemini-3.8-flash
   MM_LLM_API_KEY=<Gemini key>
   MM_LLM_NUM_CTX=32768
   ```
7. **Start** (the first build creates the image on the VM: 10-20 minutes, about 9 GB of disk
   unpacked; Ubuntu's own `docker.io` package lacks the buildx plugin the build needs, Docker's
   installer from step 5 has it):
   ```bash
   make prod-up COMPOSE_OVERRIDES="-f infra/compose/compose.cpu.yml"
   make prod-ps COMPOSE_OVERRIDES="-f infra/compose/compose.cpu.yml"
   ```
8. **First admin**: open `https://meetmind.<your-domain>/setup`, create the organization and admin,
   then invite people from **People & invites** (invites are links you send yourself; MeetMind does
   not send email).
9. **Smoke test**: upload a short recording, watch the stages finish, open the notes.
10. **Backups**: `crontab -e` -> `0 2 * * * cd /opt/meetmind && make backup` and copy
    `/var/backups/meetmind/*/meetmind.pgdump` off the VM (rclone to B2 or R2). Test one restore
    (docs/DEPLOYMENT.md section 6).
11. **Uptime**: a free UptimeRobot monitor on `https://meetmind.<your-domain>/api/v1/health`.

### 2.5 Optional: a free GPU you already own

The worker only needs the database, Redis and S3 addresses, and several workers can share the
queue. The office laptop's RTX 3050 can therefore run a second worker that pulls jobs from the
Oracle VM over a private WireGuard or Tailscale link, cutting diarization from hours to minutes
while the laptop is on. **Needs development** (small): a Compose override that publishes Postgres,
Redis and S3 on the private interface only, plus the NVIDIA driver update on the laptop. Never
publish those ports on the public interface.

## 3. Production: architecture and monthly cost

Workload: 4-10 meetings and 3-6 audio hours a day, 1-2 at once. On a T4/L4-class GPU, ASR plus
diarization takes about 0.1-0.2x the audio length, so the GPU is busy only **10-40 hours a month**.
An always-on GPU sits idle more than 90% of the time. Exchange rate used: **1 USD = ₹92.32**
(mid-market, 2026-12-13).

### 3.1 Options

| Option | What runs where | Code changes | Monthly cost |
|---|---|---|---|
| **A. Dedicated GPU server (recommended)** | Hetzner GEX45 (24 GB RTX PRO 4000 Blackwell, 64 GB RAM) runs the whole existing `compose.prod.yml` including a local LLM in Ollama; no data leaves the server | None | €214 ≈ **$249 ≈ ₹23,000** + €209 one-time setup |
| B. Hyperscaler GPU VM in India | Azure NC4as_T4_v3 (Central India) or AWS g4dn.xlarge (Mumbai), same Compose stack | None | **$423 ≈ ₹39,000** on demand; ~**$249 ≈ ₹23,000** with a 1-year Azure reservation |
| C. GCP L4 in Mumbai | g2-standard-4, same stack | None | $537 on demand; **$338 ≈ ₹31,200** with a 1-year commitment |
| D. Small VPS + GPU on demand | App on a CPU VPS (Hetzner CX43, 8 vCPU / 16 GB, €16.49) or the Oracle VM; GPU work sent to RunPod serverless or Modal only while the queue has jobs | **Needs development**: package ASR + diarization as an on-demand GPU job | €16.49 + $8-34 GPU (Modal's $30 monthly credit covers most of it) ≈ **$25-55 ≈ ₹2,300-5,100** |
| E. Scheduled GPU VM | Azure T4 VM started by a timer for 1-2 hours a night, worker exits when the queue is empty; notes arrive next morning | **Needs development** (small): an "exit when idle" worker mode + a start timer | ~$35 GPU + app VM + disk ≈ **$55-70** |

Option A is the simplest because it is exactly what the repository already ships (docs/DEPLOYMENT.md)
and the flat price covers growth. Choose B or C if meeting data must stay in India (Hetzner GPU
servers are in Germany and Finland). Choose D once the pilot proves the product and the monthly bill
matters more than a few days of engineering. RunPod "community cloud" GPUs are cheaper still
($0.16-0.35/h) but run on third-party hosts, which does not suit confidential meetings.

### 3.2 Cost breakdown for option A (and B for comparison)

| Item | A. Hetzner GEX45 | B. Azure Central India (1-yr reserved) |
|---|---|---|
| GPU + compute | $249 (€214) | $249 (NC4as_T4_v3) |
| Backend + frontend | included (same server) | included |
| PostgreSQL | included (container) | included (container); managed B1ms would add $18 |
| Audio/object storage | included (local disk; retention keeps it bounded) | managed disk, not priced here (unverified) |
| LLM | $0 local Qwen in Ollama, or ~$4 with Gemini 3.8 Flash | ~$4 Gemini / ~$5 Claude Haiku 4.5 / ~$10 Claude Sonnet 5 |
| Domain + TLS + DNS | ~$1 (domain $10-11/yr; Caddy + Cloudflare DNS free) | ~$1 |
| Backups | $3.50 (Hetzner Storage Box 1 TB, €3.20) | ~$7 (Backblaze B2, 1 TB) |
| Monitoring | $0 (bundled Prometheus/Grafana + UptimeRobot free) | $0 |
| **Total per month** | **≈ $254 ≈ ₹23,400** (+ $243 setup once) | **≈ $261 ≈ ₹24,100** (+ disk) |

LLM figures assume about 1.8 M input and 0.6 M output tokens a month. Map-reduce on long meetings
and Ask questions can multiply that by 2-4x, still under $40 a month on any listed model.

### 3.3 Always-on vs on-demand GPU

| | Always-on (A, B, C) | On-demand (D, E) |
|---|---|---|
| Monthly cost | $249-540 | $25-70 |
| Notes ready | minutes after the meeting | minutes (D, after a cold start) or next morning (E) |
| Engineering | none, ships today | days of work, more moving parts |
| Local LLM possible | yes | no, use an API |
| Data location | one server you control | audio passes through the GPU provider |

## 4. Microsoft Teams capture

### 4.1 Three ways, in order of effort

| Route | Status | Effort |
|---|---|---|
| **1. Record in Teams, upload the MP4** | **works now** | Organizer records; the MP4 lands in OneDrive/SharePoint; download and upload on `/upload`. Teams shows its own recording banner. Use this for the MVP. |
| 2. Attendee bot joins and records | **unverified** (all MeetMind code exists, never run against a real meeting) | Needs an x86 host, a bot account and a tenant policy change. Details below. |
| 3. Import Teams' own cloud recordings via Microsoft Graph | **needs development** | No bot at all: an Entra app with `OnlineMeetingRecording.Read.All`, an application access policy, and a sync job. Teams APIs are no longer metered (since 2025-08-25), so it is free. For a company that only uses Teams, this is the cleanest long-term route. |

### 4.2 Attendee bot: requirements and steps

**Host.** Attendee's image is x86-only (ARM64 is not supported), so it cannot run on the Oracle ARM
VM. Upstream reserves 4 vCPU and 4 GB RAM per concurrent bot (actual use not measured). A Hetzner
CX43 (8 vCPU / 16 GB, €16.49 a month) handles two bots; production option A can host it too. No GPU,
no inbound ports for the bot itself.

**Microsoft changes in 2026 that matter.** Since mid-2026 Teams detects external bots by default and
sends them to the lobby even when lobby bypass is allowed ("Suspected threats" for unregistered
bots); admins can block detected bots entirely. Anonymous joiners show as "Unverified".

**Accounts and tenant settings (your Teams admin):**

1. Create a dedicated Microsoft 365 user for the bot (assume it needs a license that includes Teams;
   unverified). Attendee's guide uses a separate tenant with MFA and security defaults turned off.
   If you keep it in your own tenant instead, exclude only this account from MFA with a Conditional
   Access policy, give it a long random password, and restrict where it can sign in.
2. Set the meeting policy for MeetMind users to allow the bot:
   `Set-CsTeamsMeetingPolicy -Identity <policy> -ExternalBotAccessMode AllowAllBots` (Teams admin
   center: Meetings -> Meeting policies -> "Manage external bots and their access to meetings").
   Microsoft's pages disagree on the value's spelling; check with
   `Get-CsTeamsMeetingPolicy | Select Identity, ExternalBotAccessMode`.
3. Someone still admits the bot from the lobby unless lobby settings let it in; Attendee gives up
   after 15 minutes.

Attendee ships a built-in workaround that hides its bot from Microsoft's detection for anonymous
Teams joins. Do not rely on it: it evades a Microsoft security control and can stop working at any
time. In your own tenant, the admin policy above is the legitimate route.

**Steps:**

1. On the x86 host: `cd infra/attendee && cp .env.example .env`, fill it, `docker compose up -d --build`
   (docs/CAPTURE.md has the full walkthrough).
2. In the Attendee dashboard: create an API key and a webhook secret; under Settings -> Bot Logins ->
   Teams add the bot account.
3. In MeetMind's `.env`: `MM_ATTENDEE_URL`, `MM_ATTENDEE_API_KEY`, `MM_ATTENDEE_WEBHOOK_SECRET`,
   `MM_ATTENDEE_WEBHOOK_URL=https://<domain>/api/v1/capture/attendee/webhook`; restart API and worker.
4. Test with `infra/attendee/poc/poc_bot.py` against a test meeting, then use the `/capture` page or
   calendar auto-join.

**Known gaps before relying on it (needs development, small):**

- MeetMind does not send `teams_settings.use_login` yet, so bots join anonymously. Add it as an
  organization setting.
- Attendee's default auto-leave fires after 10 minutes of silence (once 20 minutes have passed);
  MeetMind should send its own `automatic_leave_settings`.
- Breakout rooms are not followed (unverified). Teams shows no recording banner for a bot; the bot's
  display name "MeetMind Notetaker (recording)" is the notice.
- Attendee is under the Elastic License 2.0: fine for internal use, a problem only if MeetMind were
  sold as a hosted service to other companies.

## 5. Codebase readiness (2026-12-13)

| Area | Status |
|---|---|
| Sign-in (email/password, invite links, roles, teams), audit log | works now |
| Upload, ASR (Parakeet ONNX), diarization (pyannote), alignment, speaker rename/merge | works now (CPU) |
| Transcript player with synced words, versions and edits | works now |
| Notes, action items, decisions, Ask with citations | works now (Gemini verified on a real meeting) |
| Search, exports (TXT/JSON/SRT/VTT/DOCX/PDF), share links, API keys, glossary | works now |
| Retention, usage dashboard, Prometheus metrics | works now |
| Voice enrollment and speaker identification | works now end to end; accuracy across sessions not measured |
| Production Compose stack, Caddy, backups | config validated; API image (also the CPU worker) built on x86 on 2026-12-13 and checked: runs as the non-root user, `/models` and `/work` writable, worker, ONNX ASR, pyannote and CPU torch import, built web app present. The full stack was not started here: WSL on the dev laptop (5 GB of 7.8 GB RAM) crashed twice while unpacking the image. Restore drill not done |
| CPU-only deployment (`compose.cpu.yml`) | config validated with `docker compose config`; first real run will be on the VM. ARM build not tried (the lock file has Linux ARM64 wheels for torch, torchaudio and ONNX Runtime) |
| Google / Microsoft sign-in | unverified (needs OAuth client IDs) |
| Attendee bot capture, calendar auto-join | unverified (needs an Attendee server and accounts) |
| Browser recorder | built; manual browser check pending |
| GPU path | unverified (dev laptop's NVIDIA driver is broken) |
| Teams Graph import, on-demand GPU worker, `use_login` and auto-leave settings, Content-Security-Policy header, email notifications | needs development |
| Accuracy | AMI benchmark WER 20.6-26.3% (target < 10% not met on that hard far-field set); company recordings not benchmarked yet |

## 6. Roadmap

1. **Now (done):** everything runs locally; notes verified with Gemini.
2. **Week 1, free MVP:** Oracle VM + domain + steps in 2.4. Pilot with 5-10 people uploading Teams
   recordings. Paid Gemini key before real meetings.
3. **Weeks 2-4, pilot:** collect feedback; measure processing time per meeting hour on the VM;
   benchmark the company's own recordings (Parakeet v2 vs v3); colleagues enroll voices; build the
   glossary; then open it to all 80.
4. **Decide:** if processing lag bothers people, either add the laptop GPU worker (2.5) or move to
   production option A. Pick the Teams route: Graph import (cleanest for Teams-only) or Attendee with
   a signed-in bot and the tenant policy.
5. **Production:** `make prod-up` on the GPU server (docs/DEPLOYMENT.md), restore the pilot's backup
   so history carries over, add Microsoft sign-in, nightly off-site backups, monitoring.

## Sources (checked 2026-12-13)

- Oracle Always Free: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
- Hugging Face Spaces and ZeroGPU: https://huggingface.co/docs/hub/spaces-overview, https://huggingface.co/docs/hub/spaces-zerogpu, https://huggingface.co/pricing
- Render free: https://render.com/docs/free · Railway: https://docs.railway.com/pricing/free-plan · Fly.io: https://docs.fly.io/about/free-plan · Koyeb: https://www.koyeb.com/docs/reference/instances
- Cloudflare limits (100 MB body on Free): https://developers.cloudflare.com/cloudflare-one/account-limits/ · R2: https://developers.cloudflare.com/r2/pricing/ · Free plan: https://www.cloudflare.com/plans/free/
- Neon: https://neon.com/pricing · Supabase: https://supabase.com/pricing · Backblaze B2: https://www.backblaze.com/cloud-storage/pricing
- Colab terms: https://research.google.com/colaboratory/faq.html
- Gemini pricing, limits and terms: https://aistudio.google.com/docs/pricing, https://aistudio.google.com/docs/rate-limits, https://aistudio.google.com/docs/terms
- Azure VM prices: https://azure.microsoft.com/pricing/details/virtual-machines/linux/ (Azure Retail Prices API)
- AWS EC2/RDS/S3: AWS price list files (https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/) and https://instances.vantage.sh/aws/ec2/g4dn.xlarge
- GCP g2-standard-4 (third-party aggregate): https://gcloud-compute.com/g2-standard-4.html
- RunPod: https://www.runpod.io/pricing · Modal: https://modal.com/pricing · Lambda: https://lambda.com/pricing
- Hetzner GPU: https://www.hetzner.com/dedicated-rootserver/matrix-gpu/ · cloud: https://www.hetzner.com/cloud/cost-optimized · Storage Box: https://www.hetzner.com/storage/storage-box/
- LLM prices: https://aistudio.google.com/docs/pricing, https://platform.claude.com/docs/en/about-claude/pricing
- UptimeRobot: https://uptimerobot.com/pricing/ · Cloudflare Registrar: https://www.cloudflare.com/products/registrar/
- USD/INR (aggregator, confirm with the RBI reference rate): https://xrates.org/usd/inr
- Attendee: https://github.com/attendee-labs/attendee (v1.113.0), https://docs.attendee.dev/guides/signedinbots
- Teams bots and lobby: https://learn.microsoft.com/en-us/microsoftteams/manage-external-bots, https://learn.microsoft.com/en-us/powershell/module/teams/set-csteamsmeetingpolicy, https://learn.microsoft.com/en-us/microsoftteams/anonymous-users-in-meetings
- Graph recordings: https://learn.microsoft.com/en-us/graph/api/callrecording-get, https://learn.microsoft.com/en-us/graph/cloud-communication-online-meeting-application-access-policy, https://learn.microsoft.com/en-us/graph/metered-api-list
