# Deploy: Checklists (DragTask) on the Flight7 VPS

Shared Contabo Ubuntu 24.04 VPS (same host as doc_flight7). Nginx + Let's Encrypt in front,
gunicorn on `127.0.0.1:8002`, PostgreSQL, Redis (rate-limit counters). GitHub Actions ships every
push to `main` over a restricted SSH key once `CHECKLISTS_DEPLOY_ENABLED=true`.

| Item | Value |
|---|---|
| Service account | `checklists` (runs gunicorn, owns `/srv/checklists/media`) |
| Deploy account | `checklists-deploy` (SSH forced command only, builds releases) |
| Releases | `/srv/checklists/releases/<sha>/` (code + own `.venv` + `staticfiles`) |
| Active / previous | `/srv/checklists/current`, `/srv/checklists/previous` (symlinks) |
| Uploads | `/srv/checklists/media/` (outside releases) |
| DB backups | `/srv/checklists/backups/*.dump` (pg_dump before every migrate, last 10) |
| Env file | `/etc/checklists/checklists.env` (`root:checklists`, `0640`) — see `checklists.env.example` |
| Receiver | `/usr/local/libexec/checklists-receive` (root-owned copy of `receive_release.py`) |
| manage.py | `sudo checklists-manage <command>` (wrapper with the service env) |

## Files

- `receive_release.py` — forced-command receiver: `publish <sha>` (tar.gz on stdin), `rollback`, `status`.
  Builds the venv, runs `check --deploy` + `collectstatic`, backs up the DB, migrates, swaps `current`,
  restarts and checks `/healthz` reports the SHA; restores the previous release if that fails.
- `test_receive_release.py` — unit tests (`python -m unittest discover -s deploy -p 'test_*.py'`).
- `checklists.service` — systemd unit. `checklists.nginx.conf` — final vhost (replace the example name).
- `sudoers.checklists-deploy` — lets the deploy account run only `systemctl restart checklists.service`.
- `checklists-manage` — runs `manage.py` as `checklists` with the env file.

## Operations

```bash
sudo -u checklists-deploy /usr/local/libexec/checklists-receive status
sudo -u checklists-deploy /usr/local/libexec/checklists-receive rollback   # previous release + restart + verify
journalctl -u checklists -n 100 --no-pager
sudo checklists-manage createsuperuser
curl -s https://NAME/healthz        # {"revision": "<sha>", "db": "ok"}
```

Rollback does not revert migrations. To restore the database:
`sudo -u postgres pg_restore --clean --if-exists -d checklists /srv/checklists/backups/<file>.dump`.

Manual deploy from GitHub: `gh workflow run ci-deploy.yml -R FLYGHT7/checklists --ref main`.

The step-by-step first install is in the local plan `docs/2026-12-03-vps-deploy.md` (not committed).
