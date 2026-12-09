---
name: boomi-apim
description: Put the APIs this workspace migrated or built under Boomi API management - Boomi API Gateway plans, authentication, consumer applications and keys; API Control Plane products and subscriptions; or Cloud API Management (Mashery) services and packages. Designs an APIM plan with standard defaults, takes MODIFY APIM changes, and applies it after APPROVE APIM. Use after an API interface is pushed and deployed, or when asked about API gateway, plans, rate limits, API keys, consumers, API products or Mashery.
argument-hint: "<interface folder> [gateway|acp|cam] [stg|prod]"
---

# /boomi-apim

Manage the APIs built here (`LISTENER_` + API Service component) with Boomi's API management.
Everything runs through `scripts/apim.py`, a Python port of the official Boomi Companion APIM
skills (`OfficialBoomi/bc-apim`), so it works in Command Prompt without bash, curl or jq.

References (read the ones for the chosen platform before acting):
- `references/apim/api-gateway/` — `concept_model.md`, `api_convention.md`, `SKILL-upstream.md`
- `references/apim/api-control-plane/` — `concept_model.md`, `api_convention.md`, `SKILL-upstream.md`
- `references/apim/cloud-api-management/` — `request_body.md`, `SKILL-upstream.md`

The upstream guides name bash scripts (`agw-plan.sh`, `acp-product.sh`, `cam-key.sh`, ...). Here
the same operations are `python scripts/apim.py gateway|acp|cam ...` (see the table at the end).
Never run the `.sh` scripts.

## Rules

- **Credentials** come from `.env` only (`BOOMI_*`; optional `ACP_BASE_URL`, `ACP_TOKEN`;
  `CAM_*` for Cloud API Management). Never ask for them in chat, never pass them as arguments.
- **Keys and secrets are masked** in all output. Use `--show` only if the architect explicitly
  asks, and never write an unmasked key to a file, the plan, the log or the chat summary.
- **Nothing changes in an APIM product before `APPROVE APIM`.** Reads, `design` and
  `apply --dry-run` are always fine. After approval, changes to a plan, key or endpoint that
  already serves live traffic still need a one-line confirmation.
- **Platform limits** (from the references; don't try to script around them):
  - gateway: policies, policy templates, keyless plans, the Developer Portal and creating an
    Authentication Source are UI-only; detaching a plan from a deployment is UI-only (Deployed
    APIs > Plans); updates are a full replace (send every field, never `status` on a plan);
  - ACP: subscribing needs the API deployed in a PRODUCTION environment; approval doesn't deploy;
  - CAM: no deletes through the API (Control Center only), the public domain must be
    whitelisted, a new key may start `waiting`.

## Steps

1. **Check the interface is ready.** It must be an API / webhook integration that has been
   pushed and deployed (`/push`, `/deploy`). If not, say so and stop.

2. **Check what's reachable:** `python scripts/apim.py check`. It reports, for the Boomi API
   Gateway, API Control Plane and Cloud API Management, whether the credentials in `.env` reach
   it (missing variable names only, never values).

3. **Choose the platform without asking**, unless the architect named one:
   - the **Boomi API Gateway** when it's reachable (default; the API Service component deploys
     to it);
   - otherwise **API Control Plane** when reachable (it manages Boomi gateways and others);
   - otherwise **Cloud API Management** when the `CAM_*` variables are set.
   - If none is reachable, explain which `.env` variables each needs (from
     `references/apim/*/SKILL-upstream.md`) and stop.

4. **Design the APIM plan:**
   ```
   python scripts/apim.py design --folder <Interface folder> [--platform gateway|acp|cam]
   python scripts/apim.py openapi --folder <Interface folder>
   ```
   This writes `MigrationPlan/apim-plan.json` and `Documentations/apim-plan.md` (the API
   operations, the API Service component, and the considerations A01-A09 with their defaults:
   platform, authentication, rate and quota plan, environments, consumers, edge policies,
   specification, published endpoint, and the ACP product or CAM package). `openapi` writes a
   generated OpenAPI 3 (`Documentations/openapi.json`). If the source has its own OpenAPI spec
   (microservices often do), use that instead and say so.

