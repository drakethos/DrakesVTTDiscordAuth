// Ensures every Foundry world has the GM service user (GateBot) the gate needs.
// Writes straight into each world's users LevelDB. A world that is currently launched is
// locked by Foundry and is skipped (reported "locked") and retried next pass.
//
//   node seed_gatebot.mjs <worldsDir> [--watch]
// env: GATE_USER (default GateBot), FOUNDRY_GATE_PASSWORD (required)
import { ClassicLevel } from "classic-level";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const worldsDir = process.argv[2];
const watch = process.argv.includes("--watch");
const name = process.env.GATE_USER || "GateBot";
const password = process.env.FOUNDRY_GATE_PASSWORD;
if (!worldsDir || !password) { console.error("usage: seed_gatebot.mjs <worldsDir> [--watch]; needs FOUNDRY_GATE_PASSWORD"); process.exit(2); }

const ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
const randomId = (n = 16) => Array.from(crypto.randomBytes(n), (b) => ALNUM[b % ALNUM.length]).join("");
// Same scheme as Foundry (dist/core/auth.mjs): pbkdf2-sha512, 1000 iterations, 64 bytes, hex.
const hash = (pw, salt) => crypto.pbkdf2Sync(pw, salt, 1000, 64, "sha512").toString("hex");
const newSalt = () => crypto.randomBytes(64).toString("hex").slice(0, 64);

async function seedWorld(dir) {
  const usersPath = path.join(dir, "data", "users");
  if (!fs.existsSync(usersPath)) return "no-users-db";
  const db = new ClassicLevel(usersPath, { valueEncoding: "utf8" });
  try { await db.open(); }
  catch (e) { return e.code === "LEVEL_DATABASE_NOT_OPEN" || /lock/i.test(e.message) ? "locked" : `error: ${e.message}`; }
  try {
    let existing = null, template = null;
    for await (const [key, val] of db.iterator()) {
      const u = JSON.parse(val);
      template ??= u;
      if (u.name === name) existing = { key, u };
    }
    if (existing) {
      const { key, u } = existing;
      if (u.role === 4 && hash(password, u.passwordSalt) === u.password) return "ok";
      const salt = newSalt();
      Object.assign(u, { role: 4, passwordSalt: salt, password: hash(password, salt) });
      u._stats = { ...(u._stats || {}), modifiedTime: Date.now() };
      await db.put(key, JSON.stringify(u));
      return "updated";
    }
    const world = JSON.parse(fs.readFileSync(path.join(dir, "world.json"), "utf8"));
    const id = randomId();
    const salt = newSalt();
    const stats = template?._stats ?? {};
    await db.put(`!users!${id}`, JSON.stringify({
      name, role: 4, _id: id, password: hash(password, salt), passwordSalt: salt,
      avatar: null, character: null, color: "#6b6b6b", pronouns: "", hotbar: {}, permissions: {}, flags: {},
      _stats: {
        coreVersion: stats.coreVersion ?? world.coreVersion ?? null,
        systemId: stats.systemId ?? world.system ?? null,
        systemVersion: stats.systemVersion ?? world.systemVersion ?? null,
        createdTime: Date.now(), modifiedTime: Date.now(), lastModifiedBy: id,
        compendiumSource: null, duplicateSource: null, exportSource: null,
      },
    }));
    return "created";
  } finally { await db.close(); }
}

async function pass() {
  for (const w of fs.readdirSync(worldsDir, { withFileTypes: true })) {
    if (!w.isDirectory()) continue;
    const dir = path.join(worldsDir, w.name);
    if (!fs.existsSync(path.join(dir, "world.json"))) continue;
    const r = await seedWorld(dir);
    if (!watch || r !== "ok") console.log(`${w.name}: ${r}`);
  }
}

await pass();
if (watch) { setInterval(() => pass().catch((e) => console.error(e)), 5000); } else process.exit(0);
