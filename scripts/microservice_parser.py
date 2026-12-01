"""
microservice_parser.py — Java / .NET / Python microservice source -> common_ir.IntegrationIR.

Source comes from microservice-source/<subfolder>/ (/source-connect) or a cloned repository
(/repo-connect -> repo_connect.py clones it into microservice-source/<repo>/).

What it finds (static, best-effort — Copilot reads the code too in /analyze):
  Endpoints     Spring (@RestController / @RequestMapping / @Get|Post|Put|Delete|PatchMapping),
                JAX-RS (@Path + @GET...), ASP.NET Core ([ApiController] / [Route] / [HttpGet...],
                minimal APIs app.MapGet...), FastAPI (@app.get / APIRouter prefix), Flask (@app.route)
  Non-API       @Scheduled, @KafkaListener, @JmsListener, @RabbitListener, @SqsListener;
                BackgroundService / IHostedService, Azure Functions [TimerTrigger]/[ServiceBusTrigger]/...;
                APScheduler / Celery tasks / schedule.every / Kafka consumers
  Per handler   request/response types, path/query params, the code it reaches (same class +
                injected service classes, followed two levels deep), outbound I/O (HTTP, DB,
                messaging, file/S3, mail, cache), decisions/loops, try/catch, @Transactional,
                field mappings (MapStruct @Mapping, AutoMapper ForMember, setX(getY()), Prop = src.Prop)
  Contracts     DTO / record / POCO / pydantic / dataclass fields defined in the repo
  Config        property KEYS only (application.yml/.properties, appsettings*.json, .env,
                settings.py) — values are never read into the IR; hard-coded secrets are
                reported by location, never echoed
  Errors        @ControllerAdvice/@ExceptionHandler + @ResponseStatus, ProblemDetails,
                HTTPException(status_code=...) -> error-response mapping for the listener

Each endpoint / job is ONE integration -> MAIN_<Handler>. Service methods with I/O reached by
2+ integrations are proposed as Common_ subprocesses (REVIEW). Endpoints of one controller are
grouped into one API Service Component proposal.

Usage:
    python scripts/microservice_parser.py microservice-source/order-service [--json] [--outline]
"""

from __future__ import annotations

import console_safe  # noqa: F401  (Windows: never crash on a non-UTF-8 console)
import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import common_ir as ir_mod

SKIP_DIRS = {".git", "node_modules", "target", "build", "bin", "obj", "venv", ".venv", "__pycache__", ".idea",
             ".vscode", "dist", ".gradle", ".mvn", "out", "migrations", "site-packages"}
TEST_HINT = re.compile(r"(^|/)(src/test|tests?|__tests__|[^/]*\.Tests?|[^/]*Tests?\.cs$|test_[^/]*\.py$|[^/]*_test\.py$|[^/]*Test\.java$)", re.I)
LANG_EXT = {".java": "java", ".kt": "java", ".cs": "dotnet", ".py": "python"}

# outbound I/O signals -> (category, Boomi target)
IO_RULES = [
    ("http", r"\bRestTemplate\b|\bWebClient\b|\brestTemplate\.|\bwebClient\.|\bHttpClient\b|\.GetAsync\(|\.PostAsync\(|\.PutAsync\(|\.SendAsync\(|"
             r"\brequests\.(get|post|put|patch|delete|request)\(|\bhttpx\.|\baiohttp\.|\burllib\.request|\bRestClient\b|\bOkHttpClient\b",
     "HTTP Client connector operation (preferred over REST Client)"),
    ("db", r"\bJdbcTemplate\b|\bjdbcTemplate\.|\bEntityManager\b|\bentityManager\.|Repository\.(save|find|delete|exists|count)|\b\w+Repository\.\w+\(|"
           r"\bDbContext\b|\.SaveChanges(Async)?\(|\bSqlCommand\b|\.ExecuteReader|\.ExecuteNonQuery|\bDapper\b|\.Query(Async)?<|"
           r"cursor\.execute|session\.(query|add|commit|execute)|\bpsycopg2\b|\bpymysql\b|\bpyodbc\b|\bsqlalchemy\b",
     "Database (V2) connector operation"),
    ("messaging", r"\bKafkaTemplate\b|kafkaTemplate\.send|\bKafkaProducer\b|\bJmsTemplate\b|jmsTemplate\.|\bRabbitTemplate\b|rabbitTemplate\.|"
                  r"\bServiceBusSender\b|\bServiceBusClient\b|\bIPublishEndpoint\b|\bpika\b|\bboto3\.client\(['\"](sqs|sns)|\bconfluent_kafka\b",
     "JMS / Event Streams connector operation"),
    ("file", r"\bFiles\.(read|write|copy|move|newBuffered)|\bnew File\(|\bFile\.(ReadAll|WriteAll|Copy|Move)|\bopen\([^)]*['\"][rwa]b?['\"]|"
             r"\bFTPClient\b|\bSftpClient\b|\bparamiko\b|\bAmazonS3\b|\bS3Client\b|\bboto3\.(client|resource)\(['\"]s3|\bBlobServiceClient\b|\bBlobClient\b",
     "Disk V2 / FTP / SFTP / S3 connector operation"),
    ("mail", r"\bJavaMailSender\b|\bSmtpClient\b|\bsmtplib\b|\bMimeMessage\b", "Mail connector"),
    ("cache", r"\bRedisTemplate\b|\bIMemoryCache\b|\bIDistributedCache\b|\bredis\.|\bStringRedisTemplate\b", "Document Cache (or external cache via connector)"),
]
RED_RULES = [
    (r"\bSseEmitter\b|\bWebSocket\b|@MessageMapping|\bSignalR\b|\bHub<|StreamingResponse|EventSourceResponse|\bwebsockets\b", "WebSocket / SSE streaming"),
    (r"\btensorflow\b|\btorch\b|\bsklearn\b|\bMicrosoft\.ML\b|\bonnxruntime\b|\bDeepLearning4j\b|\bxgboost\b", "ML inference"),
    (r"\bHttpSession\b|\bISession\b|session\[['\"]", "persistent session state"),
    (r"\bProcessBuilder\b|Runtime\.getRuntime\(\)\.exec|\bProcess\.Start\(|\bsubprocess\.", "native OS calls"),
]
AMBER_RULES = [
    (r"@Transactional|\bTransactionScope\b|BeginTransaction\(|\.begin\(\)\s*$", "transactions"),
    (r"\bPattern\.compile|\bRegex\b|\bre\.(compile|match|search|sub)\(", "regular expressions (Groovy / careful map functions)"),
    (r"\bCompletableFuture\b|\bParallel\.ForEach|\bTask\.WhenAll|\bExecutorService\b|\basyncio\.gather|ThreadPoolExecutor", "parallel / async execution"),
    (r"\bsynchronized\b|\block\s*\(|\bReentrantLock\b|\bthreading\.Lock", "concurrency control"),
]
SECRET_RX = re.compile(r"""(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)\b\s*[:=]\s*["'][^"'${}]{4,}["']""")
HTTP_VERBS = ("GET", "POST", "PUT", "DELETE", "PATCH")


