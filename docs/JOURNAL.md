# Journal (living trail)

Newest first. Each entry: what changed, why, how it was verified. Keep it honest —
record failures and unverified assumptions too.

## 2026-12-21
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
