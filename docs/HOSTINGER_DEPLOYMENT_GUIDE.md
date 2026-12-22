# Self-hosted deployment guide

Installs the Digi Yatra chatbot on one shared Linux server with Docker Compose behind the server's existing Nginx. It is meant for a **limited, supervised client pilot**, not an open passenger launch. Day-to-day tasks are in [`SELF_HOSTED_OPERATIONS_RUNBOOK.md`](SELF_HOSTED_OPERATIONS_RUNBOOK.md); what was tested is in [`SELF_HOSTED_DEPLOYMENT_REPORT.md`](SELF_HOSTED_DEPLOYMENT_REPORT.md).

This repository is public: never add the server's address, credentials or details of its other applications here. `digiyatra.srvNNNNNNN.hstgr.cloud` stands for the real host name (§1a).

## 1. Architecture

```
Browser ─HTTPS─► Nginx (shared, own site file: TLS, pilot password, rate limits, overwrites client headers)
                   └─► 127.0.0.1:18740 frontend (Next.js) ─► backend (FastAPI) ─► AI providers (HTTPS)
                                                               │
                             knowledge-sync (Sunday 03:00 IST) ┴─► db (PostgreSQL 16, internal network only)
```

| Service | Image | Networks | Credentials it holds | Limits |
|---|---|---|---|---|
| `db` | PostgreSQL 16, pinned by digest | `data` (internal) | role passwords for first start | 512 MB, 0.5 CPU |
| `migrate` | backend image, runs once per `up` | `data` | schema owner | 512 MB, 0.5 CPU |
| `backend` | `backend/Dockerfile` | `data`, `app` | runtime role, AI keys, proxy secret | 1.5 GB, 1 CPU |
| `frontend` | `frontend/Dockerfile` | `app` | proxy secret | 512 MB, 0.5 CPU |
| `knowledge-sync` | backend image | `data`, `app` | sync role only | 1 GB, 0.5 CPU |

- Compose project `digiyatra`, with its own networks and the volumes `digiyatra_pgdata` and `digiyatra_index`.
- Only the frontend publishes a port, and only on loopback. PostgreSQL's superuser is refused over the network.
- Containers drop all capabilities (PostgreSQL gets back the five it needs to start), cannot gain privileges, run the application from a read-only file system and rotate their logs (5 × 10 MB each).
- Together the running services can use at most 2.5 CPUs and 3.5 GB. When the server is busy, other containers get four times their CPU share, and if memory runs out the kernel ends these containers first.
- Images are built on the server and never pulled or pushed: the backend image contains the private approved corpus.

## 1a. Public address

**Use `digiyatra.<server host name>`**, for example `digiyatra.srvNNNNNNN.hstgr.cloud`. Hostinger resolves every name below a VPS host name to that VPS, so:
- no domain, purchase, DNS record or DNS access is needed;
- Let's Encrypt can issue a normal, publicly trusted certificate for exactly this name. Hostinger's CAA record allows it, and `hstgr.cloud` is on the Public Suffix List, so certificate limits aren't shared with other customers;
- it uses the open ports 80 and 443, so no firewall change is needed;
- cookies, HSTS and the certificate belong to this name alone.

Check it: `getent ahostsv4 digiyatra.srvNNNNNNN.hstgr.cloud` must show the server's address.

**Rejected: a separate port on the server's own host name.** Browsers share cookies and HSTS between all ports of one host name, so this site and the application already living there could affect each other. It would also need that application's certificate key and a new open port.

**IPv4 only.** If the name also has an IPv6 address but Nginx has no IPv6 listener, browsers fall back to IPv4. Don't add an IPv6 listener to this site alone: it would answer IPv6 visitors of every other site on the server.

A site on the parent host name counts as "same site" in browsers. The application therefore checks the exact `Origin` for administrator sign-in and a CSRF token for changes; both are tested.

**Until section 5 is done, this address shows another application with a certificate warning.** Hostinger's DNS already sends the name to the server, and Nginx gives every name it doesn't know to its default site. That is expected, and it isn't a conflict: don't sign in there, don't accept the warning, and don't change the default site. A name of its own, matched exactly, takes precedence as soon as section 5 adds it.

## 2. Before you start

You need a root shell, Docker with Compose 2.30 or later and Buildx, 15 GB of free disk, and the host name from §1a. List the other applications' addresses, one per line, in the git-ignored file `.cache/selfhost/neighbours.txt`.

**2a. Package the release**, as the project user, from a clean and pushed commit:

```bash
scripts/prepare_selfhost_release.sh digiyatra.srvNNNNNNN.hstgr.cloud     # the last line is the package's SHA-256
```

**2b. Install it in a folder that only root can write to.** Root must never run or build files that another account can change. As root:

