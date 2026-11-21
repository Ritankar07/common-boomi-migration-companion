# webmethods-source/

Drop your IBM webMethods Integration Server package(s) here — one subfolder per package
(or per exported package ZIP, extracted). Selected via `/source-connect` after choosing
"webMethods" as the source platform.

## Convention

```
webmethods-source/
  CustomerOrderPkg/
    manifest.v3
    ns/
      <namespace folders>/
        node.ndf
        node.idf
        flow.xml
        java.frag
    code/
      source/
      classes/
      jars/
    lib/
    config/
    resources/
    pub/
    templates/
    web/
```

Prefer complete package directories (or full exported ZIPs, extracted) over hand-picked
files — `manifest.v3` and cross-namespace references make package dependencies and shared
assets essential to a correct migration. See the mapping document's "Mandatory webMethods
Assets" table (`references/migration-mapping/` if synced) for the full priority list:
`manifest.v3`, `node.ndf`/`node.idf`, `flow.xml`, `java.frag` + `code/source`, IS document
types/WSDL/XSD/DTD, adapter/notification/connection metadata, triggers and messaging
config, schedulers, ACLs, and sanitized package config/global variables.

## Usage

```
/source-connect
```
then choose **webMethods**, then the package subfolder name, e.g. `CustomerOrderPkg`.

## How flows are consolidated

Put the whole package (all its flow services) in one subfolder. The accelerator builds a call
graph: each integration entry point (a flow no other flow calls, or a manifest startup
service) becomes **one** Boomi process, with its single-use callee flows folded in; flows
shared by two or more integrations become common subprocesses. Check the proposed grouping in
`/migration-plan`; override entry points with `python scripts/webmethods_parser.py <pkg> --entry <service>`.

An entry service that no trigger or web-service descriptor starts, and that isn't a startup
service, has an unknown trigger (BLOCKER) until you say how it is started. An `INVOKE` of a
service in another package is also a BLOCKER until that package is added here, or you tell
`/migration-plan` how the call is replaced (for example, by an existing Boomi process).
