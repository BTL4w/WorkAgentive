import assert from "node:assert/strict";
import test from "node:test";
import { chatHandler } from "./codex-proxy.mjs";

const url = "http://127.0.0.1:8080/v1/chat/completions";
const body = {
  model: "gpt-6-luna",
  messages: [{ role: "user", content: "demo" }],
  stream: true,
  user: "shared",
};

function request(data = body, authorization = "Bearer local", path = url) {
  return new Request(path, {
    method: "POST",
    headers: { authorization, "x-session-id": "shared" },
    body: JSON.stringify(data),
  });
}

test("rejects unrelated paths, invalid credentials and models before reading the session", async () => {
  let opened = false;
  const handle = chatHandler("local", () => { opened = true; });
  assert.equal((await handle(request(body, "Bearer local", url + "/admin"))).status, 404);
  assert.equal((await handle(request(body, ""))).status, 401);
  assert.equal((await handle(request(body, "Bearer wrong"))).status, 401);
  assert.equal((await handle(request({ model: "other" }))).status, 400);
  assert.equal(opened, false);
});

test("replayed histories get distinct proxy keys and preserve streaming and cancellation", async () => {
  const received = [];
  const response = new Response("data: [DONE]\n\n");
  const handle = chatHandler("local", () => ({
    async fetch(req) {
      assert.equal(req.headers.get("x-session-id"), null);
      assert.equal(req.headers.get("authorization"), "Bearer local");
      received.push({ signal: req.signal, data: await req.json() });
      return response;
    },
  }));
  const controller = new AbortController();
  const first = new Request(request(), { signal: controller.signal });
  assert.equal(await handle(first), response);
  assert.equal(await handle(request()), response);
  controller.abort();
  assert.equal(received[0].signal.aborted, true);
  assert.equal(received[1].signal.aborted, false);
  assert.notEqual(received[0].data.user, received[1].data.user);
  for (const { data } of received) {
    assert.notEqual(data.user, body.user);
    assert.deepEqual({ ...data, user: body.user }, body);
  }
});

test("a missing CLI session fails closed without disclosing the error", async () => {
  const handle = chatHandler("local", () => { throw new Error("private"); });
  const response = await handle(request({ ...body, model: "gpt-6.1-terra" }));
  assert.equal(response.status, 503);
  assert.equal(await response.text(), "");
});
