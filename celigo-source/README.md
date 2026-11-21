# celigo-source/

Drop your Celigo integrator.io export/API extract here — one subfolder per integration
(or per account export). Selected via `/source-connect` after choosing "Celigo" as the
source platform.

## Convention

```
celigo-source/
  CustomerOrderIntegration/
    manifest/
      account-inventory.json
      export-checksums.json
    integrations/
      <integration-id>/
        integration.json
        flows/*.json
        exports/*.json
        imports/*.json
        connections/*.json
        scripts/*.js
        lookups/*
        file-definitions/*.json
        apis/*
        samples/*
    shared/
      connections/
      scripts/
      schemas/
    docs/
```

See the mapping document's "Mandatory Celigo Assets" table (`references/migration-mapping/`
if synced) for the full priority list: integration/flow definitions, exports, imports,
sanitized connections, JavaScript hooks/modules, mappings/lookups, schedules/webhooks, file
definitions/schemas/sample payloads, API definitions, and error/retry/logging config.

Export **complete** integrations, including every hook script. A hook whose script isn't
exported, or a flow step that references a missing export / import, is a BLOCKER: that flow
is not built until it is supplied. Connection credentials are never migrated; they become
`<PLACEHOLDER_*>` values in Boomi.

## How flows are grouped

`scripts/celigo_parser.py` builds a chain graph over the integration's flows:
- Each enabled flow that starts on its own (schedule, webhook or listener) is an
  **integration** and becomes one `MAIN_<Flow>` Boomi process.
- Flows started only through `_runNextFlowIds` are folded into the flow that starts them, or
  become `Common_<Name>` subprocesses when 2+ flows start them.
- Exports / imports used by several flows are built once as shared connector operations.
- A flow with no schedule, no webhook and no preceding flow has an unknown trigger (BLOCKER).
- Override entry points with `python scripts/celigo_parser.py <dir> --entry <FlowName>`.
- Use `--outline` to see each flow's steps, routers and mappings.

## Usage

```
/source-connect
```
then choose **Celigo**, then the integration subfolder name, e.g.
`CustomerOrderIntegration`, and confirm the project short name when asked. Then `/analyze`.
