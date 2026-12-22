# Self-hosted deployment guide

Installs the Digi Yatra chatbot on one shared Linux server with Docker Compose behind the server's existing Nginx. It is meant for a **limited, supervised client pilot**, not an open passenger launch. Day-to-day tasks are in [`SELF_HOSTED_OPERATIONS_RUNBOOK.md`](SELF_HOSTED_OPERATIONS_RUNBOOK.md); what was tested is in [`SELF_HOSTED_DEPLOYMENT_REPORT.md`](SELF_HOSTED_DEPLOYMENT_REPORT.md).

This repository is public: never add the server's address, credentials or details of its other applications here. `chat.example.in` stands for the real host name.

## 1. Architecture

```
Browser ─HTTPS─► Nginx (shared, own site file: TLS, pilot password, rate limits, overwrites client headers)
                   └─► 127.0.0.1:18740 frontend (Next.js) ─► backend (FastAPI) ─► AI providers (HTTPS)
                                                               │
                             knowledge-sync (Sunday 03:00 IST) ┴─► db (PostgreSQL 16, internal network only)
```

| Service | Image | Networks | Credentials it holds | Limits |
|---|---|---|---|---|
| `db` | PostgreSQL 16, pinned by digest | `data` (internal) | role passwords for first start | 512 MB, 1 CPU |
| `migrate` | backend image, runs once per `up` | `data` | schema owner | 512 MB |
| `backend` | `backend/Dockerfile` | `data`, `app` | runtime role, AI keys, proxy secret | 1.5 GB, 1.5 CPU |
| `frontend` | `frontend/Dockerfile` | `app` | proxy secret | 512 MB, 1 CPU |
| `knowledge-sync` | backend image | `data`, `app` | sync role only | 1 GB, 1 CPU |

- Compose project `digiyatra`, with its own networks and the volumes `digiyatra_pgdata` and `digiyatra_index`.
- Only the frontend publishes a port, and only on loopback. PostgreSQL's superuser is refused over the network.
- Containers drop all capabilities (PostgreSQL gets back the five it needs to start), cannot gain privileges, run the application from a read-only file system and rotate their logs (5 × 10 MB each).
- Images are built on the server and never pulled or pushed: the backend image contains the private approved corpus.

## 2. Before you start

You need a root shell, Docker with Compose 2.30 or later, and a host name. Record the state of the other applications, so you can prove later that they weren't affected:

```bash
cd /path/to/project/deploy/selfhost
docker ps --format '{{.Names}}\t{{.Status}}' | sort > /root/digiyatra-before.txt
docker network ls -q | wc -l        # Docker's default address pools allow about 30 networks; this adds 2
ss -ltn | grep ':18740 ' || echo "port 18740 is free"
```

## 3. Prepare and build (no public exposure)

As the project user, from a clean commit:

```bash
scripts/prepare_selfhost_release.sh chat.example.in
```

As root, in `deploy/selfhost`:

```bash
bin/init-secrets.sh                            # generates all passwords; prints none
bin/set-provider-key.sh SARVAM_API_KEY         # each asks at a hidden prompt
bin/set-provider-key.sh ANTHROPIC_API_KEY
bin/set-provider-key.sh ANTHROPIC_WORKSPACE_ID # only if your Anthropic key needs it
bin/set-provider-key.sh NOVITA_API_KEY
docker compose config -q && docker compose build
```

`secrets/` belongs to root (mode 700, files 600). Use keys issued for this deployment only, so they can be revoked separately. Never run `docker compose config` without `-q`: it prints the secrets.

| Where | Names |
|---|---|
| Secret, entered by you | `SARVAM_API_KEY`, `ANTHROPIC_API_KEY`, `ANTHROPIC_WORKSPACE_ID`, `NOVITA_API_KEY` |
| Secret, generated | `DATABASE_URL` (one per role), `MIGRATION_DATABASE_URL`, `PROXY_SHARED_SECRET`, database passwords, backup passphrase |
| `.env`, not secret | `DY_PUBLIC_HOST`, `DY_RELEASE`, `DY_FRONTEND_PORT`, `KNOWLEDGE_ENRICHMENT_ENABLED`, `CONVERSATIONAL_ANSWERS_ENABLED`, `SARVAM_MAX_TOKENS`, `AI_CALLS_PER_HOUR` (200), `ANALYTICS_RETENTION_ENABLED` (false) |

## 4. Database and knowledge

