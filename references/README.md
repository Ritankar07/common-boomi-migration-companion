# references/

Synced copy of the official Boomi Companion reference material:

- **Integration** — the `boomi-integration` skill's references from
  [`OfficialBoomi/bc-integration`](https://github.com/OfficialBoomi/bc-integration)
  (`skills/boomi-integration/references/`; BSD-2-Clause, see
  [`LICENSE-bc-integration.txt`](LICENSE-bc-integration.txt)).
- **API management** — the three APIM skills' references from
  [`OfficialBoomi/bc-apim`](https://github.com/OfficialBoomi/bc-apim), in [`apim/`](apim/)
  (BSD-2-Clause, see [`apim/LICENSE-bc-apim.txt`](apim/LICENSE-bc-apim.txt)).

Only the Markdown reference material is copied. The upstream bash scripts (`*.sh`) are not:
this workspace's own Python scripts do that work on Windows, macOS and Linux.
`/migrate` validates generated component XML against what's here before pushing it;
`/sync-references` refreshes it.

Last synced: see [`.last-sync`](.last-sync).

## What's here

- **`steps/`** — one reference doc per Boomi process step/shape (`decision_step.md`,
  `map_step.md`, `try_catch_step.md`, `route_step.md`, `start_step.md`,
  `data_process_step.md`, `exception_step.md`, `branch_step.md`, connector-type steps, etc.).
  This is the primary validation source for `/migrate`'s node-to-shape conversions — the
  conversion tables in `.github/sources/*.md` use this vocabulary
  ("Decision Step", "Map Step", "Try/Catch Step"...) deliberately, so they line up 1:1
  with the files here.
- **`components/`** — reference docs for design-time components (`process_component.md`,
  `map_component.md`, `map_component_functions.md`, `flat_file_profile_component.md`,
  `xml_profile_component.md`, `json_profile_component.md`, `database_profile_component.md`,
  connector connection/operation components, `document_cache_component.md`,
  `cross_reference_table_component.md`, `user_defined_function_component.md`, etc.).
- **`guides/`** — cross-cutting guides (`boomi_patterns.md`, `boomi_error_reference.md`,
  `api_conversion_patterns.md`, `problem_solving_guide.md`, `process_testing_guide.md`,
  `pulling_components.md`, `version_management_guide.md`, `parameter_value_types.md`, etc.).
- **`platform_entities/`** — platform-level entities (`flow.md`, `event_streams.md`,
  `mcp_server.md`, `shared_web_server.md`, `edi_b2b.md`, `boomi_for_sap.md`).
- **`apim/`** — API management references used by `/boomi-apim` (`scripts/apim.py`):
  - `api-gateway/` — Boomi API Gateway: plans, applications, API keys, published APIs,
    authentication sources (`concept_model.md`, `api_convention.md`);
  - `api-control-plane/` — API Control Plane (ACP, formerly APIIDA): products, plans,
    subscriptions, approvals, discovery, governance scores;
  - `cloud-api-management/` — Cloud API Management (CAM, formerly Mashery): services,
    endpoints, packages, plans, keys (`request_body.md`);
  - each also keeps the upstream skill guide as `SKILL-upstream.md` (its object model and
    workflows; the `.sh` commands it names map to `scripts/apim.py` subcommands here).
- **`BOOMI_THINKING.md`** — the diagnostic framework `/debug` applies when investigating a
  failed execution.
- **`migration-mapping/`** — NOT part of the synced Boomi Companion material; this is the
  vendored authoritative source-to-Boomi mapping specification
  (`celigo-webmethods-iib-mapping.md`) covering IIB, webMethods and Celigo. TIBCO,
  microservice and TDD mappings live only in their `.github/sources/*.md` guides (TIBCO's is a
  draft). `/sync-references`
  does not touch this folder — it's maintained separately, by hand, when the mapping spec
  itself changes.

## How `/migrate` uses this

Before writing a generated component to its `migration-output/<ProjectShort>_<Interface>/<processes|connections|profiles|maps|properties>/`
subfolder, `/migrate` checks the relevant file here (e.g. a Decision Shape generation is
checked against `steps/decision_step.md`'s XML structure and attribute requirements) and
flags anything that doesn't match rather than pushing a component that would fail platform
validation. If a source construct — from any source platform — doesn't have an
obvious file here, that's a signal to flag it for architect review rather than guessing at
the XML shape.

## Keeping it current

Run `/sync-references` periodically, and always before a large `/migrate` batch — Boomi
Companion's reference docs are updated independently of this workspace. It runs
`scripts/sync_references.py`, which takes downloaded `.zip` files or folders of the two
repositories (or `--download` from GitHub), mirrors the reference files (new, changed and
removed), reports the differences, and updates `.last-sync` with the repositories and skill
versions.
