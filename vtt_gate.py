#!/usr/bin/env python3
"""vtt-gate: Discord login + role check in front of Foundry VTT.

Flow
  browser -> nginx (auth_request /_gate/check) -> 401 -> /_gate/login
  /_gate/login    -> Discord authorize (identify + guilds.members.read)
  /_gate/callback -> exchange code, read guild member roles, map role -> game,
                     set signed gate cookie
  /_gate/enter    -> first visit: create the player's Foundry user (socket, as GateBot GM);
                     every visit: GateBot `loginAs` that user, relay the session cookie, -> /game

Foundry has no SSO, so the gate (a) blocks the whole site without a valid gate cookie and
(b) creates/logs in the player's own Foundry user. Players never see a Foundry password
(users get a random one nobody knows). Python stdlib + a small Node helper
(foundry_admin.mjs, socket.io-client) for creating users.

CLI
  serve                                   run the server
  unlink <discord_id> <world>
  list
  gen-secret
"""
from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DISCORD_API = "https://discord.com/api/v10"
GATE_COOKIE = "dwvtt_gate"
STATE_COOKIE = "dwvtt_state"
BACKUP_UID = "backup"  # not a number, so it can never collide with a Discord user id
BACKUP_HOURS = 4
BACKUP_MIN_LEN = 8


# ---------------------------------------------------------------- config
def _role_list(value) -> list[str]:
    """`gm_role_id` may be one Discord role ID or a list of them."""
    values = value if isinstance(value, list) else [value]
    return [str(v) for v in values if v]


class Config:
    def __init__(self, raw: dict, env: dict | None = None):
        env = os.environ if env is None else env
        self.public_base_url = raw["public_base_url"].rstrip("/")
        self.foundry_url = raw.get("foundry_url", "http://127.0.0.1:30000").rstrip("/")
        self.listen_host = raw.get("listen_host", "127.0.0.1")
        self.listen_port = int(raw.get("listen_port", 8790))
        self.db_path = raw.get("db_path", "gate.db")
        self.session_hours = float(raw.get("session_hours", 12))
        self.site_name = raw.get("site_name", "game")
        # Every Discord ID lives in this file. Roles are named once in `roles` and referred to by name.
        self.guild_id = str(raw["discord_guild_id"])
        self.roles = {k: str(v) for k, v in raw.get("roles", {}).items()}
        self.unknown_roles: list[str] = []
        # Site-wide gate: without this role you never get past authentication.
        self.gate_role_id = self._role(raw.get("gate_role", raw.get("gate_role_id", "")))
        # Owners (Discord USER ids, not roles): Gamemaster in whichever world is running.
        self.owner_ids = _role_list(raw.get("owner_user_ids"))
        self.games = [
            {"name": g.get("name", g["world"]), "world": g["world"],
             "role_id": self._role(g.get("player_role", g.get("role_id", ""))),  # empty: GMs only
             "foundry_role": int(g.get("foundry_role", 1)),
             "gm_role_ids": [self._role(r) for r in _role_list(g.get("gm_roles", g.get("gm_role_id")))]}
            for g in raw["games"]
        ]
        self.gate_user = raw.get("foundry_gate_user", "GateBot")
        self.gate_password = env.get("FOUNDRY_GATE_PASSWORD", "")
        self.admin_script = raw.get("admin_script", os.path.join(os.path.dirname(os.path.abspath(__file__)), "foundry_admin.mjs"))
        self.client_id = env.get("DISCORD_CLIENT_ID", "")
        self.client_secret = env.get("DISCORD_CLIENT_SECRET", "")
        self.session_secret = env.get("VTT_GATE_SESSION_SECRET", "")

    def _role(self, ref) -> str:
        """A role name from `roles`, or a raw Discord role ID."""
        ref = str(ref or "")
        if ref in self.roles:
            return self.roles[ref]
        if ref and self.roles and not ref.isdigit():
            self.unknown_roles.append(ref)
        return ref

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_base_url}/_gate/callback"

    def problems(self) -> list[str]:
        out = []
        if not self.client_id or not self.client_secret:
            out.append("DISCORD_CLIENT_ID / DISCORD_CLIENT_SECRET not set")
        if len(self.session_secret) < 32:
            out.append("VTT_GATE_SESSION_SECRET must be at least 32 chars (run gen-secret)")
        if not self.games:
            out.append("no games configured")
        if not self.gate_password:
            out.append("FOUNDRY_GATE_PASSWORD not set (password of the GateBot GM user)")
        if not self.gate_role_id:
            out.append("gate_role not set: any guild member with a game role could enter")
        out += [f"role name '{r}' is not listed under 'roles'" for r in self.unknown_roles]
        out += [f"roles.{k} is not a Discord ID" for k, v in self.roles.items() if not v.isdigit()]
        return out

    def game_for_roles(self, roles: list[str]) -> list[dict]:
        """Games the member can enter, each with `effective_role` (Foundry role): Gamemaster (4)
        if they hold any of the game's GM roles, otherwise the game's normal player role."""
        have = set(roles)
        out = []
        for g in self.games:
            gm = bool(have.intersection(g["gm_role_ids"]))
            if gm or g["role_id"] in have:
                out.append({**g, "effective_role": 4 if gm else g["foundry_role"]})
        return out