The published official documents and the aviation statistics exist **only in the production database**, not in Git or in `knowledge/deploy`.

**4a. Export (read-only), from a computer signed in to the Railway CLI.** The script opens one read-only transaction. It never reads administrators, sessions, conversations or analytics, and it exports only the active publication and the published supplements.

```bash
curl -fsSO https://raw.githubusercontent.com/yash-1105/digiyatra-chatbot-poc/<branch-or-main>/deploy/selfhost/export_production_knowledge.py
railway ssh --service <backend-service> -- sh -c 'cd /app/backend && python -' \
  < export_production_knowledge.py > production-knowledge.txt
```

It prints a one-line summary. Expected when this guide was written: **141 published records (7 documents and 134 statistics)**, publication 1, schema `0008_evidence_tiers`. Copy the file privately to the server as `knowledge/imports/production-knowledge.txt` (that folder is ignored by Git).

**4b. Start the database, migrate and import**, as root in `deploy/selfhost`:

```bash
F=../../knowledge/imports/production-knowledge.txt
docker compose up -d db
docker compose run --rm migrate
docker compose run --rm -T migrate python -m app.cli production-import - --dry-run < $F
docker compose run --rm -T migrate python -m app.cli production-import - < $F
docker compose run --rm knowledge-sync python -m app.cli sync-publish
docker compose run --rm -T migrate python -m app.cli production-verify - < $F     # must print "ok": true
```

Compare `production_settings_changed_from_default` in the import output with `.env` and `compose.yaml`, and copy any difference in answer settings to `.env`. The import keeps each named reviewer and expiry date, refuses anything not approved in production, never publishes, works only on a new database, and switches YouTube collection off.

**4c. Administrator and start:**

```bash
docker compose run --rm migrate python -m app.cli create-admin --email you@example.in   # hidden prompt
docker compose up -d
docker compose ps
curl -s http://127.0.0.1:18740/api/v1/health      # "status":"ok", 183 chunks, 7 official records
```

## 5. Public address

Do this only after approval, because Nginx is shared. Both site files are named sites: they are never the default server.

1. Create a DNS **A record** for the host name, pointing to the server. Wait until `getent hosts chat.example.in` shows it.
2. As root, in `deploy/selfhost`:

```bash
H=chat.example.in
mkdir -p /var/www/digiyatra-acme
printf 'pilot:%s\n' "$(openssl passwd -6)" > /etc/nginx/digiyatra-pilot.htpasswd   # hidden prompt
chown root:www-data /etc/nginx/digiyatra-pilot.htpasswd && chmod 640 /etc/nginx/digiyatra-pilot.htpasswd

# Port 80 only, for the certificate
sed "s/__HOST__/$H/g" nginx/digiyatra-http.conf > /etc/nginx/sites-available/digiyatra
ln -s /etc/nginx/sites-available/digiyatra /etc/nginx/sites-enabled/digiyatra
nginx -t && systemctl reload nginx
certbot certonly --webroot -w /var/www/digiyatra-acme -d $H --deploy-hook 'systemctl reload nginx'

# The HTTPS site
sed "s/__HOST__/$H/g" nginx/digiyatra.conf > /etc/nginx/sites-available/digiyatra
nginx -t && systemctl reload nginx
```

If `nginx -t` fails, don't reload: remove the link `/etc/nginx/sites-enabled/digiyatra`. No firewall change is needed when ports 80 and 443 are already open. Add one line per client to the password file, so that access can be withdrawn individually.

## 6. Acceptance

```bash
python3 deploy/selfhost/acceptance.py https://chat.example.in --user pilot --admin you@example.in          # free
python3 deploy/selfhost/acceptance.py https://chat.example.in --user pilot --live                          # 15 billed questions
bin/backup.sh && bin/restore-check.sh
docker compose restart backend frontend && docker compose ps
docker ps --format '{{.Names}}\t{{.Status}}' | sort | diff /root/digiyatra-before.txt -    # only digiyatra-* lines are new
```

Status texts such as "Up 3 days" change on their own; look for other containers that are missing or recently restarted.

## 7. Rollback and cutover

- **Before cutover:** the hosted site keeps running at its own address, so rolling back means telling pilot users the old address.
- **Take the pilot offline:** `rm /etc/nginx/sites-enabled/digiyatra && nginx -t && systemctl reload nginx`, then `docker compose stop`. Data stays in the volumes.
- **Previous release:** see the runbook.
- Railway and Vercel stay as they are until the owner separately approves retiring them.
