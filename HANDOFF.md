# Handoff: Manager agent as the first door for every command

Written 2026-12-06 for the next agent session or developer working on Cognitive Mesh.
Read this first, then [docs/agent-workflow.mmd](docs/agent-workflow.mmd) for the whole flow.

## Objective

The user's request, quoted exactly:

> TASK: Make the Manager LLM the first door for every user command. Remove the keyword router
> (route_command) as the primary path, fix the Manager schemas, and keep every safety guarantee.

## Current state

- **Done and passing offline.** Every chat message now goes to the Manager agent (Gemini) first.
  The keyword router `route_command` runs only when the Manager is unavailable (quota, timeout
  or error). All 702 backend tests pass with fake models, and `ruff check` is clean.
- **Committed by the user on a local branch.** The work is in commit `560082f` on branch
  `last/before-restructure`. That branch is **not pushed** and **not merged into `main`**.
  `main` and `origin/main` are still at `bf6f900`.
- **Not tested against real Gemini.** No live Manager call has been made with the new schema
  and prompt (see "Checked and not checked").

## How a message is routed now

Entry point: `resolve()` in [logic/src/cognitive_mesh/services/conversation.py](logic/src/cognitive_mesh/services/conversation.py).

1. If the task already has a saved route, reuse it, so retries stay exact.
2. If the message is a cancel word ("cancel", "stop", "never mind", ...) while a command is
   waiting for an answer, drop that command in code. No model call is made.
3. Otherwise ask the Manager. It receives the message, the chat's active sheet or event, the
   pending command (with the question the user was asked) and the last 3 user messages.
4. Code turns the decision into a route in
   [logic/src/cognitive_mesh/workflows/manager_routing.py](logic/src/cognitive_mesh/workflows/manager_routing.py)
   (`route_from_decision`):
   - If the target app's own parser reads the message as the same action, its exact reading is
     used.
   - Otherwise the route is built from the Manager's fields, keeping only values that appear in
     the user's message.
   - `continue` fills the pending command from the reply. `clarify` asks one question.
5. If the Manager failed, `_offline_resolution()` uses `route_command`, the same rules as before.

## Decisions and why

- **Code reads the details, the model only chooses.** The Manager picks the specialist and
  action. Post text, recipients, guests, times, cells and page content are read from the user's
  words by code, so the model cannot supply what gets published or who receives it.
- **The cancel word skips the Manager.** Stopping a pending command should never depend on a
  model being up. This is the only message type that bypasses the Manager.
- **The Manager overrules the rules.** If the Manager says "unsupported", the keyword router is
  not consulted. The rules are a fallback for outages only. The user has not yet been asked
  whether they want a fallback on "unsupported" too; it would be a small change.
- **Flat schema, not a union per specialist.** `ManagerDecision` stays one flat model because
  Gemini structured output already works with it. Instead, every action name is unique to one
  target (for example `calendar_create`, `sheet_create`), and `ManagerDecision.fits()` rejects
  any pairing that does not match `MANAGER_ACTIONS`.
- **The intent classifier now runs only offline.** When the Manager routes a LinkedIn
  `write_post`, the separate `IntentAnalyst` call is skipped. It still runs for the offline
  `model` route.

## Changed (commit `560082f`)

- [logic/src/cognitive_mesh/agents/schemas.py](logic/src/cognitive_mesh/agents/schemas.py):
  `ManagerDecision` gains the targets `facebook`, `instagram`, `notion`, `memory` and
  `continue`, plus the actions `post_exact_text`, `send_email`, `social_*`, `notion_*` and
  `memory_*`. Calendar actions are renamed to `calendar_*`. Adds the Notion fields `page`,
  `page_title` and `page_text`, the `MANAGER_ACTIONS` map and `fits()`.
- [logic/src/cognitive_mesh/agents/prompts.py](logic/src/cognitive_mesh/agents/prompts.py):
  the `MANAGER` prompt lists every specialist and explains `continue`.
- [logic/src/cognitive_mesh/workflows/manager_routing.py](logic/src/cognitive_mesh/workflows/manager_routing.py):
  routes for every specialist, the parser-first rule (`_parsed_route`) and exact-slice grounding
  (`_exact`).
- [logic/src/cognitive_mesh/services/conversation.py](logic/src/cognitive_mesh/services/conversation.py):
  `resolve()` reordered as above, plus `_pending_note`, `_offline_resolution` and
  `_manager_resolution`. The unused `_same_command` helper was removed.
- [logic/src/cognitive_mesh/workflows/command_router.py](logic/src/cognitive_mesh/workflows/command_router.py):
  the docstring now describes it as the offline fallback, and `_verbatim` is renamed to the
  public `verbatim_post`.
- [logic/tests/fakes_ai.py](logic/tests/fakes_ai.py): the fake Manager now answers like a
  correct Manager (`oracle_decision`), instead of always saying "unsupported".
