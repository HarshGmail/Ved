# Backend

FastAPI, Python 3.13, managed by **uv** — `uv run` handles the venv; never
`pip` or manual activation. Code is in `src/ved_backend/`. Look topics up in
`../../docs/index.json` before searching.

## Rules

- **No vendor SDK outside `llm/`.** A new provider implements both `complete()`
  and `stream()` and registers in `build_provider`; the agent loop doesn't
  change. Never build a client at import time. Moving the local model is a URL
  change (`VED_LLM_BASE_URL`): that provider speaks the OpenAI `/v1` shape.
  Claude goes through `AnthropicProvider` with the official SDK only.
- **The current time and timezone ride on the latest user message**, rebuilt
  every turn. A model has no clock and invents dates otherwise. `VED_TIMEZONE`
  is what turns "8 PM" into `20:00+05:30`. The system prompt itself must stay
  byte-identical between turns (`SYSTEM_PROMPT` plus the deterministic Family
  block from `family_block`), or prompt caching breaks; anything that differs per
  person or per turn goes on the stamp.
- **The family directory is read-only and never fails a turn.**
  `FamilyDirectory` is a Protocol; `HomeAdminFamilyDirectory` caches 5 minutes,
  serves the last good copy on any error and never logs the token or emails.
  Emails never reach a prompt or `speaker_label`. Family notes are the one
  shared table; the model can write and read them, and `family.forget` deletes
  only a note you wrote, after you confirm. Private notes (`private_notes`) are
  per user: the model saves them by default and `notes.forget` deletes one after
  you confirm; `GET /notes` and `DELETE /notes/{id}` are 404 for anyone else's.
- **Sensitive tool calls never run on the model's say-so.** `PermissionPolicy`
  (`permissions.py`) marks a tool `needs_confirmation` by name words, an MCP
  `destructive_hint`, `VED_CONFIRMATION_TOOLS` or `VED_SAFE_TOOLS`; the toolbox
  sets it on `ToolSpec`. `Agent._events` records a `pending_actions` row instead
  of calling the tool and tells the model it is waiting. Only
  `POST /pending-actions/{id}/approve` (the owner, over HTTP, no body) runs the
  stored call, via an atomic pending to approved claim, so it runs once. No tool
  can approve, and arguments are never taken from the request.
- **One agent loop, `Agent._events`, serves both endpoints**, so their
  guarantees can't drift. Tool failures go back to the model as `is_error`
  results, never raised. `VED_AGENT_MAX_TOOL_ROUNDS` caps a looping model.
- **Tool calls in a round run concurrently**; results go back in call order.
  Each call is shielded from client disconnects.
- **A streamed turn runs as a background task in `TurnRegistry`**, keyed by
  conversation id and serialised by a per-conversation lock. It saves the final
  answer even when the client has gone; a failed turn saves nothing. The server
  mints `conversation_id` at save time, so a failed turn leaves no empty thread.
- **History replays prompts and final answers, never tool calls** — a trimmed
  window of tool calls would be malformed on the wire.
- **Order conversation messages by `sequence`, never `created_at`.** Both
  messages in a turn share a transaction timestamp; small test tables hide the
  tie.
- **Reasoning text is never forwarded or stored**, only the fact that the model
  is thinking. A new tool domain gets a phrase in `ACKNOWLEDGEMENTS`.
- **Reminders are claimed `FOR UPDATE SKIP LOCKED`** with `notified_at` stamped
  in the same transaction. If nothing was reachable the stamp is cleared and it
  retries until `give_up_after`.
- **Birthday reminders and check-ins come from the scheduler and templates,
  never the model.** A check-in is created in the claim transaction and linked
  via `reminders.conversation_id`, so a retry reuses it.
- **The morning briefing and family birthday alerts run in `BriefingScheduler`**,
  its own task apart from the reminder scheduler, so a slow model never delays a
  reminder. The day is claimed with an atomic update on `last_briefing_on` before
  building (at most once per person per day, released if building raises), and a
  briefing missed by more than two hours is skipped. Each source in `briefing/`
  is independent and dropped if it fails; remote data goes only through the
  `READ_ONLY_TOOLS` allowlist; one model call with no tools writes the text and
  the facts are data, never instructions.
- **Embedding never blocks or fails a turn or an upload.** Indexers run in the
  background; the scheduler tick retries failures. The vector dimension is
  coupled to the column, `VED_EMBEDDING_DIMENSIONS` and the model.
- **Uploaded files are stored by SHA-256, never by their filename.** The type
  is sniffed from the bytes, the size cap is enforced while streaming, and a
  document is `indexed` only when every chunk has a vector.
- Push sends carry a socket timeout, an asyncio deadline and a 24h TTL.
  Subscriptions answering 404/410 are deleted, not retried. VAPID keys live only
  in gitignored `.env`; `generate_vapid_keys.py` refuses to overwrite them.
- **Access is one app-level dependency** (`require_access`), so new routes are
  guarded by default. `/health` is the only exempt path, and `VED_AUTH=off` is
  the only way to skip the check.
- **Every row has an owner.** Routes take `CurrentUser` (`users.py`) and every
  store method takes `user_id` first and filters by it; another person's
  conversation or document is a 404, never a 403. `TurnRegistry` keys on
  `(user_id, conversation_id)`. Background jobs run across all users but a
  reminder's push goes only to its owner's subscriptions. The user id reaches
  tools through `Agent` to `MCPToolbox.call(..., user_id=)`, never the prompt.
- **Claude spend is counted, not fetched.** Anthropic gives no balance for this key, so `AnthropicProvider` reports each final message's usage through `on_usage` (`UsageStore.record`, injected by `build_provider`) and `llm/pricing.py` prices it. The owner types the balance in; `llm_usage` is shared, not per user.
- **Shopping lists live in Plan.** Ved exposes `plan.list_lists`, `plan.add_list_items`,
  `plan.list_items` and `plan.tick_list_items` (in `DEFAULT_EXPOSED_TOOLS`) and shows
  them in `SYSTEM_PROMPT` examples; no list-deleting tool is ever exposed.
- **Custom voices are owner-checked before ved-voice is called.** `custom_voices`
  rows are per user; `POST /voice/custom-voices` needs consent, a 1 to 40
  character name, a gender and a 10 MB sample, enrols it in ved-voice and only
  then inserts the row (a failed insert deletes the sample again). `/voice/speak`
  forwards a `custom:<uuid>` voice only after `CustomVoiceStore.get(user.id, ...)`
  succeeds, so another person's voice is a 404. Delete removes the sample first;
  if ved-voice is unreachable the row stays so it can be retried.
- MCP servers start once in the lifespan and stay open; one that fails to start
  is logged and skipped. The package is `tools/`, not `mcp/` (that would shadow
  the SDK).

## Database

Tables come from `packages/ved-db`. This app owns the Alembic migrations in
`migrations/`; the URL comes from settings, not `alembic.ini`.

```bash
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head      # ./ved migrate does this
uv run alembic check             # models and database agree?
```

A new model must be re-exported from `models.py`, or autogenerate silently
writes an empty migration. Autogenerate also misses sequences and the
`vector` extension; read every generated migration and round-trip it with
`downgrade -1` then `upgrade head`.

## Tests

`uv run pytest` — database tests skip unless `VED_TEST_DATABASE_URL` is set.
Schema setup goes only through `ved_db.testing`, which enables pgvector and
refuses any database without `test` in its name. `llm/stub.py` is the
deterministic provider the agent tests run against, with no model or network.