# ---------------------------------------------------------------- backup password
def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"{salt.hex()}${key.hex()}"


def check_password(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split("$", 1)[0])
    return hmac.compare_digest(hash_password(password, salt), stored)


class Throttle:
    """Failed-attempt limit: a few per address, and a larger total across all addresses."""

    def __init__(self, per_key: int = 5, total: int = 30, window: int = 900):
        self.per_key, self.total, self.window, self.fails = per_key, total, window, []
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        """Counts the attempt up front, so parallel guesses can't slip past the limit."""
        with self._lock:
            now = time.time()
            self.fails = [(t, k) for t, k in self.fails if now - t < self.window]
            if len(self.fails) >= self.total or sum(k == key for _, k in self.fails) >= self.per_key:
                return False
            self.fails.append((now, key))
            return True

    def clear(self, key: str) -> None:
        with self._lock:
            self.fails = [(t, k) for t, k in self.fails if k != key]


# ---------------------------------------------------------------- signed tokens
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(claims: dict, secret: str) -> str:
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    mac = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(mac)}"


def verify(token: str, secret: str, now: float | None = None) -> dict | None:
    try:
        body, mac = token.split(".", 1)
        want = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(want, _unb64(mac)):
            return None
        claims = json.loads(_unb64(body))
    except Exception:
        return None
    if claims.get("exp", 0) < (time.time() if now is None else now):
        return None
    return claims


