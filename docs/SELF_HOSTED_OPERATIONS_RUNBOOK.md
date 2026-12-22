# Self-hosted operations runbook

All commands run as root in `deploy/selfhost`, unless stated otherwise. They touch only the Compose project `digiyatra`. **Never use** `docker system prune`, `docker volume prune` or a Docker restart on a shared server, and never `docker compose down -v`: it deletes the database.

## Daily checks

| Task | Command |
|---|---|
| Status | `docker compose ps` |
| Health | `curl -s http://127.0.0.1:18740/api/v1/health` |
| Errors | `docker compose logs --since 24h backend \| grep -E 'ERROR\|WARNING'` |
| Memory and CPU | `docker stats --no-stream $(docker compose ps -q)` |
| Knowledge, usage and cost | `docker compose run --rm knowledge-sync python -m app.cli ops-report` |

Logs hold no message text. The Nginx access log holds visitor addresses, which are personal data: restrict access to it and agree a retention period with the compliance owner (CERT-In's 2022 Directions refer to 180 days, while common Nginx log rotation keeps about 14).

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
- YouTube collection is off (`yt-channel-digiyatrafoundation`). The eight curated video links are part of the application and need no collection. Don't run `sync-enable` for that source.
- **International trial:** it ends on **31 December 2026**. From 1 January 2027 the assistant stops presenting it as open. Extend it only by reviewing and publishing new official information, never by changing a date.

## Backups

`bin/backup.sh` writes an encrypted database dump and the approved corpus to `backups/`. Schedule it daily as root:

```bash
echo '30 2 * * * root /path/to/project/deploy/selfhost/bin/backup.sh >> /var/log/digiyatra-backup.log 2>&1' > /etc/cron.d/digiyatra-backup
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
su - PROJECT_USER -c 'cd /path/to/project && scripts/prepare_selfhost_release.sh'
docker compose build && docker compose up -d
```

To go back, put the earlier `DY_RELEASE` in `.env` and run `docker compose up -d`: its images are still on the server. If the newer release added a database migration, restore the backup as well.

Updating the pinned base images is part of normal patching: change the digests in `compose.yaml` and `frontend/Dockerfile`, then rebuild with `docker compose build --pull`. **Node.js 20 no longer receives security updates**; the application is tested on it, so plan and test a move to a supported version before any open launch.

## Credentials

| Change | How |
|---|---|
| AI provider key | `bin/set-provider-key.sh NAME`, then `docker compose up -d backend` |
| Administrator password | `docker compose run --rm migrate python -m app.cli create-admin --email X --reset-password` (ends all of that person's sessions) |
| Pilot user | Edit `/etc/nginx/digiyatra-pilot.htpasswd`; no reload is needed |
| Proxy secret | Put the same new value in `secrets/backend.env` and `secrets/frontend.env`, then `docker compose up -d` |
| Database role password | `docker compose exec db psql -U postgres -c '\password dy_runtime'`, then update that role's URL in `secrets/` and `docker compose up -d` |

## Analytics retention (13 months), after approval

It is prepared but **off**. Once the owner has approved the period in writing:

```bash
docker compose run --rm backend python -m app.cli analytics-retention --dry-run    # what would be deleted
echo 'ANALYTICS_RETENTION_ENABLED=true' >> .env && docker compose up -d backend
```

The backend then deletes older usage records by itself. Set it back to `false` to stop. Deleted rows come back only from a backup.

## Incidents

| Symptom | First step |
|---|---|
| Site must go offline now | `rm /etc/nginx/sites-enabled/digiyatra && nginx -t && systemctl reload nginx` |
| Unexpected AI cost | Lower `AI_CALLS_PER_HOUR` in `.env`, `docker compose up -d backend`; revoke the key at the provider if needed |
| Wrong published answer | `sync-rollback`, or `sync-review RECORD revoked`, then `sync-publish` |
| `backend` unhealthy | `docker compose logs --tail 50 backend`; it refuses to start with an unsafe configuration and says why |
| Suspected data exposure | Take the site offline, keep the logs and volumes, tell the incident owner. CERT-In reporting is due within 6 hours for incidents that qualify |
