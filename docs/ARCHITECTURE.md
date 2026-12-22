# Architecture

Goal: a player signs in with Discord and lands in the right Foundry world as *their own*
user. They never see a Foundry login, and the GM never creates users by hand.

```
browser ──► nginx ──auth_request──► vtt-gate  /_gate/check  (valid gate cookie?)
              │ 401                            │
              └─► /_gate/login ─► Discord OAuth ─► /_gate/callback
                                    roles checked: gate role + a game role
              /_gate/enter ─► first visit: create Foundry user (socket, as GateBot)
                              every visit: GateBot `loginAs` that user
                              relay Foundry's session cookie ─► /game
              everything else ─► Foundry (127.0.0.1:30000)
```

## Pieces

| Piece | File | Job |
|---|---|---|
| Gate | `vtt_gate.py` | OAuth, role checks, signed gate cookie, orchestration. Python stdlib only. |
| User creation | `foundry_admin.mjs` | Node + `socket.io-client`: finds GateBot's id and creates player users over Foundry's world socket. |
| Seeder | `seed_gatebot.mjs` | Writes the `GateBot` GM user straight into each world's users database so no world ever needs manual setup. Runs as a watcher. |
| nginx | `deploy/nginx-snippet.conf` | `auth_request` guard in front of Foundry. |

## Access model

1. **Gate role** (`gate_role_id`): required to get past authentication at all.
2. **Game role** (`games[].role_id`): maps a member to a world. Several games = several entries.
3. A game may set `gm_role_id` (one Discord role ID or a list). Holding any of them makes the player a
   Foundry Gamemaster and admits them without the player role (the site-wide gate role is still required).
   Planned: further tiers such as Assistant GM
   (`games[].foundry_role` already exists; default 1 = Player).

## Why GateBot?

Foundry has no SSO and no user-management API. A GM session can do two things we need:
create users (world socket) and `loginAs` any user (`POST /join`). So the gate keeps one
GM service account, `GateBot`, per world. Players' own Foundry passwords are random and
never known to anyone; `loginAs` bypasses them.

## Why the seeder?

`GateBot` must exist in every world, and doing that by hand per world defeats the point.
Foundry stores users in a LevelDB per world. While a world is *not* launched, that
database is unlocked and we can write the user directly. The seeder polls every 5 s,
creates `GateBot` where missing, and repairs its role/password if they drift.
Caveat: a launched world holds the lock; it is skipped until it is closed once.

## Security notes

- Secrets only via environment variables; `config.json` holds IDs, not secrets.
- The gate cookie is HMAC-signed with an expiry; Discord OAuth `state` is checked.
- The seeder container has no network and only the worlds folder mounted.
- Foundry must listen on localhost only so the gate cannot be bypassed.
- Role changes take effect at the next login (cookie lifetime = `session_hours`).
