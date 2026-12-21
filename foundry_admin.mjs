// Creates a Foundry user over the world socket using an already-authenticated GM session.
// stdin : {"op":"create"|"lookup","url","host","cookie", ...}
//   create: name, role, password   update: id, changes   delete: id   lookup: name (finds a user id via the join page socket)
// stdout: {"ok":true,"id":"..."} or {"ok":false,"error":"..."}
import { io } from "socket.io-client";

const input = JSON.parse(await new Promise((res) => {
  let s = ""; process.stdin.on("data", (d) => (s += d)).on("end", () => res(s));
}));

const done = (obj) => { console.log(JSON.stringify(obj)); process.exit(obj.ok ? 0 : 1); };
setTimeout(() => done({ ok: false, error: "timeout" }), 15000);

const socket = io(input.url, {
  path: "/socket.io",
  transports: ["websocket"],
  reconnection: false,
  extraHeaders: {
    Cookie: input.cookie,
    Origin: `https://${input.host}`,
    Host: input.host,
    "X-Forwarded-Host": input.host,
    "X-Forwarded-Proto": "https",
  },
});

socket.on("connect_error", (e) => done({ ok: false, error: `connect_error: ${e.message}` }));
socket.on("session", (s) => {
  if (input.op === "lookup") {
    if (!s) return done({ ok: false, error: "no session for lookup" });
    return socket.emit("getJoinData", (data) => {
      const u = (data?.users || []).find((x) => x.name === input.name);
      done(u ? { ok: true, id: u._id || u.id } : { ok: false, error: `user "${input.name}" not found in the world (create the GM user GateBot)` });
    });
  }
  if (!s || !s.userId) return done({ ok: false, error: "socket session has no user (is GateBot a GM in the active world?)" });
  if (input.op === "update") {
    return socket.emit("modifyDocument", { type: "User", action: "update",
      operation: { updates: [{ _id: input.id, ...input.changes }], diff: true, render: false } },
      (res) => done(res?.error ? { ok: false, error: res.error.message || String(res.error) } : { ok: true, id: input.id }));
  }
  if (input.op === "delete") {
    return socket.emit("modifyDocument", { type: "User", action: "delete", operation: { ids: [input.id], render: false } },
      (res) => done(res?.error ? { ok: false, error: res.error.message || String(res.error) } : { ok: true, id: input.id }));
  }
  socket.emit("modifyDocument", {
    type: "User",
    action: "create",
    operation: {
      data: [{ name: input.name, role: input.role, password: input.password, avatar: "icons/svg/mystery-man.svg" }],
      modifiedTime: Date.now(),
      render: false,
      renderSheet: false,
    },
  }, (res) => {
    if (res?.error) return done({ ok: false, error: res.error.message || String(res.error) });
    const created = res?.result?.[0];
    const id = created?._id || created?.id;
    done(id ? { ok: true, id } : { ok: false, error: "no id in response: " + JSON.stringify(res).slice(0, 300) });
  });
});