5. **Present the plan** compactly: the API table, the considerations, anything "Not ready",
   and these options:
   ```
   APPROVE APIM                      apply to STG
   MODIFY APIM: <id> <change>; ...    e.g. A03 1200 per minute, 500,000 per month; A01 API Control Plane
   ```
   For each `MODIFY APIM` change: `python scripts/apim.py set --folder F --id A03 --value "<change>"`,
   then show only the changed rows. Don't ask design questions; the defaults stand unless changed.

6. **On `APPROVE APIM`:**
   ```
   python scripts/apim.py approve --folder F
   python scripts/apim.py apply --folder F --env stg --dry-run
   python scripts/apim.py apply --folder F --env stg [--consumer "<App name>"]
   ```
   Show the dry run's steps in one short list, then apply.
   - **gateway:** picks the Authentication Source (JWT, then OpenID, then the first), creates or
     reuses the plan, checks the API is deployed (PublishedApi), attaches the plan to the
     deployment, and creates a consumer application + key only when `--consumer` is given.
   - **acp:** runs discovery (with policy templates), finds the discovered API, creates or
     reuses the plan and a RESTRICTED product, adds the API and plan, and reports
     `subscribableStatus`.
   - **cam:** guided steps (the dry run lists them). Confirm the whitelisted public domain and
     the Boomi runtime host with the architect, then run the `cam` commands one by one:
     `domain list`, `import --create`, `endpoint update` (systemDomains), `package create`,
     `package plan-create`, `package plan-add-endpoint`.
   Each step is logged to `logs/apim-log.md`, and the published endpoint URL is recorded in
   `Documentations/apim-plan.md`.

7. **Verify and hand over:** report the published endpoint URL(s), the plan and its limits,
   the consumer application (if any), the key masked, and the UI-only follow-ups from A06
   (policies) as a short checklist. PROD repeats step 6 with `--env prod`, only when the
   architect asks, after STG is verified.

8. **Errors:** report the HTTP status and the one-line message. 401: credentials or no APIM
   access; 404 on a gateway object: wrong account or the API isn't deployed; 503: the gateway's
   rate limit (the script already retries). Don't retry in a loop.

## Command map (upstream bash → here)

| Upstream | Here |
|---|---|
| `agw-plan.sh list/get/create/update/delete/usage` | `apim.py gateway plan <op> [id] [--body file|json] [--filter name=x]` |
| `agw-application.sh ...` / `agw-key.sh ...` | `apim.py gateway application ...` / `apim.py gateway key ... [--show]`, `key call-count <id> --start --end` |
| `agw-published-api.sh list` | `apim.py gateway published-api list --filter environmentId=.. --filter componentId=..` |
| `agw-auth-source.sh list / send-changes` | `apim.py gateway auth-source list`, `gateway auth-source send-changes <id>` |
| `agw-deployment.sh add-plan` | `apim.py gateway deployment add-plan --component-id .. --environment-id .. --plan-id ..` |
| `acp-env-check.sh`, `acp-discovery.sh run` | `apim.py acp env-check`, `apim.py acp discovery [--policy-templates]` |
| `acp-api.sh / acp-plan.sh / acp-product.sh / acp-application.sh / acp-subscription.sh / acp-approval.sh` | `apim.py acp api|plan|product|application|subscription|approval <op> ...` (product `add-api <product> <api>`, `add-plan`, `allow-org`; subscription `deploy`, `keys`; approval `approve`, `decline --comment`) |
| `cam-env-check.sh`, `cam-domain.sh`, `cam-service.sh`, `cam-endpoint.sh`, `cam-import.sh`, `cam-package.sh`, `cam-app.sh`, `cam-key.sh` | `apim.py cam env-check|domain|service|endpoint|import|package|app|key <op> ...` |
