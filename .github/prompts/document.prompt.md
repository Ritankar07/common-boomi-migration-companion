---
name: document
description: "Generate TDD, mapping spec, and migration report (Markdown or Confluence)"
agent: agent
argument-hint: "<flow-name> [--confluence]"
---

# /document <flow-name> [--confluence]

## Goal
Produce the standard documentation set for a migrated item, from the blueprint, generation
summary, and validation report already on disk — source-agnostic.

## Steps

1. Assemble a **Technical Design Document (TDD)** from `templates/tdd-template.md`: overview,
   source structure (IIB message flow / webMethods package+FLOW service / TIBCO
   project+processes / TDD (the source TDD is the requirement — produce the
   **as-built** TDD and note any deviations/placeholders) / Celigo integration+flow, whichever applies), target Boomi structure, component mapping table,
   transformation-logic translation notes, open items carried over from `/migration-plan`.
2. Assemble a **Mapping Specification** from `templates/mapping-spec-template.md`: every
   field-level mapping produced by `/mapping`, source field → target field → transform.
3. Assemble a **Migration Report**: score at analysis time, items included, the full
   `migration_validator.render_report()` output from the last `/migrate` run, and
   `placeholder_registry.report_section()` listing every placeholder that needs attention.
4. Write all to `migration-output/<folder>/Documentations/` as Markdown, and test cases
   to `migration-output/<folder>/TestCases/` (see `/unittest`).
5. If `--confluence` is passed, invoke `scripts/confluence_push.py` to publish each document
   as a page under the configured Confluence space, linking them together.

## Notes
- Documentation generation never re-reads credentials into the output — link to the
  connection by name/folder, never by token. Placeholder values (`<PLACEHOLDER_...>`) are
  fine to include verbatim since they're not real values by design.
