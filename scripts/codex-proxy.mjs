// Start only the pinned proxy's chat route. No dashboard, login server or account store.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { randomUUID, timingSafeEqual } from "node:crypto";

const require = createRequire(resolve("package.json"));
const log = console.error;

export function chatHandler(key, chat) {
  const expected = Buffer.from("Bearer " + key);
  return async (request) => {
    if (request.method !== "POST" || new URL(request.url).pathname !== "/v1/chat/completions") {
      return new Response(null, { status: 404 });
    }
    const auth = Buffer.from(request.headers.get("authorization") ?? "");
    if (auth.length !== expected.length || !timingSafeEqual(auth, expected)) {
      return new Response(null, { status: 401 });
    }
    const body = await request.json().catch(() => null);
    if (!["gpt-6-luna", "gpt-6.1-terra"].includes(body?.model)) {
      return new Response(null, { status: 400 });
    }
    try {
      // The pinned chat route treats "user" as a conversation key and can otherwise
      // resume an earlier response from a matching prompt. The gateway sends full history.
      body.user = randomUUID();
      return await chat().fetch(new Request(request.url, {
        method: "POST",
        signal: request.signal,
        headers: { authorization: auth.toString(), "content-type": "application/json" },
        body: JSON.stringify(body),
      }));
    } catch {
      return new Response(null, { status: 503 });
    }
  };
}

async function start() {
  // Upstream diagnostics can include account identifiers and request content.
  console.info = console.log = console.debug = console.warn = console.error = () => {};
  const { serve } = require("@hono/node-server");
  const { loadConfig, loadFingerprint } = await import(resolve("dist/config.js"));
  const { loadStaticModels } = await import(resolve("dist/models/model-store.js"));
  const { initTransport } = await import(resolve("dist/tls/transport.js"));
  const { AccountPool } = await import(resolve("dist/auth/account-pool.js"));
  const { createChatRoutes } = await import(resolve("dist/routes/chat.js"));

  const config = loadConfig();
  loadFingerprint();
  loadStaticModels();
  const key = process.env.APP_CODEX_PROXY_API_KEY;
  if (!key?.trim() || config.api.base_url !== "https://chatgpt.com/backend-api") {
    throw new Error("Invalid configuration");
  }
  config.server.proxy_api_key = key;
  config.model.default = "gpt-6-luna";
  await initTransport();

  // The CLI owns token refresh. Pick up rotations without persisting a second copy.
  let token, routes;
  function chat() {
    const current = JSON.parse(readFileSync(process.env.CODEX_AUTH_FILE, "utf8")).tokens?.access_token;
    if (!current || typeof current !== "string") throw new Error("Missing Codex session");
    if (current !== token) {
      const pool = new AccountPool({
        initialToken: current,
        persistence: { load: () => ({ entries: [], needsPersist: false }), save() {} },
      });
      if (!pool.hasAvailableAccounts()) throw new Error("Inactive Codex session");
      routes = createChatRoutes(pool);
      token = current;
    }
    return routes;
  }
  chat();
  const server = serve({
    hostname: "127.0.0.1",
    port: Number(process.argv[2]),
    fetch: chatHandler(key, chat),
  }, () => process.stdout.write("ready\n"));
  server.on("error", () => {
    log("Codex Proxy could not bind the local port.");
    process.exit(1);
  });
}

if (import.meta.main) start().catch(() => {
  log("Codex Proxy startup failed. Check the native build, key and Codex CLI login.");
  process.exit(1);
});
