<!-- Source-specific guide. Loaded by the prompts when source_type == "microservice".
     Edit this file freely: it affects ONLY Java / .NET / Python microservice migrations.
     Cross-source rules live in ../copilot-instructions.md. -->

# Java / .NET / Python Microservice → Boomi — Source Guide

The source is application code: REST APIs, scheduled jobs and message listeners. It comes from
`microservice-source/<subfolder>/`, copied in by hand (`/source-connect`) or cloned from Git
(`/repo-connect`, with the commit SHA recorded). The goal is a well-designed Boomi integration
that does what the service does. It is not a line-by-line port of the code.

## Source artifact model

| Language | Entry points the parser finds | Build / config |
|---|---|---|
| Java / Kotlin | `@RestController` / `@Controller` + `@RequestMapping` / `@Get|Post|Put|Delete|PatchMapping`, JAX-RS `@Path` + `@GET…`, `@Scheduled`, `@KafkaListener`, `@JmsListener`, `@RabbitListener`, `@SqsListener` | `pom.xml`, `build.gradle(.kts)`, `application*.yml/properties` |
| C# / .NET | `[ApiController]` / `ControllerBase` + `[Route]` + `[HttpGet…]`, minimal APIs (`app.MapGet…`), `BackgroundService` / `IHostedService`, Azure Functions triggers | `*.csproj`, `appsettings*.json` |
| Python | FastAPI (`@app.get`, `APIRouter(prefix=…)`), Flask (`@app.route`, Blueprints), Celery tasks, APScheduler / `schedule`, Kafka consumers | `requirements.txt`, `pyproject.toml`, `.env`, `settings.py` |

`scripts/microservice_parser.py` follows each entry point into the code it reaches (same class
plus injected services, two levels deep; interface → single implementation) and records:
- **I/O operations** in order;
- **decisions, loops** and try/catch;
- **transactions**;
- **contracts:** DTO / record / POCO / pydantic fields;
- **field mappings:** MapStruct `@Mapping`, AutoMapper `ForMember`, `setX(getY())`,
  `Prop = src.Prop`, dict literals;
- **the error-to-status mapping** (`@ControllerAdvice` / `@ExceptionHandler` + `@ResponseStatus`,
  `HTTPException(status_code=…)`, `NotFound()` / `BadRequest()`);
- **config keys**, never their values.

It is static and best-effort. `/analyze` also reads the code with `@workspace`.

## Construct → Boomi target

| Source pattern | Boomi target |
|---|---|
| Controller endpoint (Java / .NET / Python) | `LISTENER_<Handler>` (WSS operation or API Service Component) → `MAIN_<Handler>` (Passthrough). One API Service Component per controller with RESTful resource paths. |
| `RestTemplate` / `WebClient` / Feign / `HttpClient` / `requests` / `httpx` | HTTP Client connector operation (preferred over REST Client). Feign `name` / config key → `CONN_<System>`. |
| `JdbcTemplate` / JPA repository / `EntityManager` / EF `DbContext` / `SqlCommand` / Dapper / SQLAlchemy / psycopg2 | Database (V2) connector operation |
| `KafkaTemplate` / `KafkaProducer` / `@KafkaListener` | Event Streams connector (produce / listen). Not JMS. |
| `JmsTemplate` / `@JmsListener` / `RabbitTemplate` / `ServiceBusClient` / `pika` | JMS (or the matching messaging) connector |
| `Files` / `File.*` / `open()` / FTP / SFTP / S3 / Blob | Disk V2 / FTP / SFTP / S3 connector |
| `JavaMailSender` / `SmtpClient` / `smtplib` | Mail connector |
| Redis / `IMemoryCache` | Document Cache (or an external cache via connector) |
| `ObjectMapper` / `JsonSerializer` / `json.loads` / pydantic | JSON Profile + Map (implicit) |
| JAXB / `XmlSerializer` / ElementTree | XML Profile + Map |
| MapStruct / AutoMapper / setter chains | One Map per input message |
| `if/else`, `switch` | Decision / Route |
| `for`, `forEach`, `stream()` over a collection | Document flow (split documents) or Map looping. Not a Process Route. |
| `Parallel.ForEach`, `CompletableFuture`, `asyncio.gather` | Branch / Flow Control (parallel units) |
| `try/catch`, `@ControllerAdvice` | Try/Catch. The status mapping goes on the listener's error response. |
| `@Transactional` / `TransactionScope` | Controlled paths, DB-level transaction or idempotent design (AMBER) |
| `@Scheduled(cron)` / `BackgroundService` / APScheduler / `[TimerTrigger]` | Process schedule on `MAIN_` (verify timezone and concurrency) |
| Business algorithm in code | Native shapes / map functions first. Groovy only as a last resort (AMBER). |
| Config keys (URLs, hosts, credentials) | Connection fields / environment extensions as `<PLACEHOLDER_*>` (values never read) |

