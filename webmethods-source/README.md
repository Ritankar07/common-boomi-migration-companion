# webmethods-source/

Drop your IBM webMethods Integration Server source here, in one subfolder per project. Any of
these works (the parser finds every package inside):

- one package folder (`<Package>/manifest.v3`, `ns/`, `code/`, ...);
- several packages, e.g. an integration package and the common / utility package it uses:
  `<Project>/OrderMgmt/`, `<Project>/CommonFramework/`;
- an Integration Server packages folder: `<Project>/IntegrationServer/instances/default/packages/`;
- a project repository, e.g. the official sample layout `assets/IS/Packages/<Package>/`, or one
  Git repository per package (Local Service Development);
- package ZIPs: Designer "Export package", or Deployer / Asset Build Environment composites
  (`<Package>.zip` with `<Package>.acdl`).

```
webmethods-source/
  OrderProject/
    OrderMgmt/                 integration package
      manifest.v3              XML: startup services, requires CommonFramework
      ns/OrderMgmt/api/orders/_post/flow.xml + node.ndf    (REST resource)
      ns/OrderMgmt/process/createOrder/flow.xml + node.ndf
      ns/OrderMgmt/java/calcTax/java.frag + node.ndf
      code/source/OrderMgmt/java.java                      (Java services of folder OrderMgmt.java)
    CommonFramework/           common package (error handling, logging, utilities)
      manifest.v3
      ns/CommonFramework/error/handleError/...
      ns/CommonFramework/util/formatDate/...
```

**Include the common packages.** The IS namespace is server-wide, so a flow that INVOKEs
`CommonFramework.util:formatDate` needs `CommonFramework` here too. Packages listed in a
`manifest.v3` `requires` but missing from the folder are reported. Product packages (`Wm*`,
such as WmPublic) are not needed and are skipped if present.

**Scheduled tasks are not in packages.** Integration Server keeps them in its database (or a
Deployer `isconfiguration` composite). A startup service that registers a task with
`pub.scheduler:add*Task` is read; otherwise say how each entry service is started.

Prefer complete packages (or full exported ZIPs) over hand-picked files. See the mapping
document's "Mandatory webMethods Assets" table (`references/migration-mapping/` if synced)
for the full priority list.

## Usage

```
/source-connect
```
then choose **webMethods**, then the package subfolder name, e.g. `CustomerOrderPkg`.

## How flows are consolidated

The parser builds one call graph over all packages. Each integration entry point (a flow
nothing else calls, a startup service, or a service a trigger, REST folder, web-service / REST
descriptor or registered schedule starts) becomes **one** Boomi process, with its single-use
callee flows folded in. Flows shared by two or more integrations, typically those in the
common package, become `Common_` subprocesses. Library services are never entry points on
their own. Check the grouping in `/migration-plan`; override entry points with
`python scripts/webmethods_parser.py <folder> --entry <service>`.

An entry service with no trigger, REST folder, descriptor or schedule is built without a
listener or schedule until you say how it is started. An `INVOKE` of a service that is in none
of the packages here is a gap: add that package, or tell `/migration-plan` how the call is
replaced (for example, by an existing Boomi process).