# ---------------------------------------------------------------- storage
class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS players (
              discord_id TEXT NOT NULL, world TEXT NOT NULL,
              foundry_user_id TEXT NOT NULL, foundry_name TEXT NOT NULL,
              foundry_role INTEGER NOT NULL DEFAULT 1,
              PRIMARY KEY (discord_id, world));
            CREATE TABLE IF NOT EXISTS logins (
              discord_id TEXT, username TEXT, ts INTEGER, outcome TEXT);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """
        )
        try:  # databases created before roles were tracked
            self.db.execute("ALTER TABLE players ADD COLUMN foundry_role INTEGER NOT NULL DEFAULT 1")
            self.db.commit()
        except sqlite3.OperationalError:
            pass

    def link(self, discord_id: str, world: str, user_id: str, name: str, role: int = 1) -> None:
        self.db.execute(
            "INSERT INTO players (discord_id, world, foundry_user_id, foundry_name, foundry_role) "
            "VALUES (?,?,?,?,?) ON CONFLICT(discord_id, world) DO UPDATE SET "
            "foundry_user_id=excluded.foundry_user_id, foundry_name=excluded.foundry_name, "
            "foundry_role=excluded.foundry_role",
            (discord_id, world, user_id, name, role),
        )
        self.db.commit()

    def backup_hash(self) -> str | None:
        row = self.db.execute("SELECT value FROM settings WHERE key='backup_password'").fetchone()
        return row[0] if row else None

    def set_backup_hash(self, value: str | None) -> None:
        if value is None:
            self.db.execute("DELETE FROM settings WHERE key='backup_password'")
        else:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES ('backup_password', ?)", (value,))
        self.db.commit()

    def unlink(self, discord_id: str, world: str) -> int:
        n = self.db.execute("DELETE FROM players WHERE discord_id=? AND world=?", (discord_id, world)).rowcount
        self.db.commit()
        return n

    def get_link(self, discord_id: str, world: str):
        return self.db.execute(
            "SELECT * FROM players WHERE discord_id=? AND world=?", (discord_id, world)
        ).fetchone()

    def all_links(self):
        return self.db.execute("SELECT discord_id, world, foundry_user_id, foundry_name FROM players").fetchall()

    def audit(self, discord_id: str, username: str, outcome: str) -> None:
        self.db.execute("INSERT INTO logins VALUES (?,?,?,?)", (discord_id, username, int(time.time()), outcome))
        self.db.commit()


# ---------------------------------------------------------------- discord
class DiscordError(Exception):
    pass


class DiscordApi:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def _req(self, method: str, url: str, data: dict | None = None, bearer: str | None = None):
        headers = {"User-Agent": "vtt-gate (self-hosted)"}
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, None
        except Exception as e:  # network
            raise DiscordError(str(e))

    def exchange_code(self, code: str) -> str:
        status, js = self._req("POST", f"{DISCORD_API}/oauth2/token", {
            "client_id": self.cfg.client_id, "client_secret": self.cfg.client_secret,
            "grant_type": "authorization_code", "code": code, "redirect_uri": self.cfg.redirect_uri})
        if status != 200 or not js or "access_token" not in js:
            raise DiscordError("code exchange failed")
        return js["access_token"]

    def me(self, token: str) -> dict:
        status, js = self._req("GET", f"{DISCORD_API}/users/@me", bearer=token)
        if status != 200 or not js:
            raise DiscordError("identify failed")
        return js

    def member(self, token: str, guild_id: str) -> dict | None:
        status, js = self._req("GET", f"{DISCORD_API}/users/@me/guilds/{guild_id}/member", bearer=token)
        if status == 404 or status == 403:
            return None
        if status != 200:
            raise DiscordError("member lookup failed")
        return js


# ---------------------------------------------------------------- foundry
class FoundryError(Exception):
    pass


def _cookie_pair(set_cookie: str) -> str:
    return set_cookie.split(";", 1)[0]


def _session_cookie(set_cookies: list[str]) -> str | None:
    """Foundry sends several Set-Cookie headers (session, device-*) and may rotate the session
    id during login, so the LAST `session=` wins."""
    for c in reversed(set_cookies):
        if c.startswith("session="):
            return _cookie_pair(c)
    return None


class Foundry:
    """Server-side Foundry client. One GM service user (GateBot) does everything:
    it creates player users over the socket and then `loginAs` them for the browser."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.host = urllib.parse.urlparse(cfg.public_base_url).netloc
        self._gate_id: str | None = None

    def _headers(self, cookie: str | None = None, json_body: bool = False) -> dict:
        h = {"Host": self.host, "Origin": self.cfg.public_base_url,
             "X-Forwarded-Proto": "https", "X-Forwarded-For": "127.0.0.1"}
        if json_body:
            h["Content-Type"] = "application/json"
        if cookie:
            h["Cookie"] = cookie
        return h

    def _open(self, req):
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read(), r.headers.get_all("Set-Cookie") or []
        except urllib.error.HTTPError as e:
            return e.code, b"", []
        except (urllib.error.URLError, OSError) as e:
            raise FoundryError(f"foundry unreachable: {e}")

    def _post_join(self, payload: dict, cookie: str | None = None) -> tuple[dict, list[str]]:
        req = urllib.request.Request(f"{self.cfg.foundry_url}/join", data=json.dumps(payload).encode(),
                                     method="POST", headers=self._headers(cookie, True))
        status, body, cks = self._open(req)
        try:
            return json.loads(body or b"{}"), cks
        except ValueError:
            return {"status": "failed"}, cks

    def active_world(self) -> str | None:
        try:
            status, body, _ = self._open(urllib.request.Request(f"{self.cfg.foundry_url}/api/status"))
            js = json.loads(body)
            return js.get("world") if js.get("active") else None
        except (FoundryError, ValueError):
            return None

    def _admin(self, payload: dict) -> dict:
        payload = {**payload, "url": self.cfg.foundry_url, "host": self.host}
        try:
            p = subprocess.run(["node", self.cfg.admin_script], input=json.dumps(payload),
                               capture_output=True, text=True, timeout=25)
            out = json.loads(p.stdout.strip().splitlines()[-1])
        except Exception as e:
            raise FoundryError(f"admin helper failed: {e}")
        if not out.get("ok"):
            raise FoundryError(out.get("error", "unknown"))
        return out

    def _anon_cookie(self) -> str:
        h = self._headers()
        h.update({"Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "none"})
        status, _, cks = self._open(urllib.request.Request(f"{self.cfg.foundry_url}/join", headers=h))
        ck = _session_cookie(cks)
        if not ck:
            raise FoundryError(f"no anonymous session from /join (status {status})")
        return ck

    def gate_user_id(self) -> str:
        if not self._gate_id:
            self._gate_id = self._admin({"op": "lookup", "name": self.cfg.gate_user,
                                         "cookie": self._anon_cookie()})["id"]
        return self._gate_id

    def gm_session(self) -> str:
        js, cks = self._post_join({"action": "join", "userId": self.gate_user_id(),
                                   "password": self.cfg.gate_password})
        ck = _session_cookie(cks)
        if js.get("status") != "success" or not ck:
            raise FoundryError("GateBot login failed (check FOUNDRY_GATE_PASSWORD; GateBot must be a GM)")
        return ck

    def provision(self, display_name: str, discord_id: str, role: int) -> tuple[str, str]:
        """Create a Foundry user for a new player. Returns (user_id, final_name)."""
        cookie = self.gm_session()
        last = ""
        for name in (display_name, f"{display_name} ({discord_id[-4:]})"):
            try:
                out = self._admin({"op": "create", "cookie": cookie, "name": name, "role": role,
                                   "password": secrets.token_urlsafe(24)})
                return out["id"], name
            except FoundryError as e:
                last = str(e)
        raise FoundryError(last)

    def update_user(self, user_id: str, changes: dict) -> None:
        self._admin({"op": "update", "cookie": self.gm_session(), "id": user_id, "changes": changes})

    def set_role(self, user_id: str, role: int) -> None:
        self.update_user(user_id, {"role": role})

    def delete_user(self, user_id: str) -> None:
        self._admin({"op": "delete", "cookie": self.gm_session(), "id": user_id})

    def login_as(self, user_id: str) -> list[str] | None:
        """Fresh GateBot session -> loginAs(target). Returns Set-Cookie values for the browser,
        or None if Foundry refused (e.g. the user was deleted)."""
        cookie = self.gm_session()
        js, cks = self._post_join({"action": "loginAs", "userId": user_id}, cookie)
        if js.get("status") != "success":
            return None
        return cks or [cookie + "; Path=/; HttpOnly; Secure"]


# ---------------------------------------------------------------- web
PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>{title}</title><style>body{{font:16px system-ui;background:#14110f;color:#eee;display:grid;
place-items:center;min-height:100vh;margin:0}}main{{max-width:30rem;padding:2rem;text-align:center}}
a.b{{display:inline-block;margin-top:1rem;padding:.7rem 1.2rem;background:#5865f2;color:#fff;
border-radius:6px;text-decoration:none}}
.b{{border:0;font:inherit;cursor:pointer;min-width:15rem}}a.g{{background:#444}}
input{{font:inherit;padding:.6rem;width:15rem;border-radius:6px;border:1px solid #555;background:#222;color:#eee}}
button.b{{display:inline-block;margin-top:1rem;padding:.7rem 1.2rem;background:#5865f2;color:#fff;border-radius:6px}}</style><main><h1>{title}</h1><p>{body}</p>{extra}</main>"""


ENTER_PAGE = (b"<!doctype html><meta charset=utf-8><meta http-equiv=refresh content='0;url=/game'>"
              b"<title>Entering\xe2\x80\xa6</title><body style='background:#14110f;color:#eee;font:16px system-ui;"
              b"display:grid;place-items:center;min-height:100vh;margin:0'>Entering the game\xe2\x80\xa6"
              b"<script>location.replace('/game')</script>")


def page(title: str, body: str, extra: str = "") -> bytes:
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;")
    return PAGE.format(title=esc(title), body=esc(body), extra=extra).encode()


MENU = ('<a class=b href="/_gate/login">Sign in with Discord</a><br>'
        '<a class="b g" href="/_gate/login?switch=1">Use a different Discord account</a><br>'
        '<a class="b g" href="/_gate/backup">Backup password sign-in</a><br>'
        '<a class="b g" href="/join?manual">Foundry password screen</a><br>'
        '<a class="b g" href="/_gate/logout">Sign out</a>')
MENU_LINK = '<a class="b g" href="/_gate/menu">Sign-in options</a>'
BACKUP_FORM = ('<form method=post action="/_gate/backup"><input type=password name=password required autofocus '
               'autocomplete=current-password aria-label="Backup password"><br><button class=b>Sign in</button></form>')


SET_PASSWORD_FORM = ('<form method=post action="/_gate/password">'
                     '<input type=password name=password required autocomplete=new-password placeholder="New password" '
                     'aria-label="New password"><br><br>'
                     '<input type=password name=again required autocomplete=new-password placeholder="Type it again" '
                     'aria-label="Type it again"><br><button class=b>Save password</button></form>')


class App:
    def __init__(self, cfg: Config, store: Store, discord: DiscordApi | None = None,
                 foundry: "Foundry | None" = None):
        self.cfg, self.store = cfg, store
        self.discord = discord or DiscordApi(cfg)
        self.foundry = foundry or Foundry(cfg)
        self._lock = threading.Lock()
        self.throttle = Throttle()

    def session_from(self, cookie_header: str) -> dict | None:
        c = cookies.SimpleCookie()
        try:
            c.load(cookie_header or "")
        except cookies.CookieError:
            return None
        if GATE_COOKIE not in c:
            return None
        return verify(c[GATE_COOKIE].value, self.cfg.session_secret)

    def backup_login(self, password: str, origin: str | None, addr: str):
        """Sign in without Discord. Disabled until a password is set from the server."""
        def fail(status, message):
            return status, [], page("Backup sign-in", message, BACKUP_FORM + "<br>" + MENU_LINK)

        stored = self.store.backup_hash()
        if not stored:
            return fail(403, "No backup password has been set on the server.")
        if origin != self.cfg.public_base_url:
            return fail(403, "That request didn't come from this site.")
        if not self.throttle.allow(addr):
            self.store.audit(BACKUP_UID, addr, "backup_throttled")
            return fail(429, "Too many attempts. Wait 15 minutes.")
        if not check_password(password, stored):
            self.store.audit(BACKUP_UID, addr, "backup_bad_password")
            return fail(403, "Wrong password.")
        self.throttle.clear(addr)
        self.store.audit(BACKUP_UID, addr, "ok:backup")
        claims = {"uid": BACKUP_UID, "name": "Backup GM", "worlds": [], "roles": {},
                  "exp": time.time() + BACKUP_HOURS * 3600}
        ck = (f"{GATE_COOKIE}={sign(claims, self.cfg.session_secret)}; Path=/; HttpOnly; Secure; "
              f"SameSite=Lax; Max-Age={BACKUP_HOURS * 3600}")
        return 303, [("Location", "/_gate/enter"), ("Set-Cookie", ck)], b""

    def is_owner(self, sess: dict | None) -> bool:
        """A Discord-verified owner. A backup-password session is deliberately not one here."""
        return bool(sess) and sess["uid"] in self.cfg.owner_ids

    def menu(self, sess: dict | None, title: str = "Sign-in options", body: str = "How do you want to sign in?"):
        extra = MENU
        if self.is_owner(sess):
            extra += '<br><a class="b g" href="/_gate/password">Set backup password</a>'
        return page(title, body, extra)

    def left_game(self, referer: str | None) -> bool:
        """Foundry's Log Out just navigates from /game to /join, which lands on /_gate/enter."""
        u = urllib.parse.urlparse(referer or "")
        return f"{u.scheme}://{u.netloc}" == self.cfg.public_base_url and u.path == "/game"

    def password_page(self, sess: dict | None, message: str = f"At least {BACKUP_MIN_LEN} characters.", status: int = 200):
        if not self.is_owner(sess):
            return 403, [], page("Owner only", "Sign in with the owner's Discord account first.", MENU_LINK)
        return status, [], page("Set backup password", message, SET_PASSWORD_FORM + "<br>" + MENU_LINK)

    def set_password(self, sess: dict | None, password: str, again: str, origin: str | None):
        if not self.is_owner(sess):
            return self.password_page(sess)
        if origin != self.cfg.public_base_url:
            return self.password_page(sess, "That request didn't come from this site.", 403)
        if len(password) < BACKUP_MIN_LEN:
            return self.password_page(sess, f"Too short: use at least {BACKUP_MIN_LEN} characters. Nothing changed.", 400)
        if password != again:
            return self.password_page(sess, "Those didn't match. Nothing changed.", 400)
        self.store.set_backup_hash(hash_password(password))
        self.store.audit(sess["uid"], sess.get("name", ""), "backup_password_set")
        return 200, [], page("Saved", "The backup password is set.", MENU_LINK)

    def authorize_url(self, state: str, prompt: str = "none") -> str:
        q = urllib.parse.urlencode({
            "client_id": self.cfg.client_id, "redirect_uri": self.cfg.redirect_uri,
            "response_type": "code", "scope": "identify guilds.members.read",
            "state": state, "prompt": prompt})
        return f"https://discord.com/oauth2/authorize?{q}"

    def callback(self, code: str | None, state: str | None, state_cookie: str | None):
        """Returns (status, headers, body)."""
        if not code or not state or not state_cookie or not hmac.compare_digest(state, state_cookie):
            return 400, [], page("Login failed", "Login session expired. Please try again.",
                                 '<a class=b href="/_gate/login">Retry</a>')
        try:
            token = self.discord.exchange_code(code)
            me = self.discord.me(token)
            member = self.discord.member(token, self.cfg.guild_id)
        except DiscordError:
            return 502, [], page("Discord error", "Could not reach Discord. Try again shortly.")
        uid, uname = me["id"], me.get("global_name") or me.get("username", "")
        owner = uid in self.cfg.owner_ids
        if owner:  # skips guild and role checks: the way back in if roles are misconfigured
            member = member or {}
        if member is None:
            self.store.audit(uid, uname, "not_in_guild")
            return 403, [], page("Not a member", f"Your Discord account isn't in the {self.cfg.site_name} Discord server.", MENU_LINK)
        games = self.cfg.game_for_roles(member.get("roles", []))
        roles = member.get("roles", [])
        if not owner and self.cfg.gate_role_id and self.cfg.gate_role_id not in roles:
            self.store.audit(uid, uname, "no_gate_role")
            return 403, [], page("No access", f"This site is for approved {self.cfg.site_name} members only. "
                                 "Ask in the Discord server for access.", MENU_LINK)
        if not owner and not games:
            self.store.audit(uid, uname, "no_role")
            return 403, [], page("No access", "You don't have a role that unlocks a game. Ask in the Discord server.", MENU_LINK)
        self.store.audit(uid, uname, "ok:owner" if owner else "ok:" + ",".join(g["world"] for g in games))
        claims = {"uid": uid, "name": uname, "worlds": [g["world"] for g in games],
                  "roles": {g["world"]: g["effective_role"] for g in games},
                  "exp": time.time() + self.cfg.session_hours * 3600}
        ck = f"{GATE_COOKIE}={sign(claims, self.cfg.session_secret)}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={int(self.cfg.session_hours*3600)}"
        clear = f"{STATE_COOKIE}=; Path=/_gate; Max-Age=0"
        return 302, [("Location", "/_gate/enter"), ("Set-Cookie", ck), ("Set-Cookie", clear)], b""

    def enter(self, sess: dict):
        """Log the player into Foundry, creating their Foundry user on first visit."""
        active = self.foundry.active_world()
        game = next((g for g in self.cfg.games if g["world"] in sess["worlds"] and g["world"] == active), None)
        if sess["uid"] == BACKUP_UID:
            if not self.store.backup_hash():  # clearing the password also ends backup sessions
                return 403, [], page("Backup sign-in is off", "Sign in with Discord.", MENU_LINK)
            owner = True
        else:
            owner = sess["uid"] in self.cfg.owner_ids
        if owner:
            if not active:
                return 200, [], page("No world is running", "Open Foundry's setup screen to launch one. "
                                     "It asks for your Foundry administrator password.",
                                     '<a class=b href="/setup">Go to setup</a>')
            game = {"world": active, "foundry_role": 4}
        if not game:
            return 503, [], page("Game not running",
                                 "The world for your game isn't running right now. Ask the GM to launch it.", MENU_LINK)
        world = game["world"]
        try:
            with self._lock:  # one provisioning at a time; avoids duplicate users on double-click
                role = 4 if owner else sess.get("roles", {}).get(world, game["foundry_role"])
                link = self.store.get_link(sess["uid"], world)
                if link and link["foundry_role"] != role:  # Discord roles changed: promote/demote in Foundry
                    self.foundry.set_role(link["foundry_user_id"], role)
                    self.store.link(sess["uid"], world, link["foundry_user_id"], link["foundry_name"], role)
                cookies_out = self.foundry.login_as(link["foundry_user_id"]) if link else None
                if cookies_out is None:
                    if link:  # user was deleted inside Foundry: recreate
                        self.store.unlink(sess["uid"], world)
                    uid, name = self.foundry.provision(sess.get("name") or "Player", sess["uid"], role)
                    self.store.link(sess["uid"], world, uid, name, role)
                    cookies_out = self.foundry.login_as(uid)
                    if cookies_out is None:
                        raise FoundryError("loginAs refused for a freshly created user")
        except FoundryError as e:
            sys.stderr.write(f"enter failed: {e}\n")
            return 502, [], page("Couldn't enter the game", "Something went wrong talking to Foundry. "
                                 "Tell the GM and try again in a minute.")
        # Foundry's session cookie is SameSite=Strict. A 302 chain that began at Discord is
        # cross-site, so the browser would NOT send it on the hop to /game and Foundry would
        # show its login screen. Land on a same-site page first; its own navigation is same-site.
        return 200, [("Set-Cookie", c) for c in cookies_out], ENTER_PAGE


def make_handler(app: App):
    class H(BaseHTTPRequestHandler):
        server_version = "vtt-gate"

        def log_message(self, fmt, *args):  # keep cookies/urls with codes out of logs
            sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

        def _send(self, status, headers, body=b""):
            self.send_response(status)
            ctype = any(k.lower() == "content-type" for k, _ in headers)
            if body and not ctype:
                self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            for k, v in headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            cookie = self.headers.get("Cookie", "")
            if u.path == "/healthz":
                return self._send(200, [("Content-Type", "text/plain")], b"ok")
            if u.path == "/_gate/check":
                s = app.session_from(cookie)
                return self._send(200 if s else 401, [("X-Discord-User", s["uid"])] if s else [])
            if u.path == "/_gate/login":
                state = secrets.token_urlsafe(24)
                ck = f"{STATE_COOKIE}={state}; Path=/_gate; HttpOnly; Secure; SameSite=Lax; Max-Age=600"
                url = app.authorize_url(state, "consent" if "switch" in q else "none")
                return self._send(302, [("Location", url), ("Set-Cookie", ck)])
            if u.path == "/_gate/menu":
                return self._send(200, [], app.menu(app.session_from(cookie)))
            if u.path == "/_gate/password":
                return self._send(*app.password_page(app.session_from(cookie)))
            if u.path == "/_gate/backup":
                return self._send(200, [], page("Backup sign-in", "For the site owner when Discord isn't working.",
                                                BACKUP_FORM + "<br>" + MENU_LINK))
            if u.path == "/_gate/callback":
                c = cookies.SimpleCookie()
                c.load(cookie)
                sc = c[STATE_COOKIE].value if STATE_COOKIE in c else None
                return self._send(*app.callback(q.get("code", [None])[0], q.get("state", [None])[0], sc))
            if u.path == "/_gate/enter":
                if app.left_game(self.headers.get("Referer")):
                    return self._send(302, [("Location", "/_gate/logout")])
                s = app.session_from(cookie)
                if not s:
                    return self._send(302, [("Location", "/_gate/login")])
                return self._send(*app.enter(s))
            if u.path == "/_gate/logout":
                ck = f"{GATE_COOKIE}=; Path=/; Max-Age=0"
                return self._send(200, [("Set-Cookie", ck)], app.menu(None, "Signed out", "You've been signed out."))
            self._send(404, [], page("Not found", ""))

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if path not in ("/_gate/backup", "/_gate/password"):
                return self._send(404, [], page("Not found", ""))
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if not 0 <= length <= 4096:
                return self._send(400, [], page("Bad request", ""))
            form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            if path == "/_gate/password":
                return self._send(*app.set_password(
                    app.session_from(self.headers.get("Cookie", "")), form.get("password", [""])[0],
                    form.get("again", [""])[0], self.headers.get("Origin")))
            addr = self.headers.get("X-Forwarded-For", self.client_address[0])
            self._send(*app.backup_login(form.get("password", [""])[0], self.headers.get("Origin"), addr))

    return H


# ---------------------------------------------------------------- CLI
def load_config() -> Config:
    path = os.environ.get("VTT_GATE_CONFIG", "config.json")
    with open(path) as f:
        return Config(json.load(f))


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "serve"
    if cmd == "gen-secret":
        print(secrets.token_urlsafe(48))
        return 0
    cfg = load_config()
    store = Store(cfg.db_path)
    if cmd == "unlink" and len(argv) >= 4:
        print("removed" if store.unlink(argv[2], argv[3]) else "no such link")
        return 0
    if cmd == "list":
        for r in store.all_links():
            print(r["discord_id"], r["world"], r["foundry_user_id"], r["foundry_name"])
        return 0
    if cmd == "set-backup-password":
        first = getpass.getpass(f"New backup password ({BACKUP_MIN_LEN}+ characters): ")
        if len(first) < BACKUP_MIN_LEN:
            print("too short; nothing changed")
            return 1
        if getpass.getpass("Type it again: ") != first:
            print("they don't match; nothing changed")
            return 1
        store.set_backup_hash(hash_password(first))
        print("backup password set")
        return 0
    if cmd == "clear-backup-password":
        store.set_backup_hash(None)
        print("backup sign-in disabled")
        return 0
    if cmd == "serve":
        probs = cfg.problems()
        if probs:
            print("config problems:\n - " + "\n - ".join(probs), file=sys.stderr)
            return 2
        srv = ThreadingHTTPServer((cfg.listen_host, cfg.listen_port), make_handler(App(cfg, store)))
        print(f"vtt-gate listening on {cfg.listen_host}:{cfg.listen_port}", file=sys.stderr)
        srv.serve_forever()
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
