import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import vtt_gate as g

RAW = {"public_base_url": "https://vtt.example.net", "discord_guild_id": "1", "gate_role_id": "GATE",
       "games": [{"name": "Squad", "world": "w1", "role_id": "SQUAD", "gm_role_id": "GM"}]}
ENV = {"DISCORD_CLIENT_ID": "x", "DISCORD_CLIENT_SECRET": "y", "VTT_GATE_SESSION_SECRET": "s" * 40,
       "FOUNDRY_GATE_PASSWORD": "gp"}


class FakeDiscord:
    def __init__(self, member): self.member_ = member
    def exchange_code(self, c): return "tok"
    def me(self, t): return {"id": "42", "username": "bob", "global_name": "Bob"}
    def member(self, t, gid): return self.member_


class FakeFoundry:
    def __init__(self, world="w1"):
        self.world, self.created, self.users, self.fail_provision = world, [], set(), False
        self.role_changes = []
    def active_world(self): return self.world
    def provision(self, name, did, role):
        if self.fail_provision: raise g.FoundryError("boom")
        uid = f"u{len(self.created)+1}"; self.created.append((name, role)); self.users.add(uid)
        return uid, name
    def set_role(self, uid, role): self.role_changes.append((uid, role))
    def login_as(self, uid):
        return ["session=%s; HttpOnly" % uid] if uid in self.users else None