**WSS vs API management (LTM Interop convention).** Use WSS for internal service-to-service
calls: a simple REST/SOAP listener on the Atom, with no gateway. Use API management for any
external-facing or Entra-ID-protected API: JWT, rate limiting, Shared Server.

## Scoring (per integration and six dimensions)

- **GREEN:** stateless request/response, CRUD, file transfer / ETL, queue patterns, simple
  routing, format conversion, scheduled batch, OAuth client-credential chaining.
- **AMBER:** transactions, complex business rules (Groovy), regex, parallel / async,
  high-frequency real-time (>100 TPS: consider Molecule scaling), OAuth PKCE / device code.
- **RED (BLOCKER until a redesign is agreed):** WebSocket / SSE streaming, ML inference,
  persistent session state, native OS calls, UI rendering, media streaming, Kafka-scale stream
  processing.

Don't promote AMBER to GREEN to be optimistic.

## Microservice-specific gaps

| Finding | Severity |
|---|---|
| Endpoint reaches no recognisable I/O (logic in a library / base class / reflection) | BLOCKER until the logic is identified |
| Request / response type not defined in the repo | BLOCKER (contract unknown): supply the schema or the source |
| HTTP call whose target system can't be named | BLOCKER (system unknown): name it, and its URL becomes a placeholder |
| Health / liveness endpoint | REVIEW: usually dropped (the runtime provides it) |
| Hard-coded credential literals | PLACEHOLDER. Reported by location, never echoed. Recommend rotation. |
| Shared I/O service method (Common_ candidate) | REVIEW: decide `Common_` vs per-integration |

## Naming

`MAIN_<Handler>` (e.g. `MAIN_CreateOrder`; prefixed with the controller only on collision),
`LISTENER_<Handler>` and `Common_<ServiceMethod>`. Other components follow the production
standards naming (`CONN_`, `MAP_<Source>_TO_<Target>`, `<Entity>_<Direction>_<Format>`
profiles, `PP_`, `XREF_`, `CACHE_`).

## Main process rule (MAIN_) and source-coverage check

- One `MAIN_<Handler>` per endpoint / job / listener, holding all of its logic and mappings.
  Only functionality shared by 2+ integrations is a `Common_` subprocess. APIs get a thin
  `LISTENER_` that wraps `MAIN_` (Passthrough Start).
- `/migration-plan` fills `MigrationPlan/coverage.json`, and `coverage_verifier.py check` must
  PASS before `APPROVE PLAN`. After approval `/migrate` only reports coverage.

## Mapping rule: one Map per input message

Field-level transformations and external lookups for one input message go into **one Boomi
Map**, with the calls made inside it. Fall back to separate maps only when a call changes the
document structure, and record why.

## Error handling and auditing on every process

Every process gets the production pattern in `.github/boomi-production-standards.md`:
- a Try/Catch on every process;
- `MAIN_` audits START / END / ERROR (metadata only) and calls the ERROR HANDLER on the catch
  path, through the common handlers in `handlers.json` (Process Route) or `[PLACEHOLDER]` Notify
  slots;
- `Common_` re-throws to its caller;
- `LISTENER_` returns the mapped error response, using the source's `@ControllerAdvice` /
  `HTTPException` statuses.

`process_quality.py` enforces this before push.

## Missing values → placeholders; missing logic → placeholder process or BLOCKER (no skeletons)

- **Placeholder** (built and tracked via `scripts/placeholder_registry.py`): base URLs, hosts,
  connection strings, credentials, API keys, queue / topic names and other config values.
- **Missing logic** (gap reported for the architect): business logic outside
  the repo, unknown request/response structures, unnamed target systems, RED patterns.
  Each is built as a `PLACEHOLDER_<Subject>_<gap id>` **placeholder process** with a note in the
  missing step's place, and the rest of the integration is built (C22). The integration is not
  built only when most of its logic is unknown (above C22, default 50%) or there is nothing to
  put a placeholder in. A gap about a well-known application (Salesforce, SAP, ServiceNow, ...)
  is first looked up in the official vendor and Boomi documentation in `/analyze`.
  Nothing is generated as a skeleton, dummy process or stub. Never guess, never fabricate.