@dataclass
class Handler:
    id: str                 # Class.method / module.function
    kind: str               # api | schedule | listener
    language: str
    file: str
    line: int
    name: str
    verb: str = ""
    path: str = ""
    trigger_detail: str = ""
    request_type: str = ""
    response_type: str = ""
    params: list = field(default_factory=list)
    body: str = ""
    controller: str = ""


def _files(root: Path) -> tuple[list[Path], list[Path]]:
    src, tests = [], []
    for p in root.rglob("*"):
        if not p.is_file() or any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        rel = p.relative_to(root).as_posix()
        if p.suffix in LANG_EXT:
            (tests if TEST_HINT.search(rel) else src).append(p)
    return sorted(src), sorted(tests)


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def _brace_body(text: str, start: int) -> str:
    """Body of the block whose '{' is the first one at/after `start` (Java / C#)."""
    i = text.find("{", start)
    if i < 0:
        return ""
    depth, j, in_str = 0, i, None
    while j < len(text):
        c = text[j]
        if in_str:
            if c == "\\":
                j += 2; continue
            if c == in_str:
                in_str = None
        elif c in "\"'":
            in_str = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[i + 1:j]
        j += 1
    return text[i + 1:]


def _py_body(lines: list[str], def_idx: int) -> str:
    ind = len(lines[def_idx]) - len(lines[def_idx].lstrip())
    out = []
    for ln in lines[def_idx + 1:]:
        if ln.strip() and (len(ln) - len(ln.lstrip())) <= ind and not ln.lstrip().startswith((")", "#")):
            break
        out.append(ln)
    return "\n".join(out)


def _ann_value(ann_args: str) -> str:
    m = re.search(r"""(?:value|path)\s*=\s*\{?\s*["']([^"']*)["']|^\s*\{?\s*["']([^"']*)["']""", ann_args or "")
    return (m.group(1) or m.group(2) or "") if m else ""


def _join(*parts: str) -> str:
    p = "/".join(x.strip("/") for x in parts if x and x.strip("/"))
    return "/" + p if p else "/"


def _unwrap(t: str) -> str:
    """Task<ActionResult<ClaimDto>> -> ClaimDto; ResponseEntity<List<X>> -> List<X>; IActionResult -> ''"""
    t = (t or "").replace(" ", "")
    while True:
        m = re.fullmatch(r"(Task|ValueTask|ActionResult|ResponseEntity|Mono|Flux|Optional|CompletableFuture|Results<.*?>|Ok)<(.+)>", t)
        if not m:
            break
        t = m.group(2)
    return "" if t in ("IActionResult", "ActionResult", "Task", "void", "IResult") else t


def _common_name(method_id: str) -> str:
    cls, meth = method_id.split(".", 1)
    stem = re.sub(r"(ServiceImpl|Service|Manager|Helper|Client|Repository|Impl)$", "", cls)
    return f"Common_{_pascal(stem)}{_pascal(meth)}"


def _pascal(s: str) -> str:
    words = re.findall(r"[A-Z]+(?=[A-Z][a-z]|[^A-Za-z]|$)|[A-Z]?[a-z]+|[A-Z]+|[0-9]+", s)
    return "".join(w[:1].upper() + w[1:] for w in words) or "Unnamed"


# ------------------------------------------------------------------ Java
JAVA_MAP_ANN = re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping\s*(\(([^)]*)\))?")
JAVA_METHOD = re.compile(r"(?:public|protected|private)?\s*(?:static\s+)?(?:<[^>]+>\s*)?([\w<>\[\],.? ]+?)\s+(\w+)\s*\(([^)]*)\)\s*(?:throws [\w., ]+)?\s*\{", re.S)


