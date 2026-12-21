# foundry-discord-gate

Sign in to Foundry VTT with Discord. Role-gated, zero manual user management:

- Not in your Discord server / missing the gate role → can't even reach Foundry.
- Have the gate role + a game role → you're logged into that game's world as **your own
  Foundry user**, created automatically on first visit and reused forever.
- GMs never create player accounts; players never see a Foundry password.
- New worlds need no setup: a seeder adds the service GM account (`GateBot`) to every world.

It works by wrapping Foundry (reverse-proxy `auth_request` + a Discord OAuth gate + a
service GM account), not by patching it — see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Licensed MIT. **Status:** working prototype, Foundry v14 build 371. See [docs/JOURNAL.md](docs/JOURNAL.md)
for what's done, what's verified live, and what's next.

## Docs
- [SETUP](docs/SETUP.md) · [ARCHITECTURE](docs/ARCHITECTURE.md)
- [FOUNDRY-INTERNALS](docs/FOUNDRY-INTERNALS.md) — the undocumented behaviour we depend on
- [UPGRADING](docs/UPGRADING.md) · [CHANGELOG](CHANGELOG.md) · [ROADMAP](docs/ROADMAP.md)

## Develop
`python3 -I -m unittest discover -s tests -v` (mocked Discord + Foundry).
Contributing rule: **every change updates `docs/JOURNAL.md`** (what, why, how verified).