- [logic/tests/test_manager_routing.py](logic/tests/test_manager_routing.py): new tests for the
  points listed under "Checked". Other test files changed only the old `manager_calls == []`
  assertions, which now expect exactly one Manager call.
- [docs/agent-workflow.mmd](docs/agent-workflow.mmd): the routing section of the diagram.

The same commit also contains files the user added: `currentcommand.txt`,
`workinginstruction,txt` and two copies of `FYP2_Progress_Report.pdf`. Earlier sessions kept
the two `.txt` files out of git on purpose. Ask the user before pushing them.

## Checked and not checked

Checked, offline with fake models:
- Full suite: `cd logic && .venv/Scripts/python.exe -m pytest -q` reported 702 passed.
- `cd logic && .venv/Scripts/ruff.exe check src tests` reported no problems.
- Tests cover these points:
  - Every command reaches the Manager first, and the route is recorded as `routed_by: manager`.
  - The Manager's "unsupported" is not overridden by the rules.
  - A cancel word skips the Manager.
  - `continue` fills the pending command, and a new command replaces the pending one.
  - Offline fallback works on Manager error and on timeout.
  - Invalid target and action pairs are rejected.
  - The schema has no field for post text or recipients.
  - LinkedIn, Facebook and Instagram text comes only from the user's message.
  - Memory is saved only after an explicit "remember".
  - Notion values must appear in the message, and the stored text keeps the user's wording.

Not checked:
- **Real Gemini with the new schema and prompt.** Nobody has confirmed that Gemini accepts the
  larger `ManagerDecision` JSON schema, or that it chooses `continue` correctly.
- **Gemini budget impact.** Clear commands used to cost no model call; now every command costs
  one Manager call (20-second timeout). Real latency and quota use are unmeasured.
- **Frontend.** No change was needed, and no page was checked after this work.
- **`ruff format`.** It was not run; the repo is not fully formatted and was left as it was.

## Next step

Ask the user to run **one** live command in the Command Center. Do not run it yourself, because
of the Gemini budget rule below. A good test:

> pls put my project deadline on the calender 24 november

Then check that the task's `route.selected` event shows `routed_by: manager` and that a
calendar approval card appears. If the Manager call fails, read the backend log warning
"Manager routing unavailable" for the real error.

After that, **stop and ask the user** what comes next. Do not push, merge or start the
restructure on your own.

## Open questions for the user

- What is the plan for `restructure/logic`? The branch exists at `bf6f900` with no commits of
  its own, and the name `last/before-restructure` suggests a restructure is planned. Nothing in
  the repo says what it is.
- Should `last/before-restructure` be merged into `main` and pushed after the live test?
- Should the rules also step in when the Manager answers "unsupported"?
- [currentcommand.txt](currentcommand.txt) describes a larger goal: a Composio Connector Hub, the
  AI employee hierarchy, and an approval workflow for every app. Is that the next phase?

## Rules from the user (earlier sessions)

These are summarised from saved notes, not quoted:
- **Gemini budget.** There are only about 20 Gemini requests per account. Never make live Gemini
  calls to verify work. Use offline tests with fakes, then ask the user to run one command.
- **Git.** Commit or push only when asked. Work on a branch, and merge to `main` only after the
  live test works.
- **Permissions.** Keep OAuth permissions minimal. For HubSpot, never fall back to the broad
  37-scope config.
- **Approvals.** Every external change needs the user's explicit approval before it runs.

## Do not touch

- Branch `feature/cloudflare-image-worker` (`a7c9dd0`, local only, untested). Keep it separate
  until the user's live test of the Cloudflare image Worker.
- `logic/.env` and `.claude/settings.local.json`. They hold secrets; never print, copy or
  commit them.
- The safety layer in `manager_routing.py` (grounding, `fits()`, exact-text readers). Changing
  it weakens guarantees the user asked to keep.

## Environment

- Repository: `d:\Cognitive` on Windows 11. Backend in `logic/` (Python 3.12, FastAPI,
  LangGraph, uv). Frontend in `visual/` (Next.js).
- Branch `last/before-restructure`, commit `560082f`. `origin/main` is at `bf6f900`.
- Run the backend with `uv --directory logic run uvicorn cognitive_mesh.main:app --port 8000 --reload`.
  Run the frontend with `npm --prefix visual run dev` (port 3000). Both are in
  [.claude/launch.json](.claude/launch.json).
- The settings to fill in are listed in [logic/.env.example](logic/.env.example): Clerk,
  Composio, approval signing key, Google API keys with failover keys, model and search provider.
- Background: [docs/agent-platform-implementation-plan.md](docs/agent-platform-implementation-plan.md)
  (overall plan), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/RULES.md](docs/RULES.md).