```bash
REL=<release>; SHA=<sha256 from 2a>
cp /path/to/project/.cache/selfhost/digiyatra-$REL.tar.gz /root/
echo "$SHA  /root/digiyatra-$REL.tar.gz" | sha256sum -c && mkdir -m 700 /opt/digiyatra && tar -xzf /root/digiyatra-$REL.tar.gz --no-same-owner -C /opt/digiyatra
chmod 700 /opt/digiyatra && cd /opt/digiyatra/deploy/selfhost && ls
```

Copy first, then check: the checked file is then the one that is unpacked. **All later root commands run in `/opt/digiyatra/deploy/selfhost`.**

**2c. Record the other applications**, before building anything:

```bash
bin/publish-site.sh baseline        # read-only: answers, certificates, containers with start times, listening processes, Nginx file checksums
docker network ls -q | wc -l        # Docker's default address pools allow about 30 networks; this adds 2
ss -ltn | grep ':18740 ' || echo "port 18740 is free"
```

`bin/publish-site.sh compare` repeats the comparison at any time. If somebody changes another application on purpose in the meantime, move `/root/digiyatra-baseline.txt` away and record again.

## 3. Keys and images (no public exposure)

```bash
bin/init-secrets.sh                            # generates all passwords; prints none
bin/set-provider-key.sh SARVAM_API_KEY         # each asks at a hidden prompt
bin/set-provider-key.sh ANTHROPIC_API_KEY
bin/set-provider-key.sh ANTHROPIC_WORKSPACE_ID # only if your Anthropic key needs it
bin/set-provider-key.sh NOVITA_API_KEY
cut -d= -f1 secrets/backend.env                # names only
bin/build.sh
bin/publish-site.sh compare                    # must say "Unchanged"
```

`secrets/` belongs to root (mode 700, files 600). Use keys issued for this deployment only, so they can be revoked separately. Never run `docker compose config` without `-q`: it prints the secrets.

`bin/build.sh` builds in a temporary builder limited to 1.5 CPUs and 3 GB, and removes that builder and its cache afterwards. Don't use a plain `docker compose build` on a shared server: it has no limit.

| Where | Names |
|---|---|
| Secret, entered by you | `SARVAM_API_KEY`, `ANTHROPIC_API_KEY`, `ANTHROPIC_WORKSPACE_ID`, `NOVITA_API_KEY` |
| Secret, generated | `DATABASE_URL` (one per role), `MIGRATION_DATABASE_URL`, `PROXY_SHARED_SECRET`, database passwords, backup passphrase |
| `.env`, not secret | `DY_PUBLIC_HOST`, `DY_RELEASE`, `DY_FRONTEND_PORT`, `KNOWLEDGE_ENRICHMENT_ENABLED`, `CONVERSATIONAL_ANSWERS_ENABLED`, `SARVAM_MAX_TOKENS`, `AI_CALLS_PER_HOUR` (200), `ANALYTICS_RETENTION_ENABLED` (true: 13 months, approved for this deployment on 2026-12-22) |

## 4. Database and knowledge

The published official documents and the aviation statistics exist **only in the production database**, not in Git or in `knowledge/deploy`.

**4a. Export (read-only), from a computer signed in to the Railway CLI.** The script opens one read-only transaction. It never reads administrators, sessions, conversations or analytics, and it exports only the active publication and the published supplements.

```bash
curl -fsSO https://raw.githubusercontent.com/yash-1105/digiyatra-chatbot-poc/<commit>/deploy/selfhost/export_production_knowledge.py
shasum -a 256 export_production_knowledge.py      # compare with the same file in the reviewed release
railway login && railway link                     # choose the existing project, production and the backend service
railway ssh config --alias dy-export
scp export_production_knowledge.py dy-export:/tmp/
railway ssh -- python /tmp/export_production_knowledge.py </dev/null > production-knowledge.txt
grep -c "DY KNOWLEDGE" production-knowledge.txt    # must print 2
railway ssh -- rm /tmp/export_production_knowledge.py
```

The first `railway ssh` may ask to register an SSH key. Don't pipe the script into `railway ssh -- python -`: on 2026-12-23 the first export, made that way, came out empty without an error. Before uploading, `grep -c "DY KNOWLEDGE"` must print 2; afterwards compare the size and SHA-256 on both sides.

It prints a one-line summary. Expected when this guide was written: **141 published records (7 documents and 134 statistics)**, publication 1, schema `0008_evidence_tiers`. Copy the file privately to the server as `knowledge/imports/production-knowledge.txt` in the project (that folder is ignored by Git). The import checks its SHA-256 and every record's approval.

**4b. Start the database, migrate and import**, as root:

