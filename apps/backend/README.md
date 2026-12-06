# Ved backend

Python/FastAPI. Will eventually host agent orchestration, LLM calls, the MCP
client, memory, and the event bus. Right now it serves one endpoint.

## Running

```bash
cd apps/backend
uv sync
uv run uvicorn ved_backend.main:app --reload
```

Serves at <http://localhost:8000>; interactive docs at `/docs`.

```bash
uv run pytest
uv run ruff check .
uv run ruff format .
```

`uv sync` creates the venv and installs from `uv.lock` — no manual venv
activation needed, `uv run` handles it.

Database-backed tests drop and recreate every table, so they need their own
database and are skipped without one:

```bash
VED_TEST_DATABASE_URL=postgresql+psycopg://ved:PASSWORD@localhost:5432/ved_test \
  uv run pytest
```

The fixture refuses any database whose name does not contain `test`. Pointing
it at the real database would otherwise wipe it.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Liveness probe, including live database connectivity |
| POST | `/agent/message` | Send a prompt; Ved answers, calling MCP tools as needed |
| GET | `/conversations` | Recent conversations, most recently used first |
| GET | `/conversations/{id}` | Full transcript, including the tool calls each turn made |
| GET | `/push/status` | Whether push is configured, and how many devices subscribed |
| POST | `/push/subscribe` | Register a browser's push subscription |
| POST | `/push/unsubscribe` | Drop one by endpoint |
| POST | `/push/test` | Send a test notification to every subscribed device |

`/health` returns `status: "degraded"` and `database: "down"` when Postgres is
unreachable, rather than failing the request — the caller can tell the
difference between "backend is gone" and "backend is up but impaired".

`/agent/message` returns `503` when no MCP server connected at startup, since
Ved can answer but cannot act. The reply names the `model` that produced it and
lists every `tool_calls` entry with a `failed` flag, so a client can show what
actually happened rather than trusting the prose.

```bash
curl -X POST localhost:8000/agent/message \
  -H 'Content-Type: application/json' \
  -d '{"prompt": "Ved, remind me at 8 PM to call Mom"}'
```

Omit `conversation_id` to start a thread; the reply carries the id the server
assigned. Send it back to continue, and Ved remembers:

```bash
curl -X POST localhost:8000/agent/message \
  -H 'Content-Type: application/json' \
  -d '{"prompt": "actually make it 9 PM", "conversation_id": "<id>"}'
```

The server mints the id rather than accepting one from the client, so a typo
cannot silently create a thread. An unknown id is a `404`.

## Conversation memory

`memory.py` loads prior turns and saves each new one; `agent.py` stays unaware
of storage and simply accepts a `history` argument.

