# ved-db

The only place database tables are defined. The backend and every MCP server
import these models through `[tool.uv.sources]` (path, editable).

## Rules

- **Never redeclare a model in a service.** Add it here.
- **A new model must also be re-exported** from `src/ved_db/__init__.py` and
  from `apps/backend/src/ved_backend/models.py`, or Alembic autogenerate writes
  an empty migration. The migration itself lives in `apps/backend/migrations/`.
- **`users` owns people, reminders, push_subscriptions, conversations and
  documents** through a non-null indexed `user_id`. Messages and chunks inherit
  through their parent; never add `user_id` to them. Names and file hashes are
  unique per user, not globally. Tests add users with `ved_db.testing.add_user`.
- **`private_notes` is owned per user** (`owner_column`, cascade on delete); no one
  reads another person's rows.
- **`custom_voices` is owned per user** (`owner_column`, cascade on delete) and
  unique on `(user_id, name)`. It holds the name, gender, sample length and
  `consented_at`; the sample and its embedding live on the ved-voice volume, keyed
  by this row's id. Deleting a user cascades the row but not the files.
- **`briefing_settings` is keyed by `user_id`** (one row per person, cascade on
  delete; no row means the defaults) and `family_birthday_alerts` is owned per
  user and unique on `(user_id, family_person_id, year)`, which is what makes a
  birthday push once-a-year.
- **`pending_actions` is owned per user** (`owner_column`, cascade) and links to a
  conversation (nullable until the turn is saved, cascade on delete). It holds the
  tool name, the arguments exactly as the model sent them, a human summary, a
  `status` check (pending, approved, denied, expired), the stored `result`,
  `expires_at` and `decided_at`.
- **`family_notes` is the shared exception to per-user ownership.** Its
  `author_user_id` is nullable (`ON DELETE SET NULL`) and is not an owner
  column; every user may read every note.
- **Conversation messages order by `sequence`**, a database sequence, never by
  `created_at`.
- **Vectors are `vector(768)`** to match `nomic-embed-text` and
  `VED_EMBEDDING_DIMENSIONS`. Changing the model means a migration and a
  re-embed.
- **`testing.py` is the only database test fixture.** It creates required
  extensions before `create_all` and refuses a database without `test` in its
  name. Every suite uses it; never hand-copy schema setup into a suite.
