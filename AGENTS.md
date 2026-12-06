# AGENTS.md

## Project

Containerd/nerdctl Compose stack for the homelab — Immich, Gitea, Caddy, AdGuard,
Jellyfin, Hermes, Plik, Multica, Glance in `containerd/docker-compose.yml`, plus Home Assistant and its Matter Server in `containerd/hostnet/` (see
`containerd/README.md` for per-service notes). Host-level config (systemd units)
is applied with Ansible via `just deploy` (`ansible/playbook.yml`), which also
installs Hermes' dependency extras (`matrix`, `voice`) into the running container,
and sets up the hostnet stack (bluetooth.service, a ufw rule for Matter, `hostnet/.env`, `nerdctl compose up -d`).

This repo used to be a single-node K3s/Helmfile homelab on host `khadas`
(`10.250.163.241`). The K3s stack, the Helmfile releases (`k8s/`, `values/`,
`helmfile.yaml`) and the host itself were retired in 2026-10 — Compose is the
only deployment mechanism now. Service notes for apps that were dropped with the
cluster (Radarr, Prowlarr, Homepage) live in the *private* repo's `FUTURE.md`.

## Conventions

- `nerdctl compose`, never `docker compose` — named volumes resolve differently
  (`homelab_*` prefix) and mixing the two creates empty volumes.
- **Exception: `containerd/hostnet/`** (Home Assistant + Matter Server) runs on
  the *rootful* containerd with `network_mode: host` — `sudo nerdctl compose up -d`
  from that folder. Matter needs the real LAN (IPv6 link-local, mDNS, BlueZ),
  which rootless can't give. Separate compose project; never `include` it from
  the main file. Its `.env` holds only `DATA_ROOT` — never `--env-file ../.env`
  (nerdctl forwards it into the containers, leaking every secret). Containers
  run as uid 1000 so the backup can read their data.
- Service data lives under `DATA_ROOT` (see `containerd/README.md`), outside any
  git tree on the server. Never commit it.
- `containerd/docker-compose.yml` is the single source of truth for the Immich
  compose spec — `restore-drill/setup.sh` generates its copy from it; never
  hand-duplicate.

## Backups

One systemd timer/service pair, `kopia-homelab-backup`, runs `/usr/local/bin/homelab-backup` every 4h at `:15` (`OnCalendar=*-*-* 0/4:15:00`). The script, units and `DATA_ROOT/.kopiaignore` are templated by Ansible (`ansible/templates/`, applied via `just deploy`); paths come from `data_root` / `compose_dir` in `ansible/playbook.yml`, which must match `DATA_ROOT` in `containerd/.env`. Everything goes to the same kopia repository on Backblaze B2.

Each run:

