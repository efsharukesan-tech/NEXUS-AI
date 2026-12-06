def generate_reply(message: str) -> str:
    """Mock AI reply. Phase 3 will replace this with OpenAI + LangGraph."""
    words = message.lower().split()
    if any(w in words for w in ("hi", "hello", "hey")):
        return "Hello! I'm NEXUS AI. My real brain arrives in Phase 3, but I can already store our chat."
    if "task" in message.lower():
        return "You can manage your tasks on the Daily Tasks page. Soon I'll be able to create them for you."
    return f'(Mock reply) I received: "{message}". Real AI responses will be added in Phase 3.'
