# Self-hosted operations runbook

All commands run as root in `/opt/digiyatra/deploy/selfhost`, unless stated otherwise. They touch only the Compose project `digiyatra`. **Never use** `docker system prune`, `docker volume prune` or a Docker restart on a shared server, and never `docker compose down -v`: it deletes the database.

## Daily checks

| Task | Command |
|---|---|
| Status | `docker compose ps` |
| Health | `curl -s http://127.0.0.1:18740/api/v1/health` |
| Errors | `docker compose logs --since 24h backend \| grep -E 'ERROR\|WARNING'` |
| Memory and CPU | `docker stats --no-stream $(docker compose ps -q)` |
| Knowledge, usage and cost | `docker compose run --rm knowledge-sync python -m app.cli ops-report` |

**What logs contain:** no message text, personal data, passwords, keys, pilot user names or query strings. The Nginx access log keeps only the visitor's network (for example `203.0.113.0`), and its error log only critical messages. PostgreSQL logs errors without the statement or row values.

The price of this privacy is that a single visitor can't be traced from these logs, and a blocked or failed request shows up only as a status code. CERT-In's 2022 Directions refer to keeping logs for 180 days, while common Nginx log rotation keeps about 14: agree both points with the compliance owner.

The application allows 20 requests per minute per public address, so people in one office share that limit during a demonstration.

## Knowledge synchronisation

- `knowledge-sync` runs every **Sunday 03:00 IST**. Weekly sources are due every 7 days and fortnightly ones every 14. If the server was down at that time, the missed run starts a minute after start-up.
- A database lease allows one run at a time, a run stops after 15 minutes (hard stop at 17), and each run is recorded in `sync_run`.
- **Nothing is published automatically.** A person reviews, then publishes:

```bash
docker compose run --rm knowledge-sync python -m app.scheduler --next
docker compose run --rm knowledge-sync python -m app.cli sync-status
docker compose run --rm knowledge-sync python -m app.cli sync-pending
docker compose run --rm knowledge-sync python -m app.cli sync-review RECORD verified --reviewer "Full Name"
docker compose run --rm knowledge-sync python -m app.cli sync-publish
docker compose run --rm knowledge-sync python -m app.cli sync-rollback       # back to the previous publication
```

- The first run after the import collects every source, so expect many pending records.
- YouTube collection is off twice: the source is disabled in the database, and `YOUTUBE_COLLECTION_ENABLED=false` stops every YouTube request even if someone enables it. The eight curated video links are part of the application and need no collection.
- **International trial:** it ends on **31 December 2026**. From 1 January 2027 the assistant stops presenting it as open. Extend it only by reviewing and publishing new official information, never by changing a date.

## Backups

`bin/backup.sh` writes an encrypted database dump and the approved corpus to `backups/`. Schedule it daily as root:

```bash
echo '30 2 * * * root /opt/digiyatra/deploy/selfhost/bin/backup.sh >> /var/log/digiyatra-backup.log 2>&1' > /etc/cron.d/digiyatra-backup
```

- **Keep a copy of `secrets/backup.pass` somewhere other than this server.** Without it the backups can't be opened. Copy the backups off the server too.
- `bin/restore-check.sh` proves that the newest backup restores, in a throwaway container without network. Run it weekly and after every upgrade.
- The backup script never deletes anything. Remove old files yourself after checking the list: `ls -l backups/`.

**Restore into the live database** (this replaces its content: take a fresh backup first):

```bash
docker compose stop frontend backend knowledge-sync
gpg --batch --pinentry-mode loopback --passphrase-file secrets/backup.pass -d backups/digiyatra-DATE.dump.gpg |
  docker compose exec -T db pg_restore -U postgres -d digiyatra --clean --if-exists --exit-on-error
docker compose up -d          # `migrate` runs again and re-applies the grants
```

## Upgrade and rollback

```bash
grep DY_RELEASE .env                                       # note the current release
bin/backup.sh
# As the project user: scripts/prepare_selfhost_release.sh   (prints the package's SHA-256)
REL=<release>; SHA=<sha256>
cp /path/to/project/.cache/selfhost/digiyatra-$REL.tar.gz /root/
echo "$SHA  /root/digiyatra-$REL.tar.gz" | sha256sum -c && tar -xzf /root/digiyatra-$REL.tar.gz --no-same-owner -C /opt/digiyatra
bin/build.sh && docker compose up -d
```

Unpacking keeps `secrets/` and `backups/`, but replaces `.env`: put any setting you changed there back before `up`.

To go back, put the earlier `DY_RELEASE` in `.env` and run `docker compose up -d`: its images are still on the server. If the newer release added a database migration, restore the backup as well.

Updating the pinned base images is part of normal patching: change the digests in `compose.yaml`, `bin/build.sh` and `frontend/Dockerfile`, then package and build again. The frontend runs on Node.js 24 LTS, which is supported until 30 April 2028.

## Credentials

| Change | How |
|---|---|
| AI provider key | `bin/set-provider-key.sh NAME`, then `docker compose up -d backend` |
| Administrator password | `docker compose run --rm migrate python -m app.cli create-admin --email X --reset-password` (ends all of that person's sessions) |
| Pilot user | Edit `/etc/nginx/digiyatra-pilot.htpasswd`; no reload is needed |
| Proxy secret | Put the same new value in `secrets/backend.env` and `secrets/frontend.env`, then `docker compose up -d` |
| Database role password | `docker compose exec db psql -U postgres -c '\password dy_runtime'`, then update that role's URL in `secrets/` and `docker compose up -d` |

## Analytics retention (13 months)

The owner approved this for the self-hosted deployment on 2026-12-22, and it is **on**: the backend itself deletes older usage records, at start-up and then regularly. The new database starts empty, so nothing is deleted before early 2028. Preview it with:

```bash
docker compose run --rm backend python -m app.cli analytics-retention --dry-run
```

To stop it, put `ANALYTICS_RETENTION_ENABLED=false` in `.env` and run `docker compose up -d backend`. The approval doesn't cover the hosted Railway deployment, where it stays off.

## Incidents

| Symptom | First step |
|---|---|
| Site must go offline now | `bin/publish-site.sh remove` |
| The address shows another application and a certificate warning | The Digi Yatra site isn't enabled, so Nginx uses the server's default site. Don't change that site: run `bin/publish-site.sh https HOST` |
| Another application seems affected | `bin/publish-site.sh compare` shows what differs from the record; `bin/publish-site.sh remove` takes only this site out |
| Unexpected AI cost | Lower `AI_CALLS_PER_HOUR` in `.env`, `docker compose up -d backend`; revoke the key at the provider if needed |
| Wrong published answer | `sync-rollback`, or `sync-review RECORD revoked`, then `sync-publish` |
| `backend` unhealthy | `docker compose logs --tail 50 backend`; it refuses to start with an unsafe configuration and says why |
| Suspected data exposure | Take the site offline, keep the logs and volumes, tell the incident owner. CERT-In reporting is due within 6 hours for incidents that qualify |
