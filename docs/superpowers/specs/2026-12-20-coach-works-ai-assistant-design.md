# Coach Works AI Assistant — Design

Date: 2026-12-20 · Project 3 of 3 (1 = v2 desk, done; 2 = worker/supervisor PWA, later)

## Intent

Unicorn Coach Works' office staff and supervisors have little computer skill. They should be
able to ask, in Malayalam or English, "where is this job?", "how many vehicles did we deliver
this month?", "make an estimate for a Tata Ace food truck with a dosa tawa", or show a photo of a
filled QC checklist, and get an answer or a ready draft without hunting through ERPNext lists
and filters.

Frappe 16's built-in assistant (Flow) is generic. This assistant must understand our own
doctypes (Coach Job, Build Estimate, Build Template, Work Stage, Customer Vehicle, the QC
templates) and the shop's real pain points: late jobs, a crowded paint shed, money not yet
collected, QC failures. That is why it is our own build and not a Flow agent (owner's decision,
2026-12-20).

The UX is the mockup in `assets/2026-12-20-ai-assistant-mockup.html` (open it in a browser). It is a guide to layout and behaviour; the panel itself uses the normal Frappe look.

## Goals

- A "Coach Works Assistant" panel on the right of every Desk page, opened with an **Ask AI**
  button in the page header or **Ctrl+J**. The open record shows as a context chip ("Looking
  at: CJ-2026-00012").
- Answers in the language the question was asked in (Malayalam or English).
- Answers come from live data, read **as the logged-in user** (Frappe permissions apply), with
  links to the records behind them.
- **The AI never saves anything by itself.** Anything that would create or change a record is
  shown as a draft card with a **Create / Apply** button; only that click writes, through a
  normal permission-checked endpoint.
- Providers configurable by the site: **OpenAI (GPT)** and **DeepSeek** keys now. Every provider
  has a base URL, so the TBO gateway (api.teambackoffice.com) can be added later as one more
  provider, with no code change expected.
- When the assistant is enabled, **Frappe's Flow assistant is switched off** (no Flow icon, no
  Ctrl+I panel, no "Choose a provider" screen). Disabling ours brings Flow back.

## Non-goals (this project)

- The api.teambackoffice.com gateway itself (only the base-URL shape that allows it later).
- Use by labourers (they have no desk; that is project 2, the PWA).
- Autonomous or scheduled actions, emails or WhatsApp sent by the AI.
- Anything that submits, cancels or deletes documents.
- Building on Flow, or other TBO sites (see "Approaches").

## Anti-goals (a failure even if it "works")

- A number or date in an answer that is not in the data the tools returned.
- Showing data the user cannot open in Desk (e.g. cost or margin to a role without access).
- A write without the user's click.
- An API key reaching the browser, a log or an error message.
- A broken migrate or desk when no provider is configured or the provider is down: the panel
  says so plainly and the rest of the desk works.

## Constraints

- Frappe 16 / ERPNext 16 (demo: frappe 16.67.1, erpnext 16.64.0, india_compliance 16.12.0, hrms 16.61.0).
- Lives in the `coach_works` app, in its own package `coach_works/assistant/`, with no imports from
  the rest of coach_works except through the "Coach Works skills" module, so it can later become
  its own app.
- No AI SDK dependency: HTTP via `requests`, as tbo_smart does.
- Repo rules: no AI-tool references in commits, PRs or files; Frappe semgrep, ruff, prettier and
  eslint must pass; Server CI tests must pass.

## Approaches considered

1. **Build on Frappe Flow.** A Coach Works agent and tools inside Flow, with Flow's default
   assistant hidden. Least work, but the panel and its behaviour are Frappe's, and the owner
   wants full control over how it understands our doctypes and pain points. **Not chosen.**
2. **Our own panel, our own provider layer, Flow switched off.** **Chosen by the owner.**
   This is several times more work: the chat UI, history, attachments and confirm flow are all
   ours to write.
3. **A separate app for every TBO site.** Deferred. The `assistant/` package boundary keeps
   this open. *(Builder's call: build inside coach_works now; the owner can still choose
   otherwise.)*

