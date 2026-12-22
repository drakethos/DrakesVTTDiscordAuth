# Setup (from zero)

Prereqs: Foundry VTT running in Docker on localhost only, a reverse proxy with the nginx
`auth_request` module, a Discord server you manage, Docker + Compose.

1. **Discord application** (developer portal): note the client ID/secret; under OAuth2 add the
   redirect `https://<your-vtt-host>/_gate/callback`.
2. **Roles**: create (or pick) a *gate role* and one *game role* per game. Copy their IDs
   (Discord → Settings → Advanced → Developer Mode → right-click → Copy ID).
3. **Config**: `cp config.example.json config.json`, fill in guild, gate role, games.
4. **Secrets** in `gate.env` (chmod 600, never commit):
   ```
   DISCORD_CLIENT_ID=...
   DISCORD_CLIENT_SECRET=...
   VTT_GATE_SESSION_SECRET=<python3 vtt_gate.py gen-secret>
   FOUNDRY_GATE_PASSWORD=<any long random string>
   VTT_GATE_CONFIG=/app/config.json
   ```
5. **Deploy**: copy `deploy/compose.example.yaml` to `compose.yaml`, adjust the worlds path
   and the uid of the Foundry data owner (`stat -c %u:%g .../worlds`), then
   `docker compose up -d --build`. The seeder adds `GateBot` to every world on its own.
6. **nginx**: merge `deploy/nginx-snippet.conf` into your Foundry server block;
   `nginx -t` before reload.
7. **Test**: launch a world, sign in at your VTT URL with a Discord account holding both roles.

No per-world or per-player manual steps exist after this. Add a game = add an entry to
`config.json` and restart the gate.

## One place for IDs

All Discord IDs go in `config.json` (ignored by git): `discord_guild_id`, `owner_user_ids`, and `roles`,
a list of names and role IDs. `gate_role`, `player_role` and `gm_roles` refer to those names. Secrets
(client secret, session secret, GateBot password) go in `gate.env`, also ignored.

## Gamemaster roles (optional)

Add `gm_roles` to a game in `config.json`, such as `["gm", "assistant_dm"]`, naming entries from `roles`. Members holding any of them sign in as Foundry Gamemaster.
Roles are re-checked at each sign-in, so removing the role demotes the player at their next login.
Restart the gate after editing the config.

## Owner access and backup route

`owner_user_ids` lists Discord **user** IDs (not roles). An owner signs in as Gamemaster to whichever
world is running, with no `games[]` entry or role needed. With no world running they get a link to
Foundry's setup screen (still protected by the Foundry administrator password). To switch worlds:
in game, Return to Setup, launch the other world, then open `/_gate/enter`.

If Discord or the gate is down, reach Foundry directly over SSH and use a Foundry password:

    ssh -N -L 30000:127.0.0.1:30000 root@YOUR_SERVER

then open http://localhost:30000.

## Sign-in menu and backup password

`/_gate/menu` has buttons for Discord sign-in, switching Discord account, backup password, Foundry's own
password screen (`/join?manual`) and sign out (`/_gate/logout`).

The backup sign-in works without Discord and is **off until you set a password** on the server
(8+ characters, stored as a salted scrypt hash). An owner signed in with Discord can set it on the website at
`/_gate/password`, or use the command line:

    docker exec -it vtt-gate python3 /app/vtt_gate.py set-backup-password
    docker exec -it vtt-gate python3 /app/vtt_gate.py clear-backup-password   # turn it off again

It grants Gamemaster in the running world for 4 hours. Wrong guesses are limited to 5 per address
(30 in total) per 15 minutes. It is a password on a public page, so make it long and unique.