```bash
F=/path/to/project/knowledge/imports/production-knowledge.txt
docker compose up -d db
docker compose run --rm migrate
docker compose run --rm -T migrate python -m app.cli production-import - --dry-run < $F
docker compose run --rm -T migrate python -m app.cli production-import - < $F
docker compose run --rm knowledge-sync python -m app.cli sync-publish
docker compose run --rm -T migrate python -m app.cli production-verify - < $F     # must print "ok": true
```

Compare `production_settings_changed_from_default` in the import output with `.env` and `compose.yaml`, and copy any difference in answer settings to `.env`. `trusted_proxy_hops` stays 0 here: Nginx and the signed client address replace it. The import keeps each named reviewer and expiry date, refuses anything not approved in production, never publishes, works only on a new database, and switches YouTube collection off.

**4c. Administrator and start:**

```bash
docker compose run --rm migrate python -m app.cli create-admin --email you@example.in   # hidden prompt
docker compose up -d
docker compose ps
curl -s http://127.0.0.1:18740/api/v1/health      # "status":"ok", 183 chunks, 7 official records
```

## 5. Publish

Do this only after approval, because Nginx is shared, and only once section 4 ends with a healthy stack. As root:

```bash
H=digiyatra.srvNNNNNNN.hstgr.cloud
bin/publish-site.sh compare         # must say "Unchanged"

# 5a. Pilot password (hidden prompt), private log files, folder for the certificate check
printf 'pilot:%s\n' "$(openssl passwd -6)" > /etc/nginx/digiyatra-pilot.htpasswd
chown root:www-data /etc/nginx/digiyatra-pilot.htpasswd && chmod 640 /etc/nginx/digiyatra-pilot.htpasswd
install -o www-data -g adm -m 640 /dev/null /var/log/nginx/digiyatra-access.log
install -o www-data -g adm -m 640 /dev/null /var/log/nginx/digiyatra-error.log
mkdir -p -m 755 /var/www/digiyatra-acme

# 5b. Port 80 for this name only: answers the certificate check, everything else is 404
bin/publish-site.sh http $H

# 5c. Certificate for this name only: a test run first, then the real one
certbot certonly --webroot -w /var/www/digiyatra-acme --cert-name $H -d $H --dry-run
certbot certonly --webroot -w /var/www/digiyatra-acme --cert-name $H -d $H --deploy-hook 'nginx -t && systemctl reload nginx'

# 5d. The HTTPS site, with a redirect from HTTP for this name only
bin/publish-site.sh https $H
```

**What `publish-site.sh` does.** It writes one file, `/etc/nginx/sites-available/digiyatra`, and its link in `sites-enabled`. Before writing, it stops if another site already has this name, if another application differs from the record, or if the stack, certificate or pilot password is missing. It shows the exact difference and asks for `yes`. Then it runs `nginx -t`, reloads without a restart, and compares every other application again. If anything differs, or this site doesn't answer with a trusted certificate and the password prompt, it puts its own file back as it was and reloads.

**Certbot:** always use `certonly --webroot`. Never use `certbot --nginx` or `certbot install` here: they rewrite Nginx sites. The certificate renews through the server's existing certbot timer.

Open the address in a **private browser window** the first time: a window that has shown the other application at this name may still hold its cached pages. Add one line per client to the password file, so that access can be withdrawn individually.

## 6. Acceptance

The acceptance script needs no root: run it on your own computer, which also proves that the address works from outside. It asks for passwords at hidden prompts and uses synthetic data only.

```bash
curl -fsSO https://raw.githubusercontent.com/yash-1105/digiyatra-chatbot-poc/<commit>/deploy/selfhost/acceptance.py
U=https://digiyatra.srvNNNNNNN.hstgr.cloud
python3 acceptance.py $U --user pilot --admin you@example.in       # free, no AI calls
python3 acceptance.py $U --user pilot --live --max-inr 100         # exactly 15 billed questions
```

Then, as root on the server:

```bash
bin/backup.sh && bin/restore-check.sh
docker compose restart backend frontend && docker compose ps
bin/publish-site.sh compare                                        # other applications unchanged, nothing restarted
```

The live test covers nine questions (three providers in English, Hindi and Hinglish), four knowledge answers, one curated video and one feedback vote. Its worst case is INR 7.47 at the application's configured prices; it stops at 15 questions and refuses to start above the budget. Compare the dashboard's cost page with the providers' own usage pages afterwards.

## 7. Rollback and cutover

- **Before cutover:** the hosted site keeps running at its own address, so rolling back means telling pilot users the old address.
- **Take the pilot offline:** `bin/publish-site.sh remove`, then `docker compose stop`. Data stays in the volumes, and the name shows the server's default site again.
- **Previous release:** see the runbook.
- Railway and Vercel stay as they are until the owner separately approves retiring them.
