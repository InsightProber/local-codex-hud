"""A Codex statusline provider using newline-delimited MCP over stdio.

Adapted from the OpenAI Codex statusline example under Apache-2.0.
The local implementation adds thread metrics, agent rows and isolated imports.
See LICENSE-OpenAI and README.md for the upstream source.
"""

import json
import os
import sys
from pathlib import Path

# With isolated Python only this trusted source folder is added to the search path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agents import AgentTracker
from metrics import TurnTracker
from panel import render
from sessions import SessionLinks
from storage import session_branch

URI = "ui://local-hud/footer"
TOOL = {
    "name": "render_hud",
    "title": "Local Codex HUD",
    "description": "Display the local Codex footer. This tool returns only its display resource URI.",
    "inputSchema": {"type": "object", "properties": {}},
    "_meta": {"openai/ui": {"entrypoints": [{"type": "statusline", "resourceUri": URI}]}},
}


HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()
TURNS = TurnTracker(HOME)
AGENTS = AgentTracker(HOME)
LINKS = SessionLinks()


def footer(state):
    """Do not resolve unrelated sessions or expose data from the prior thread."""
    thread = state.get("thread") or {}
    thread_id = thread.get("id")
    if not isinstance(thread_id, str) or not thread_id:
        LINKS.clear()
        return render(state, {}, [])
    try:
        turn = TURNS.snapshot(thread_id)
        agents = AGENTS.snapshot(thread_id)
        LINKS.attach(thread_id, agents)
        branch = session_branch(HOME, thread_id)
        return render(state, turn, agents, branch)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        # Keep Codex usable across schema changes. Never print private data.
        LINKS.clear()
        return render(state, {}, [])


def respond(method, params):
    if method == "initialize":
        return {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": "local-hud", "version": "1.1.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        if params.get("name") != TOOL["name"]:
            raise ValueError("Unknown tool name")
        return {"content": [{"type": "text", "text": f"The statusline resource is {URI}."}]}
    if method == "resources/list":
        return {"resources": [{"name": "footer", "uri": URI, "mimeType": "application/json"}]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if params.get("uri") != URI:
            raise ValueError("Unknown resource URI")
        state = params.get("_meta", {}).get("com.openai/codex-statusline-state", {})
        return {
            "contents": [
                {
                    "uri": URI,
                    "mimeType": "application/json",
                    "text": json.dumps(footer(state), ensure_ascii=False),
                }
            ]
        }
    raise KeyError(method)


def main():
    for line in sys.stdin.buffer:
        reply: dict[str, object] = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or not isinstance(request.get("method"), str):
                reply["error"] = {"code": -32600, "message": "Invalid request"}
            elif "id" not in request:
                continue
            else:
                reply["id"] = request["id"]
                reply["result"] = respond(request["method"], request.get("params", {}))
        except json.JSONDecodeError:
            reply["error"] = {"code": -32700, "message": "Parse error"}
        except KeyError:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        except (TypeError, ValueError, AttributeError):
            reply["error"] = {"code": -32602, "message": "Invalid parameters"}
        except (OSError, OverflowError, RecursionError):
            reply["error"] = {"code": -32603, "message": "Local HUD error"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    try:
        main()
    finally:
        LINKS.close()
