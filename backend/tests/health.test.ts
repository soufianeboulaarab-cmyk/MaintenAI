import assert from "node:assert/strict";
import { once } from "node:events";
import test from "node:test";
import { createApp } from "../src/app.js";

test("la disponibilité de PostgreSQL ne masque pas la santé du processus", async (context) => {
  let available = true;
  const server = createApp(async () => {
    if (!available) throw new Error("database offline");
  }).listen(0, "127.0.0.1");
  context.after(() => server.close());
  await once(server, "listening");
  const address = server.address();
  assert.ok(address && typeof address === "object");
  const base = "http://127.0.0.1:" + address.port;
  assert.equal((await fetch(base + "/api/ready")).status, 200);
  available = false;
  assert.equal((await fetch(base + "/api/ready")).status, 503);
  assert.equal((await fetch(base + "/api/health")).status, 200);
  assert.equal((await fetch(base + "/api/unknown")).status, 404);
});