1. **Dumps** into `DATA_ROOT/backups/` (mode 0700): `multica.sql.gz` (`pg_dump` of `multica_postgres`), `sqlite/<relative path>` (an online `.backup` copy of every SQLite DB under `DATA_ROOT` — Gitea, Hermes incl. the Matrix E2EE `crypto.db`, Plik, Jellyfin, Home Assistant's recorder), and `containerd.env` (the gitignored compose secrets).
2. **Snapshots two kopia sources:** `DATA_ROOT/library` (Immich, its own snapshot history — restore-drill depends on it) and `DATA_ROOT` itself, filtered by `.kopiaignore`. Anything new under `DATA_ROOT` is backed up by default; `.kopiaignore` lists what isn't: `library/` (own source), the live Postgres dirs `postgres/` and `multica/postgres/` (unsafe to copy while running — covered by the dumps), `adguard/work/` (query log), Hermes caches/installs/tools/logs, Home Assistant deps/tts/logs/own backups, Jellyfin cache/metadata/extracted subtitles, and `*-backup-*` upgrade copies. `~/media` is deliberately not backed up. `DATA_ROOT` minus all that is ~100 MB.

**Container-owned files.** Rootless containerd maps container uids onto subuids (e.g. `hermes-data/` is 100999, mode 0700), which the host user can't read. The script runs the SQLite copies and the `DATA_ROOT` snapshot inside the rootlesskit user namespace (`nsenter -U -m -t $(cat $XDG_RUNTIME_DIR/containerd-rootless/child_pid)` — what `nerdctl unshare` does; this nerdctl build lacks it). There we are root, so everything is readable, and what kopia writes still lands as our user. The library is snapshotted outside the namespace so its recorded ownership stays as before. **Restore `DATA_ROOT` paths inside the namespace too** to get the original ownership back, e.g.:

```bash
P=$(cat $XDG_RUNTIME_DIR/containerd-rootless/child_pid)
nsenter -U --preserve-credentials -m -t "$P" kopia snapshot restore <snapshot-id>/hermes-data ./hermes-data
gunzip -c backups/multica.sql.gz | nerdctl exec -i multica_postgres psql -U multica -d multica
```

If a live SQLite file comes back corrupt (it was copied mid-write), use its twin under `backups/sqlite/`.

**Immich's DB** isn't dumped by the script: Immich's own scheduled DB backup (Administration → Settings → Backup in the UI, not stored in git) writes `pg_dump` output into `library/backups/` **daily at 02:00**, which rides along in the library snapshot. The 04:15 run is the first to carry each new dump, so the Immich DB in the newest snapshot can be up to a day old.

**After editing the templates**, `just deploy` alone is sufficient — `daemon-reload` doesn't restart an already-running timer with the old `OnCalendar` baked in, so the playbook notifies a handler (`Restart kopia-homelab-backup timer`) whenever the unit content actually changes. The playbook also removes the old `kopia-immich-backup` units. A failed dump or snapshot makes the service exit non-zero (`systemctl status kopia-homelab-backup`), but the remaining steps still run.

**Restore drills**: `restore-drill/` is a throwaway Immich instance for testing recovery locally, driven by the project-scoped `restore-drill` skill (`.claude/skills/restore-drill/`) plus two checked-in scripts. `setup.sh` generates `docker-compose.yml` from `containerd/docker-compose.yml` (the single source of truth for the compose spec — never hand-duplicated) and a throwaway `.env` with a fresh DB password; `restore.sh` connects to the already-authenticated kopia repository and restores the latest snapshot into `restore-drill/library`. B2 credentials (bucket, key ID, application key) live in `restore-drill/keys.txt` (gitignored, template at `keys.txt.example`) — deliberately separate from the compose `.env`, and the repository *password* itself is never stored anywhere, only supplied interactively when connecting kopia. The skill restores the snapshot, brings the stack up, then leaves the DB half to Immich's own "Restore Your Library" wizard, which replays the newest `library/backups/immich-db-backup-*.sql.gz` against the fresh Postgres container. `restore-drill/keys.txt`, `docker-compose.yml`, `.env`, `library/`, `postgres/`, and `.kopia/` are all gitignored — credentials, generated config, and restored data never get committed.

## Directory structure

```
├── containerd/
│   ├── docker-compose.yml      # The whole stack (Immich, Gitea, Caddy, AdGuard, Jellyfin, Hermes, Plik, Multica, Glance, Home Assistant)
│   ├── Caddyfile
│   ├── README.md               # Per-service notes (data layout, gotchas)
│   ├── hermes/                 # Hermes personas + .example config seeds
│   ├── homeassistant/          # Home Assistant configuration.yaml + .storage/http seeds
│   ├── hostnet/                # ROOTFUL compose project: Home Assistant + Matter Server (host network)
│   └── glance/                 # Glance module, `include`d by the main compose file
│       ├── docker-compose.yml  #   glance + claude-usage + container-stats services
│       ├── config/             #   glance.yml + widgets/ (one file per widget)
│       ├── claude-usage/       #   Stdlib-Python API behind the Claude usage widget
│       └── container-stats/    #   Stdlib-Python API behind the Containers widget
├── ansible/                    # Kopia backup (script + timer) + Hermes extras, via `just deploy`
├── restore-drill/              # Scripts for the throwaway Immich restore-drill instance
├── .claude/skills/restore-drill/  # The restore-drill skill itself
└── justfile                    # `just deploy` — runs ansible/playbook.yml against $HOST
```
