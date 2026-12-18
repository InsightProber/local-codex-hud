# Agent installation guide

Install Local Codex HUD v1.1.0 for the current user. The registered Python program runs from the checkout, so keep that directory in place. Use a terminal on the same computer as the Codex app server. Do not use sudo.

## 1. Check prerequisites

Run `git --version`, `codex --version`, `codex features list` and `python3 --version`. The tested CLI is 0.179.0 on macOS. Python 3.11 or newer is required. Check that `tui_extensions_statusline` is available and enabled. Respect managed restrictions and any existing custom provider. Use a stable Python installation with SQLite support. If the user has a different Python command, use its absolute path consistently.

Use the existing `CODEX_HOME` or the default `~/.codex`. If the directory does not exist, start Codex normally to finish its first-run setup. No account data is needed for installation.

## 2. Get and inspect the release

Use a user-owned directory outside other projects. For a fresh install in a POSIX shell, run the following commands.

```sh
HUD_DIR="$HOME/.local/share/local-codex-hud"
git clone --branch v1.1.0 --depth 1 https://github.com/InsightProber/local-codex-hud.git "$HUD_DIR"
```

If the destination already exists, check its origin, tag and working tree. Reuse an unmodified checkout of this version from this repository. Preserve local edits and unrelated directories. Never force a checkout. Review `configure.py` and `statusline.py` before executing them. Do not run remote text as a shell script.

By default the HUD serves temporary session metadata at a random loopback URL when subagents exist. If local listeners are disabled by policy or the user wants a text-only footer, create an empty `NO_LINKS` file in the checkout before starting Codex.

## 3. Enable and verify

```sh
python3 -I -B -S "$HUD_DIR/configure.py" enable
python3 -I -B -S "$HUD_DIR/configure.py" check
codex mcp get local_hud
```

Run in order, stopping on errors. Enabling only updates the local HUD server entry and selected status line provider. Existing settings receive a private backup. An existing incompatible registration or provider causes the installer to stop. Do not override it. Do not print the user's configuration, credentials or session contents.

The expected check result is `Registration and isolated MCP check passed.` Confirm the registered command references the intended checkout. The check exercises a synthetic thread in a temporary home. It requires no model call, network connection or extra packages. For the optional full test suite, see the README.

Open a new Codex conversation in the user's project. Existing conversations may keep an older MCP process. Do not restart a shared background server or interrupt existing jobs. If necessary, use `/statusline` → **Choose a status line provider** → **Local Codex HUD**. Verify the footer if the terminal is available. Report the version, Git revision, checkout path, backup path if one was created, checks performed, and any unverified step. Do not claim a visual check based only on the isolated test.

## Rollback

```sh
python3 -I -B -S "$HUD_DIR/configure.py" remove
```

Run this from the same checkout before moving it. Open a new Codex conversation to return to the built-in footer. The command preserves the source directory and unrelated settings.
