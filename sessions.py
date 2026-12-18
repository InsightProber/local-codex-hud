"""Serve read-only, in-memory subagent summaries on loopback while the HUD runs."""

import secrets
import threading
import time
from datetime import datetime
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from panel import duration, label

STALE_SECONDS = 600
STYLES = """
:root {color-scheme:light dark;--bg:#f2f5f4;--card:#fff;--ink:#162d32;--soft:#53666c;
       --line:#d8e1df;--accent:#006e62;--tint:#dff6ee}
@media(prefers-color-scheme:dark) {
  :root {--bg:#0e171a;--card:#172529;--ink:#e6f2ef;--soft:#abc1c3;
         --line:#304448;--accent:#78e1c9;--tint:#203e3c}
}
* {box-sizing:border-box}
body {background:var(--bg);color:var(--ink);font:16px/1.55 system-ui;margin:0}
main {max-width:800px;margin:auto;padding:48px 22px}
header,article>div {display:flex;align-items:center;justify-content:space-between;gap:10px}
header,dt,footer,p {color:var(--soft);font-size:14px}
header {font-weight:600;letter-spacing:.04em}
h1 {font-size:clamp(26px,5vw,38px);line-height:1.2;margin:24px 0 6px;letter-spacing:-.04em}
p {margin:0 0 26px}
article {margin:15px 0;padding:22px;border:1px solid var(--line);border-radius:14px;
         background:var(--card);scroll-margin:20px;overflow-wrap:anywhere}
article:target {border-color:var(--accent);box-shadow:0 0 0 2px var(--accent)}
h2 {font-size:21px;line-height:1.25;margin:0}
span {font-size:13px;font-weight:600;border-radius:20px;padding:4px 12px;
      color:var(--accent);background:var(--tint)}
dl {display:grid;grid-template-columns:100px 1fr;gap:8px 14px;
    padding-top:16px;margin:18px 0 0;border-top:1px solid var(--line)}
dd {margin:0;min-width:0}
code {font:14px ui-monospace,monospace;user-select:all}
footer {margin-top:24px}
@media(max-width:460px){dl{grid-template-columns:1fr;gap:3px}dt{margin-top:8px}}
"""


def page(rows, updated):
    """Render only the metadata allowlist. Never serialize the input objects."""
    cards = []
    for anchor, agent in rows:

        def field(key, source=agent):
            return escape(label(source.get(key), 96) or "—")

        started = agent.get("started_at")
        try:
            when = (
                datetime.fromtimestamp(started).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
                if started
                else "—"
            )
        except (ValueError, TypeError, OSError, OverflowError):
            when = "—"
        elapsed = agent.get("elapsed")
        clock = duration(elapsed) if isinstance(elapsed, int) else "—"
        cards.append(f"""<article id="{anchor}"><div>
<h2>{field("name")}</h2><span>{field("state").title()}</span></div>
<dl><dt>Session ID</dt><dd><code>{field("id")}</code></dd>
<dt>Role</dt><dd>{field("role")}</dd>
<dt>Model</dt><dd>{field("model")} · {field("effort")}</dd>
<dt>Started</dt><dd>{escape(when)}</dd>
<dt>Elapsed</dt><dd>{clock}</dd>
<dt>Activity</dt><dd>{field("activity")}</dd></dl></article>""")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Subagent sessions · Local Codex HUD</title><style>{STYLES}</style></head>
<body><main><header>LOCAL CODEX HUD<span>On this device</span></header>
<h1>Subagent sessions</h1>
<p>Current turn · Updated {updated} · Reload to see the latest activity.</p>
{"".join(cards)}
<footer>Use <code>/subagents</code> in Codex to inspect a conversation.
This page contains session metadata only.</footer></main></body></html>""".encode()


class _Handler(BaseHTTPRequestHandler):
    server: "_Server"
    timeout = 2

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        server = self.server
        route, rows, updated, stamp = server.snapshot
        if (
            self.headers.get("Host") != f"127.0.0.1:{server.server_port}"
            or not route
            or self.path != route
            or time.monotonic() - stamp > STALE_SECONDS
        ):
            self.send_error(404)
            return
        data = page(rows, updated)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class _Server(HTTPServer):
    snapshot: tuple = ("", (), "", 0)

    def handle_error(self, request, client_address):
        # A closed browser tab must not write a traceback into the MCP client.
        pass


class SessionLinks:
    """Attach ephemeral URLs to one displayed turn. Never accept session paths."""

    def __init__(self):
        self.server: _Server | None = None
        self.key: tuple | None = None
        self.anchors: dict[str, str] = {}
        self.route = ""
        self.disabled = Path(__file__).with_name("NO_LINKS").exists()

    def clear(self):
        self.key = None
        self.anchors.clear()
        if self.server:
            self.server.snapshot = ("", (), "", 0)

    def attach(self, thread_id, agents):
        if not agents or self.disabled:
            self.clear()
            return
        if self.server is None:
            try:
                self.server = _Server(("127.0.0.1", 0), _Handler)
                threading.Thread(
                    target=self.server.serve_forever,
                    kwargs={"poll_interval": 0.2},
                    daemon=True,
                    name="local-hud",
                ).start()
            except (OSError, RuntimeError):
                self.disabled = True
                if self.server:
                    self.server.server_close()
                    self.server = None
                return
        key = (thread_id, agents[0]["root_turn"])
        if self.key != key:
            self.clear()
            self.key = key
            self.route = "/sessions/" + secrets.token_urlsafe(24)
        url = f"http://127.0.0.1:{self.server.server_port}{self.route}"
        rows = []
        for agent in agents:
            identity = agent["id"]
            if identity not in self.anchors:
                self.anchors[identity] = "a-" + secrets.token_hex(8)
            anchor = self.anchors[identity]
            rows.append((anchor, agent.copy()))
            agent["href"] = url + "#" + anchor
        self.server.snapshot = (
            self.route,
            tuple(rows),
            time.strftime("%H:%M:%S"),
            time.monotonic(),
        )

    def close(self):
        self.clear()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
