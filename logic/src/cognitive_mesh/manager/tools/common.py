"""Shared wording for propose tools, so the model always gets the same clear signals."""


def queued(step_key: str, summary: str) -> str:
    return (
        f"Prepared for approval as step {step_key}: {summary}. Nothing has changed yet. It runs "
        "only after the user approves the plan card."
    )


def not_prepared(reason: str) -> str:
    return f"Not prepared: {reason}"


def not_connected(app: str) -> str:
    return f"{app} is not connected. The user can connect it on the Connectors page."