class T(unittest.TestCase):
    def app(self, roles, in_guild=True, foundry=None):
        cfg = g.Config(RAW, ENV)
        member = {"roles": roles} if in_guild else None
        return g.App(cfg, g.Store(":memory:"), FakeDiscord(member), foundry or FakeFoundry())

    def test_token_roundtrip_and_tamper(self):
        t = g.sign({"uid": "1", "exp": 9e12}, "k" * 40)
        self.assertEqual(g.verify(t, "k" * 40)["uid"], "1")
        self.assertIsNone(g.verify(t + "x", "k" * 40))
        self.assertIsNone(g.verify(g.sign({"exp": 1}, "k" * 40), "k" * 40))

    def test_state_mismatch(self):
        self.assertEqual(self.app(["GATE"]).callback("c", "a", "b")[0], 400)

    def test_not_in_guild(self):
        self.assertEqual(self.app([], in_guild=False).callback("c", "s", "s")[0], 403)

    def test_no_gate_role_blocked_even_with_game_role(self):
        self.assertEqual(self.app(["SQUAD"]).callback("c", "s", "s")[0], 403)

    def test_gate_role_without_game_role_blocked(self):
        self.assertEqual(self.app(["GATE"]).callback("c", "s", "s")[0], 403)

    def session(self, a):
        status, headers, _ = a.callback("c", "s", "s")
        self.assertEqual(status, 302)
        cookie = [v for k, v in headers if k == "Set-Cookie" and v.startswith(g.GATE_COOKIE)][0].split(";")[0]
        return a.session_from(cookie)

    def test_owner_is_gm_in_any_running_world_without_roles(self):
        for in_guild in (True, False):
            f = FakeFoundry(world="unlisted")
            a = g.App(g.Config({**RAW, "owner_user_ids": ["42"]}, ENV), g.Store(":memory:"),
                      FakeDiscord({"roles": []} if in_guild else None), f)
            self.assertEqual(a.enter(self.session(a))[0], 200)
            self.assertEqual(f.created, [("Bob", 4)])

    def test_owner_with_no_world_is_sent_to_setup(self):
        a = g.App(g.Config({**RAW, "owner_user_ids": ["42"]}, ENV), g.Store(":memory:"),
                  FakeDiscord({"roles": []}), FakeFoundry(world=None))
        status, _, body = a.enter(self.session(a))
        self.assertEqual(status, 200)
        self.assertIn(b'href="/setup"', body)

    def test_backup_login(self):
        f = FakeFoundry(world="unlisted"); a = self.app([], foundry=f)
        origin = "https://vtt.example.net"
        self.assertEqual(a.backup_login("x", origin, "ip")[0], 403)          # disabled until set
        a.store.set_backup_hash(g.hash_password("correct horse battery"))
        self.assertEqual(a.backup_login("nope", origin, "ip")[0], 403)
        self.assertEqual(a.backup_login("correct horse battery", "https://evil.example", "ip")[0], 403)
        status, headers, _ = a.backup_login("correct horse battery", origin, "ip")
        self.assertEqual(status, 303)
        sess = a.session_from(dict(headers)["Set-Cookie"].split(";")[0])
        self.assertEqual(a.enter(sess)[0], 200)
        self.assertEqual(f.created, [("Backup GM", 4)])
        a.store.set_backup_hash(None)
        self.assertEqual(a.enter(sess)[0], 403)

    def test_backup_login_is_throttled(self):
        a = self.app([])
        a.store.set_backup_hash(g.hash_password("correct horse battery"))
        for _ in range(5):
            self.assertEqual(a.backup_login("no", "https://vtt.example.net", "ip")[0], 403)
        self.assertEqual(a.backup_login("correct horse battery", "https://vtt.example.net", "ip")[0], 429)

    def test_only_discord_owner_can_set_backup_password(self):
        a = g.App(g.Config({**RAW, "owner_user_ids": ["42"]}, ENV), g.Store(":memory:"),
                  FakeDiscord({"roles": []}), FakeFoundry())
        origin, pw = "https://vtt.example.net", "correct horse battery"
        for sess in (None, {"uid": "7"}, {"uid": "backup"}):
            self.assertEqual(a.set_password(sess, pw, pw, origin)[0], 403)
        owner = {"uid": "42", "name": "Bob"}
        self.assertEqual(a.set_password(owner, pw, pw, "https://evil.example")[0], 403)
        self.assertEqual(a.set_password(owner, "short", "short", origin)[0], 400)
        self.assertEqual(a.set_password(owner, pw, pw + "x", origin)[0], 400)
        self.assertIsNone(a.store.backup_hash())
        self.assertEqual(a.set_password(owner, pw, pw, origin)[0], 200)
        self.assertEqual(a.backup_login(pw, origin, "ip")[0], 303)

    def test_foundry_logout_is_recognised(self):
        a = self.app([])
        self.assertTrue(a.left_game("https://vtt.example.net/game"))
        for ref in (None, "", "https://vtt.example.net/setup", "https://evil.example/game"):
            self.assertFalse(a.left_game(ref))

    def test_roles_are_named_once_and_referred_to_by_name(self):
        raw = {**RAW, "roles": {"access": "11", "players": "22", "gm": "33"}, "gate_role": "access",
               "games": [{"world": "w1", "player_role": "players", "gm_roles": ["gm"]},
                         {"world": "w2", "gm_roles": ["gm"]}]}
        cfg = g.Config(raw, env=ENV)
        self.assertEqual(cfg.gate_role_id, "11")
        self.assertEqual([x["world"] for x in cfg.game_for_roles(["22"])], ["w1"])
        self.assertEqual([x["effective_role"] for x in cfg.game_for_roles(["33"])], [4, 4])
        self.assertEqual(cfg.problems(), [])
        bad = g.Config({**raw, "gate_role": "acess"}, env=ENV).problems()
        self.assertTrue(any("acess" in p for p in bad))

    def test_example_config_refuses_to_start_unfilled(self):
        import json
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.example.json")) as f:
            self.assertTrue(g.Config(json.load(f), env=ENV).problems())

    def test_first_login_autocreates_then_reuses(self):
        f = FakeFoundry(); a = self.app(["GATE", "SQUAD"], foundry=f)
        sess = self.session(a)
        self.assertEqual(sess["worlds"], ["w1"])
        status, headers, body = a.enter(sess)
        self.assertEqual((status, f.created), (200, [("Bob", 1)]))
        self.assertIn(b"/game", body)
        self.assertIn(("Set-Cookie", "session=u1; HttpOnly"), headers)
        a.enter(sess)                      # second visit: no new user
        self.assertEqual(len(f.created), 1)

    def test_deleted_foundry_user_is_recreated(self):
        f = FakeFoundry(); a = self.app(["GATE", "SQUAD"], foundry=f)
        sess = self.session(a); a.enter(sess)
        f.users.clear()                    # GM deleted the user inside Foundry
        self.assertEqual(a.enter(sess)[0], 200)
        self.assertEqual(len(f.created), 2)

    def test_gm_role_gets_gamemaster_even_without_player_role(self):
        f = FakeFoundry(); a = self.app(["GATE", "GM"], foundry=f)
        a.enter(self.session(a))
        self.assertEqual(f.created, [("Bob", 4)])

    def test_several_gm_roles(self):
        raw = {**RAW, "games": [{**RAW["games"][0], "gm_role_id": ["GM", "DM"]}]}
        cfg = g.Config(raw, env=ENV)
        for role in ("GM", "DM"):
            self.assertEqual(cfg.game_for_roles([role])[0]["effective_role"], 4)
        self.assertEqual(cfg.game_for_roles(["SQUAD"])[0]["effective_role"], 1)
        self.assertEqual(cfg.game_for_roles(["OTHER"]), [])

    def test_promotion_updates_existing_user(self):
        f = FakeFoundry()
        a = self.app(["GATE", "SQUAD"], foundry=f); a.enter(self.session(a))        # joins as player
        a.discord = FakeDiscord({"roles": ["GATE", "SQUAD", "GM"]})                 # later gets GM role
        a.enter(self.session(a))
        self.assertEqual(f.role_changes, [("u1", 4)])
        a.enter(self.session(a))                                                     # no repeat update
        self.assertEqual(len(f.role_changes), 1)

    def test_world_not_running(self):
        a = self.app(["GATE", "SQUAD"], foundry=FakeFoundry(world=None))
        self.assertEqual(a.enter(self.session(a))[0], 503)

    def test_provision_failure_is_502(self):
        f = FakeFoundry(); f.fail_provision = True
        a = self.app(["GATE", "SQUAD"], foundry=f)
        self.assertEqual(a.enter(self.session(a))[0], 502)

    def test_problems(self):
        raw = dict(RAW); raw.pop("gate_role_id")
        self.assertTrue(any("gate_role" in p for p in g.Config(raw, ENV).problems()))
        self.assertTrue(any("FOUNDRY_GATE_PASSWORD" in p for p in g.Config(RAW, {**ENV, "FOUNDRY_GATE_PASSWORD": ""}).problems()))


if __name__ == "__main__":
    unittest.main()
