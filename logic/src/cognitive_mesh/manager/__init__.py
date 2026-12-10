"""The Manager agent: the first door for chat messages, built on the OpenAI Agents SDK.

    model.py        Gemini through its OpenAI-compatible endpoint, with API-key failover
    context.py      what one Manager turn may see and use (tenant, gateway, provenance, plan)
    provenance.py   where every value came from: the user's words, a read, or saved memory
    plan.py         proposed external changes, collected for ONE approval (Phase 2 fills it)
    state.py        open tasks that outlive one message, stored per chat
    tools/          read tools (run now, change nothing) and the reply tool that ends a turn
    agent.py        the Agent definition and its instructions
    service.py      one Manager turn for one task: context in, ManagerOutcome out
    front_door.py   the graph's entry point, with the legacy router as outage fallback

The model chooses what to call. Code owns every safety rule: which tools exist, tenant
isolation, provenance checks and human approval of every external change.
"""
