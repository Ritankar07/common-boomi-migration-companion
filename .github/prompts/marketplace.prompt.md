---
name: marketplace
description: "Search Boomi Marketplace before hand-migrating a connector/integration pattern"
agent: agent
argument-hint: "<search term>"
---

# /marketplace <search term>

## Goal
Check whether Boomi Marketplace already has a connector or accelerator that covers what a
source construct (an IIB node/ESQL block, a webMethods adapter service, a TIBCO JDBC/JMS/SOAP activity, a Celigo
connection/export/import) is doing, before generating custom logic for it.

## Steps

1. Invoke `scripts/boomi_marketplace.py --search "<term>"` (e.g. the external system name
   from an `MQOutput`/`HTTPRequest` node, or a known integration pattern).
2. Present matching Marketplace listings: name, description, connector type, install command.
3. If a match is a strong fit, recommend installing it instead of hand-building a Connector
   Shape/custom extension, and note the substitution in the flow's blueprint.
4. If installed, invoke the listed `gh skill install` or Marketplace install step and record
   it in `preferred_connections.md`.

## Notes
- Always check Marketplace for RED-flagged custom-logic constructs (IIB JavaCompute,
  webMethods Java services, Celigo JavaScript hooks) calling named external systems (SAP,
  Salesforce, mainframe/CICS, etc.) before recommending a Custom Extension — a maintained
  connector is preferable to hand-rolled integration code.
