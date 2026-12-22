# Changelog

## Unreleased
- Owners can set the backup password on the website; Foundry's Log Out now really signs out.
- Sign-in menu, account switching, and an optional backup password login.
- Opening `/join` signs you in automatically (`/join?manual` for Foundry's form).
- `owner_user_ids`: maintainer accounts get Gamemaster in any running world.
- `gm_role_id` per game (one role ID or a list): grants Foundry Gamemaster, re-checked at every sign-in.
- Discord login gate (OAuth, gate role + per-game roles), nginx `auth_request` integration.
- Automatic Foundry user provisioning and `loginAs`; no manual linking.
- `seed_gatebot.mjs`: writes the GateBot GM user into every world's users DB; watch mode.
