# containerd / nerdctl

The homelab's containerd/nerdctl Compose stack (Immich, Gitea, Caddy, AdGuard, Jellyfin, Hermes, Plik, Multica, Glance, Home Assistant) — the only deployment mechanism since the old K3s/Helmfile stack was removed in 2026-10.

## Setup (Immich)

1. `rsync` your backed-up Immich library into `./library` (under `DATA_ROOT` — see [Data root](#data-root); `./postgres` for the database).
2. Bring it up:

   ```bash
   nerdctl compose up -d
   ```

3. Open `http://<host>:2283` and create the admin account.

## Data root

Service data (Immich `library`/`postgres`, `adguard/`, `jellyfin/`, `gitea/`, `hermes-data/`, `plik/`, `multica/`, `homeassistant-data/`, `matter-server-data/`) lives under `DATA_ROOT`, which defaults to `.` (this folder) so the stack stays standalone. On the server it points at a directory outside any git tree — set `DATA_ROOT=/home/rafaelhdr/homelab-data` in `.env` to keep live state out of clones (`git clean` can't touch it).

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

## Home Assistant

Home automation hub ([docs](https://www.home-assistant.io/installation/linux#docker-compose)), run as **Home Assistant Container**: just HA Core, without the Supervisor or the add-on store. Two containers, `homeassistant` and `matter-server`, defined in **`hostnet/docker-compose.yml`** and run on the **rootful** (system) containerd with host networking — not in the rootless stack like everything else.

### Why rootful + host network

Rootless containerd puts every container behind rootlesskit's NAT (`gvisor-tap-vsock`); even `network_mode: host` there only means rootlesskit's namespace, not the LAN. That NAT breaks IPv6 link-local, mDNS multicast and inbound connections from devices — exactly what Matter runs on. Under rootful containerd, `network_mode: host` is the real host network, so HA and the Matter Server see the LAN like any other machine on it.

Both containers run as **uid 1000** (`user: "1000:1000"`), which under rootful containerd *is* the host user. Files in `DATA_ROOT` stay owned by that user, so `kopia-homelab-backup` (which reads `DATA_ROOT` inside the rootless user namespace, where host root shows up as `nobody`) can still read HA's 0600 `.storage/` files.

Living with two runtimes:

- `nerdctl ps` shows the rootless stack only; **`sudo nerdctl ps`** shows `homeassistant` and `matter-server`. Neither manages the other's containers.
- The two are separate compose projects (`homelab` and `homelab-hostnet`). Never `include` `hostnet/` from the main file.
- Host-network containers bind host ports directly: 8123 (HA), 5580 (Matter Server, localhost only), plus mDNS 5353. Don't publish those from the rootless stack.
- HA isn't on the compose network, so Caddy and Glance reach it at the host's LAN IP (`192.168.51.17:8123`; the Caddyfile reads `HA_UPSTREAM` to override). That IP is AdGuard's too, so it is already a fixed DHCP reservation.
- `hostnet/.env` holds **only** `DATA_ROOT` (written by Ansible). Don't run with `--env-file ../.env`: nerdctl passes `--env-file` through to every container, leaking all of the main stack's secrets into them.

### Host requirements (applied by `just deploy`)

- `bluetooth.service` enabled: the Matter Server commissions Wi-Fi devices over the host adapter (`hci0`) through BlueZ/D-Bus. BlueZ's default D-Bus policy lets uid 1000 use it.
- ufw: `allow in on eno0 from fe80::/10 proto udp`. Matter talks to devices over IPv6 link-local UDP on ephemeral ports, so the rule is scoped by interface and prefix, not port. ufw's stock rules already allow mDNS.
- The LAN has **no routable IPv6** (no router advertisements; `eno0` only has a link-local address). Matter works on link-local alone: the plug was commissioned and is controlled over `fe80::…%eno0`.

### Config and data

- **Web**: `http://home.internal` (Caddy → `192.168.51.17:8123`). AdGuard needs a DNS rewrite `home.internal`, same answer as `photos.internal`. The mobile app works through the same URL. Port 8123 is closed on the LAN by ufw, but reachable over NetBird (`wt0` bypasses ufw); HA's own login protects it.
- **Seeds** (once, before the first start; see First run). After that the live copies are HA's, like Hermes' `config.yaml`.
  - `homeassistant/configuration.yaml.example` → `configuration.yaml`: HA's default config.
  - `homeassistant/http.json` → `.storage/http`: HA's HTTP settings, trusting `X-Forwarded-For` from the host's own LAN IP (`192.168.51.17`, which is where Caddy's requests come from through rootlesskit) and localhost. Without it, HA answers every request through Caddy with **400 Bad Request**.
- **Why not `http:` in `configuration.yaml`**: in current releases (seen on 2026.11.3), HA moves the YAML `http:` block into `.storage/http` as a *pending trial*. An admin has to confirm it in the UI within 5 minutes, or HA reverts to the last confirmed config, which has no proxy settings. On a fresh install no admin exists yet, so it always reverts, and after that HA ignores the YAML block for good. Seeding `.storage/http` directly skips the trial. To change these settings later, use Settings → System → Network in the UI, and confirm within 5 minutes.
- **Data**: `homeassistant-data/` (under `DATA_ROOT`) holds `configuration.yaml`, `.storage/` (users, device and entity registries, integration config entries), and `home-assistant_v2.db` (SQLite history). `matter-server-data/` holds the **Matter fabric** (keys and commissioned nodes) — lose it and every Matter device has to be factory reset and re-paired. Both are backed up by `kopia-homelab-backup`; the SQLite dump picks up the recorder DB automatically. HA's `deps/`, `tts/`, logs and own `backups/` are excluded. Never commit either.
- `/run/dbus` is mounted into HA too, for its Bluetooth integration (part of `default_config`). It logs one error about missing `NET_ADMIN`/`NET_RAW` ("automatic adapter recovery is unavailable"); that's harmless and deliberately not granted.

### Matter

The Matter Server is [matterjs-server](https://github.com/matter-js/matterjs-server) (the Python `python-matter-server` is discontinued; this is its drop-in replacement). HA's Matter integration connects to it at **`ws://localhost:5580/ws`**. Its WebSocket API and dashboard have no authentication, so it listens on `127.0.0.1` only; for the dashboard, `ssh -L 5580:127.0.0.1:5580 <host>` and open `http://localhost:5580`.

**Pairing a new Wi-Fi Matter device** (no Google/Apple Home involved):

1. Put the device within ~1 m of the server (the internal Bluetooth has short range) and into Matter pairing mode.
2. The Matter Server needs the Wi-Fi credentials it hands to the device: set once via the WebSocket API command `set_wifi_credentials` (stored in `matter-server-data/`). The IoT Wi-Fi network must be on the same LAN (layer 2) as the server: Matter uses link-local multicast.
3. In HA: Settings → Devices & services → Matter → **Add device**, or the API command `commission_with_code` with the 11-digit code. Pairing takes about 30–60 s.
4. Afterwards the device can move anywhere with 2.4 GHz Wi-Fi coverage; no DHCP reservation needed, the server re-finds it over mDNS.

**Paired devices**:

- **KlikAanKlikUit MACC-2300S** smart plug (Trust International, node 8, firmware 1.1.14). Matter over Wi-Fi plus a 433 MHz Start-Line receiver. Pairing mode: one **short press** → LED blinks green for **5 min** (a green blink that stops after ~12 s is the 433 MHz remote-learning mode instead). Matter reset: hold 15 s until red blink, then hold 6 s again → 4 clicks. 2.4 GHz Wi-Fi only.

### Devices without Matter

| | Works? | Notes |
|---|---|---|
| HA → device on the LAN (HTTP, WebSocket, TCP) | ✅ | Most local integrations, Shelly and ESPHome included. |
| Device → HA on the LAN (webhooks, a device's "outbound WebSocket") | ✅ | Via `http://home.internal`; port 8123 directly needs a ufw rule. |
| Auto-discovery (mDNS/zeroconf, SSDP, DHCP) | ✅ | Host network. Discovered devices show up under Settings → Devices & services. |
| Cloud integrations (Tuya, Google, …) | ✅ | Outbound internet. |
| Thread devices | ⚠️ | Need a Thread border router on the LAN and routable IPv6 (RA processing on the host); not set up. |
| USB radios (Zigbee/Z-Wave sticks) | ⚠️ | Add `devices: ["/dev/serial/by-id/<id>:/dev/ttyUSB0"]` to `homeassistant`. As uid 1000 the host user must be in the `uucp` group to open the port (add `group_add` for it). |

### The Shelly switch

The current device is a **Shelly 1 Mini Gen3** (`shelly1minig3-5432045e31e8`) at `192.168.51.186`, with no device password. Gen2+ Shelly devices speak RPC over a WebSocket that **HA opens to the device**, and state changes are pushed to HA over that connection right away, without polling. The integration created `switch.shelly1minig3_5432045e31e8` (the relay), `binary_sensor.…_input_0` (the wall-switch input), a restart button and a firmware `update` entity.

1. Settings → Devices & services → **Add integration** → *Shelly* → host `192.168.51.186` (or accept the discovered device).
2. Reserve that IP in the router's DHCP, so the config entry keeps pointing at the right device.
3. Optional: set a device password in the Shelly web UI first (`http://192.168.51.186` → Settings → Authentication). HA will then ask for it.

### Adding more devices later

For each new device, check how its HA integration connects. The integration page lists its **IoT class**:

- **Local polling / Local push** (Shelly, ESPHome, Tasmota, WLED, Hue bridge, most IP devices): usually discovered automatically; otherwise add by IP.
- **Matter**: see [Matter](#matter) above.
- **Needs an MQTT broker** (Tasmota-MQTT, Zigbee2MQTT, Frigate, …): add a `mosquitto` service. There are no add-ons in Container mode, so every "add-on" becomes its own service. With HA on the host network, either put Mosquitto in `hostnet/` too (host network, `localhost:1883`) or in the rootless stack with a published port.
- **Zigbee**: a USB coordinator (see the table) or a network coordinator, plus ZHA (built in). Use Zigbee2MQTT (its own service + Mosquitto) if you want its wider device support.

### First run

```bash
cd containerd
D=${DATA_ROOT:-.}/homeassistant-data   # DATA_ROOT as set in .env
mkdir -p "$D" "${DATA_ROOT:-.}/matter-server-data"
cp homeassistant/configuration.yaml.example "$D/configuration.yaml"
touch "$D"/{automations,scripts,scenes}.yaml   # configuration.yaml !includes them
mkdir -p "$D/.storage"
cp homeassistant/http.json "$D/.storage/http"   # trust Caddy (see Config above)
grep '^DATA_ROOT=' .env > hostnet/.env          # only DATA_ROOT (Ansible does this too)
sudo systemctl enable --now bluetooth
(cd hostnet && sudo nerdctl compose up -d)
nerdctl compose up -d --force-recreate caddy    # picks up the site
```

1. AdGuard: DNS rewrite `home.internal`, same answer as `photos.internal`.
2. Open `http://home.internal` and go through onboarding (owner account, location, units).
3. Settings → Devices & services → Add integration → **Matter** → URL `ws://localhost:5580/ws`.
4. Add the Shelly (above).

### Bumping the version

HA: `image: ghcr.io/home-assistant/home-assistant:<version>` in `hostnet/docker-compose.yml`, then `cd hostnet && sudo nerdctl compose up -d homeassistant`. HA migrates its own `.storage` and DB on start. Read the release notes' **Backward-incompatible changes** section first. HA releases monthly (`YYYY.MM.patch`). Matter Server: same, `ghcr.io/matter-js/matterjs-server:<version>`.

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

`ons-thuis` can file Multica tickets ("maak een ticket…") through the homelab MCP server on the host — no CLI and no Multica credential in the container, just one allowlisted tool. Setup is in `hermes/README.md#multica`.

The root profile's `monthly-repo-updates` cron job is seeded **disabled**: it needs `gh` and a GitHub App that are deliberately not in the image. See `hermes/README.md`.

### First run

1. Seed the config, cron and `.env` files into `hermes-data/` from the `.example` files under `hermes/` (host, then `profiles/ons-thuis/` and `profiles/root/`), then fill in the secrets (Xiaomi key, Matrix credentials, room ids). Steps in `hermes/README.md`.
2. Carry the household state over from wherever Hermes ran before, into `hermes-data/profiles/ons-thuis/`: `grocery.md`, `future-appointments.md`, `past-appointments.md`, `memories/`. Not `state.db`, `sessions/`, `platforms/` or `config.yaml`.
3. AdGuard: add a DNS rewrite `hermes.internal` → `100.82.83.52`, like `photos.internal`/`git.internal` (same answer as its neighbours — check what they resolve to and match, rather than trusting a literal here).
4. `nerdctl compose up -d`, then `nerdctl logs -f hermes` — expect both profiles served and both Matrix devices claimed.

### Bumping the version

`image: docker.io/nousresearch/hermes-agent:<version>` in `docker-compose.yml` — change the tag, then `nerdctl compose up -d`. Hermes migrates its own `config.yaml`. For a significant release, diff `hermes/*/config.yaml.example` against the new upstream [`cli-config.yaml.example`](https://github.com/NousResearch/hermes-agent/blob/main/cli-config.yaml.example) and re-apply the deltas.
