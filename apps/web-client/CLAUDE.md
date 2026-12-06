@AGENTS.md

# Web client

Next.js 16 App Router + TypeScript PWA. Look topics up in
`../../docs/index.json` before searching.

## Rules

- **Next.js 16 differs from older versions.** Check `node_modules/next/dist/docs/`
  before writing Next code (see `AGENTS.md` above). It has been right every time.
- **`src/connector/` is the only code that talks to the backend.** It has no
  React or Next imports, so it can move into a shared package for a native
  wrapper later. Components call `connector.*`, never `fetch`.
- **Replies stream over SSE through `connector.streamMessage`**, which uses
  `fetch` because `EventSource` can't `POST`. `sse.ts` buffers events split
  across chunks. If streaming is unavailable the chat falls back to
  `sendMessage`.
- **Messages sent while a reply is busy queue in memory** and send in order.
  A conversation opened while the server is still answering polls
  `connector.conversationStatus` every 3 s and reloads when it finishes.
- **The open conversation lives in the URL as `?c=<id>`**, written with
  `history.pushState`. `useSearchParams` needs a `<Suspense>` boundary.
- **Settings has a "What Ved knows" section** (`settings/what-ved-knows.tsx`):
  who Ved thinks you are, the family list, your private notes and the shared
  family notes. It reads `connector.family()`, `connector.privateNotes()` and
  `connector.familyNotes()`; private notes always show Delete
  (`connector.deletePrivateNote`), family notes only your own
  (`connector.deleteFamilyNote`). The directory is edited in home-admin,
  never here.
- **Settings has a "Briefing" section** (`settings/briefing-controls.tsx`): a
  switch, a time picker (local time in the server's timezone), a family birthday
  alerts switch and "Send me one now". It reads and saves through
  `connector.briefingSettings`, `connector.updateBriefingSettings` and
  `connector.sendBriefingNow`; a failed save reverts the control.
- **Sensitive actions show a confirmation card** (`confirmation-card.tsx`) in
  the chat after the reply that asked for them, built from `reply.pending_actions`
  and, after a reload, from `connector.pendingActions(conversationId)`. Approve
  and Deny call `connector.decidePendingAction`, which streams the continued
  reply (events `decided`, tokens, `done`) like a normal turn. A 404, 409 or 410
  closes the card; the card shows the backend's summary of the stored call, never
  text the model wrote for it. In talk mode the notice asks the person to confirm on screen.
- **Muting Ved's voice is one saved setting** (`muted` in `ved.voice`). The talk
  overlay's speaker button and Settings → Voice both write it; talk mode and
  auto-read check it per sentence, so unmuting speaks from the next sentence.
  The speaker button on a reply is explicit and ignores it.
- **Server voices are chosen per language** (`serverVoiceName` for English,
  `serverTeluguVoice`, `serverHindiVoice`). `speechOptionsFor` turns them into
  `SpeechOptions.voices`; the player picks one by the sentence's script, and a saved
  id that `/voice/status` no longer lists falls back to the server default. Settings →
  Voice has a picker and Test button per language the server speaks, plus a Custom
  voices section (`settings/custom-voices.tsx`, shown when `status.cloning`):
  record in the browser (`sample-recording.ts`) or upload, name, consent box, create,
  test, delete. `refreshVoiceStatus` reloads the voice list after a change.
- **Assistant replies render as markdown** through `markdown-reply.tsx`. Raw
  HTML is never rendered; links open with `rel="noopener noreferrer"`.
- **Every icon is generated from `assets/ved-mark.png`** by
  `scripts/generate-icons.py`. Never hand-edit the outputs. The mark itself is
  drawn in `assets/ved-mark.svg` (render it to the 1024px PNG with sharp, then
  run the script).
- Push needs a secure context: `localhost` or real HTTPS. A `192.168.x.x`
  address is not enough.

## Commands

```bash
npm run dev          # ./ved web does this, on :3000
npm run lint
npm run build        # includes the type check
uv run --with pillow python scripts/generate-icons.py
```

There is no web test runner yet. Verify UI changes in a real browser.
