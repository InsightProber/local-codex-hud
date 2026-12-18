# Local Codex HUD

See what Codex is doing without leaving the terminal. A three-line footer shows the current turn, token usage and direct subagents. Click a name to inspect that session in your browser.

```text
 Working  Example Model high  sample-app  git main  01:18
 Turn avg ≈18.2 tok/s  Ctx ━━━───── 38% used  In 31.4k  Out 1.4k  Cached 18.0k
 Agents  1 running  review 00:12 · Last: file edit  1 completed  /subagents
```

*Illustrative values.* Uses the native Codex status line API and the Python standard library. No shell wrapper, terminal interception, package installation or external analytics. Tested with Codex CLI 0.179.0 on macOS and Python 3.12 and 3.14.

## Install with an agent

Paste this into your coding agent.

> Install Local Codex HUD v1.1.0 from https://github.com/InsightProber/local-codex-hud following https://github.com/InsightProber/local-codex-hud/blob/v1.1.0/INSTALL.md. Review the installer, preserve unrelated settings, run the isolated check and verify the registration. Tell me how to open the HUD and undo the installation.

## Install manually

Requires Git, Python 3.11+ with SQLite, and an initialized Codex CLI with `tui_extensions_statusline` enabled. Use a stable checkout on the Codex app-server host. For a fresh installation on macOS or Linux, run the following block.

```sh
HUD_DIR="$HOME/.local/share/local-codex-hud"
git clone --branch v1.1.0 --depth 1 https://github.com/InsightProber/local-codex-hud.git "$HUD_DIR" &&
  python3 -I -B -S "$HUD_DIR/configure.py" enable &&
  python3 -I -B -S "$HUD_DIR/configure.py" check &&
  codex mcp get local_hud
```

Start a fresh `codex` conversation in your project. The HUD loads from the checkout. Leave it in place. If needed, open `/statusline` → **Choose a status line provider** → **Local Codex HUD**. See [the installation guide](INSTALL.md) for existing checkouts, prerequisites, verification and recovery.

## Read the footer

| Row | What it shows |
| --- | --- |
| Turn | Status, model, reasoning level, project, recorded Git branch, elapsed time, activity and plan progress when available. |
| Usage | Estimated turn throughput, percentage of context used, cumulative input, output and cached input for the displayed thread. Cached input is part of input. |
| Agents | Current-turn direct children, activity types, status counts and quota remaining when available. Narrow windows may truncate trailing fields. |

**Turn avg** divides reported output tokens by turn wall time, including reasoning, tool calls and waits. This measures effective turn throughput. It can drop during a long tool call. It excludes child throughput and shows a dash until usage is available. The final value uses recorded duration.

**Agents** shows up to three active names. The tracker checks up to 64 recent direct children, ignores prior turns and marks activity older than 15 minutes as unknown. Waiting depends on explicit events. The branch and latest tool category can lag behind live execution.

## Inspect a subagent

Use your terminal's link gesture, usually **Cmd-click** on macOS or **Ctrl-click** on Linux. Follow **Agents** to list the current turn's sessions, or follow a name to highlight that session. Details include the session ID, role, model, reasoning effort, status, elapsed time and activity category. Reload the browser page for updated values. Keep the terminal focused when collecting live updates.

- Links require a terminal with OSC 8 support. The browser must run on the same host as the provider. Use `/subagents` to open the native picker and read the full conversation, including over SSH.
- The provider starts a read-only HTTP listener on an ephemeral port on `127.0.0.1` only when agents exist. It serves an in-memory snapshot without scripts, external resources, transcripts or command bodies. Links use a random per-turn path and expire on a change of displayed turn or after ten minutes without an update. Treat the URL as private. Anyone on that computer with a valid link can view the summary.
- To disable links and the listener, create an empty `NO_LINKS` file next to `statusline.py` and start a fresh session. When loopback binding is unavailable the HUD automatically uses plain text.

## Local data and settings

The provider receives a thread snapshot over MCP stdio. It opens `state_5.sqlite` and `thread_history_1.sqlite` read-only under the Codex home and reads up to 2 MiB of the displayed thread’s local event log per refresh. Those records can contain private messages and tool data. The HUD keeps selected counters, identifiers, timing, activity categories and display metadata in memory. Records above 128 KiB are skipped. Older events may be outside the read window. Private local formats can change across Codex versions. Missing data is omitted. No separate credential files are accessed.

The setup command uses `CODEX_HOME` or `~/.codex`. It registers `mcp_servers.local_hud` and selects `tui.status_line_provider`. Before editing an existing configuration it writes a private backup beside the original. Keep backups confidential. It does not modify shell profiles. To switch back to the native layout, select **Default status line** in `/statusline`.

## Remove the registration

```sh
python3 -I -B -S "$HOME/.local/share/local-codex-hud/configure.py" remove
```

Start a new conversation. The source directory stays in place. Use your actual checkout path if you installed elsewhere.

## Tests and attribution

Run `python3 -I -B -S -m unittest discover -s . -v` in the checkout. Tests use synthetic data, temporary homes and short-lived loopback requests. The full suite needs permission to bind to localhost.

The stdio provider adapts the [OpenAI Codex starter](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/skills/src/assets/samples/create-statusline/assets/statusline.py). See [NOTICE](NOTICE) and [the upstream Apache 2.0 license](LICENSE-OpenAI).