def _java_handlers(p: Path, text: str, rel: str) -> list[Handler]:
    out: list[Handler] = []
    cls_m = re.search(r"\b(class|interface|record)\s+(\w+)", text)
    cls = cls_m.group(2) if cls_m else p.stem
    is_ctrl = bool(re.search(r"@(Rest)?Controller\b|@Path\s*\(", text))
    base = ""
    if is_ctrl and cls_m:
        head = text[:cls_m.start()]
        bm = list(re.finditer(r"@RequestMapping\s*\(([^)]*)\)|@Path\s*\(\s*\"([^\"]*)\"", head))
        if bm:
            base = _ann_value(bm[-1].group(1)) if bm[-1].group(1) is not None else bm[-1].group(2)
    # annotated methods
    for m in re.finditer(r"((?:@\w+(?:\s*\((?:[^()]|\([^()]*\))*\))?\s*)+)\s*(?:public|protected|private)[^;{]*?\(", text):
        anns = m.group(1)
        sig = JAVA_METHOD.match(text, m.end(1)) or JAVA_METHOD.search(text, m.end(1), m.end(1) + 600)
        if not sig:
            continue
        rtype, name, params = sig.group(1).strip(), sig.group(2), sig.group(3)
        line = text.count("\n", 0, m.start()) + 1
        body = _brace_body(text, sig.end() - 1)
        hid = f"{cls}.{name}"
        mm = JAVA_MAP_ANN.search(anns) if is_ctrl else None
        jx = re.search(r"@(GET|POST|PUT|DELETE|PATCH)\b", anns) if is_ctrl else None
        if mm or jx:
            if mm:
                verb = mm.group(1).upper() if mm.group(1) != "Request" else (
                    (re.search(r"RequestMethod\.(\w+)", mm.group(3) or "") or re.match("(GET)", "GET")).group(1))
                sub = _ann_value(mm.group(3) or "")
            else:
                verb = jx.group(1)
                pm = re.search(r"@Path\s*\(\s*\"([^\"]*)\"", anns)
                sub = pm.group(1) if pm else ""
            req = re.search(r"@RequestBody\s+(?:@\w+\s+)*([\w<>.]+)", params)
            ptypes = re.findall(r"@(PathVariable|RequestParam|RequestHeader|PathParam|QueryParam|HeaderParam)[^)]*?\)?\s*(?:final\s+)?[\w<>]+\s+(\w+)", params)
            out.append(Handler(hid, "api", "java", rel, line, name, verb, _join(base, sub), "", req.group(1) if req else "",
                               _unwrap(rtype),
                               [f"{k}:{v}" for k, v in ptypes], body, cls))
            continue
        sch = re.search(r"@Scheduled\s*\(([^)]*)\)", anns)
        if sch:
            out.append(Handler(hid, "schedule", "java", rel, line, name, trigger_detail=sch.group(1).strip(), body=body, controller=cls))
            continue
        lst = re.search(r"@(KafkaListener|JmsListener|RabbitListener|SqsListener|StreamListener|EventListener)\s*(\(([^)]*)\))?", anns)
        if lst:
            req = re.search(r"([\w<>.]+)\s+\w+\s*(?:,|$)", params)
            out.append(Handler(hid, "listener", "java", rel, line, name, trigger_detail=f"{lst.group(1)} {lst.group(3) or ''}".strip(),
                               request_type=req.group(1) if req else "", body=body, controller=cls))
    return out


# ------------------------------------------------------------------ .NET
def _dotnet_handlers(p: Path, text: str, rel: str) -> list[Handler]:
    out: list[Handler] = []
    for cm in re.finditer(r"((?:\[(?:[^\[\]]|\[[^\]]*\])+\]\s*)*)\s*(?:public\s+)?(?:sealed\s+|abstract\s+|partial\s+)*class\s+(\w+)(\s*:\s*[\w<>, .]+)?", text):
        attrs, cls, bases = cm.group(1), cm.group(2), cm.group(3) or ""
        body = _brace_body(text, cm.end())
        body_off = text.find("{", cm.end()) + 1
        is_ctrl = "ApiController" in attrs or re.search(r"\bController(Base)?\b", bases)
        rm = re.search(r'\[Route\("([^"]*)"\)\]', attrs)
        base = (rm.group(1) if rm else "").replace("[controller]", re.sub(r"Controller$", "", cls).lower())
        if re.search(r"\b(BackgroundService|IHostedService)\b", bases):
            em = re.search(r"(ExecuteAsync|StartAsync)\s*\(", body)
            out.append(Handler(f"{cls}.{em.group(1) if em else 'ExecuteAsync'}", "schedule", "dotnet", rel,
                               text.count("\n", 0, cm.start()) + 1, cls, trigger_detail=f"hosted service ({bases.strip(': ').strip()})",
                               body=body, controller=cls))
            continue
        for mm in re.finditer(r"((?:\[(?:[^\[\]]|\[[^\]]*\])+\]\s*)+)\s*public\s+(?:async\s+)?(?:virtual\s+)?([\w<>\[\],. ?]+?)\s+(\w+)\s*\(([^)]*)\)", body):
            mattrs, rtype, name, params = mm.groups()
            line = text.count("\n", 0, body_off + mm.start()) + 1
            mbody = _brace_body(body, mm.end())
            hv = re.search(r'\[Http(Get|Post|Put|Delete|Patch)(?:\("([^"]*)"\))?\]', mattrs)
            fn = re.search(r"\[(TimerTrigger|ServiceBusTrigger|QueueTrigger|EventHubTrigger|BlobTrigger|HttpTrigger|KafkaTrigger)\s*\(([^)]*)\)", mattrs + params)
            if is_ctrl and hv:
                mr = re.search(r'\[Route\("([^"]*)"\)\]', mattrs)
                sub = hv.group(2) or (mr.group(1) if mr else "")
                req = re.search(r"\[FromBody\]\s*([\w<>.]+)", params)
                rt = _unwrap(rtype)
                out.append(Handler(f"{cls}.{name}", "api", "dotnet", rel, line, name, hv.group(1).upper(), _join(base, sub), "",
                                   req.group(1) if req else "", rt, re.findall(r"\[From(Route|Query|Header)\]\s*[\w<>?]+\s+(\w+)", params),
                                   mbody, cls))
            elif fn:
                kind = "schedule" if fn.group(1) == "TimerTrigger" else ("api" if fn.group(1) == "HttpTrigger" else "listener")
                out.append(Handler(f"{cls}.{name}", kind, "dotnet", rel, line, name, trigger_detail=f"{fn.group(1)}({fn.group(2).strip()})",
                                   body=mbody, controller=cls))
    for mm in re.finditer(r'\b(?:app|group|api|routes)\.Map(Get|Post|Put|Delete|Patch)\(\s*"([^"]*)"\s*,\s*([^;]+);', text):
        verb, path_, rest = mm.groups()
        hname = (re.match(r"\s*(\w+)\.(\w+)\s*\)?\s*$", rest) or re.match(r"\s*(\w+)\s*\)", rest))
        name = hname.group(hname.lastindex) if hname else f"{verb.title()}{_pascal(path_)}"
        out.append(Handler(f"{p.stem}.{name}", "api", "dotnet", rel, text.count("\n", 0, mm.start()) + 1, name, verb.upper(), path_,
                           body=rest, controller=p.stem))
    return out


