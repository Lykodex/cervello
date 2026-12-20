"""Client adapters (layer 5; ``clients.adapters``).

An adapter turns one client's hook input into a normalised
``events.Event`` (recognising a sub-agent and a start without user input)
and the engine's ``events.Result`` into the answer the client expects. The
client's *data* (event names, fields, limits, registry) is in
``clients.spec``; only the code that handles it lives here.

:data:`ADAPTERS` maps a client id to its module, imported only when a hook
of that client runs. ``hook`` is the command the client
calls (one entry for every event).
"""

from __future__ import annotations

ADAPTERS = {
    "claude-code": "engine.clients.adapters.claude_code",
    "antigravity": "engine.clients.adapters.antigravity",
    "codex": "engine.clients.adapters.codex",  # tried live (2026-12-17)
}
