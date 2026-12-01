---
name: repo-connect
description: "Take the source code from a Git repository (or a local checkout): clone it into the right source folder, then continue like /source-connect"
agent: agent
argument-hint: "[repo-url | org/repo | local-path]"
---

# /repo-connect [repo-url | org/repo | local-path]

## Goal
The repository-based alternative to `/source-connect`, which works on files copied into the source
folders. Both options stay available and end in the same state: the source sits under
`<platform>-source/<name>/` and the session is recorded in `.migration-staging/_inventory/session.json`.
Typical for Java / .NET / Python microservices, but it works for every platform.

## Steps

1. Only the repository is required. Ask for it only if it wasn't given (an https URL, an SSH
   URL, `org/repo` on GitHub, or a local path). Everything else has a default and is not asked:
   - branch or tag: the repository's default branch;
   - source platform: `microservice`, unless the repository's content clearly shows another
     platform (`manifest.v3` + `ns/` = webMethods, `.msgflow` = IIB, `.process` / `.bwp` = TIBCO,
     `integration.json` + `flows/` = Celigo, a TDD document = TDD);
   - sub-folder: none (the whole repository);
   - project and short name: the repository name, as in `/source-connect` step 2a (consideration
     C01 in the plan; change it with `MODIFY PLAN`).
   Use any of these the architect's message does state.

2. Clone (or copy) it:
   ```
   python scripts/repo_connect.py --repo <repo> [--branch <b>] --source-type <type> [--subdir <path>] [--name <folder>]
   ```
   - Authentication is the developer's own (git credential helper, SSH key, `gh auth login`).
     **Never** put credentials in the URL. The script refuses them; ask the developer to
     authenticate instead.
   - Clones are shallow and git-ignored: this workspace never commits another repository.
     The origin, branch and **commit SHA** are recorded in `repo-source.json`, so every
     generated component traces to an exact source revision.
   - If the clone fails (no access, wrong URL), report the error and stop. Never fall back to
     another source.

3. Record the session:
   `python scripts/output_layout.py set-session --source-type <type> --subfolder <name>[/<subdir>] --repo-url <url> --repo-branch <branch> --repo-commit <sha> --project-name "<name>" --project-short <Short>`
   (or `--standalone`).

4. Continue with `/source-connect` steps 3–9 for the cloned folder: classify the files, write
   the inventory (`.migration-staging/_inventory/repo-inventory.md`, first line
   `source_type: <type>`), record `preferred_connections.md`. Flag, but never echo,
   hard-coded credentials, API keys or PII.

5. Print:
   ```
   REPOSITORY CONNECTED
     Repository : <origin>   Branch: <branch>   Commit: <sha>
     Folder     : <platform>-source/<name>[/<subdir>]
     Language(s): <detected>   Framework(s): <detected>
     Project    : <Project name> (<Short>) | standalone
   Run /analyze next.
   ```

## Refreshing
`python scripts/repo_connect.py --refresh --name <folder> [--source-type <type>]` pulls the
latest commit. Re-run `/analyze` afterwards: the commit SHA changes, and so may the gap report.