# ------------------------------------------------------------------ Python
def _python_handlers(p: Path, text: str, rel: str) -> list[Handler]:
    out: list[Handler] = []
    lines = text.splitlines()
    prefixes = {m.group(1): m.group(2) for m in re.finditer(r"(\w+)\s*=\s*(?:APIRouter|Blueprint)\([^)]*?(?:prefix|url_prefix)\s*=\s*['\"]([^'\"]*)['\"]", text)}
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        dm = re.match(r"@(\w+)\.(get|post|put|delete|patch|route|api_route)\(\s*['\"]([^'\"]*)['\"]([^)]*)\)?", ln)
        sm = re.match(r"@(\w+)\.(scheduled_job|task|shared_task)\b(\(([^)]*)\))?|@(shared_task|periodic_task)\b", ln)
        if dm or sm:
            j = i
            while j < len(lines) and not re.match(r"\s*(async\s+)?def\s+\w+", lines[j]):
                j += 1
            if j >= len(lines):
                break
            d = re.match(r"\s*(?:async\s+)?def\s+(\w+)\s*\(([^)]*)\)\s*(?:->\s*([\w\[\], .]+))?", lines[j])
            name, params, ret = d.group(1), d.group(2), (d.group(3) or "").strip()
            body = _py_body(lines, j)
            hid = f"{p.stem}.{name}"
            if dm:
                obj, verb, path_, rest = dm.groups()
                if verb in ("route", "api_route"):
                    mv = re.search(r"methods\s*=\s*\[([^\]]*)\]", lines[i] + "".join(lines[i + 1:j]))
                    verb = (re.findall(r"\w+", mv.group(1))[0] if mv else "GET")
                rm = re.search(r"response_model\s*=\s*([\w\[\].]+)", rest or "")
                req = next((t for nm_, t in re.findall(r"(\w+)\s*:\s*([A-Z]\w+)", params) if t not in ("Request", "Response", "Depends", "Session", "BackgroundTasks")), "")
                out.append(Handler(hid, "api", "python", rel, i + 1, name, verb.upper(), _join(prefixes.get(obj, ""), path_), "",
                                   req, rm.group(1) if rm else ret, re.findall(r"(\w+)\s*:\s*(?:int|str|float|bool)\b", params), body, p.stem))
            else:
                out.append(Handler(hid, "schedule", "python", rel, i + 1, name, trigger_detail=ln.lstrip("@"), body=body, controller=p.stem))
            i = j + 1
            continue
        i += 1
    for m in re.finditer(r"\.add_job\(\s*(\w+)\s*,\s*['\"]?(\w+)['\"]?([^)]*)\)|schedule\.every\(([^)]*)\)\.[\w.()]*\.do\(\s*(\w+)", text):
        fn = m.group(1) or m.group(5)
        dm2 = re.search(rf"^(\s*)(?:async\s+)?def\s+{re.escape(fn)}\s*\(", text, re.M) if fn else None
        body = _py_body(lines, text.count("\n", 0, dm2.start())) if dm2 else ""
        out.append(Handler(f"{p.stem}.{fn}", "schedule", "python", rel, text.count("\n", 0, m.start()) + 1, fn,
                           trigger_detail=(m.group(2) or "") + (m.group(3) or m.group(4) or ""), body=body, controller=p.stem))
    for m in re.finditer(r"(KafkaConsumer|Consumer)\(([^)]*)\)", text):
        out.append(Handler(f"{p.stem}.consumer", "listener", "python", rel, text.count("\n", 0, m.start()) + 1, f"{p.stem}_consumer",
                           trigger_detail=f"{m.group(1)}({m.group(2)[:80]})", body=text[m.end():m.end() + 3000], controller=p.stem))
    return out


# ------------------------------------------------------------------ code reach
def _class_index(files: list[Path], root: Path) -> dict[str, dict]:
    """class name -> {file, text, methods: {name: body}, fields: {var: type}}"""
    idx = {}
    for f in files:
        text = _read(f)
        lang = LANG_EXT[f.suffix]
        if lang == "python":
            lines = text.splitlines()
            for cm in re.finditer(r"^class\s+(\w+)(\(([^)]*)\))?:", text, re.M):
                cidx = text.count("\n", 0, cm.start())
                cbody = _py_body(lines, cidx)
                methods = {}
                blines = cbody.splitlines()
                for k, bl in enumerate(blines):
                    mm = re.match(r"\s+(?:async\s+)?def\s+(\w+)", bl)
                    if mm:
                        methods[mm.group(1)] = _py_body(blines, k)
                idx[cm.group(1)] = {"file": f.relative_to(root).as_posix(), "text": cbody, "methods": methods,
                                    "fields": {}, "bases": cm.group(3) or "", "lang": lang}
            mod_methods = {}
            for k, ln in enumerate(lines):
                mm = re.match(r"(?:async\s+)?def\s+(\w+)", ln)
                if mm:
                    mod_methods[mm.group(1)] = _py_body(lines, k)
            idx[f"module:{f.stem}"] = {"file": f.relative_to(root).as_posix(), "text": text, "methods": mod_methods,
                                       "fields": {}, "bases": "", "lang": lang}
            continue
        for cm in re.finditer(r"\b(class|interface|record)\s+(\w+)([^{]*)\{", text):
            body = _brace_body(text, cm.end() - 1)
            methods = {}
            for mm in re.finditer(r"(?:public|protected|private|internal)?\s*(?:static\s+|async\s+|virtual\s+|override\s+)*[\w<>\[\],.? ]+?\s+(\w+)\s*\([^)]*\)\s*(?:throws [\w., ]+)?\s*\{", body):
                if mm.group(1) in ("if", "for", "while", "switch", "catch", "using", "foreach", "lock"):
                    continue
                ann = re.findall(r"@\w+(?:\([^)]*\))?|\[\w+(?:\([^)]*\))?\]", body[max(0, mm.start() - 300):mm.start()].split(";")[-1].split("}")[-1])
                methods.setdefault(mm.group(1), " ".join(ann) + "\n" + _brace_body(body, mm.end() - 1))
            fields = {v: t for t, v in re.findall(r"(?:private|protected|public|readonly|final|\s)+\s*([A-Z][\w<>]*)\s+_?(\w+)\s*[;=]", body)}
            ctor = re.findall(r"\(\s*((?:[A-Z][\w<>]*\s+\w+\s*,?\s*)+)\)", body[:2000])
            for group in ctor:
                for t, v in re.findall(r"([A-Z][\w<>]*)\s+(\w+)", group):
                    fields.setdefault(v, t)
            idx[cm.group(2)] = {"file": f.relative_to(root).as_posix(), "text": body, "methods": methods, "fields": fields,
                                "bases": cm.group(3), "lang": lang, "kind": cm.group(1)}
    for k, v in idx.items():
        v["name"] = k
    return idx


