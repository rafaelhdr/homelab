# Hermes

[Hermes Agent](https://github.com/NousResearch/hermes-agent) as a container — one
gateway process, two peers, on `matrix.org`. Replaces the three systemd units
that used to run on a dedicated Hetzner box.

| Profile | Path | Role |
|---|---|---|
| *(host)* | `/opt/data` | Empty default profile. Multiplexing host + dashboard, **not an agent** |
| `ons-thuis` | `/opt/data/profiles/ons-thuis` | Household bot — grocery list, storeroom, family calendar — and a simple-Dutch companion |
| `root` | `/opt/data/profiles/root` | Ops hand — repo dependency updates |

Neither agent is "the main one". `~/.hermes` is Hermes' installation root, so
it is *always* the multiplexing host and its internal id is always `default` —
that role cannot be skipped or renamed (only given a display name). But it does
not have to hold an agent, so this one is deliberately empty: no Matrix bot, no
persona, no household data. Both real agents are named profiles beside each
other.

Both think with Claude (`sonnet`) on the Claude Pro/Max subscription, through
the official `claude` CLI — see [Claude](#claude). The gateway **multiplexes**
(`gateway.multiplex_profiles` on the host), so one process serves every
profile. See
[Multi-profile gateways](https://hermes-agent.nousresearch.com/docs/user-guide/multi-profile-gateways).

## Tracked source vs live state

```
containerd/hermes/                      tracked — source of truth, in git
├── README.md                           this file
├── host/                               the empty default profile
│   ├── config.yaml.example             gateway.multiplex_profiles  → seeded
│   └── .env.example                    TZ + dashboard URL only     → seeded
├── ons-thuis/
│   ├── AGENTS.md                       tool instructions   → bind-mounted :ro
│   ├── SOUL.md                         persona             → bind-mounted :ro
│   ├── config.yaml.example             settings delta      → seeded copy
│   ├── cron-jobs.json.example          scheduled jobs      → seeded copy
│   └── .env.example                    secret *names*      → seeded copy
└── root/                               same five files

containerd/hermes-data/                 live state — gitignored, never commit
├── config.yaml, .env                   the host's (no secrets in .env)
├── logs/, gateway_state.json, installs/, cache/, skills/, plugins/
└── profiles/
    ├── ons-thuis/                     grocery.md, *-appointments.md,
    │                                   memories/, cron/, state.db*, sessions/
    └── root/                           its own config, .env, cron, state
```

`hermes-data/` rather than `hermes/` on purpose: tracked source and mutable state
would collide under the `DATA_ROOT=.` default. Keep `DATA_ROOT` pointing outside
the git tree on the server (see `../README.md`) and the split is unambiguous.

**Personas are bind-mounted, config is seeded.** `SOUL.md` and `AGENTS.md` are
read-only prompts Hermes never writes, so edits there go live on restart.
`config.yaml` and `cron/jobs.json` are *mutable* — Hermes migrates the former
(`_config_version`) and stamps run counters into the latter — so those must be
writable copies in `hermes-data/`, re-seeded by hand when you want to change
them.

## Ownership

Rootless containerd maps container UID *N* onto host `100000 + N - 1`, and that
mapping is fixed — no setting makes a bind-mounted file come out owned by your
host user. `HERMES_UID: 1000` is still worth having: it pins the container-side
UID so everything lands on host **100999**, the same subuid gitea's data uses.
Leave it out and the image's baked UID maps to a different subuid (109999),
which desyncs from a tree you have already handed over, and Hermes then refuses
to start with *"install state is not writable by this user"*.

The consequences, and the fix:

| File | Needs to be writable by | Mode |
|---|---|---|
| `grocery.md`, `*-appointments.md`, `memories/`, `state.db`, `installs/`, logs | the bot (`100999`) | owned by `100999` |
| `.env` (×3) | **both** — you edit it, the bot reads it | `0666` |

Anything you seed by hand is created as *you* and the bot cannot write it, so
hand the whole tree over once after seeding — and again whenever Hermes has
written new files as a different UID:

```bash
sudo chown -R 100999:100999 $DATA_ROOT/hermes-data
sudo chmod 0666 $DATA_ROOT/hermes-data/.env \
               $DATA_ROOT/hermes-data/profiles/ons-thuis/.env \
               $DATA_ROOT/hermes-data/profiles/root/.env
```


After that, edit `.env` as yourself (it stays `0666`) and everything else
through the bot or `sudo`. Hermes rewrites `.env` back to `0600`/`100999` on
boot and whenever `hermes config set` touches it, so it is worth re-checking
before an edit:

```bash
chmod 0666 $DATA_ROOT/hermes-data/.env \
           $DATA_ROOT/hermes-data/profiles/ons-thuis/.env \
           $DATA_ROOT/hermes-data/profiles/root/.env
```

## First run

Everything below runs from `containerd/`. `DATA_ROOT` is whatever `../.env`
sets it to (on the server, a directory outside any git tree).

### 1. Seed the config and cron files

```bash
D=$DATA_ROOT/hermes-data
mkdir -p $D/profiles/ons-thuis/cron $D/profiles/root/cron

# host (the empty default profile — gateway.multiplex_profiles lives here)
cp hermes/host/config.yaml.example       $D/config.yaml

# ons-thuis
cp hermes/ons-thuis/config.yaml.example    $D/profiles/ons-thuis/config.yaml
cp hermes/ons-thuis/cron-jobs.json.example $D/profiles/ons-thuis/cron/jobs.json

# root
cp hermes/root/config.yaml.example         $D/profiles/root/config.yaml
cp hermes/root/cron-jobs.json.example      $D/profiles/root/cron/jobs.json
```

### 2. Write the secrets

The host `.env` carries no secrets by design — only `HERMES_TIMEZONE` and
`HERMES_DASHBOARD_PUBLIC_URL`. The two agents each have their own:

```bash
cp hermes/host/.env.example       $D/.env
cp hermes/ons-thuis/.env.example $D/profiles/ons-thuis/.env
cp hermes/root/.env.example       $D/profiles/root/.env
chmod 0666 $D/.env $D/profiles/ons-thuis/.env $D/profiles/root/.env
```

> **Not `chmod 600`.** Under rootless nerdctl the container runs as the host's
> subuid (here `100999`), so a `0600` file you create as your own user is
> invisible to Hermes — and a `0600` file Hermes touches is invisible to you.
> `0666` is what makes both sides work. It is not a real exposure: `DATA_ROOT`'s
> parent is `0700`, so nothing else can reach the directory. See
> [Ownership](#ownership).

Then fill in, per profile:

| Variable | Value |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | from `claude setup-token` — **repeated in both** agent `.env` files (profiles share no secrets). See [Claude](#claude) |
| `XIAOMI_API_KEY` / `XIAOMI_BASE_URL` | the MiMo token-plan key and endpoint — the alternative provider, also repeated in both |
| `MATRIX_USER_ID` | the bot's MXID on `matrix.org` |
| `MATRIX_ALLOWED_USERS` | who may talk to it, comma-separated |
| `MATRIX_ACCESS_TOKEN` / `MATRIX_DEVICE_ID` | **one device per profile** — see below |
| `MATRIX_RECOVERY_KEY` | the account's existing E2EE recovery key |
| `MATRIX_HOME_ROOM` / `MATRIX_ALLOWED_ROOMS` | the home/grocery room id for `ons-thuis`, the root room id for `root` |
| `HOMELAB_MCP_TOKEN` | optional, per profile: the homelab MCP server token — `ons-thuis` files Multica tickets with it. See [Multica](#multica) |

Room ids: Element → room settings → Advanced → *Internal room ID*.

> **Xiaomi MiMo stays configured as the alternative.** Fill in `XIAOMI_API_KEY`
> / `XIAOMI_BASE_URL` too (the `.env.example` files explain the `sk-…` vs
> `tp-…` key trap), and switch a profile by swapping its `model:` lines for the
> commented `xiaomi` pair in `config.yaml`. Note the MiMo
> token plan's terms only allow coding tools, which the household bot is not.

### 3. Mint one Matrix device per profile

Matrix is a per-credential platform — the multiplexer refuses to poll one token
from two profiles. Same bot account is fine, **different devices are not
optional**. Mint each one once and pin it, so restarts never mint more:

```bash
curl -sS -XPOST 'https://matrix.org/_matrix/client/v3/login' \
  -H 'Content-Type: application/json' \
  -d '{"type":"m.login.password","identifier":{"type":"m.id.user","user":"<MXID>"},"password":"<pw>","initial_device_display_name":"hermes-ons-thuis"}' \
  | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["access_token"], d["device_id"])'
```

Run it twice (`hermes-ons-thuis`, `hermes-root`) and drop each pair into the
matching `.env`. Old devices from earlier deploys pile up — clean them with
`remove-matrix-devices.yml` in the reference `hermes-deploy` repo when the list
gets long.

> **Matrix needs one extra install step.** The image ships `mautrix`, `olm` and
> `libolm`, so the imports work — but Hermes gates the platform on its own
> `pm` extras table, and without that resolved the gateway logs
> `Platform 'Matrix' requirements not met (pip install 'mautrix[encryption]')`
> and builds no adapter. Once the container is up, run `just deploy` from the
> repo root: the playbook installs the `matrix` extra (and `voice`, see
> [Voice](#voice)) into `/opt/data/installs/…` and restarts hermes. It is
> idempotent, so run it again after a **data** wipe or a restore —
> `installs/` is excluded from backups. An image bump doesn't need it.

> **New devices cannot read old history.** With `MATRIX_RECOVERY_KEY` set, the
> bot self-signs its device on every startup, so clients will share *new*
> encryption sessions with it. Messages sent before it joined stay undecryptable
> (the log will show `no session with given ID`), and Element may still show the
> device as needing verification — Sessions → verify the bot's device if
> replies are slow to arrive.

### 4. Carry over the household state

From the old box. These four are the household's memory; everything else is
runtime state and should **not** come across (stale v0.16.0 schema, stale Matrix
device store):

```bash
scp root@<old-host>:'~hermes/hermes-grocery/{grocery.md,future-appointments.md,past-appointments.md}' \
      $DATA_ROOT/hermes-data/profiles/ons-thuis/
scp -r root@<old-host>:'~hermes/hermes-grocery/memories' $DATA_ROOT/hermes-data/profiles/ons-thuis/
```

Do **not** copy `state.db*`, `sessions/`, `platforms/`, `cron/jobs.json`, or
`config.yaml`.

### 5. DNS and start

AdGuard rewrite `hermes.internal` → whatever its `*.internal` neighbours
already answer (read one of `photos.internal` / `git.internal` and match it —
the literal has drifted before), alongside
`photos.internal` / `git.internal` / `dns.internal`. Then from the **repo root**
(no `-f` flags — the override file must be auto-discovered):

```bash
nerdctl compose up -d
```

### 6. Verify

```bash
nerdctl logs -f hermes
```

Look for the gateway claiming both Matrix devices and serving both profiles. Then
message the bot in its room and open `http://hermes.internal`.

## Claude

Both profiles run on the Claude Pro/Max subscription through
[`claude-subscription-directsdk`](https://github.com/NousResearch/hermes-official-plugins/tree/main/claude-subscription-directsdk),
NousResearch's official provider plugin. It drives the **unmodified `claude`
CLI** for every turn; Hermes keeps its own tools, approvals and memory.

That is the route Anthropic permits for a subscription: its
[legal page](https://code.claude.com/docs/en/legal-and-compliance) does not
"prevent an end user from signing in to the unmodified Claude Code binary with
their own Claude subscription". Handing the subscription token straight to
Hermes' built-in `anthropic` provider is **not** — those requests are billed as
extra usage. Limits assume "ordinary, individual usage", so this fits one
person using both bots; for a bot several people talk to, use an API key.

Everything below lives in `/opt/data`, so it survives container recreation and
image upgrades. Re-run it only after a data wipe.

### 1. Install the CLI into the shared volume

```bash
nerdctl exec -u hermes -e HOME=/opt/data hermes sh -c 'curl -fsSL https://claude.ai/install.sh | bash'
nerdctl exec -u hermes hermes claude --version
```

`/opt/data/.local/bin` is already on the image's `PATH`. `HOME=/opt/data` is
required: the installer writes absolute symlinks under `$HOME/.local`.

### 2. Point every profile's home at it

Inside a container Hermes runs each profile's commands with
`HOME=/opt/data/profiles/<profile>/home`. Linking that home's `.local` back to
the shared install keeps one copy, and keeps `claude update` (and the CLI's own
auto-updater) writing to it instead of a stray per-profile copy:

```bash
nerdctl exec -u hermes hermes sh -c '
  for d in /opt/data/profiles/*/; do
    P=${d}home
    mkdir -p $P/.local/share
    ln -sfn /opt/data/.local/bin           $P/.local/bin
    ln -sfn /opt/data/.local/share/claude  $P/.local/share/claude
  done
'
```

### 3. Install the provider plugin per profile

A plugin in the host's `/opt/data/plugins` is **not** visible to the named
profiles, so install it into each one:

```bash
nerdctl exec -u hermes -e HOME=/opt/data hermes sh -c '
  for p in root ons-thuis; do
    HERMES_HOME=/opt/data/profiles/$p hermes plugins install claude-subscription-directsdk
  done
'
```

### 4. Log in

On any machine with a browser and Claude Code: `claude setup-token`. Put the
printed `sk-ant-oat01-…` into **both** agent `.env` files as
`CLAUDE_CODE_OAUTH_TOKEN=` (the plugin passes each profile its own token), then
`nerdctl restart hermes`. `nerdctl restart` rather than `compose restart`
avoids re-interpolating every other service's `.env` variables.

### 5. Check

`root` is a reserved name for `hermes -p`, so select a profile with
`HERMES_HOME` instead:

```bash
nerdctl exec -u hermes -w /opt/data/profiles/root hermes sh -c \
  'HOME=/opt/data HERMES_HOME=/opt/data/profiles/root hermes -z "Reply with exactly: pong"'
```

Then message each bot on Matrix. Turns count against the plan's session and
weekly limits. Both `config.yaml.example` files set `extra_usage: notify`: past
the plan limit the bots keep answering and log a warning. Don't use `stop` or
`ask` with a `setup-token` login. Those modes look up plan usage first, the
token cannot do that lookup, and so every request gets refused. To never pay
for overage, disable extra usage in the Claude account settings.

## Voice

Both agents transcribe Matrix voice messages locally with
[faster-whisper](https://github.com/SYSTRAN/faster-whisper): Element's voice
note is downloaded, turned into text on this box and handed to the agent as if
typed. No plugin and no API key — it is built into Hermes. Replies stay text
(no `tts:` is configured). On the 4-core host a few seconds of speech takes
about 10 s to transcribe.

### 1. Install the `voice` extra — `just deploy`

`ansible/playbook.yml` ("Ensure Hermes dependency extras") installs it, together
with `matrix`, into the running container and restarts hermes — only when one
is missing, so re-running is a no-op. Run `just deploy` after the first
`compose up`, and again after a data wipe or a restore: `installs/` and
`tools/` are excluded from backups, and Hermes does **not** reinstall
faster-whisper on its own (with no backend installed, the STT resolver reports
`none` before its lazy-install path is ever reached).

What it runs, if you need to do it by hand:

```bash
nerdctl exec -u hermes -e HOME=/opt/data hermes hermes pm install pnpm
nerdctl exec -u hermes -e HOME=/opt/data hermes hermes pm install --extra voice
nerdctl restart hermes
```

`pnpm` comes first because on this image `pm install --extra …` refuses with
`tools not on PATH before venv sync: pnpm: not installed or outdated` until it
is in `/opt/data/tools`. The extra builds a new dependency environment
alongside the old one (existing extras are kept); the restart is what makes the
gateway pick it up. Image bumps re-resolve recorded extras at boot, so they
need nothing.

### 2. Enable it in the profile

The `stt:` block in each agent's `config.yaml.example` — copy it
into `profiles/<agent>/config.yaml` (that file is seeded, not mounted), then
`nerdctl restart hermes`. Language is left to auto-detect in both:
`ons-thuis` hears Dutch, English and Portuguese, and pinning `nl` would mangle
the other two. The first voice message downloads the `small` whisper
model (about 0.5 GB), so it is slow once.

To turn it off again, set `stt.enabled: false` in that profile's config.

## Multica

`ons-thuis` can file tickets on the Multica board at `http://kanban.internal`
("maak een ticket…" in the home room). The coding agents pick those up and do
the work. The rules the bot follows are in `ons-thuis/AGENTS.md`, under
"Multica tickets". `root` has no ticket access.

Filing goes through the homelab MCP server on the host (the same one `root`
uses for service ops): the profile gets exactly one tool on it,
`multica_ticket_create`, enforced server-side. No CLI is installed in the
container and no Multica credential lives in the profile — the server holds
the token, so there is nothing here to leak or rotate.

### 1. Token

The server side needs a Multica API token (`mul_…`) — Multica → Settings →
API Token. It acts as the member who created it, with that member's full
rights, and tickets show that member as creator; create it from a dedicated
member if that matters. Whoever runs the homelab MCP server fills it in there
(not in anything under `hermes-data/`).

### 2. Wire the profile

- `profiles/ons-thuis/.env` — `HOMELAB_MCP_TOKEN`, the value the server
  issued for the `ons-thuis` principal.
- `profiles/ons-thuis/config.yaml` — copy the `mcp_servers` block from
  `ons-thuis/config.yaml.example` (that file is seeded, not mounted). Then
  `nerdctl restart hermes`.

### 3. Check

In the home room: "maak een ticket: test from Hermes, please close". The bot
asks for a yes, then replies with the new identifier (e.g. `RAFA-14`); the
ticket appears on the board assigned to **Claude Byte** with status `todo`,
so work starts straight away.

To switch it off, comment out the `mcp_servers` block (or empty
`HOMELAB_MCP_TOKEN`) and restart.

## Upgrading

`image: docker.io/nousresearch/hermes-agent:<tag>` in
`../docker-compose.yml` — change the tag, `nerdctl compose up -d`. Check the
[changelog](https://github.com/NousResearch/hermes-agent/releases) first.
Hermes migrates its own `config.yaml`; if a release notes a schema change, diff
the seeded `config.yaml.example` against the new
[`cli-config.yaml.example`](https://github.com/NousResearch/hermes-agent/blob/main/cli-config.yaml.example)
and re-apply any deltas you care about.

## Deliberately not migrated

- **`gh` and the `rafaelhdr-bot` GitHub App.** The root profile's
  `monthly-repo-updates` cron job needs both, so it ships **disabled**
  (`enabled: false` in `root/cron-jobs.json.example`) and
  `root/AGENTS.md`'s token-renewal procedure is dormant. Add `gh` to the image
  and `GITHUB_APP_ID` + `github_app.pem` to `profiles/root/` to bring it back,
  then flip the job on.

## Dashboard

`http://hermes.internal` → the dashboard served by the `hermes` container on
port 9119 (`HERMES_DASHBOARD=1`). It is
**not** published on the host and not on any public network: only Caddy reaches
it, over the compose network.

**Auth is mandatory, not a hardening extra.** Hermes refuses to bind the
dashboard to `0.0.0.0` unless an auth provider is registered, and a configured
`HERMES_DASHBOARD_PUBLIC_URL` requires auth *even when a reverse proxy is the
only thing reaching it*. There is no unauthenticated public-dashboard option —
the container exits with:

```
Refusing to bind dashboard to 0.0.0.0 — the auth gate engages on non-loopback
binds (0.0.0.0), but no auth providers are registered.
```

So both of these live in `host/.env` (the dashboard's home):

| Variable | Purpose |
|---|---|
| `HERMES_DASHBOARD_PUBLIC_URL` | must match the Caddy site name — it is what the HTTP Host / WebSocket Origin guard accepts, since `hermes.internal` never appears in the container's own bind address |
| `HERMES_DASHBOARD_BASIC_AUTH_USERNAME` / `_PASSWORD` | activates the bundled basic-auth provider; generate the password with `openssl rand -base64 18 \| tr -d '/+=' \| head -c 20` |

`GET /` then answers `302 → /login`. `/api/status` stays public by design — it
carries no secrets and is what a health check should hit.

### Editing the personas

`AGENTS.md` and `SOUL.md` are read-only bind mounts of files in git. They do
**not** update in place: `rsync`/editors that replace the file give it a new
inode, and a running container stays bound to the old one. After changing them,
recreate (not just restart) to re-establish the mounts:

```bash
nerdctl compose up -d --force-recreate hermes caddy
```

Caddy has the same behaviour for its own `public.Caddyfile`, which is what makes
a new `*.internal` site silently look like it "doesn't work" — the change is on
disk but the container is still reading the previous inode.
