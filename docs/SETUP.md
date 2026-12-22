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

## Gamemaster roles (optional)

Add `gm_role_id` to a game in `config.json`: one Discord role ID, or a list such as
`["ACTIVE_GM_ROLE_ID", "GM_ROLE_ID"]`. Members holding any of them sign in as Foundry Gamemaster.
Roles are re-checked at each sign-in, so removing the role demotes the player at their next login.
Restart the gate after editing the config.