def _reach(h: Handler, idx: dict, depth: int = 2) -> tuple[str, list[str]]:
    """Text of the handler plus the service methods it reaches; and the 'Class.method' list."""
    seen, texts, order = set(), [h.body], []
    owner = idx.get(h.controller, {})
    frontier = [(h.body, owner)]
    for _ in range(depth):
        nxt = []
        for body, cls in frontier:
            for var, meth in re.findall(r"\b(?:this\.|self\.|_)?(\w+)\.(\w+)\s*\(", body):
                typ = (cls.get("fields", {}).get(var) or cls.get("fields", {}).get("_" + var) or "")
                typ = re.sub(r"<.*>", "", typ)
                tgt = idx.get(typ) or idx.get(_pascal(var)) or None
                if not tgt:
                    # interface -> single implementation (IOrderService -> OrderService)
                    impl = [n for n, c in idx.items() if typ and re.search(rf"\b{re.escape(typ)}\b", c.get("bases", ""))]
                    tgt = idx.get(impl[0]) if len(impl) == 1 else None
                    if tgt:
                        typ = impl[0]
                if tgt and meth in tgt["methods"]:
                    key = f"{tgt['name']}.{meth}"
                    if key not in seen:
                        seen.add(key); order.append(key)
                        texts.append(tgt["methods"][meth]); nxt.append((tgt["methods"][meth], tgt))
            for meth in re.findall(r"(?<![\w.])(\w+)\s*\(", body):
                if meth in cls.get("methods", {}) and f"self:{meth}" not in seen:
                    seen.add(f"self:{meth}"); texts.append(cls["methods"][meth]); nxt.append((cls["methods"][meth], cls))
        frontier = nxt
    classes = {k.split(".", 1)[0] for k in order} | {h.controller}
    class_text = "\n".join(idx[c]["text"] for c in classes if c in idx)
    return "\n".join(texts), order, class_text


def _io_ops(text: str) -> list[dict]:
    ops = []
    for cat, rx, target in IO_RULES:
        for m in re.finditer(rx, text):
            ops.append({"pos": m.start(), "category": cat, "match": m.group(0)[:60], "boomi": target})
    ops.sort(key=lambda o: o["pos"])
    dedup, last = [], None
    for o in ops:
        key = (o["category"], o["match"])
        if key != last:
            dedup.append(o)
        last = key
    return dedup


def _systems(text: str, idx: dict) -> list[str]:
    names = set(re.findall(r"@FeignClient\s*\(\s*(?:name|value)?\s*=?\s*\"([^\"]+)\"", text))
    names |= {m for m in re.findall(r"\$\{([\w.\-]+?)(?:\.url|\.base-url|\.host|\.endpoint|\.uri)[}:]", text)}
    names |= set(re.findall(r"CreateClient\(\s*\"([^\"]+)\"", text))
    names |= {m.lower().replace("_url", "").replace("_base", "") for m in re.findall(r"\b([A-Z][A-Z0-9_]*_(?:URL|BASE_URL|HOST|ENDPOINT))\b", text)}
    names |= set(re.findall(r"getenv\(\s*['\"]([A-Z0-9_]+_(?:URL|HOST))['\"]", text))
    return sorted(names)


def _contract_fields(type_name: str, idx: dict) -> list[str] | None:
    t = re.sub(r"^(List|IEnumerable|Set|Collection|IList|list|Sequence)\s*[<\[](.+)[>\]]$", r"\2", (type_name or "").strip())
    t = t.split(".")[-1]
    c = idx.get(t)
    if not c:
        return None
    body = c["text"]
    if c["lang"] == "python":
        return re.findall(r"^\s+(\w+)\s*:\s*[\w\[\], .|]+", body, re.M)
    if c.get("kind") == "record":
        m = re.search(r"\(([^)]*)\)", c.get("bases", ""))
        return re.findall(r"[\w<>.,\[\]]+\s+(\w+)\s*(?:,|$)", m.group(1)) if m else []
    props = re.findall(r"public\s+(?:required\s+)?[\w<>\[\]?.]+\s+(\w+)\s*\{\s*get;", body)
    flds = re.findall(r"(?:private|protected|public)\s+(?:final\s+)?[\w.]+(?:<[^;=]*?>)?(?:\[\])?\s+(\w+)\s*(?:=[^;]*)?;", body)
    return props or flds


def _read_safe(c: dict) -> str:
    return c.get("text", "")


def _mappings(text: str) -> list[tuple[str, str, str]]:
    out = []
    out += [(s, t, "MapStruct @Mapping") for s, t in re.findall(r"@Mapping\s*\(\s*source\s*=\s*\"([^\"]+)\"\s*,\s*target\s*=\s*\"([^\"]+)\"", text)]
    out += [(t2, s2, "MapStruct @Mapping") for s2, t2 in re.findall(r"@Mapping\s*\(\s*target\s*=\s*\"([^\"]+)\"\s*,\s*source\s*=\s*\"([^\"]+)\"", text)]
    out += [(src, dst, "AutoMapper ForMember") for dst, src in re.findall(r"ForMember\(\s*\w+\s*=>\s*\w+\.(\w+)\s*,\s*\w+\s*=>\s*\w+\.MapFrom\(\s*\w+\s*=>\s*\w+\.([\w.]+)", text)]
    out += [(g, s_, "setter/getter") for s_, g in re.findall(r"\.set(\w+)\(\s*\w+\.get(\w+)\(\)\s*\)", text)]
    out += [(src, dst, "property assignment") for dst, src in re.findall(r"^\s*(\w+)\s*=\s*\w+\.(\w+)\s*,\s*$", text, re.M)]
    out += [(src, dst, "dict literal") for dst, src in re.findall(r"[\"'](\w+)[\"']\s*:\s*(?:body|req|request|payload|data|item|dto|src)\.(\w+)", text)]
    out += [(src, dst, "keyword argument") for dst, src in re.findall(r"\b(\w+)\s*=\s*(?:req|request|payload|body|data|dto|item|src)\.(\w+)\b", text)]
    return out


