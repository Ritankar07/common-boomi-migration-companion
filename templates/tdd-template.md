# Technical Design Document — {{ITEM_NAME}}

## 1. Overview
{{ITEM_PURPOSE}}

## 2. Source Structure ({{SOURCE_PLATFORM}})
- IIB: Application: {{APPLICATION_NAME}} / Message Flows: {{MSGFLOW_FILES}} / Subflows: {{SUBFLOWS}} / ESQL Modules: {{ESQL_MODULES}} / JavaCompute Classes: {{JAVA_CLASSES}} / DFDL Schemas: {{DFDL_SCHEMAS}}
- webMethods: Package: {{PACKAGE_NAME}} / FLOW Services: {{FLOW_SERVICES}} / Java Services: {{JAVA_SERVICES}} / Document Types: {{DOCUMENT_TYPES}}
- TIBCO: Project: {{PROJECT_NAME}} / BW Version: {{BW_VERSION}} / Entry Processes: {{ENTRY_PROCESSES}} / Called Processes: {{CALLED_PROCESSES}} / Shared Resources: {{SHARED_RESOURCES}}
- TDD: Source TDD: {{SOURCE_TDD_FILES}} / Integrations: {{INTEGRATIONS}} / Deviations from the TDD: {{DEVIATIONS}} / Open placeholders: {{PLACEHOLDERS}}
- Celigo: Integration: {{INTEGRATION_NAME}} / Flows: {{FLOWS}} / Exports/Imports: {{EXPORTS_IMPORTS}} / JS Hooks: {{JS_HOOKS}}
- Microservice: Service: {{SERVICE_NAME}} / Language & framework: {{FRAMEWORK}} / Repository & commit: {{REPO_AND_COMMIT}} / Endpoints, jobs, listeners: {{ENTRY_POINTS}} / DTOs: {{DTOS}}
(fill in only the section for the relevant source platform)

## 3. Target (Boomi) Structure
- Processes: {{LISTENER_PROCESS}} / {{MAIN_PROCESS}} / Common subprocesses called: {{COMMON_SUBPROCESSES}}
- Output folder: `migration-output/{{PROJECT_SHORT}}_{{INTERFACE}}/` (shared components: `{{PROJECT_SHORT}}_Shared/`)
- Source coverage: {{COVERAGE_STATUS}} (from `coverage_verifier.py`)
- Connectors: {{CONNECTORS}} (HTTP Client vs REST Client per `copilot-instructions.md`)
- Maps: {{MAPS}}
- Profiles: {{PROFILES}}
- API Service Component (if applicable): {{API_SERVICE_DETAILS}}

## 4. Component / Shape Mapping
{{MAPPING_TABLE}}

## 5. Transformation / Custom-Logic Translation Notes
{{TRANSLATION_NOTES}}

## 6. Error Handling, Audit, and Listener Architecture
- Error handling pattern applied: {{ERROR_HANDLING_SUMMARY}}
- Audit (START / END / ERROR, metadata only) — handler and how to replace placeholder slots: {{AUDIT_SUMMARY}}
- Error handler (Process Route / placeholder) and catch-path behaviour: {{ERROR_HANDLER_SUMMARY}}
- Listener → MAIN_ (Passthrough) architecture (listener/API only): {{LISTENER_ARCHITECTURE_SUMMARY}}

## 6a. Not Built (blocked integrations and the information required)
{{BLOCKED_SUMMARY — from readiness.json / gap-report.md}}

## 7. Placeholders Requiring Attention
{{PLACEHOLDER_SECTION — from placeholder_registry.report_section()}}

## 8. Open Items Carried From /migration-plan
{{OPEN_ITEMS}}

## 9. Deployment
- Environments: {{ENVIRONMENTS}}
- Rollback plan: {{ROLLBACK_PLAN}}