## Design

### What the user sees

```
┌ Coach Job CJ-2026-00012 ───────────── [Ask AI ⌃J] ┐┌ Coach Works Assistant      ✕ ┐
│ … the normal form …                                ││ Looking at: CJ-2026-00012    │
│                                                    ││ ┌ ഈ ജോബ് എവിടെ എത്തി?      ┐ │
│                                                    ││ └ In Work: Fabrication done…┘ │
│                                                    ││   [Open Job Card]            │
│                                                    ││ ┌ Draft · Build Estimate ───┐ │
│                                                    ││ │ … lines, total incl. GST  │ │
│                                                    ││ │ [Create draft] [Change]   │ │
│                                                    ││ └───────────────────────────┘ │
│                                                    ││ Try: Late jobs · This month   │
│                                                    ││ [📎] [ type or ask …   ] [➤] │
└────────────────────────────────────────────────────┘└──────────────────────────────┘
  AI ഒന്നും സ്വയം save ചെയ്യില്ല — ഓരോ മാറ്റവും നിങ്ങൾ confirm ചെയ്യണം.
```

- The panel keeps the conversation while the user moves between pages. The context chip follows
  the current route and can be removed.
- Suggested chips: on a Coach Job, "Where is this job?" and "What is left?"; on the Dashboard,
  "Late jobs" and "This month's deliveries"; on a Lead, "Make an estimate".
- Answers can carry: plain text, small tables, record links, action buttons (open a list with
  filters, open a record) and draft cards.
- History: the user's last conversations are listed and can be reopened. *(Builder's call: keep
  30 days.)*

### Phases

1. **Ask** (first release): panel, settings, providers with failover, usage log, Flow off,
   read tools (below), Malayalam/English, number guard.
