"""Per-chat adapter capabilities for transports with mixed delivery modalities."""


def supports_chat_updates(adapter, chat_id: str, capability: str) -> bool:
    """Honor an adapter's existing opt-out without changing legacy adapters."""
    check = getattr(adapter, capability, None)
    return bool(check(chat_id)) if callable(check) else True
