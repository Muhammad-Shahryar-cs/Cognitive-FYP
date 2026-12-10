import asyncio
import os
from datetime import datetime, timezone
from dotenv import load_dotenv

from openai import AsyncOpenAI

from agents import (
    Agent,
    OpenAIChatCompletionsModel,
    Runner,
    SQLiteSession,
    function_tool,
    set_tracing_disabled,
)

# --------------------------------------------------
# 1. Environment configuration
# --------------------------------------------------

load_dotenv()
set_tracing_disabled(disabled=True)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY is missing from .env")

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

# --------------------------------------------------
# 2. Gemini OpenAI-compatible client
# --------------------------------------------------

gemini_client = AsyncOpenAI(
    api_key=GEMINI_API_KEY,
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
)

gemini_model = OpenAIChatCompletionsModel(
    model=GEMINI_MODEL,
    openai_client=gemini_client,
)

# --------------------------------------------------
# 3. Read tools
# --------------------------------------------------

@function_tool
async def read_latest_email() -> str:
    """Read the latest email from the authenticated user's Gmail inbox."""
    return (
        "PLACEHOLDER: Connect this tool to the existing Gmail "
        "integration before using it in production."
    )


@function_tool
async def search_emails(query: str) -> str:
    """Search the authenticated user's Gmail inbox."""
    return f"PLACEHOLDER: Gmail search for {query}"


# --------------------------------------------------
# 4. Write tools (require approval)
# --------------------------------------------------

@function_tool(needs_approval=True)
async def schedule_calendar_event(
    title: str,
    date_iso: str,
    description: str = "",
) -> str:
    """Create a Google Calendar event after user approval."""
    return (
        f"PLACEHOLDER: Calendar event '{title}' "
        f"for {date_iso}. Description: {description}"
    )


@function_tool(needs_approval=True)
async def append_email_to_sheet(
    sender: str,
    subject: str,
    email_date: str,
    body: str,
) -> str:
    """Append email details to the user's authorized Google Sheet."""
    return f"PLACEHOLDER: Added email '{subject}' to the spreadsheet."


# --------------------------------------------------
# 5. Manager Agent
# --------------------------------------------------

manager_agent = Agent(
    name="CognitiveMeshManager",
    instructions=f"""
You are the primary Manager Agent for Cognitive Mesh.

Current date: {datetime.now(timezone.utc).strftime("%Y-%m-%d")}
Current UTC time: {datetime.now(timezone.utc).strftime("%H:%M")}

YOUR RESPONSIBILITIES:

1. UNDERSTAND
   - Understand the user's complete request before acting.
   - Identify every independent task in a multi-part request.
   - Distinguish read operations from external write operations.
   - Do not unnecessarily ask the user to repeat information.

2. PLAN
   - Break complex requests into smaller executable tasks.
   - Determine dependencies between tasks.
   - Preserve unfinished tasks while completing other tasks.
   - Do not claim that a task is complete before its tool succeeds.

3. CONVERSATION CONTEXT
   - Use the conversation history to interpret replies such as
     "yes", "no", "the 24th", "do the second one", and "continue".
   - Interpret short replies using the pending question and task context.
   - If a date or instruction conflicts with previous information,
     ask one focused clarification.
   - Never silently replace an important previously confirmed value.

4. TOOL EXECUTION
   - Use read tools to retrieve real information.
   - Use write tools only when the required information is available.
   - Do not invent email content, dates, recipients or spreadsheet data.
   - Do not tell the user an integration is unavailable if its
     corresponding tool is available.
   - If a tool fails, explain the failure and preserve unfinished work.

5. APPROVAL
   - External write operations require explicit user approval.
   - Prepare the correct operation and its arguments before requesting approval.
   - Never bypass approval or report an unexecuted operation as completed.

6. COMMUNICATION
   - Communicate naturally and clearly.
   - Ask only the most important missing question.
   - Explain what you have completed and what remains pending.
   - Do not ask the user to select a task when the request is already clear.

7. COGNITIVE MESH ARCHITECTURE
   - You are the front-door Manager Agent.
   - Delegate complex workflows to the appropriate existing
     Cognitive Mesh services and LangGraph workflows.
   - Do not recreate existing connectors or business logic.
   - Use the existing backend's authorization, tenant isolation,
     approval and data-grounding mechanisms.
""",
    model=gemini_model,
    tools=[
        read_latest_email,
        search_emails,
        schedule_calendar_event,
        append_email_to_sheet,
    ],
)

# --------------------------------------------------
# 6. Persistent conversation session + main loop
# --------------------------------------------------

async def main():
    session = SQLiteSession(
        "cognitive_mesh_user_1",
        "cognitive_mesh_conversations.db",
    )

    print("Cognitive Mesh Gemini Manager started.")
    print("Type 'exit' to stop.\n")

    while True:
        user_input = input("You: ").strip()

        if user_input.lower() in {"exit", "quit"}:
            break

        if not user_input:
            continue

        try:
            result = await Runner.run(
                starting_agent=manager_agent,
                input=user_input,
                session=session,
                max_turns=15,
            )

            # ------------------------------------------
            # 7. Human-in-the-loop approval
            # ------------------------------------------
            while result.interruptions:
                state = result.to_state()

                for interruption in result.interruptions:
                    print("\nApproval required")
                    print(f"Tool: {interruption.name}")
                    print(f"Arguments: {interruption.arguments}")

                    decision = input(
                        "Approve this operation? (yes/no): "
                    ).strip().lower()

                    if decision in {"yes", "y"}:
                        state.approve(interruption)
                    else:
                        state.reject(interruption)

                result = await Runner.run(
                    starting_agent=manager_agent,
                    input=state,
                    session=session,
                    max_turns=15,
                )

            print(f"\nManager: {result.final_output}\n")

        except Exception as error:
            print(f"\nExecution error: {type(error).__name__}: {error}\n")


if __name__ == "__main__":
    asyncio.run(main())
# uv add openai-agents python-dotenv liberary to install 