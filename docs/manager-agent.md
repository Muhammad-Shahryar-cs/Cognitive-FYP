# Manager agent (OpenAI Agents SDK): design, status and Phase 3 plan

Written 2026-12-06 for whoever continues this work. Branch `restructure/logic`; nothing is
committed yet.

## Agent team (2026-12-10, branch `feature/agent-team`)

The single Manager with 23 tools is now a **team** built with Agents SDK handoffs. Each agent
owns one job; the Manager is still the first door for every message.

```
user message ─► Manager ──hand_to_*──► specialist ──hand_to_*──► specialist ... ─► reply_to_user
                (understands intent,     Inbox · Calendar · Sheets · CRM · Notion ·
                 answers small talk,     Writer · Publisher
                 asks one question
                 only when unclear)
```

- **Manager** (`recall_memory`, `remember_fact`): reads the message with the recent chat, the
  open tasks, the saved drafts and who replied last, works out the intent and every task in
  it, then answers itself or hands the FIRST step to a specialist with a brief
  (`intent`, `your_part`, `then`).
- **Specialists** own their app's read and propose tools (`tools/__init__.py: TEAM_TOOLS`).
  Each can hand to every other specialist, so "add my latest email to my sheet and mark the
  24th off" runs Manager → Inbox → Calendar → Sheets. A tool call and a handoff can share one
  model step, which keeps the call count low.
- **Writer** writes post text and saves it with `save_draft`; **Publisher** proposes posts.
  "Write a post and put it on Facebook" runs Manager → Writer → Publisher in one message.
- Every agent receives the whole conversation (`nest_handoff_history=False`) and its brief
  in its instructions. One context is shared, so reads, provenance and the plan carry across
  handoffs, and everything proposed is still **one** approval card.
- Loop guard: the same agent can receive a turn at most twice (`MAX_VISITS`); a turn has at
  most `MANAGER_MAX_TURNS` (default 10) model calls across the team.
- Chat state (`chat_memories.manager_state`) now also keeps the last 3 drafts and the last
  agent, so "yes, post it" or "make it shorter" in the next message works.
- The task card shows the route, for example "Manager → Writer → Publisher"
  (`resolved_route.team`, `answered_by`).

**Rule change (user request, 2026-12-10):** published post text may now be the user's own
words **or a draft the Writer saved** (`POST_SOURCES`). Read content (emails, pages) still
can't be published, the Publisher can't alter a draft, and the card marks Writer text as
"written by the Writer agent; review it before approving". Recipients stay strict.

Tests: `logic/tests/test_manager_team.py`; the older manager tests now script the handoffs.

## What it is

With `MANAGER_ENGINE=agents`, every chat message goes first to one Agents SDK agent on Gemini.
Gemini is reached through its OpenAI-compatible endpoint, with failover across the API keys.
The agent reads with tools, plans every task in the message, and proposes changes. It ends
each turn by calling `reply_to_user`. All the changes proposed in one message become **one**
signed workflow run, shown as one plan card. If the Manager fails, the legacy router handles
the message.

Code lives in `logic/src/cognitive_mesh/manager/`:

| File | Role |
|---|---|
| `model.py` | `FailoverModel`: Gemini over the OpenAI-compatible endpoint, sharing the existing `KeyPool` |
| `context.py` | `ManagerContext`, passed to every tool: tenant, gateway, provenance, plan, reads, reply |
| `provenance.py` | Where each value came from: `user`, `read` or `memory`. `STRICT_SOURCES` = user + memory |
| `plan.py` | `PlanDraft.add()` checks each step with the app's ActionSpec; `to_workflow_plan()` puts all steps behind gate 0 |
| `state.py` | `OpenTask` list per chat, stored in `chat_memories.manager_state` |
| `history.py` | The last 12 messages from both sides, plus the briefing |
| `tools/read.py` | Gmail, Calendar, Sheets, CRM, Notion and memory reads |
| `tools/propose.py` | Calendar event, sheet rows, new spreadsheet (Phase 2) |
| `tools/reply.py` | `reply_to_user`, which ends the turn (`StopAtTools`) |
| `agent.py` | Instructions and Agent; tool schemas inlined (no `$ref`) for Gemini |
| `service.py` | One turn; raises `ManagerUnavailableError`, which triggers the legacy fallback |
| `front_door.py` | Graph entry: replay, cancel word, turn, plan submission |
| `runs.py` | `submit()` creates the signed run; `sync()` moves the task with its run and posts the result once |

## Rules the user decided (2026-12-06)

- The AI decides what to call. The keyword router is only the outage fallback.
- A value read in the same turn (for example an email's sender) may fill another app's write.
  The approval card shows the exact values.
- **Strict fields:** recipients, and anything published (LinkedIn, Facebook, Instagram), must
  come from the user's own words or saved memory. Read content can never fill them.
- One plan card per message, approved or rejected as a whole.
- Gemini budget: about 20 requests per key. Never test live without the user's go-ahead.

## Status

- Phases 0–3 are done. A live "hello" check against Gemini passed. The Manager has 23 tools,
  covering Calendar, Sheets, Gmail, CRM, Notion, Facebook, Instagram, LinkedIn and memory.
- Phase 3 tests: `logic/tests/test_manager_apps.py` (10 tests, scripted model).
- Migrations: `a51c0e7d2f93` (manager_state), `c3f8a9d1e7b2` (workflow_runs.task_id and
  reported_at).
- Frontend: `visual/src/components/command/plan-card.tsx`, shown for runs awaiting approval.

## Phase 3 (done): every app as a propose tool

Each tool reuses the app's existing service and payload builders. It checks provenance, adds
to `ctx.plan`, and returns "Prepared for approval..." or "Not prepared: <reason>". It never
executes anything.

| Tool | Service reused | Provenance |
|---|---|---|
| `propose_email(to, cc, subject, body)` | `gmail.build_send_payload`, mailbox via `email_actions.mailbox` | to/cc: STRICT. Subject and body may be written by the Manager (shown on the card) |
| `propose_forward_email(email_id, to, note)` | `gmail.build_forward_payload` | email_id: only an id returned by `read_emails` in this turn. to: STRICT |
| `propose_trash_email(email_id)` | `gmail.build_trash_payload` | email_id from this turn's reads |
| `propose_crm_contact(crm, action, email, fields...)` | `crm_actions.prepare_change` (create/update) | values: any source |
| `propose_crm_note(crm, contact_email, note)` | `crm_actions.prepare_change` (note) | contact_email: any source |
| `propose_notion_page(parent, title, body)` | `notion_actions.prepare_change` (create) | body may be written by the Manager |
| `propose_notion_append(page, body)` | `notion_actions.prepare_change` (append) | same |
| `propose_social_post(platform, text, image_url)` | `social_actions.prepare_post` | text and image_url: the user's own words only |
| `propose_linkedin_post(text)` | `linkedin.build_post_payload` + profile read | text: the user's own words only |
| `start_linkedin_writer(topic, research)` | a child task routed to the legacy content pipeline (research, write, review, approval card) | topic from the user |
| `remember_fact(fact)` | `LongTermMemory.remember_fact` (internal; the legacy path also saves without a card) | the current message must say "remember", and the fact must be in it |

Graph rule: a task that already has a legacy `resolved_route` (for example a child task from
`start_linkedin_writer`) skips the Manager and runs the legacy path.

Tests: one scripted-model test per tool, plus strict-field refusals, for example a recipient
taken from an email or published text the user didn't write.
