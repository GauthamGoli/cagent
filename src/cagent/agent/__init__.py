"""The CA agent: a conversation with Claude over the deterministic tax engine.

Claude talks to the client, reads their documents and decides what to ask next. Every number it
quotes comes from the engine through a tool; it never does tax arithmetic itself.
"""
