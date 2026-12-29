# Single-user Antigravity chat on localhost

Use an isolated demo database and an individual Antigravity login. Follow the
[CLI usage guidance](https://antigravity.google/docs/faq/). The local worker
gives the official CLI ownership of each chat. It does not expose a gateway to
the WorkAgentive tool loop. It cannot execute business actions, approve cards,
or test grouped delegation. The normal application worker keeps its provider
configuration.

Stop the Compose API, worker and frontend first. Keep PostgreSQL and Redis running.
Use the local backend defaults with hosted AI disabled, apply migrations, then
start the API from `backend` on loopback. Use the demo user's organization and
membership IDs from the authenticated `/api/v1/me` response. Start the following
commands in separate terminals from the repository root.

```bash
(cd backend && APP_AI_PROVIDER=disabled .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers)
(cd backend && APP_AI_PROVIDER=disabled .venv/bin/python -m app.scripts.local_agy_chat "$ORG_ID" "$MEMBER_ID")
(cd frontend && NEXT_PUBLIC_LOCAL_AGY_MEMBER="$MEMBER_ID" corepack pnpm@10.34.5 build && \
  cp -r public .next/standalone/ && cp -r .next/static .next/standalone/.next/ && \
  HOSTNAME=127.0.0.1 PORT=3000 NODE_ENV=production node .next/standalone/server.js)
```

Open [localhost](http://localhost:3000) with that account. Only new messages
from the configured membership are processed. Project selection uses the current
user's read APIs. Adding a snapshot copies visible fields into the draft for
review. The picker uses the first page of projects and up to 20 tasks per project.
Check the displayed subset before using totals. Only send synthetic, non-sensitive
data. Sent text is stored in the Assistant and passed to `agy -p` as a process
argument, visible to local process inspection and subject to CLI retention.
Antigravity uses its own quota. The worker associates CLI conversations in memory.
Start a new chat after restarting it. Stop the local worker before restoring
the normal stack and rebuild without the public member variable.
