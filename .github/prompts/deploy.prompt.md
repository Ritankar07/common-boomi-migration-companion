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
4. Verify deployment status via the AtomSphere API before reporting success; do not assume
   success from a 200 response on the deploy call alone — poll deployment status.
5. Check `scripts/placeholder_registry.py`'s `load(flow_name)` for any placeholder still
   attached to a connection parameter, credential, URL, or host required by the components
   being deployed — per requirement #7, these are expected during migration, but deploying
   a connection whose credential is still `<PLACEHOLDER_...>` to anywhere beyond a
   throwaway test environment needs an explicit architect confirmation first; halt and warn
   before a PROD deploy if any remain unresolved.
5a. **Placeholder processes.** Run
   `python scripts/placeholder_process.py check --flow-name <folder> --env <stg|prod>` (and for
   the project's shared folder). For STG it lists any placeholder process (an architect
   override that stands in for missing logic) as a warning: say which gaps they stand in for.
   For PROD it exits 1 while any remain: **halt**. This one is not overridable here; the
   architect replaces the logic first (`/migration-plan` → `MODIFY PLAN: <gap id> <the missing
   information>` → `/migrate`).
6. **Handler prerequisites.** If `MigrationPlan/handlers.json` uses `process_route`: Process
   Route participants are not bundled with the parent process. Before deploying, confirm that
   the handler Process Route component(s) and their handler subprocesses are already deployed
   in the target environment, using the AtomSphere deployment queries. If they are not, halt
   and report it. Never deploy the project's common handlers on its behalf. If any
   `[PLACEHOLDER]` audit or error-handler slots remain, warn before STG and halt before PROD
   unless the architect explicitly confirms.
7. Log deployment (component, environment, timestamp, result) to
   `migration-output/<folder>/logs/deploy-log.md`.
8. Show a "what next?" menu: `/debug` (if issues), `/document`, `/unittest`.

## Notes
- To roll back, use `scripts/boomi_undeploy.py` directly — this prompt does not automate
  rollback.
