# Foundry v14 internals this project relies on

Verified against **v14 build 371** by reading the server source inside the container
(`/home/node/resources/app/dist`). Re-verify after Foundry upgrades — this is the
fragile part of the project. See `docs/UPGRADING.md`.

- `GET /api/status` → `{active, world, version, ...}` (no auth). Used to find the running world.
- `POST /join` JSON `{action:"join", userId, password}` → `{status:"success"}` + `session`
  cookie (httpOnly). Rejects POSTs whose `Origin`/`Sec-Fetch-Site` is not same-origin, so the
  gate sends `Origin`, `Host` and `X-Forwarded-Proto: https`.
- `POST /join` JSON `{action:"loginAs", userId}` with a **GM session** cookie → that session
  becomes the target user. Our login mechanism; no player password involved.
- Join-page socket event `getJoinData` returns all users (names + ids); used to find GateBot's id.
  Needs an anonymous session cookie from `GET /join` (sent with `Sec-Fetch-Dest: document`).
- Socket event `modifyDocument` `{type:"User", action:"create", operation:{data:[{name, role, password}]}}`
  creates a user. The server hashes `password` itself (`User._preCreate`). Roles: 0 none,
  1 player, 2 trusted, 3 assistant, 4 gamemaster.
- Sockets authenticate by `session` cookie and check `Origin` against the request host.
- **User storage**: `Data/worlds/<id>/data/users` is a LevelDB (`classic-level` 3.x),
  keys `!users!<16-char id>`, JSON values:
  `{name, role, _id, password, passwordSalt, avatar, character, color, pronouns, hotbar,
  permissions, flags, _stats{coreVersion, systemId, systemVersion, createdTime, modifiedTime,
  lastModifiedBy, compendiumSource, duplicateSource, exportSource}}`
- **Password hash**: `pbkdf2Sync(password, salt, 1000, 64, "sha512")` hex; salt = 64 random hex chars.
- A launched world holds the LevelDB `LOCK`; only unlaunched worlds can be written directly.