2. **Draft**: draft cards with confirm. Build Estimate from a Lead or a Coach Job (template +
   equipment items), and "remind the supervisor" (a ToDo assigned to the job's supervisor).
3. **See and hear**: QC checklist photo → readings, shown as a draft for the Quality Inspection
   (needs a model that reads images); mic input (browser speech-to-text, Malayalam).

Each phase ships as its own PR and is usable on its own.

### Server

- `assistant/providers.py`: OpenAI-compatible chat completions with **tool calling**. One
  provider is primary with an optional fallback; failover, 30-minute pause and usage logging are
  modelled on `tbo_smart/ai.py`, and that code is adapted rather than reinvented. DeepSeek is
  spoken through the same OpenAI-compatible client. *(Builder to verify: DeepSeek's tool calling
  and the chosen model's image input, before phase 3.)*
- `assistant/agent.py`: the loop. System prompt (role, shop context, language rule, "never write;
  propose"), the conversation, the context record, then tool calls until an answer or an
  iteration cap. *(Builder's call: max 6 tool rounds and a token budget per question.)*
- **Tools always run as the user**: `frappe.get_list`, `frappe.get_doc` plus `has_permission`;
  never `ignore_permissions`.
  - Generic and metadata-driven, so new or custom doctypes work without new code:
    `describe_doctype`, `find_records` (filters, fields, sort, limit), `get_record`,
    `count_by` (group and count or sum).
  - Coach Works skills (`assistant/skills/coach_works.py`): job status with steps and the paint
    shed queue, late jobs, deliveries in a period, balance to collect, job profitability, a
    template's price with GST. These reuse the existing `coach_works.api` and services, so
    answers match the Dashboard.
  - Draft tools (phase 2 and later) **only return a proposal**: doctype, values, a preview and a
    one-time token. Nothing is written.
- `assistant/api.py`: whitelisted `ask(conversation, message, context, attachments)`,
  `apply_draft(token)` (re-validates as the user, then inserts or updates as a **draft** doc),
  `conversations()`, `conversation(name)`. `ask` runs in a background job and streams progress
  over realtime, so a slow provider never hangs a web worker. *(Builder's call.)*
- **Number guard**: before showing an answer, any number or date not present in the tool results
  or the question is removed and flagged, as in tbo_smart.
- **Field privacy**: tool results drop any field the user cannot read (permlevel) before they
  reach the model.

### Data

- **Coach Works AI Settings** (Single):
  - Enabled.
  - Primary provider and fallback provider.
  - Per provider: name, kind (OpenAI-compatible), base URL, chat model, image model (optional),
    API key (Password).
  - Price per 1M input/output tokens.
  - Daily questions per user; roles allowed (default: Coach Manager, Coach Office, Coach
    Supervisor).
  - "Test connection" button.
- **AI Conversation**: owner, title, context doctype/name, last used; child **AI Message**: role,
  content, tool calls (JSON), draft (JSON), tokens.
- **AI Usage Log**: user, provider, model, tokens in/out, estimated cost, outcome, duration. Keys
  never stored here.

### Switching Flow off

- When Enabled is saved on:
  - Flow's launcher is not added for users who cannot read **Flow Session**
    (`frappe/flow/launcher.py`), and the sidebar and dock show Flow only when
    `frappe.flow.can_offer()` is true.
  - So the setting removes read on Flow Session for every role except Administrator, through
    Custom DocPerm, and remembers what it changed.
  - A small boot flag also makes `frappe.flow.can_offer` return false and hides the Flow
    workspace, which covers Administrator.
- When Enabled is saved off: the remembered permissions are restored.
- *(Builder to verify on Frappe 16.67 that no other path still opens Flow.)*

### Errors and empty states

- **No provider configured:** "AI is not set up yet. Ask your administrator." System Manager gets
  a link to the settings.
- **Provider down, or daily limit reached:** a plain sentence. The question is kept so it can be
  retried.
- **A tool fails:** the assistant says what it could not read. It never makes up a value.

## Calls made after the builder check

- **The first plan covers phase 1 only.** The message and draft schema (AI Message `draft` JSON,
  `apply_draft`) is designed once, now. The attach button and draft cards stay hidden until their
  phase ships.
- **Number guard:** all arithmetic happens in tools. Totals, counts and percentages are returned
  ready-made, already formatted the Indian way (1,20,000). Before comparing, the guard normalises
  Indian grouping, Malayalam digits and dates. If an answer still carries an unknown number, the
  model is asked once more, with the reason. If the second try also fails, the answer is shown
  with the number replaced by "—" and a small note.
- **Background job plus realtime:** TBO Cloud sites run workers and socketio. The job runs with
  `frappe.set_user(<asker>)`, so permissions apply. No synchronous fallback.
- **Roles:** Coach Manager, Coach Office and Coach Supervisor exist (from v2). System Manager is
  in the default allowed roles. Anyone else sees no Ask AI button.
- **History:** stored are the user's messages, the final answers with their links, draft
  proposals and the names of the tools called. Raw tool results are not stored. Conversations are
  kept 30 days.
- **Phase 2, an item that is not in the Item master:** the draft card shows the line as "not
  found — pick an item" and Create stays disabled until it is resolved. The AI never proposes a
  new Item.

## Left to the builder

File layout inside `assistant/`, prompt wording, the panel's CSS within the normal Frappe look,
test structure, realtime event names, and how the draft token is stored (cache with expiry).

## Decisions on the owner's open questions (2026-12-20, owner said "proceed")

- **Flow is off for everyone on the site** while the assistant is enabled, as the owner asked
  ("hide ERPNext's default Flow when our AI assistant is enabled").
  - The Custom DocPerm change and the JS override of `frappe.flow.can_offer` (loaded after
    `flow.js`) both apply.
  - For Administrator, an `after_request` hook also removes the launcher script that
    `launcher.py` adds, because permission checks always pass for Administrator.
- **Coach Supervisor gets no money in answers** (balance, margin, cost, prices).
  - The Coach Works skills check the role explicitly. The generic tools drop Currency fields for
    users whose only Coach role is Coach Supervisor.
  - This can be relaxed once the "hide cost fields from Supervisor" decision is made.
- **Still open, but it does not block building:** which provider and model are primary on the
  demo, and who supplies the keys.
