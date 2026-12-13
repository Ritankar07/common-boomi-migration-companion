---
name: deploy
description: "Package and deploy pushed components to STG then PROD"
agent: agent
argument-hint: "<flow-name> [--env stg|prod]"
---

# /deploy <flow-name> [--env stg|prod]

## Goal
Package the pushed components into a deployable and promote through the environment split
defined by `BOOMI_ENVIRONMENT_ID_STG` / `BOOMI_ENVIRONMENT_ID_PROD`.

## Steps

1. Confirm the flow was successfully migrated: `python scripts/migration_validator.py
   --flow-name <flow-name>` reports `PASSED` or `PASSED WITH WARNINGS` (not `FAILED`), and
   no `missing`/`broken` items remain for what's being deployed.
2. Default target is STG unless `--env prod` is given; PROD deploys additionally require the
   architect to have already confirmed a successful STG run in this session.
3. Invoke `scripts/boomi_deploy.py --component-id <id> --environment <env-id>`.
4. Verify the deployment through the Platform API before reporting success; never from a
   200 on the deploy call alone, and never by asking anyone to look in the Boomi UI:
   `python scripts/boomi_platform.py deployments --flow-name <f> --component <name> --env <stg|prod>`
   must report `[OK] deployed`. `boomi_deploy.py` already polls, and on failure prints what the
   DeployedPackage query shows.
5. Check `scripts/placeholder_registry.py`'s `load(flow_name)` for any placeholder still
   attached to a connection parameter, credential, URL, or host required by the components
   being deployed — per requirement #7, these are expected during migration, but deploying
   a connection whose credential is still `<PLACEHOLDER_...>` to anywhere beyond a
   throwaway test environment needs an explicit architect confirmation first; halt and warn
   before a PROD deploy if any remain unresolved.
5a. **Placeholder processes.** Run
   `python scripts/placeholder_process.py check --flow-name <folder> --env <stg|prod>` (and for
   the project's shared folder). For STG it lists any placeholder process (it stands in for
   missing logic) as a warning: say which gaps they stand in for and what each note says.
   For PROD it exits 1 while any remain: **halt**. This one is not overridable here; the
   architect replaces the logic first (`/migration-plan` → `MODIFY PLAN: <gap id> <the missing
   information>` → `/migrate`).
6. **Handler prerequisites.** If `MigrationPlan/handlers.json` uses `process_route`: Process
   Route participants are not bundled with the parent process. Before deploying, confirm that
   the handler Process Route component(s) and their handler subprocesses are already deployed
   in the target environment: `python scripts/boomi_platform.py deployments --component-id
   <process route id> --env <stg|prod>` (and the same for each handler subprocess). If they are not, halt
   and report it. Never deploy the project's common handlers on its behalf. If any
   `[PLACEHOLDER]` audit or error-handler slots remain, warn before STG and halt before PROD
   unless the architect explicitly confirms.
6a. **Environment extensions, by API.** Placeholder values are set through the
   EnvironmentExtensions API, not in the UI:
   - `python scripts/boomi_platform.py extensions template --flow-name <folder> --env <stg|prod>`
     writes `properties/extension-values.<env>.json` from the placeholder registry. The
     architect types the non-secret values into it. A secret row names a `.env` key
     (`EXT_<COMPONENT>_<FIELD>`): the architect puts the value in `.env`. Never ask for a value
     in chat, never read `.env` values, never write a secret into the file.
   - `extensions apply --flow-name <folder> --env stg` is a dry run: show its table (secrets as
     `****`). Then `--apply`. PROD also needs `--confirm-prod`, only after the architect
     confirms in chat.
   - Rows reported "not extensible" are fields the deployed process doesn't declare as
     extensions: report them; don't work around it.
   - `extensions get --env <env>` shows what the environment exposes (set / not set, no values).
6b. **Schedules, by API.** For a `schedule` integration, set the run schedule from its
   `trigger_detail` (e.g. timer every 15 minutes → `--every-minutes 15`; a calendar timer →
   `--cron "m h dom mon dow"`): `python scripts/boomi_platform.py schedule set --flow-name <f>
   --process <MAIN_x> --atom-id <runtime in that environment> --every-minutes 15`. Show the dry
   run, then `--apply`. On a PROD runtime it also needs `--confirm-prod` after the architect
   confirms. `schedule off` disables it. Timezone: the runtime's; say so when the source
   timer had its own.
7. Log deployment (component, environment, timestamp, result) to
   `migration-output/<folder>/logs/deploy-log.md`.
8. Show a "what next?" menu: `/unittest <flow> --run` (runs the tests on STG through the
   Platform API), `/debug` (if issues), `/document`.

## Notes
- To roll back, use `scripts/boomi_undeploy.py` directly — this prompt does not automate
  rollback. `boomi_platform.py deployments` gives the deployment id it needs.
