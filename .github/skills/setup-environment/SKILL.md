---
name: setup-environment
description: Check and set up everything the Common Boomi Migration Companion needs in VS Code with GitHub Copilot - Python 3.10-3.14, the .venv virtual environment and packages, git / gh, .env and handler settings, VS Code settings and extensions, prompt files and slash commands - then confirm the workspace is ready. Use on first open, after cloning, when a script fails with ModuleNotFoundError, when slash commands are missing, or when asked to set up, repair or verify the environment.
argument-hint: "[check | fix | test-auth]"
---

# /setup-environment

Get this workspace ready to run every migration command, and prove it is ready. Run the
checks yourself in the terminal; don't just describe them.

## Rules

- **Never read, print or ask for credential values.** The script reports which `.env` keys are
  empty, never their values. If the user pastes a credential into chat, tell them to remove it
  from the chat and put it in `.env` themselves.
- **Never overwrite** an existing `.env`, and never edit its values. The user fills them in.
- **Never install system software** (Python, git, gh, poppler, VS Code extensions) without the
  user's confirmation. Give the exact command and let them run or approve it.
- Don't change anything in Boomi. The only Boomi call is the optional read-only connection test.

## Steps

1. **Check.** Run from the workspace root:
   ```
   python scripts/setup_environment.py
   ```
   If Python stops with `No module named 'encodings'`: when it is `.venv`'s Python, `--fix`
   recreates `.venv` (step 2). When even `python --version` fails, `PYTHONHOME` / `PYTHONPATH`
   is set or the Python install is broken: have the user run `set PYTHON` in Command Prompt,
   remove those variables (System Properties → Environment Variables) or repair Python, then
   restart VS Code. Don't try to work around it in scripts.
   On Windows the terminal is Command Prompt (`cmd.exe`), not PowerShell: use cmd syntax only
   (`set NAME=value`, `copy`, `.venv\Scripts\activate.bat`), never PowerShell cmdlets. If
   `python` is not found, try `py -3.14 scripts/setup_environment.py` (or `py -3`). If neither
   exists, Python isn't installed: tell the user to install Python 3.10-3.14 from python.org (tick
   "Add python.exe to PATH" on Windows), reopen VS Code, and run `/setup-environment` again. Stop.

2. **Fix what can be fixed safely.** If the result has any FAIL or WARN that `--fix` handles
   (`.venv`, packages, `.env` file missing, VS Code settings, folders), run:
   ```
   python scripts/setup_environment.py --fix
   ```
   It is idempotent: it creates `.venv`, installs `requirements.txt` into it, copies
   `.env.template` to `.env` only if `.env` doesn't exist, and adds missing VS Code settings.
   - If `pip install` fails on a corporate network, explain that pip needs proxy access to PyPI
     (`HTTPS_PROXY`, or a `pip.ini` / `pip.conf` with the company index) and ask how they reach
     PyPI. Don't guess a proxy.

3. **Hand over what only the user can do**, as one short checklist (only the items still open):
   - **Interpreter:** `Ctrl+Shift+P` → **Python: Select Interpreter** → `.venv`, then open a new
     terminal so it activates.
   - **Windows terminal:** if a command failed because PowerShell / `pwsh` isn't available,
     `--fix` has added the Command Prompt terminal settings; the user reloads the window
     (**Developer: Reload Window**) and, if VS Code still opens PowerShell, picks **Command
     Prompt** under terminal dropdown → **Select Default Profile**.
   - **Credentials:** open `.env` and fill in `BOOMI_API_URL`, `BOOMI_USERNAME`,
     `BOOMI_API_TOKEN` (raw, not base64) and `BOOMI_ACCOUNT_ID`; the folder, environment and
     test Atom IDs before `/migrate`.
   - **Handlers:** does the project have a common error / audit handler? If yes,
     `ERROR_HANDLER_MODE` / `AUDIT_HANDLER_MODE=process_route` plus the Process Route ID and
     route key(s). If no, `placeholder`. Blank is fine: the plan uses placeholder slots by
     default, changeable later with `MODIFY PLAN`.
   - **Optional tools** reported as missing: git (for `/repo-connect`), GitHub CLI with
     `gh auth login`, poppler `pdftotext`.
   - **Extensions:** accept the workspace's recommended extensions (GitHub Copilot Chat, Python).
   - **Reload:** `Ctrl+Shift+P` → **Developer: Reload Window** after settings or skills change.

4. **Re-check.** When the user says the values are filled in, run:
   ```
   python scripts/setup_environment.py --test-auth
   ```
   This adds a read-only Boomi connection test. If it fails, report the one-line reason from the
   output (401/403 = wrong username / token or no API access; network error = proxy or
   firewall). Don't retry in a loop.

5. **Confirm the slash commands.** The script lists every command it found. Tell the user to type
   `/` in Copilot Chat with **Agent** selected in the mode picker. They should see:
   `/setup-environment`, `/source-connect`, `/repo-connect`, `/analyze`, `/as-is-doc`,
   `/feasibility-study`, `/select-flows`, `/migration-plan`, `/migrate`, `/mapping`, `/push`,
   `/pull-component`, `/deploy`, `/boomi-apim`, `/unittest`, `/document`, `/debug`, `/marketplace`,
   `/sync-references`, `/tidy`.
   If they don't appear: the window wasn't reloaded, VS Code or the Copilot Chat extension is
   out of date, or an organisation policy disables prompt files / agent mode.

6. **Finish** with one line: READY (with any remaining warnings) or NOT READY (with the single
   next thing to do). If READY, the next step is `/source-connect` or `/repo-connect`.

## If the script itself fails

Follow the "Self-Correcting Scripts" rule in `.github/copilot-instructions.md`: fix the script
(never the credential handling or the checks' meaning), log the fix to
`.activity-log/script-fixes.md`, and re-run once. If it still fails, report and stop.
