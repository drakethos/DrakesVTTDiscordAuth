# Journal (living trail)

Newest first. Each entry: what changed, why, how it was verified. Keep it honest —
record failures and unverified assumptions too.

## 2026-12-22
- **Nothing site-specific in the repo**: every Discord ID and role now lives in `config.json` (not committed), with roles named once under `roles`; page text uses `site_name`. Addresses and world names removed from this journal.
- **Backup password minimum** lowered from 12 to 8 characters at the maintainer's request; the guess limit (5 per address, 30 total per 15 minutes) is unchanged.
- **Confirmed in a browser** by the maintainer: Foundry's Log Out staying signed out. Correction: no backup password had actually been saved (server check: none stored, form never submitted), so the password form and backup sign-in are still untried.
- **Logout and password form**: Foundry's Log Out was signing the player straight back in (auto login from `/join`); the gate now sends a `/join` visit coming from `/game` to `/_gate/logout`. Owners can set the backup password at `/_gate/password` (Discord owner session only, same-origin POST). 19 mock tests pass; deployed. Checked publicly with a simulated Referer; not yet tried from Foundry's button in a browser.
- **Sign-in menu and backup login**: `/_gate/menu`, account switching (`?switch=1`, Discord consent screen), and `/_gate/backup`, a Discord-free owner password that is disabled until set from the server. 17 mock tests pass; deployed. Checked publicly: menu and backup pages load, a POST is refused while no password is set. Not yet tried with a real password.
- **Auto login from the join screen**: nginx sends `GET /join` to `/_gate/enter`; `/join?manual` and the form POST still reach Foundry. `nginx -t` passed before reload; previous site file kept as `the site file.pre-autologin.bak`.
- **Owner access**: new `owner_user_ids` (Discord user IDs) makes the maintainer Gamemaster in whatever world is running, skipping role checks, so new or unlisted worlds cannot lock them out. 15 mock tests pass; deployed with one owner, `/healthz` 200. SSH tunnel to port 30000 answers `/join` (not yet tried in a browser). Known gap: a visitor who already holds a gate cookie reaches Foundry's own join screen from `/`; `/_gate/enter` logs them in.
- **Locked out after switching worlds**: Foundry was running a second test world that had no entry in the gate config, so sign-in ended on "Game not running". Added that world on the live server for GM roles only (empty `role_id` admits no players). Previous config kept as `a config backup`. Checked: `/healthz` 200, GateBot lookup and login work in that world. Each world people should reach needs its own `games[]` entry.

## 2026-12-21
- **Several GM roles per game**: `gm_role_id` now accepts a list, so a second GM role could be added on the live server (IDs stay there). 13 mock tests pass; deployed, `/healthz` 200, parsed config shows 2 GM roles, public requests still redirect to login. Previous code kept on the server as `vtt_gate.py.prev`. Not yet verified: a real sign-in with a GM role.
- **GM role enabled** on the live server: set `gm_role_id` on the test world game in the server's `config.json` (real ID stays on the server; previous file kept as `config.json.pre-gm.bak`) and restarted the gate. Verified `/healthz` 200 and public requests still redirect to login. Not yet verified: a sign-in by a member holding the GM role.
- **GM mapping**: per-game `gm_role_id`. Holding it makes the player's Foundry user a Gamemaster (role 4); it also
  grants entry to that game by itself. Roles are reconciled on every login (promote/demote via socket `update`),
  and the player's role is stored in the `players` table (auto-migrated). Needs the Discord GM role id in the
  deployed config before it does anything; empty = disabled. Unit tests: 12 pass (mocks).
- **Avatar error reported by the first real player** ("avatar: does not have a valid file extension" on saving
  User Configuration). Our created user was structurally identical to Foundry's own Gamemaster (`avatar: null`),
  so the cause looks like Foundry's form handling of a null avatar. Mitigation: new users are created with
  `icons/svg/mystery-man.svg`; the existing user was patched. Not yet confirmed to fix the form error.
- **Verified end to end in a real browser** (Firefox private window, existing Discord session): Discord login ->
  role check -> Foundry user created -> landed in the world as that user, no Foundry login screen. The
  SameSite interstitial fix works.
- **First real browser sign-in**: Discord login worked and the user was created, but Foundry then showed
  its own login screen. Cause (verified from the live cookie): Foundry's `session` cookie is
  `SameSite=Strict`; a redirect chain that starts at discord.com is cross-site, so the browser did not send
  it on the hop to `/game`. Fix: `/_gate/enter` now answers 200 with a tiny same-site page that navigates to
  `/game` (meta refresh + JS). Lesson recorded in FOUNDRY-INTERNALS.
- **Went live** on the live site: nginx `auth_request` applied to the shared proxy (backup of the
  prior site file kept; `nginx -t` first, then reload). Verified from the public internet: `/`, `/join`,
  `/api/status`, `/socket.io/` all 302 to `/_gate/login` without a gate cookie; the login redirect goes to
  Discord with the right redirect URI and a `state` cookie; unrelated sites unaffected.
- **Bug found live**: `return 302 /_gate/login` made nginx emit the *internal* listen port (`:8443`) in the
  Location header. Fix: absolute `https://$host/_gate/login`. Snippet updated.
  Still to confirm by hand: a complete Discord sign-in in a browser.
- **Live verification on Foundry v14 build 371 (test world)** — passed, through the gate's own code on the VPS:
  seeded GateBot record accepted by Foundry; GateBot login works; user creation over the world socket
  works; `loginAs` returns a session for the new user; test user deleted again via socket (`delete` op).
  Not yet exercised: the full browser flow (Discord OAuth -> /_gate/enter), nginx `auth_request`.
- **Bug found live**: Foundry sends several `Set-Cookie` headers and rotates the session id during
  login; the gate took the first cookie (stale). Fix: pick the *last* `session=`. Unit tests could not
  catch this (mocks) — keep a live smoke test in the upgrade checklist.
- **Published**: repo made public under the MIT license (history scanned first: no IDs, IPs or secrets).
- **Seeder**: added `seed_gatebot.mjs` + `gatebot-seeder` service. Why: GateBot must exist in
  every world; per-world manual creation defeats automation. Verified: rehearsal on a copy of
  the test world created the user then reported `ok` on re-run; real world seeded after a backup
  of its users DB. **Not yet verified**: Foundry itself accepting/loading the seeded record
  (needs the world launched), `loginAs`, and socket user creation.
- **Auto-provisioning**: first Discord login creates the Foundry user via socket as GateBot;
  later logins `loginAs`. Replaced the manual `link` CLI. Unit tests (10) pass against mocks only.
- **Gate role**: site-wide required role added (nothing passes without it).
- **Initial build**: gate service cloned in spirit from an existing Discord-login service;
  deployed to the VPS under `/opt/vtt-gate`; nginx change staged, deliberately **not** applied
  until the Discord redirect URI is registered and the live test passes.
- Foundry internals learned by reading the v14 server source: see FOUNDRY-INTERNALS.md.