def _config_keys(root: Path) -> tuple[list[str], list[str]]:
    keys, sens = set(), set()
    for f in list(root.rglob("application*.properties")) + list(root.rglob("application*.yml")) + list(root.rglob("application*.yaml")) \
            + list(root.rglob("appsettings*.json")) + list(root.rglob(".env*")) + list(root.rglob("settings.py")):
        if any(part in SKIP_DIRS for part in f.relative_to(root).parts) or not f.is_file():
            continue
        t = _read(f)
        if f.suffix == ".json":
            try:
                def walk(d, pre=""):
                    for k, v in d.items():
                        if isinstance(v, dict):
                            walk(v, f"{pre}{k}:")
                        else:
                            keys.add(f"{pre}{k}")
                walk(json.loads(t))
            except Exception:  # noqa: BLE001
                pass
        elif f.suffix in (".yml", ".yaml"):
            stack = []
            for ln in t.splitlines():
                m = re.match(r"^(\s*)([\w\-.]+)\s*:", ln)
                if not m or ln.strip().startswith("#"):
                    continue
                ind = len(m.group(1))
                stack = [(i, k) for i, k in stack if i < ind] + [(ind, m.group(2))]
                if not ln.split(":", 1)[1].strip() == "":
                    keys.add(".".join(k for _, k in stack))
        else:
            keys |= {m.group(1) for m in re.finditer(r"^\s*([\w.\-]+)\s*[=:]", t, re.M)}
    for k in keys:
        if re.search(r"(?i)url|uri|host|endpoint|port|password|secret|token|key|user|connection|queue|topic|bucket|path", k):
            sens.add(k)
    return sorted(keys), sorted(sens)


def _error_mapping(texts: list[str]) -> list[str]:
    out = []
    for t in texts:
        for exc, status in re.findall(r"@ExceptionHandler\s*\(\s*\{?\s*([\w.]+)\.class[^)]*\)\s*(?:@ResponseStatus\s*\(\s*(?:code\s*=\s*|value\s*=\s*)?HttpStatus\.(\w+))?", t):
            out.append(f"{exc} -> {status or '(status set in handler body)'}")
        for status, detail in re.findall(r"HTTPException\(\s*status_code\s*=\s*(\d{3}|status\.\w+)\s*(?:,\s*detail\s*=\s*([^)]+))?", t):
            out.append(f"HTTPException -> {status}" + (f" ({detail.strip()[:40]})" if detail else ""))
        for code in re.findall(r"\b(BadRequest|NotFound|Conflict|Unauthorized|Forbid|UnprocessableEntity|StatusCode)\s*\(", t):
            out.append(f".NET {code}()")
    return sorted(set(out))


