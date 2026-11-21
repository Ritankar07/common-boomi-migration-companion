# {{PROJECT_TITLE}} — Technical Design Document (→ Boomi)

> Author this document (or have Copilot help you) in this structure, then place it in
> `tdd-source/<subfolder>/` and run `/source-connect` → "TDD". The parser reads
> these headings; anything missing becomes a gap-report entry and a `<PLACEHOLDER_*>`.
> `.md`, `.docx` and `.pdf` are accepted (Markdown gives the most reliable result). Large field-level
> mappings can live in an Excel/CSV file in the same folder instead — name the file (and sheet) in the
> integration's Mappings section, e.g. "Mappings: see `Order_Mapping.xlsx`, sheet `CreateOrder`"; columns:
> Source Field | Target Field | Transformation/Rule | Default | Lookup | Condition.

## 1. Overview
{{Business purpose, scope, stakeholders, volumes, SLAs}}

## 2. Systems and Connections
| Name | Type | Direction | Auth | Endpoint / Notes |
|---|---|---|---|---|
| {{CRM}} | REST API | outbound | OAuth2 | {{base URL — or leave blank for a placeholder}} |
| {{ERP}} | Database | outbound | basic | {{host/schema}} |

(Types: REST API, SOAP, Database, SFTP, JMS/Queue, Kafka, Mail, SAP, Salesforce, … Never put
secrets here — credentials become `<PLACEHOLDER_*>` / environment values.)

## 3. Data Contracts
| Name | Format | Schema / Sample | Notes |
|---|---|---|---|
| {{OrderRequest}} | JSON | {{path or inline sample}} | {{cardinality / required fields}} |

## 4. Integrations

### Integration: {{Create Order}}
- Trigger: {{api | schedule | listener | file | manual}} — {{details: path/verb, cron, queue, folder}}
- Description: {{what it does}}

#### Process Flow
1. Receive the order request ({{OrderRequest}}).
2. [call: Common Audit] Log the incoming request.
3. Validate mandatory fields; if invalid, return 400 with the error list.
4. Map the request to the ERP order structure.
5. Insert the order into {{ERP}}.
6. For each order line, look up the product in {{CRM}} and enrich.
7. Return 201 with the order id.

#### Mappings
| Source field | Target field | Transformation / Rule |
|---|---|---|
| orderId | ORDER_NO | copy |
| customer.name | CUST_NAME | uppercase |

#### Error Handling
- {{What happens on validation failure, downstream failure, retry policy, who is alerted}}

#### Test Scenarios
- {{Happy path; invalid input; downstream timeout; duplicate order}}

## 5. Common Subprocesses
(Functionality used by two or more integrations. Referenced from flows as `[call: <Name>]`.)

### Common: {{Audit}}
#### Process Flow
1. Build an audit record (timestamp, integration, correlation id).
2. Write it to {{Audit store}}.

## 6. Non-Functional Requirements
{{Throughput, latency, retries, security, data retention, monitoring}}

## 7. Deployment
- Environments: {{Dev / Stage / Prod}}
- Open questions: {{anything undecided — each becomes a placeholder rather than blocking}}
