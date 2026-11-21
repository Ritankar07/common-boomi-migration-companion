# tibco-source/

Drop your TIBCO BusinessWorks project(s) here — one subfolder per project (or per exported
archive, extracted). Selected via `/source-connect` after choosing "TIBCO" as the source
platform. BW 5.x and BW 6.x / CE are both supported.

## Convention

```
tibco-source/
  OrderProject/                      # BW 5.x project (Designer export / VCS checkout)
    Processes/
      Orders/CreateOrder.process
      Common/Audit.process
    Schemas/*.xsd  *.wsdl  *.dtd
    *.substvar                       # global variables (sanitized)
    Shared/*.sharedjdbc *.sharedhttp *.sharedjmscon *.httpConnection ...
  OrderModule/                       # BW 6.x / CE application module
    Processes/app/Main.bwp
    Schemas/*.xsd  *.wsdl
    META-INF/ module descriptors, *.substvar
```

Prefer complete project directories over hand-picked files: cross-process `Call Process`
references, shared resources and global variables are needed for a correct migration.
Remove or sanitize credentials before committing — endpoints and secrets are never migrated;
they become `<PLACEHOLDER_*>` values in Boomi.

## How processes are grouped

`scripts/tibco_parser.py` builds a call graph over all processes. Each process with a
starter (HTTP/JMS/timer/file/SOAP event source or BW6 receive) or that nothing else calls is
an **integration** and becomes one `MAIN_<Name>` Boomi process; single-use called processes
are folded into it; processes shared by 2+ integrations become `Common_<name>` subprocesses.
Override entry points with `python scripts/tibco_parser.py <project> --entry <Process.Name>`.

## Usage

```
mkdir -p tibco-source/OrderProject
# copy the project contents in, then in Copilot Chat:
/source-connect          → choose 4 (TIBCO) → OrderProject
/analyze
```