# ------------------------------------------------------------------ main
def parse_repo(root: Path, include: list[str] | None = None) -> ir_mod.IntegrationIR:
    if not root.exists():
        raise FileNotFoundError(f"Source folder not found: {root}")
    ir = ir_mod.IntegrationIR(source_platform="microservice", source_id=root.name, business_name=root.name)
    src, tests = _files(root)
    if not src:
        ir.unresolved_questions.append("No Java / C# / Python source files found — nothing to migrate (check the folder or the clone).")
        ir_mod.score_dimension(ir, "artifacts", "red", "no source files")
        ir.complexity.rollup()
        return ir
    langs = sorted({LANG_EXT[f.suffix] for f in src})
    build = [n for n in ("pom.xml", "build.gradle", "build.gradle.kts", "requirements.txt", "pyproject.toml", "Pipfile")
             if any(True for _ in root.rglob(n))] + (["*.csproj"] if any(True for _ in root.rglob("*.csproj")) else [])
    alltext = {f: _read(f) for f in src}
    fw = []
    joined = "\n".join(alltext.values())
    for nm_, rx in [("Spring Boot", r"@SpringBootApplication|org\.springframework"), ("JAX-RS", r"javax\.ws\.rs|jakarta\.ws\.rs"),
                    ("ASP.NET Core", r"Microsoft\.AspNetCore|\[ApiController\]|WebApplication\.Create"), ("Azure Functions", r"Microsoft\.Azure\.(WebJobs|Functions)"),
                    ("FastAPI", r"\bfrom fastapi\b|\bFastAPI\("), ("Flask", r"\bfrom flask\b|\bFlask\("), ("Celery", r"\bcelery\b"), ("APScheduler", r"apscheduler")]:
        if re.search(rx, joined):
            fw.append(nm_)

    handlers: list[Handler] = []
    for f, t in alltext.items():
        rel = f.relative_to(root).as_posix()
        lang = LANG_EXT[f.suffix]
        handlers += (_java_handlers(f, t, rel) if lang == "java" else _dotnet_handlers(f, t, rel) if lang == "dotnet" else _python_handlers(f, t, rel))
    if include:
        handlers = [h for h in handlers if h.id in include or h.name in include]
    idx = _class_index(src, root)

    # unique interface names
    base_names = {h.id: _pascal(h.name) for h in handlers}
    dup = {v for v in base_names.values() if list(base_names.values()).count(v) > 1}
    iface = {h.id: (f"{_pascal(re.sub(r'(Controller|Resource|Api|Router|Routes|Service)$', '', h.controller))}{base_names[h.id]}"
                    if base_names[h.id] in dup else base_names[h.id]) for h in handlers}

    reach_by: dict[str, list[str]] = {}
    texts_by: dict[str, str] = {}
    class_text_by: dict[str, str] = {}
    for h in handlers:
        texts_by[h.id], reach_by[h.id], class_text_by[h.id] = _reach(h, idx)

    # Common_ candidates: service methods with I/O reached by 2+ handlers
    users: dict[str, set[str]] = {}
    for hid, methods in reach_by.items():
        for m in methods:
            users.setdefault(m, set()).add(hid)
    common = {}
    for m, us in users.items():
        cls, meth = m.split(".", 1)
        body = idx.get(cls, {}).get("methods", {}).get(meth, "")
        if len(us) >= 2 and _io_ops(body):
            common[m] = sorted(us)

    s2c, integrations = {}, []
    for h in handlers:
        main = f"MAIN_{iface[h.id]}"
        s2c[h.id] = main
        calls = sorted(_common_name(m) for m in common if h.id in common[m])
        integrations.append({
            "process": main, "entry_service": h.id, "kind": h.kind, "trigger": h.kind if h.kind != "api" else "api",
            "is_listener": h.kind in ("api", "listener"), "verb": h.verb, "path": h.path, "trigger_detail": h.trigger_detail,
            "source": f"{h.file}:{h.line}", "controller": h.controller, "request_type": h.request_type,
            "response_type": h.response_type, "params": h.params, "reaches": reach_by[h.id],
            "inlined_services": [m for m in reach_by[h.id] if m not in common], "calls_shared": calls, "source_flow_count": 1,
        })
    shared = []
    for m, us in sorted(common.items()):
        cname = _common_name(m)
        s2c[m] = cname
        shared.append({"process": cname, "service": m, "folded_services": [], "used_by": sorted(s2c[u] for u in us),
                       "calls_shared": [], "recursive": False})
        ir.unresolved_questions.append(
            f"Service method '{m}' does I/O and is reached by {len(us)} integrations ({', '.join(sorted(s2c[u] for u in us))}) — "
            f"proposed as shared subprocess {cname}; review whether a Common_ subprocess or per-integration logic is the better Boomi design.")
    api_groups: dict[str, list[str]] = {}
    for h in handlers:
        if h.kind == "api":
            api_groups.setdefault(h.controller, []).append(f"{h.verb} {h.path} -> MAIN_{iface[h.id]}")

    worst = {d: "green" for d in ("orchestration", "transformation", "connectivity", "transactions", "artifacts", "testing")}
    why: dict[str, set] = {d: set() for d in worst}

    def bump(dim, tier, reason):
        if ir_mod.TIER_RANK[tier] > ir_mod.TIER_RANK[worst[dim]]:
            worst[dim] = tier; why[dim] = set()
        if tier == worst[dim] and tier != "green":
            why[dim].add(reason)

    integ_by = {i["entry_service"]: i for i in integrations}
    for h in handlers:
        main = s2c[h.id]
        text = texts_by[h.id]
        loc = f"{h.file}:{h.line}"
        tag = f"[{h.id}]"
        tier, reasons = "green", []
        for rx, why_ in RED_RULES:
            if re.search(rx, text):
                tier = "red"; reasons.append(why_)
        for rx, why_ in AMBER_RULES:
            if re.search(rx, text) and tier != "red":
                tier = "amber"; reasons.append(why_)
        if len(re.findall(r"\b(if|elif|else if|switch|case)\b", text)) > 6 and tier == "green":
            tier = "amber"; reasons.append("many decisions")
        integ_by[h.id]["tier"], integ_by[h.id]["tier_reasons"] = tier, reasons
        ir.steps.append(ir_mod.Step(id=f"{h.id}#0:TRIGGER", type="trigger", source_locator=loc, config={
            "source_service": h.id, "boomi_component": main, "trigger": h.kind, "verb": h.verb, "path": h.path,
            "detail": h.trigger_detail,
            "boomi_target": {"api": "LISTENER_ (WSS / API Service Component) + MAIN_ (Passthrough)",
                             "schedule": "Process schedule on MAIN_", "listener": "Connector listen (JMS / Event Streams) + MAIN_"}[h.kind]}))
        for k, op in enumerate(_io_ops(text), 1):
            ir.steps.append(ir_mod.Step(id=f"{h.id}#{k}:{op['category'].upper()}", type="invoke", source_locator=loc, config={
                "source_service": h.id, "boomi_component": main, "io": op["category"], "evidence": op["match"], "boomi_target": op["boomi"]}))
        n_dec = len(re.findall(r"\b(if|elif|else if|switch|case)\b", text))
        n_loop = len(re.findall(r"\b(for|foreach|while)\b|\.forEach\(|\.stream\(\)", text))
        if n_dec:
            ir.steps.append(ir_mod.Step(id=f"{h.id}#d:DECISION", type="decision", source_locator=loc, config={
                "source_service": h.id, "boomi_component": main, "count": n_dec, "boomi_target": "Decision / Route"}))
            bump("orchestration", "amber" if n_dec > 6 else "green", "many decisions" if n_dec > 6 else "decisions")
        if n_loop:
            ir.steps.append(ir_mod.Step(id=f"{h.id}#l:LOOP", type="loop", source_locator=loc, config={
                "source_service": h.id, "boomi_component": main, "count": n_loop, "boomi_target": "Document flow / Map looping / Flow Control"}))
        if re.search(r"\btry\b", text):
            ir.steps.append(ir_mod.Step(id=f"{h.id}#e:ERROR", type="error", source_locator=loc, config={
                "source_service": h.id, "boomi_component": main, "boomi_target": "Try/Catch (+ connector-level retries)"}))
        for src_, dst, how in _mappings(text):
            ir.mappings.append(ir_mod.Mapping(source=f"{h.id}:{src_}", target=dst, functions=[how]))
        for rx, why_ in RED_RULES:
            if re.search(rx, text):
                bump("orchestration", "red", why_)
                ir.unresolved_questions.append(f"{tag} uses {why_} — not a Boomi pattern. BLOCKER: agree a redesign or exclude this integration.")
        for rx, why_ in AMBER_RULES:
            if re.search(rx, text):
                bump("transactions" if "transaction" in why_ else "orchestration", "amber", why_)
        if not _io_ops(text) and h.kind == "api" and re.search(r"(?i)/(health|healthz|ping|ready|readiness|live|liveness|status)$", h.path):
            ir.unresolved_questions.append(f"{tag} is a health/liveness endpoint ({h.path}) — the Boomi runtime provides this; "
                                           f"review: usually dropped (coverage disposition 'dropped').")
        elif not _io_ops(text) and h.kind == "api":
            ir.unresolved_questions.append(f"{tag} reaches no recognisable I/O — the business logic may live in a library or "
                                           f"base class this scan can't follow; review the code. BLOCKER until the logic is identified.")
        for t_name, role in ((h.request_type, "request"), (h.response_type, "response")):
            if t_name and t_name not in ("void", "Void", "IActionResult", "ActionResult", "dict", "Any", "None", "object", "String", "string", "str"):
                flds = _contract_fields(t_name, idx)
                if flds is None:
                    ir.unresolved_questions.append(f"{tag} {role} type '{t_name}' is not defined in this repository (library / generated code) — "
                                                   f"BLOCKER: add the schema/sample or the source of that type.")
                else:
                    ir.contracts.append(ir_mod.DataContract(name=f"{h.id}.{role}:{t_name}", format="json",
                                                            schema_ref=idx.get(re.sub(r'^\w+[<\[](.+)[>\]]$', r'\1', t_name).split('.')[-1], {}).get("file"),
                                                            cardinality=f"{len(flds)} fields: {', '.join(flds[:12])}"))
        systems = _systems(text + "\n" + class_text_by[h.id], idx)
        if any(op["category"] == "http" for op in _io_ops(text)) and not systems:
            ir.unresolved_questions.append(f"{tag} makes HTTP calls but the target system can't be named from the code "
                                           f"(URL built at runtime?) — review; name the system (its URL becomes a placeholder).")
        for sname in systems:
            ir.connections.append(ir_mod.ConnectorOperation(logical_name=sname, connector="http", endpoint=None,
                                                            secret_ref="<PLACEHOLDER_CREDENTIAL>"))
        for cat in sorted({op["category"] for op in _io_ops(text)} - {"http"}):
            ir.connections.append(ir_mod.ConnectorOperation(logical_name=f"{h.controller}:{cat}", connector=cat,
                                                            secret_ref="<PLACEHOLDER_CREDENTIAL>"))
        ir_mod.merge_traceability(ir, source_ref=loc, ir_ref=f"{h.id}#0:TRIGGER")

    specs = sorted(p.relative_to(root).as_posix() for pat in ("openapi*.y*ml", "openapi*.json", "swagger*.y*ml", "swagger*.json", "*.openapi.*")
                   for p in root.rglob(pat) if not any(part in SKIP_DIRS for part in p.relative_to(root).parts))
    for sp in specs:
        ir.contracts.append(ir_mod.DataContract(name=f"OpenAPI:{sp}", format="json", schema_ref=sp, cardinality="API specification"))
    keys, sens = _config_keys(root)
    if sens:
        ir.unresolved_questions.append(f"Configuration keys {', '.join(sens[:12])}{'…' if len(sens) > 12 else ''} — endpoints, "
                                       f"credentials and environment values become <PLACEHOLDER_*> / environment extensions (values not read).")
    secrets = sorted({f"{f.relative_to(root).as_posix()}:{t.count(chr(10), 0, m.start()) + 1}"
                      for f, t in alltext.items() for m in SECRET_RX.finditer(t)})
    if secrets:
        ir.unresolved_questions.append(f"Hard-coded credential-like literals at {', '.join(secrets[:8])} — not migrated (values not echoed); "
                                       f"they become <PLACEHOLDER_*> credentials. Rotate them.")
    errmap = _error_mapping(list(alltext.values()))
    if not tests:
        bump("testing", "amber", "no tests in repository")
    if not handlers:
        ir.unresolved_questions.append("No endpoints, scheduled jobs or message listeners were found. BLOCKER: point at the "
                                       "entry classes (python scripts/microservice_parser.py <dir> --include Class.method) or confirm the framework.")
        bump("artifacts", "red", "no integration entry points")
    for dim, tier in worst.items():
        ir_mod.score_dimension(ir, dim, tier, ", ".join(sorted(why[dim])) or f"{len(handlers)} entry point(s)")
    order = [s["process"] for s in shared] + [i["process"] for i in integrations]
    ir.consolidation = {
        "rule": "one MAIN_ process per endpoint / job / listener; I/O service methods shared by 2+ integrations -> Common_ (review)",
        "languages": langs, "frameworks": fw, "build": build, "source_files": len(src), "test_files": len(tests),
        "entry_points": [h.id for h in handlers], "integrations": integrations, "shared_subprocesses": shared,
        "service_to_component": s2c, "generation_order": order, "recursive_services": [], "unreachable_cycles": [],
        "external_invokes": {}, "api_service_groups": api_groups, "openapi_specs": specs, "error_response_mapping": errmap, "config_keys": keys,
    }
    if len(integrations) == 1:
        i0 = integrations[0]
        ir.trigger = ir_mod.Trigger(type=i0["kind"] if i0["kind"] != "listener" else "listener", configuration={"path": i0["path"], "verb": i0["verb"]})
    ir.complexity.rollup()
    return ir


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("source_dir", type=Path)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--outline", action="store_true")
    ap.add_argument("--include", action="append", help="limit to these handlers (Class.method or method name)")
    a = ap.parse_args()
    try:
        ir = parse_repo(a.source_dir, a.include)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr); return 1
    if a.json:
        print(json.dumps(ir.to_dict(), indent=2)); return 0
    c = ir.consolidation
    print(f"Repository: {ir.source_id}  [{ir.complexity.tier.upper()}]  {'/'.join(c.get('languages', []))}  {', '.join(c.get('frameworks', []))}")
    print(f"  Source files: {c.get('source_files', 0)} (+{c.get('test_files', 0)} test)  Steps: {len(ir.steps)}  Mappings: {len(ir.mappings)}  "
          f"Connections: {len(ir.connections)}  Contracts: {len(ir.contracts)}")
    for dim, v in ir.complexity.dimensions.items():
        print(f"  {dim}: {v['tier']} — {v['reason']}")
    for i in c.get("integrations", []):
        trig = f"{i['verb']} {i['path']}" if i["kind"] == "api" else f"{i['kind']} {i['trigger_detail']}"
        print(f"    {i['process']:<30} {i.get('tier', '').upper():<6} {trig:<38} {i['source']}  calls: {', '.join(i['calls_shared']) or '-'}"
              + (f"  ({', '.join(i['tier_reasons'])})" if i.get("tier_reasons") else ""))
        if a.outline:
            print(f"        reaches: {', '.join(i['reaches']) or '-'}  request: {i['request_type'] or '-'}  response: {i['response_type'] or '-'}")
    for sp in c.get("shared_subprocesses", []):
        print(f"    SUBPROCESS {sp['process']} ({sp['service']}) used by {', '.join(sp['used_by'])}")
    if c.get("error_response_mapping"):
        print(f"  Error mapping: {'; '.join(c['error_response_mapping'][:6])}")
    for q in ir.unresolved_questions:
        print(f"  ! {q}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
