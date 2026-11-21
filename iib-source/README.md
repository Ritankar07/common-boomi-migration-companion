# iib-source/

Drop your IIB/ACE source artifacts here — **inside this repo** — one subfolder per application
or project. Copy them in by hand (`/source-connect`), or clone them from Git with
`/repo-connect <git-url>` (`python scripts/repo_connect.py --repo <url> --source-type iib`).

## Convention

Create one subfolder per application/project you're migrating:

```
iib-source/
  OrderProcessingApp/
    flows/
      OrderProcessingFlow.msgflow
      EnrichmentSubflow.subflow
    esql/
      OrderTransform.esql
    src/
      com/example/EnrichCompute.java
    schemas/
      OrderRecord.xsd          (DFDL-annotated)
  ClaimsIntakeApp/
    ...
```

The internal layout under each project subfolder doesn't need to match this exactly —
`/source-connect` walks the whole subfolder recursively and classifies files by extension and
content (`.msgflow`, `.esql`, `.java` under a JavaCompute node, DFDL-annotated `.xsd`,
`.subflow`), not by directory convention. Keeping flows/esql/src/schemas separated is just
a readability convention, not a requirement.

Include **every** `.esql` module, subflow and JavaCompute class the flows use. A Compute node
whose ESQL module is missing, or a subflow that isn't there, is a BLOCKER: that integration is
not built until it is supplied.

## How flows are grouped

`scripts/iib_ir_adapter.py` reads the whole application:
- Each flow with an input node (HTTP / MQ / File / Timer / SOAP …) is an **integration** and
  becomes one `MAIN_<Name>` Boomi process.
- Subflows used by one flow are folded into it. Subflows used by 2+ flows become `Common_<Name>`
  subprocesses.
- Override entry points with `python scripts/iib_ir_adapter.py <app> --entry <FlowName>`.
- Use `--outline` to see each flow in execution order, with its field mappings.

## Usage

1. Copy or extract your IIB/ACE artifacts (or an extracted `.bar` file's contents) into a
   new subfolder here, e.g. `iib-source/OrderProcessingApp/`.
2. Run:
   ```
   /source-connect OrderProcessingApp
   ```
   passing the subfolder name (path relative to `iib-source/`). Choose **IBM IIB** when
   `/source-connect` asks which platform, and confirm the project short name when asked.
3. Continue the normal journey: `/analyze` → `/select-flows` → `/migration-plan` → `/migrate` → ...

Subfolders you **copy** here are not gitignored. They are meant to be committed alongside the
migration workspace so the source snapshot and the generated Boomi components stay versioned
together. If your IIB source is large or contains anything sensitive, review `.gitignore` and
adjust before committing. Clones made by `/repo-connect` are git-ignored automatically, with
their commit SHA recorded in `repo-source.json`.