**Only user prompts and final answers are replayed** — never the intermediate
tool calls, though those are stored for the transcript. Two reasons. The
OpenAI wire format requires every assistant `tool_calls` to be followed by
matching `tool` results, so trimming a window mid-chain produces a malformed
request. And the answer already contains the fact that mattered ("Reminder set
for 8 PM"); replaying the raw JSON spends a local model's context on detail it
can re-fetch by calling the tool again.

`VED_CONVERSATION_HISTORY_LIMIT` caps how many messages are replayed. It is a
message count, not a token count — a crude bound that is honest about being
crude. Summarising older turns is the obvious next step when it starts to bite.

**Order comes from a `sequence` column, not `created_at`.** Both messages in a
turn are written in one transaction, so `now()` gives them an identical
timestamp and the tie breaks arbitrarily — on a table with real statistics
Postgres returned the answer before the prompt every time, silently destroying
the follow-up behaviour. Small test tables hid it by happening to come back in
insert order.

**A failed turn creates nothing.** The conversation row is written after the
model answers, so an unreachable model leaves no empty thread behind.

## Agent loop

`agent.py` runs the standard cycle: ask the model, run any tools it asked for,
feed the results back, repeat until it answers in prose or hits
`VED_AGENT_MAX_TOOL_ROUNDS`.

Two decisions worth knowing:

**Tool failures are data, not exceptions.** A failed tool call goes back to the
model as a result with `is_error` set, so it can read "due_at must include a UTC
offset" and retry with a corrected argument. Raising would throw away a turn the
model could have recovered from.

**The round limit is a real cap, not a safety net.** A model that keeps calling
tools without answering is stopped and says so, rather than looping until the
request times out.

MCP servers are started once in the FastAPI lifespan and held open, not spawned
per request — see `tools/`. A server that fails to start is logged and skipped;
the rest still work.

The model sees only the tools named in `VED_EXPOSED_TOOLS` (about a dozen by
default), sorted by name, and the system prompt is a short constant. Ollama
reuses its cache only when the system prompt and tools are byte-identical from
one request to the next, so the tool list never changes per message: a small
model slows down and ignores tools when it is handed 25 of them. Run
`uv run python scripts/prompt_size.py` to see what the model is sent and what
it costs in tokens.

## Plan (family planner)

Plan, the family planner on the home server, is reached over its MCP endpoint
and its tools appear as `plan.<tool>`; delete tools run only after the person
approves them on a confirmation card (see Confirmations). Each
person links their own Plan token on the Connections page (see below). The
owner can keep the older global setup: `./ved set-plan-token <file>` writes
`VED_PLAN_MCP_TOKEN`, which is used for the owner only while the owner has no
`plan` connection of their own. Without either, Plan is skipped and Ved runs as
before.

## Connections

Each signed-in person links their own MCP servers from the Connections page
(the link under the Ved title, `/connections`). The presets are Plan
(`http://family-planner:3456/api/mcp`, token from Plan → Settings → API tokens)
and MyFinances (`https://mcp.my-finances.site/mcp`, token from MyFinances →
Integrations → MCP → ingest token). A custom MCP server takes any name, URL and
token.

- A connection's name is its tool prefix: a name of `finances` exposes
  `finances.<tool>`. Names are 2 to 20 lowercase letters or digits with single
  dashes, and the built-in prefixes (`memory`, `documents`, `web`, `people`,
  `reminders`) are reserved.
- Tokens are encrypted with Fernet under `VED_SECRET_KEY` and never returned by
  the API; responses carry `has_token` only. Without the key, connections are
  refused with 503 and nothing else changes. `./ved server` generates the key in
  `infra/.env`; `./ved setup` generates it in `apps/backend/.env`.
- `plan` keeps the `VED_EXPOSED_TOOLS` allowlist. Other connections expose every
  non-destructive tool, in name order, capped at 15 per connection.
- A user with an enabled `plan` connection (or the owner's fallback) does not see
  Ved's own `reminders.*` tools, so the model has one reminder path. Ved's
  reminders server still runs; the filter is per user.
- Remote sessions are kept per user and connection for five minutes, then
  reopened. Changing a connection's URL or token reconnects at once, and a
  connection that fails to open is skipped for that turn only.

API, all scoped to the signed-in user (another person's id is a 404):
`GET /connections`, `POST /connections` `{name, url, token}`,
`PATCH /connections/{id}` `{enabled, url?, token?}`, `DELETE /connections/{id}`,
`POST /connections/{id}/test` returning `{ok, tool_count, error}`, and
`GET /connections/presets`.

## Reminders actually firing

Storing a reminder is not reminding anyone. `scheduler.py` runs a background
task in the FastAPI lifespan that polls for reminders now due, claims them, and
pushes a notification.

**Claiming is the important part.** `claim_due_reminders` selects
`FOR UPDATE SKIP LOCKED` and stamps `notified_at` in the same transaction, so a
reminder fires exactly once even if two backend processes poll simultaneously.
Without that, a restart mid-send would notify twice.

**A reminder nothing received is released, not lost.** Claiming marks it sent
up front to avoid double-delivery, but if no device was reachable the stamp is
cleared so the next tick retries. After `give_up_after` (24h) it stops retrying
and logs an error — otherwise an undeliverable reminder would be announced
forever.

The scheduler only runs while the backend does. That is honest about what this
is: good enough on a machine that stays on, which is what the i7 home server is
for. It is not a durable job queue, and does not pretend to be.

`VED_SCHEDULER_POLL_SECONDS` (default 30) trades latency for query volume. A
reminder can fire up to that late.

### Push notifications

Web Push via VAPID — the browser holds a subscription, the backend signs a
message, and the push service (FCM, Mozilla, Apple) delivers it even with Ved
closed.

```bash
uv run python scripts/generate_vapid_keys.py
```

That writes the keypair into `apps/backend/.env` and the public half into
`apps/web-client/.env.local`, both gitignored. **The private key never leaves
this machine**, and rotating it invalidates every existing subscription, so the
script refuses to overwrite silently.

Two behaviours worth knowing:

- **Expired subscriptions are pruned automatically.** A push service answering
  `404` or `410` means that browser's subscription is dead; it is deleted rather
  than retried forever. Browsers rotate endpoints, so this is routine.
- **One dead device does not block the others.** Sends run concurrently and each
  outcome is handled independently, under both a socket timeout and an asyncio
  deadline. A push endpoint that accepts a connection then never answers would
  otherwise stall the scheduler and stop every later reminder.
- **Messages carry a 24-hour TTL.** With the default of zero, a push service may
  discard the message outright if the phone is asleep at that instant.

Without keys configured, due reminders are logged and nothing is sent — the
scheduler still marks them fired, so it is visible but silent.

## LLM providers

Selected by `VED_LLM_PROVIDER`:

- **`openai-compatible`** — any endpoint speaking the OpenAI chat-completions
  shape. Runs against a local model by default, so nothing leaves the machine.
- **`stub`** — a deterministic rule-based fake. No model, no network; this is
  what the agent-loop tests run against.

Swapping where the model runs is a URL change, not a code change. See
[`src/ved_backend/llm/README.md`](src/ved_backend/llm/README.md) for the
provider contract, the runtime table, and the tool-calling caveats.

### Running a local model

```bash
brew install ollama
OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve
ollama pull qwen3.6:35b
```

The model must support tool calling — check `ollama show <model>` lists `tools`
under Capabilities, or Ved will get prose where it expects a tool call.

If the endpoint is down, `/agent/message` returns `503` naming the cause rather
than a generic `500`. A local model that is not running is an expected state,
not a crash.

### Evaluating a model

`scripts/model_eval.py` runs `scripts/model_eval_cases.json` (30 prompts with the
expected tool and arguments) against one or more models and reports tool and
argument accuracy, latency and time to first token. The image ships both files:

```bash
docker compose -f infra/compose.yaml exec backend python scripts/model_eval.py \
  --base-url http://host.docker.internal:11434/v1 \
  --model qwen3.6:35b --out /tmp/model_eval.json
```

On the server, use `--base-url http://ollama:11434/v1` with the `server` profile
running. Copy the results out with `docker compose cp backend:/tmp/model_eval.json .`.

## Birthdays

The people MCP server stores birthdays; it never creates reminders. On each tick,
before claiming, the scheduler calls `schedule_birthday_reminders`, which turns
every saved birthday into ordinary `reminders` rows: one on the day and one
`birthday_notice_days` earlier. From there they are claimed and pushed exactly
like any other reminder, tagged `birthday`.

The rows carry `person_id`, `birthday_on` and `lead_days`, unique together, and
are inserted `ON CONFLICT DO NOTHING`. Replanning every tick is therefore
idempotent, and once a birthday passes the next tick plans next year's.

A notice whose time has already passed (Mom's birthday saved 5 days out with a
15-day notice) is sent now, with the real countdown, rather than dropped. It is
skipped only on the birthday itself, where the on-the-day reminder covers it.

## Layout

```text
src/ved_backend/
  main.py      FastAPI app, middleware, routes, lifespan
  agent.py     The think → call tools → answer loop
  config.py    Settings via VED_-prefixed env vars
  database.py  Engine and session factory, built from ved-db helpers
  models.py    Re-exports ved-db models so Alembic autogenerate sees them
  memory.py    Conversation history — load, record, list, transcript
  scheduler.py Polls for due reminders and announces them
  birthdays.py Plans each saved birthday into reminder rows, every year
  push.py      Web Push delivery and subscription storage
  schemas.py   Pydantic request and response models
  llm/         Provider interface and implementations
  tools/       MCP client — connects to servers, routes tool calls
migrations/    Alembic — env.py reads the URL from settings
tests/
```

`tools/` is not named `mcp/`: a local package sharing a name with the installed
`mcp` SDK is a shadowing bug waiting to happen.

## Database

Async SQLAlchemy over psycopg 3, against PostgreSQL with pgvector. Start it with
the Compose stack in `infra/`.

```bash
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
uv run alembic downgrade -1
```

Alembic takes its URL from `VED_DATABASE_URL` via `migrations/env.py`, not from
`alembic.ini`, so migrations and the app can never target different databases.

Table definitions live in [`packages/ved-db`](../../packages/ved-db), shared with
the MCP servers. This app owns the migrations that apply them. A new model must
be re-exported from `models.py` or autogenerate will not see it and will silently
produce an empty migration.

`uv run alembic check` reports whether the models and the live database agree —
useful after changing either.

## Configuration

Settings read `VED_`-prefixed env vars, or a local `.env`. See `.env.example`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `VED_DATABASE_URL` | `postgresql+psycopg://ved:ved@localhost:5432/ved` | Database connection |
| `VED_CORS_ALLOW_ORIGINS` | `["http://localhost:3000"]` | JSON list of allowed origins |
| `VED_DATABASE_POOL_SIZE` | `5` | Connection pool size |
| `VED_LLM_PROVIDER` | `stub` | `stub` or `openai-compatible` |
| `VED_LLM_BASE_URL` | `http://localhost:11434/v1` | Where the model is served |
| `VED_LLM_MODEL` | `qwen3.6:35b` | Model name at that endpoint |
| `VED_LLM_API_KEY` | unset | Only for hosted endpoints |
| `VED_LLM_TEMPERATURE` | `0.0` | 0 keeps tool arguments deterministic |
| `VED_LLM_TIMEOUT_SECONDS` | `120.0` | A cold local model loads slowly |
| `VED_TIMEZONE` | `Asia/Kolkata` | Resolves "8 PM" to a real offset |
| `VED_AGENT_MAX_TOOL_ROUNDS` | `4` | Stops a model that loops on tool calls |
| `VED_CONVERSATION_HISTORY_LIMIT` | `20` | Messages replayed into each turn |
| `VED_CONVERSATION_LIST_LIMIT` | `50` | Conversations `/conversations` returns |
| `VED_SCHEDULER_POLL_SECONDS` | `30` | How often due reminders are checked |
| `VED_BIRTHDAY_REMINDER_TIME` | `09:00` | Local time birthday reminders arrive |
| `VED_VAPID_PUBLIC_KEY` | unset | Generated by `scripts/generate_vapid_keys.py` |
| `VED_VAPID_PRIVATE_KEY` | unset | Never commit this |
| `VED_VAPID_SUBJECT` | `mailto:ved@example.com` | Contact the push service can use |
| `VED_REMINDERS_SERVER_DIR` | repo path | Where to launch the reminders MCP server |
| `VED_PEOPLE_SERVER_DIR` | repo path | Where to launch the people MCP server |
| `VED_PLAN_MCP_URL` | `http://family-planner:3456/api/mcp` | Plan's MCP endpoint |
| `VED_PLAN_MCP_TOKEN` | unset | Plan token for the owner when the owner has no `plan` connection |
| `VED_SECRET_KEY` | unset | Fernet key that encrypts connection tokens; `./ved server` and `./ved setup` generate it |
| `VED_EXPOSED_TOOLS` | 26 tools (memory, documents, family and private notes, web, people, reminders and Plan reminders, tasks and shopping lists) | Comma list or JSON list of tool names the model sees; empty exposes all |

`VED_TIMEZONE` is not cosmetic. The reminders server rejects timestamps without
a UTC offset, so this is what turns "8 PM" into `20:00+05:30` rather than a
guess.

## Current state

Phases 1, 2 and 4 are done: streaming chat with history, reminders delivered by
push, people and birthday check-ins, semantic search over conversations and
uploaded documents, and web search through the `web` MCP server. Rules for
working here are in `CLAUDE.md` next to this file.

## Access (Cloudflare Access)

`VED_AUTH` defaults to `off`, which leaves the API open for local use. On the
home server set `VED_AUTH=cloudflare-access` and every route except `/health`
requires the `Cf-Access-Jwt-Assertion` token that Cloudflare Access sends. The
backend verifies its RS256 signature, audience and issuer, then admits only the
emails in `VED_ADMIN_EMAILS (`*` lets in anyone the Access policy allows)` (case-insensitive). Anything else gets `401` with
a `detail` naming the cause.

| Setting | Purpose |
| --- | --- |
| `VED_AUTH` | `off` or `cloudflare-access` |
| `VED_ACCESS_TEAM_DOMAIN` | Team domain whose certs and issuer are used |
| `VED_ACCESS_AUD` | The Access application's AUD tag (required when auth is on) |
| `VED_ADMIN_EMAILS` | JSON list of admin emails, e.g. `["you@example.com"]` |
| `VED_OWNER_EMAIL` | The owner: who existing data is assigned to by the migration, and who every request acts as when `VED_AUTH=off`. Defaults to `owner@ved.local` |

## People and per-user data

Every person gets their own chats, memory, documents, people, reminders and
push devices. The signed-in Access email picks the `users` row (created on first
sign-in, stored lowercase); with `VED_AUTH=off` every request acts as the
owner. Another person's conversation or document is a `404`.

The migration that introduced users creates the owner from `VED_OWNER_EMAIL`
(read from the process environment, not `.env`: export it before `./ved migrate`;
`./ved server` passes it through compose) and assigns every existing row to it.
Set it before the first upgrade; later changes do not rename the owner.

The `people`, `memory` and `reminders` MCP servers take a `user_id` argument that
`MCPToolbox` injects on every call and strips from the schemas the model sees.

## Confirmations

Tools that delete, remove, clear, cancel, reset, send, pay, transfer, shut
down, purchase, forget, erase, wipe, unlock or revoke, tools an MCP server
annotates as destructive, and any tool named in `VED_CONFIRMATION_TOOLS` do not
run when the model calls them. The backend records a `pending_actions` row,
streams a `confirm` event and the web client shows an Approve / Deny card.
Approving runs the stored call once, within ten minutes
(`VED_PENDING_ACTION_LIFETIME_MINUTES`); denying tells the model it was
declined. Tools named in `VED_SAFE_TOOLS` skip the check unless they are also in
`VED_CONFIRMATION_TOOLS`. Both settings take comma-separated full tool names
such as `tv.power_off`.
