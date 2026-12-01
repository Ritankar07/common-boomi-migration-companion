# tdd-source/

Drop a Technical Design Document (TDD) here — one subfolder per project — and build Boomi
processes from it. There is no legacy code to migrate: the TDD is the requirement. Selected via
`/source-connect` → "5. TDD".

## Accepted inputs

`.md` / `.txt` (most reliable), `.docx` (headings, lists and tables are read), `.pdf` (text via
`pdftotext`; headings and tables are rebuilt best-effort — a verification note is raised, and
Markdown/DOCX is more reliable). **Data-mapping files** the TDD refers to — `.xlsx` / `.xlsm` /
`.csv` (not legacy `.xls`) — go in the same folder. Start from
[`templates/tdd-input-template.md`](../templates/tdd-input-template.md).

```
tdd-source/
  OrderPlatform/
    order-platform-tdd.md      # or .docx / .pdf
    Order_Mapping.xlsx         # data-mapping workbook referenced by the TDD (one sheet per integration/map)
    schemas/order.json         # optional: referenced schemas / samples
```

## What the parser reads

| TDD section | Becomes |
|---|---|
| `### Integration: <Name>` | one `MAIN_<Name>` Boomi process |
| `### Common: <Name>` | one `Common_<Name>` subprocess, called via `[call: <Name>]` |
| Trigger line | Start shape (api / schedule / listener / file) |
| Process Flow (numbered steps) | process shapes (decision, loop, connector, map, call, error, reply) |
| Mappings table, or Excel/CSV mapping sheet | Boomi Map field rules (one Map per input message) |
| Systems and Connections table | connections (credentials always `<PLACEHOLDER_*>`) |
| Data Contracts table | profiles |
| Error Handling / Test Scenarios | error-handling design / `/unittest` cases |

Anything missing, vague or contradictory is **not guessed**: it goes into the gap report and
is a BLOCKER for that integration (it isn't built until the TDD is completed); missing
connection properties, credentials and endpoints become `<PLACEHOLDER_*>` values.

## Mapping workbooks

Header row needs a **Source** and a **Target** column; optional columns: Transformation/Rule,
Default, Lookup, Condition, types, Required. Name each sheet after the integration (or mention the
sheet/file in that integration's section of the TDD) so it is assigned automatically. Sheets named
Cover/Notes/History are skipped. Unassignable sheets are kept as `(unassigned)` and flagged.

## Usage

```
mkdir tdd-source\OrderPlatform       (then add the TDD)
/source-connect   → 5 (TDD) → OrderPlatform
/analyze → /select-flows → /migration-plan → (APPROVE PLAN) → /migrate
```
