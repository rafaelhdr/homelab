# containerd / nerdctl

The homelab's containerd/nerdctl Compose stack (Immich, Gitea, Caddy, AdGuard, Jellyfin, Hermes, Plik, Multica, Glance) — the only deployment mechanism since the old K3s/Helmfile stack was removed in 2026-10.

## Setup (Immich)

1. `rsync` your backed-up Immich library into `./library` (under `DATA_ROOT` — see [Data root](#data-root); `./postgres` for the database).
2. Bring it up:

   ```bash
   nerdctl compose up -d
   ```

3. Open `http://<host>:2283` and create the admin account.

## Data root

Service data (Immich `library`/`postgres`, `adguard/`, `jellyfin/`, `gitea/`, `hermes-data/`, `plik/`, `multica/`) lives under `DATA_ROOT`, which defaults to `.` (this folder) so the stack stays standalone. On the server it points at a directory outside any git tree — set `DATA_ROOT=/home/rafaelhdr/homelab-data` in `.env` to keep live state out of clones (`git clean` can't touch it).

## Notes (Immich)

- `.env` holds `DB_PASSWORD` — gitignored, don't commit it.
- `docker-compose.yml` is copied from [immich-app/immich's release compose file](https://github.com/immich-app/immich/releases/latest/download/docker-compose.yml). When bumping `IMMICH_VERSION`, diff against that file first and re-sync any changes (image digests, service definitions).
- Machine learning is enabled (CPU inference, no hardware acceleration configured).
- `nerdctl compose` reads the same compose spec as `docker compose`; commands are otherwise identical (`nerdctl compose logs -f`, `nerdctl compose down`, etc).

## Plik

Temporary file and text sharing ([source](https://github.com/root-gg/plik)): open the web UI on one device, upload a file or paste text, then open the link on another.

- **Web**: `http://share.internal` (Caddy → `plik:8080`). No host port is published, so Caddy is the only way in. AdGuard needs a DNS rewrite `share.internal` pointing at the same address as `photos.internal`/`git.internal`.
- **Auth**: optional. Anonymous uploads work, but uploads made while logged in are listed under **My uploads** on any device, so there's no link to pass around. Uploads expire after 30 days by default.
- **First login**: user `admin` is created on first start with a random password printed once in the logs: `nerdctl logs plik | grep -i password`. Log in and change it in the UI.
- **Data**: `./plik` (under `DATA_ROOT`): `files/` holds the uploads and `plik.db` holds the metadata. Never commit it.

## Glance

Dashboard ([source](https://github.com/glanceapp/glance)) at `http://dash.internal`: one page with host resources, the status of every service in this stack, per-container CPU/memory and a Claude Code usage panel.

- **Web**: `http://dash.internal` (Caddy → `glance:8080`). No host port. AdGuard needs a DNS rewrite `dash.internal`, same answer as `photos.internal`.
- **Layout**: everything lives in `glance/`, a self-contained module. `glance/docker-compose.yml` defines `glance`, `claude-usage` and `container-stats` and is pulled into the main compose file via `include`. Run compose commands from `containerd/` as usual, e.g. `nerdctl compose up -d glance claude-usage container-stats`.
- **Config**: `glance/config/glance.yml` holds the page layout. Each widget that needs more than a few lines gets its own file under `glance/config/widgets/`, pulled in with `- $include: widgets/<name>.yml`. Glance pastes the file in place of the whole `- $include:` line, so a widget file must itself be a list item (start with `- type: ...`); check with `nerdctl run --rm -v $PWD/glance/config:/app/config:ro docker.io/glanceapp/glance:v0.8.8 --config /app/config/glance.yml config:validate`. `config/` is mounted read-only as a directory, and Glance reloads it and any included file on save, so no restart is needed. An invalid edit keeps the old config running; check `nerdctl logs glance`.
- **Service checks**: the `monitor` widget checks each service by its compose name (`check-url`, e.g. `http://gitea:3000/api/healthz`), so it doesn't need `*.internal` to resolve inside the container. Clicking a tile opens the Caddy URL. Add a new service there when you add one to the stack.
- **Server stats**: Glance's built-in `server-stats` widget (`glance/config/widgets/server-stats.yml`) shows host CPU, RAM, swap, root disk, temperature and uptime. `/proc` isn't namespaced for these, so the glance container sees the host's numbers. For the disk bar, the host's `/` is mounted read-only at `/host/root` in the glance container. To show another disk, mount it under `/host/` and add it to `mountpoints`. The hostname shown is the `name:` in the widget, not the real one.
- **Containers**: `container-stats` (`glance/container-stats/server.py`, stdlib Python on `python:3.13-alpine`, like `claude-usage`) reports CPU and memory per running container as JSON at `/containers`. It reads each container's cgroup v2 files (host `/sys/fs/cgroup`, read-only) and maps IDs to names using nerdctl's name store (`~/.local/share/nerdctl`, read-only; for rootful nerdctl it would be `/var/lib/nerdctl`). It samples every 5s in the background, so CPU% covers the last 5 seconds. CPU follows `docker stats`, where 100% means one full core. Memory excludes reclaimable page cache (`inactive_file`), again like `docker stats`. The widget is `glance/config/widgets/containers.yml`, shown below Claude usage, sorted by memory and collapsed after 8 rows. No host port.
- **Claude usage**: `claude-usage` is a stdlib-Python HTTP server (`glance/claude-usage/server.py`, run on a stock `python:3.13-alpine`, no build) that reads the transcripts Claude Code writes to `~/.claude/projects` (mounted read-only) and serves `/usage` as JSON. The widget is `glance/config/widgets/claude-usage.yml`. The widget starts with **Current session** and **This week**, the same "% used" and reset times as Claude's Settings → Usage page. Those come from Anthropic's usage endpoint (`api.anthropic.com/api/oauth/usage`), called at most every 2 minutes with Claude Code's own OAuth token. For that, `~/.claude` is mounted read-only (the folder, not the file: Claude Code replaces `.credentials.json` when it refreshes the token). The sidecar only reads the token and never refreshes it, so it can't log Claude Code out. When the token has expired, it keeps the last answer until Claude Code refreshes it, and the error shows in red under the bars. Each limit also shows the tokens and messages from the transcripts inside that window. If the endpoint has never answered, the widget falls back to the local 5-hour window (ccusage's rule: it starts at the hour of the first message and lasts 5h). Below that: today, the last 7 days per day, and the top projects and models. No host port. It only sees sessions run as the user who runs compose on this host. Reset times use the host timezone (`/etc/localtime`).
- **Data**: none. Glance keeps no state.

### Bumping the version

`image: docker.io/glanceapp/glance:<version>` in `docker-compose.yml`, then `nerdctl compose up -d glance`. Check the release notes for widget/template changes.

## Multica

Issue tracker with AI coding agents as assignees ([source](https://github.com/multica-ai/multica), [self-hosting docs](https://github.com/multica-ai/multica/blob/main/SELF_HOSTING.md)). Three containers: `multica-backend` (Go API + WebSocket, runs its own migrations), `multica-frontend` (Next.js) and `multica-postgres` (pgvector/pg17). The server never runs agents itself. A `multica` daemon does that, on any machine where an agent CLI (Claude Code, Codex, …) is installed and logged in.

- **Web**: `http://kanban.internal`. Caddy sends `/ws` to the backend and everything else to the frontend. No host ports are published.
- **Secrets** (`.env`): `MULTICA_DB_PASSWORD` and `MULTICA_JWT_SECRET`, each `openssl rand -hex 32`. Compose refuses to start until both are set.
- **Login**: email + one-time code. No mail server is configured, so the code is written to the log: `nerdctl logs multica_backend 2>&1 | grep 'Verification code'`. Signup is open to anyone who can reach the site, and the first account creates the workspace.
- **Agents**: on the machine that runs them, install the CLI (`curl -fsSL https://raw.githubusercontent.com/multica-ai/multica/main/scripts/install.sh | bash`), then `multica setup self-host` and point it at `http://kanban.internal`. The runtime shows up under **Settings → Runtimes**.
- **Data**: `./multica` (under `DATA_ROOT`). `postgres/` holds the database and `uploads/` holds attachments. Never commit it.
- **Telemetry** is off (`DO_NOT_TRACK=1`). Upstream turns it on by default.

### First run

1. Add `MULTICA_DB_PASSWORD` and `MULTICA_JWT_SECRET` to `.env`.
2. AdGuard: DNS rewrite `kanban.internal`, same answer as `photos.internal`.
3. `nerdctl compose up -d`, then log in with the code from the backend log.

### Bumping the version

The backend and web images share one tag (`v0.13.0`). Change both together, diff `docker-compose.selfhost.yml` upstream for new required env, then `nerdctl compose up -d`.

## Gitea

Self-hosted Git service ([docs](https://docs.gitea.com/installation/install-with-docker/)), configured entirely from `docker-compose.yml` — SQLite on a bind mount, so no extra database service and nothing new in `.env`.

- **Web**: `http://git.internal` (Caddy → `gitea:3000`), also published directly on `:3000`.
- **SSH**: host port `2222` → container `22`. Host port 22 stays this machine's own `sshd`. `GITEA__server__SSH_PORT=2222` is set so clone URLs show the real port.
- **Data**: `./gitea` (relative to this folder) — git repos, the SQLite DB, and `gitea/conf/app.ini`, which holds Gitea's auto-generated `SECRET_KEY`/`INTERNAL_TOKEN`. Backed up by `kopia-homelab-backup` (see `AGENTS.md` → "Backups"); never commit it.
- **Registration** is disabled and the install wizard is locked (`INSTALL_LOCK=true`), so clone URLs are correct on first boot.

### First run

1. AdGuard: add a DNS rewrite `git.internal` → `100.82.83.52`, like `photos.internal`/`dns.internal`.
2. `nerdctl compose up -d`
3. Create the admin account — Gitea refuses to run its CLI as root, hence `-u git`:

   ```bash
   nerdctl exec -u git gitea gitea admin user create --admin \
     --username <you> --email <you@example.com> --password '<pw>' --must-change-password
   ```

4. Optional, on each machine you push from — hides the non-standard SSH port so
   `git clone git@git.internal:<you>/repo.git` carries no port in the URL:

   ```
   Host git.internal
       User git
       Port 2222
   ```

### Bumping the version

`image: docker.io/gitea/gitea:<version>` in `docker-compose.yml` — change the tag, then `nerdctl compose up -d`. Gitea migrates its own schema on start, so no manual DB step.

## Hermes

[Hermes Agent](https://github.com/NousResearch/hermes-agent) — an AI agent that lives in Matrix. One gateway process, two equal agents:

| Profile | Role | Matrix room |
|---|---|---|
| *(host)* | empty default profile — multiplexing host + dashboard, **not an agent** | — |
| `ons-thuis` | grocery list, storeroom, family calendar | the home/grocery room |
| `root` | repo dependency updates | the root room |

Neither agent is "the main one": `~/.hermes` is always the multiplexing host and cannot be renamed, but it is deliberately left empty so both real agents sit beside each other as named profiles. Both run Xiaomi MiMo (`mimo-v2-flash`) via the built-in `xiaomi` provider.

- **Web**: `http://hermes.internal` (Caddy → `hermes:9119`, the dashboard the gateway serves in-process when `HERMES_DASHBOARD=1`; login with the basic-auth user in `hermes/host/.env`). The dashboard publishes **no** host port — Caddy is the only route in. **Auth is mandatory**: Hermes refuses to bind `0.0.0.0` without an auth provider and requires auth whenever `HERMES_DASHBOARD_PUBLIC_URL` is set, even behind a reverse proxy. That URL must match the Caddy site name or the Host guard rejects requests. `GET /` answers `302 → /login`; `/api/status` is public by design.
- **Data**: `./hermes-data` (relative to this folder, under `DATA_ROOT`) — host `config.yaml`/`.env`, then `profiles/{ons-thuis,root}/` each holding their own config, `.env` secrets and Matrix device tokens, `state.db`, sessions, and the E2EE crypto store. Backed up by `kopia-homelab-backup` minus caches/installs (see `AGENTS.md` → "Backups"); never commit it (gitignored).
- **Source**: `./hermes/` — `host/` (gateway settings), plus per-agent personas (`AGENTS.md`, `SOUL.md`, bind-mounted read-only) and `.example` files for the `config.yaml` / `cron/jobs.json` that Hermes keeps writable in `hermes-data/`.

Hermes runs two Matrix **devices** on one bot account, one per agent. The multiplexing gateway refuses to poll a single token from two profiles, so each gets its own `MATRIX_ACCESS_TOKEN` / `MATRIX_DEVICE_ID`. Pin both — restarting must never mint a fresh device.

The root profile's `monthly-repo-updates` cron job is seeded **disabled**: it needs `gh` and a GitHub App that are deliberately not in the image. See `hermes/README.md`.

### First run

1. Seed the config, cron and `.env` files into `hermes-data/` from the `.example` files under `hermes/` (host, then `profiles/ons-thuis/` and `profiles/root/`), then fill in the secrets (Xiaomi key, Matrix credentials, room ids). Steps in `hermes/README.md`.
2. Carry the household state over from wherever Hermes ran before, into `hermes-data/profiles/ons-thuis/`: `grocery.md`, `future-appointments.md`, `past-appointments.md`, `memories/`. Not `state.db`, `sessions/`, `platforms/` or `config.yaml`.
3. AdGuard: add a DNS rewrite `hermes.internal` → `100.82.83.52`, like `photos.internal`/`git.internal` (same answer as its neighbours — check what they resolve to and match, rather than trusting a literal here).
4. `nerdctl compose up -d`, then `nerdctl logs -f hermes` — expect both profiles served and both Matrix devices claimed.

### Bumping the version

`image: docker.io/nousresearch/hermes-agent:<version>` in `docker-compose.yml` — change the tag, then `nerdctl compose up -d`. Hermes migrates its own `config.yaml`. For a significant release, diff `hermes/*/config.yaml.example` against the new upstream [`cli-config.yaml.example`](https://github.com/NousResearch/hermes-agent/blob/main/cli-config.yaml.example) and re-apply the deltas.
