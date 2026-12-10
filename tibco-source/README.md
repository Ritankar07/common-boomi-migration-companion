# tibco-source/

Drop your TIBCO BusinessWorks project(s) here, one subfolder per project. Selected via
`/source-connect` after choosing "TIBCO" as the source platform. BW 5.x and BW 6.x / CE are both
supported.

## What to put here

Put the **complete** project here, not hand-picked files. Cross-process Call Process
references, shared resources, global variables, service bindings and schemas are all needed for
a correct migration.

**BW 5.x:** the TIBCO Designer project folder (the one holding `vcrepo.dat`), saved in
multi-file format:
```
tibco-source/
  OrderProject/
    vcrepo.dat
    Processes/Orders/CreateOrder.process      # any folder depth; spaces in names are fine
    Processes/Common/Audit.process
    Services/OrderService.serviceagent         # SOAP Service Agents (operation -> process)
    Shared/*.sharedjdbc *.sharedhttp *.sharedjmscon *.sharedjmsapp *.sharedftp *.sharedvariable ...
    Schemas/*.xsd *.wsdl *.dtd
    defaultVars/defaultVars.substvar           # global variables
    defaultVars/DB/defaultVars.substvar        # -> DB/URL, DB/Password, ...
```
If the Call Process targets live in a library project (`*.projlib`) or another project, add
that project too. Otherwise each such call is a BLOCKER (or a placeholder process if you ask for
one with `MODIFY PLAN: <gap id> placeholder`).

**BW 6.x / CE:** the application module, its `.application` project and any shared modules
it uses, as exported from TIBCO Business Studio:
```
tibco-source/
  OrderBW6/
    OrderService/                              # application module
      META-INF/module.bwm                      # components, REST/SOAP service bindings, module properties
      META-INF/MANIFEST.MF  META-INF/*.substvar
      Processes/<package>/*.bwp
      Resources/<package>/*.jdbcResource *.jmsConnResource *.httpConnResource *.httpClientResource ...
      Schemas/*.xsd   Service Descriptors/*.wsdl *.json (Swagger / OpenAPI)
    OrderService.application/META-INF/TIBCO.xml  default.substvar
    OrderCommon/                               # shared module, if processes call into it
```

**Only an archive?** Put the `.ear` (BW 5 or BW 6), module `.jar` or a `.zip` export here.
The parser unpacks it into `.migration-staging/_tibco_unpacked/` when the folder holds no
process files. A BW 5 project saved as a single-file XML repository (`.dat`) must be saved in
multi-file format first.

**Credentials:** remove or sanitize them before committing. Endpoints and secrets are never
read or migrated. Only the resource names, their type, the database vendor and the global
variables / module properties they use are recorded. In Boomi they become `<PLACEHOLDER_*>`
values set through environment extensions.

## How processes are grouped

`scripts/tibco_parser.py` builds a call graph over all processes, then decides as follows.
- **Entry points:** each process with a starter is an integration and becomes one
  `MAIN_<Name>` Boomi process. So is each process that nothing else calls. Starters include
  HTTP, JMS, timer, file, SOAP or REST service, a BW 5 Service Agent operation and a BW 6
  `module.bwm` component.
- **Called processes:** one used by a single integration is folded into it. One shared by 2+
  integrations becomes a `Common_<name>` subprocess.

Override entry points with `python scripts/tibco_parser.py <project> --entry <process.name>`.
To check what the parser found:
```
python scripts/tibco_parser.py tibco-source\OrderProject --outline
```

## Usage

```
mkdir tibco-source\OrderProject
(copy the project contents in, then in Copilot Chat:)
/source-connect          -> choose 4 (TIBCO) -> OrderProject
/analyze
```
