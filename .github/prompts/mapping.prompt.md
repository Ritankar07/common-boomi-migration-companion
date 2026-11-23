---
name: mapping
description: "Build or fix a single Boomi Map component from source transformation logic (ESQL/JavaCompute, FLOW MAP/Java, or Celigo mapping/JS)"
agent: agent
argument-hint: "<name> [component-name]"
---

# /mapping <name> [component-name]

## Goal
Produce (or repair) one Boomi Map component's field-to-field and function logic, either
standalone or as a sub-step of `/migrate` — source-agnostic.

## Source guide (load first)
Take the session's `source_type` (set by `/source-connect`; also the `source_type` in `.migration-staging/_inventory/session.json`, also the first line of `.migration-staging/_inventory/repo-inventory.md`), then load
**`.github/sources/<source_type>.md`** (`iib`, `webmethods`, `celigo`, `tibco`, `tdd` or `microservice`) before doing
anything else. It holds that platform's artifact model, construct→Boomi tables, scoring,
redesign guidance and placeholder rules. Never apply another platform's guide.

## Steps

1. Identify the source, per platform:
   - **IIB**: an ESQL `Compute` node's `SET`/`CREATE FIELD` statements, or a pure-mapping
     JavaCompute node's field assignments.
   - **webMethods**: a `MAP` step's pipeline transformations from `flow.xml`, or a
     pure-mapping Java service's field assignments.
   - **Microservice**: the DTO → entity / request conversions the handler reaches (MapStruct `@Mapping`, AutoMapper `ForMember`, setter chains, property / dict assignments) and the request / response DTO fields.
   - **TDD**: the integration's Mappings table or the Excel/CSV data-mapping sheet the TDD refers to (source field → target field → rule/default/lookup/condition), plus any mapping steps in its Process Flow — one Map per input message; rules the TDD omits become `<PLACEHOLDER_*>`.
   - **TIBCO**: a Mapper/Assign/XSLT activity's input bindings (XPath expressions), including per-field service calls — design one Map per input message.
   - **Celigo**: an import's `mapping.fields` (extract/generate/lookup/conditional pairs).

2. Build the source and destination profile field trees (from the relevant contract in the
   `IntegrationIR` — IIB DFDL/XSD, webMethods IS document type, TIBCO XSD/WSDL schema, or Celigo file
   definition/sample — or from message/pipeline references otherwise).

3. For each field assignment, choose:
   - Direct field-to-field link, if it's a straight copy.
   - A Boomi Map function (String, Numeric, Date, Cleansing, Custom Scripting) if the
     source expression applies transformation.
   - A looping function if the assignment is inside a repeating-group loop (IIB ESQL `FOR`,
     webMethods `LOOP`/`REPEAT`, or a Celigo mapping over an array).
   - A Cross Reference or Cache lookup if the source uses a Celigo lookup or an IIB/
     webMethods reference table, per the "Lookup" row of the relevant mapping table.

4. Flag any expression that doesn't map to a standard Boomi Map function for Groovy
   scripting instead, and note it explicitly rather than approximating.

5. Any field with no source value available becomes a placeholder via
   `scripts/placeholder_registry.py` (never hand-written), not a blocked mapping.

6. Write/update the Map component XML under
   `migration-output/<folder>/maps/` (see `boomi_common.COMPONENT_TYPE_SUBFOLDER`).

7. Summarize the field count mapped directly vs. via function vs. flagged for review.

## Notes
- Called automatically by `/migrate` for any Map with more than a trivial field count; can
  also be invoked directly by the architect to iterate on one map without regenerating the
  whole item.
