"""Enable, check or remove the local HUD without rewriting unrelated Codex settings."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime
from pathlib import Path

PROVIDER = {"server": "local_hud", "tool": "render_hud"}
LINE = 'status_line_provider = { server = "local_hud", tool = "render_hud" }'
BEGIN = "# Begin Local Codex HUD"
END = "# End Local Codex HUD"
SAVED = "# Local Codex HUD previous selection: "
CREATED = "# Local Codex HUD created this table"
HEADER = r"(?m)^[ \t]*\[tui\][ \t]*(?:#.*)?$"
SELECTION = r"(?m)^[ \t]*status_line_provider[ \t]*=.*$"


def server():
    return {
        "command": sys.executable,
        "args": ["-I", "-B", "-S", "-u", str(Path(__file__).resolve().with_name("statusline.py"))],
    }


def matches(service):
    """An interpreter change is harmless when the managed script and flags match."""
    return (
        isinstance(service, dict)
        and isinstance(service.get("command"), str)
        and (service == {**server(), "command": service["command"]})
    )


def require_feature(config):
    if config.get("features", {}).get("tui_extensions_statusline") is False:
        raise ValueError("Custom status lines are disabled in the Codex configuration.")


def updated(original, action):
    """Make a narrow edit and validate the full parsed result before writing."""
    if action not in ("enable", "remove"):
        raise ValueError("Unknown configuration action.")
    expected = tomllib.loads(original)
    tui = expected.setdefault("tui", {})
    servers = expected.setdefault("mcp_servers", {})
    current = tui.get("status_line_provider")
    if "local_hud" in servers and not matches(servers["local_hud"]):
        raise ValueError("A different local_hud server is registered. Settings unchanged.")
    if action == "enable":
        require_feature(expected)
        if current not in (None, "default", PROVIDER):
            raise ValueError("Another status line provider is already configured.")
        if current == PROVIDER and "local_hud" in servers:
            return original
    elif "local_hud" not in servers and current != PROVIDER:
        return original

    data = original.replace("\r\n", "\n")
    if action == "enable":
        if not re.search(HEADER, data):
            data += ("\n\n" if data else "") + CREATED + "\n[tui]\n"
        if current == "default":
            data = re.sub(SELECTION, lambda m: SAVED + m[0] + "\n" + LINE, data, count=1)
        elif current is None:
            data = re.sub(HEADER, lambda m: m[0] + "\n" + LINE, data, count=1)
        tui["status_line_provider"] = PROVIDER
        if "local_hud" not in servers:
            service = server()
            fields = "\n".join(
                f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in service.items()
            )
            data = data.rstrip("\n") + f"\n\n{BEGIN}\n[mcp_servers.local_hud]\n{fields}\n{END}\n"
            servers["local_hud"] = service
    else:
        if current == PROVIDER:
            data, n = re.subn(SELECTION + r"\n?", "", data)
            if n != 1:
                raise ValueError("Unable to isolate the provider selection.")
            del tui["status_line_provider"]
            if SAVED in data:
                data = re.sub(r"(?m)^" + re.escape(SAVED), "", data, count=1)
                tui["status_line_provider"] = "default"
        if "local_hud" in servers:
            data, n = re.subn(rf"(?ms)^\n?{BEGIN}\n.*?^{END}\n?", "", data)
            if n != 1:
                raise ValueError("Could not isolate the managed server block.")
            del servers["local_hud"]
        if not tui:
            data = data.replace(CREATED + "\n[tui]\n", "", 1)
    parsed = tomllib.loads(data)
    for key in ("tui", "mcp_servers"):
        if key not in parsed and not expected.get(key):
            expected.pop(key, None)
    if parsed != expected:
        raise ValueError("The edit would affect other settings.")
    return data.replace("\n", "\r\n") if "\r\n" in original else data


def create_private(path, contents):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
        handle.write(contents)


def configure(path, action):
    if path.is_symlink() or not path.parent.is_dir() or (path.exists() and not path.is_file()):
        raise ValueError("Expected a Codex home directory and a regular configuration file.")
    if not path.exists():
        if action == "remove":
            return None
        create_private(path, updated("", action).encode("utf-8"))
        return path
    before = path.read_bytes()
    after = updated(before.decode("utf-8"), action).encode("utf-8")
    if before == after:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = path.with_name(f"config.before-local-hud-{stamp}.toml")
    create_private(backup, before)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(after)
    try:
        if path.read_bytes() != before:
            raise ValueError("Codex settings changed concurrently. No edits applied.")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return backup


def check(path):
    """Check the registration, then exercise the local code with an empty Codex home."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("No regular Codex configuration found.")
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    require_feature(config)
    service = config.get("mcp_servers", {}).get("local_hud")
    if config.get("tui", {}).get("status_line_provider") != PROVIDER or not matches(service):
        raise ValueError("This checkout is not registered and selected as the status line.")
    python = Path(service["command"])
    if not python.is_absolute() or not python.is_file() or not os.access(python, os.X_OK):
        raise ValueError("The registered Python executable is unavailable.")

    uri = "ui://local-hud/footer"
    state = {"thread": {"id": "test", "model": {"display_name": "HUD-check"}}}
    params = {"uri": uri, "_meta": {"com.openai/codex-statusline-state": state}}
    calls = [("initialize", {}), ("tools/list", {}), ("resources/read", params)]
    payload = "".join(
        json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": args}) + "\n"
        for i, (method, args) in enumerate(calls)
    )
    # Never run an executable supplied by the configuration under inspection.
    with tempfile.TemporaryDirectory() as home:
        process = subprocess.run(
            [sys.executable, *server()["args"]],
            input=payload,
            cwd=home,
            env={**os.environ, "CODEX_HOME": home},
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    try:
        init, tools, response = [json.loads(line)["result"] for line in process.stdout.splitlines()]
        tool = tools["tools"][0]
        entries = tool["_meta"]["openai/ui"]["entrypoints"]
        content = response["contents"][0]
        if (
            not init["protocolVersion"]
            or tool["name"] != PROVIDER["tool"]
            or entries != [{"type": "statusline", "resourceUri": uri}]
            or content["uri"] != uri
            or content["mimeType"] != "application/json"
            or json.loads(content["text"])["type"] != "col"
            or "HUD-check" not in content["text"]
        ):
            raise ValueError
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("The isolated HUD protocol check failed.") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["enable", "check", "remove"])
    args = parser.parse_args()
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    path = home / "config.toml"
    try:
        if args.action == "check":
            check(path)
            print("Registration and isolated MCP check passed.")
            return
        saved = configure(path, args.action)
        if saved == path:
            print(f"Created {path}")
        else:
            print(f"Settings updated. Backup: {saved}" if saved else "Settings already match.")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Local HUD: {exc}\n")


if __name__ == "__main__":
    main()
