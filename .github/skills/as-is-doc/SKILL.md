---
name: as-is-doc
description: Optional. Document the legacy source as it runs today, after /analyze - an overview, one page per integration with a simple flow diagram, its steps, ingress and egress, downstream application calls and error handling - then offer editable draw.io diagrams of the complete data flows, orchestration logic, ingress/egress and downstream calls. Use when asked for as-is documentation, current-state diagrams, or draw.io flows of the source.
argument-hint: "[integration names]"
---

# /as-is-doc

Optional, at any point after `/analyze`. It documents the **source as it is**, not the Boomi
design (that's the blueprint and `/document`). It reads the analysis
(`.migration-staging/<plan-key>/MigrationPlan/source-ir.json`) and never changes the source.

## Steps

1. **Check `/analyze` has run** for the connected source (the plan key is in
   `.migration-staging/_inventory/session.json`; `python scripts/output_layout.py plan-key`
   prints it). If not, say so and stop.

2. **Write the as-is documents**, for all integrations or the ones named:
   ```
   python scripts/asis_doc.py --flow-name <plan-key> [--integration MAIN_x ...]
   ```
   This writes, to `.migration-staging/<plan-key>/AsIs/`:
   - `as-is-overview.md`: the source, every integration (trigger, steps, downstream calls,
     complexity), a landscape diagram of integrations and systems, shared logic, connections
     and open points;
   - `as-is-<MAIN_x>.md` per integration: the trigger, a **simple flow diagram** (Mermaid),
     the steps in execution order (nested where the source nests), ingress and egress with
     protocols, downstream application calls in call order, error handling, data contracts
     and open points.

3. **Present it briefly:** a few lines per integration (trigger, number of steps, the systems it
   reads from and writes to, number of downstream calls), the simple flow diagram of the first
   or most complex integration, and the file links. Where the analysis couldn't tell something
   (an unknown trigger, a call target not in the source), say so; don't fill it in.

4. **Ask once** (this is the one question this skill asks):
   > Do you want editable draw.io diagrams as well? They cover the complete data flows, the
   > orchestration logic, ingress/egress, and the downstream application calls, one file per
   > integration plus a landscape of all integrations.

   Options: all of them / only some views (data flow, orchestration, ingress-egress,
   downstream) / only some integrations / no.

5. **If yes**, generate them:
   ```
   python scripts/asis_doc.py --flow-name <plan-key> --drawio [--views dataflow,orchestration,ingress-egress,downstream] [--integration MAIN_x ...]
   ```
   - `as-is-<MAIN_x>.drawio`: one page (tab) per view;
   - `as-is-landscape.drawio`: all integrations and the systems they touch.
   They open in VS Code with the recommended **Draw.io Integration** extension, or in
   diagrams.net. Every shape is editable; the layout is a starting point, so tell the
   architect they can rearrange it.

6. **Finish** with the file list. Mention that `/migrate` Step 0 copies each interface's as-is
   files into `migration-output/<folder>/Documentations/as-is/`, and that re-running this skill
   after a new `/analyze` refreshes them.

## Notes

- **Diagram rendering:** the Mermaid diagrams render in GitHub and in VS Code's Markdown
  preview with the recommended **Markdown Preview Mermaid Support** extension.
- **Protocol labels:** these (HTTP / REST, SOAP, Database, Messaging, File / FTP, Mail,
  Salesforce, SAP, Schedule) come only from the source's own text. The Boomi target in the
  analysis is never used here. "Application" means the source didn't say.
- **Scope:** as-is documents are read-only and need no Boomi credentials.
