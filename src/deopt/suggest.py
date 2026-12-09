"""Name suggestions from Claude for an app's obfuscated classes, methods and
fields: DeGuard's idea (Bichsel et al., CCS 2016) of predicting original
names from how the code uses them, with a Claude model in place of DeGuard's
statistical model.

One request per class family (an outermost class and the classes nested in
it) shows the family's declarations and bytecode, with the names recorded so
far substituted, and asks for the original names of the identifiers it
lists; the answer is JSON (structured outputs). The research prototype on
the research/experiments branch (experiments/symbol_recovery) measured the
approach; its prompts differ in detail from these.

The code always comes from Deoptfuscator: the APK is deobfuscated first
(cached by the APK's SHA-256, in the layout the jadx plugin uses), and the
requests show the deobfuscated copy whenever the pass removed counter
fields, as jadx then does. Without redex-all there are no suggestions.

Suggestions are written to the APK's names file (names.py), marked with the
model that made them. A name recorded before, by a person, an agent or an
earlier suggestion, is never replaced. Nothing is executed. The families'
code is sent to the Claude API, with the SDK's own credentials (the
ANTHROPIC_API_KEY variable or an `ant auth login` profile), which are never
read, printed or stored here. A dry run writes the prompts and estimates the
cost without sending anything.
"""

import concurrent.futures
import hashlib
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass

from . import __version__
from .names import Names, RenameError, names_path
from .program import Klass
from .render import Renderer
from .tools import ToolError, _components, resolve

SYSTEM = """\
You recover identifiers in an Android app. The code is Dalvik bytecode in \
smali-like syntax. An obfuscator renamed the app's classes, methods and \
fields to meaningless short names. Android and Java platform classes and \
members kept their names, and so did methods that override platform \
methods. Some app classes and members already carry recovered names.

Every app class, method and field has an id (c12, m345, f6). For each id \
the request lists, give the most likely original name as written in the \
Java source: for a class its simple name (for a nested class, only the part \
after the last '$'), for a method or field its name. Base each name on what \
the code does and how it is used, and give the main evidence in a few words \
as the reason. Give exactly one entry per listed id."""

SCHEMA = {
    "type": "object",
    "properties": {
        "names": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"},
                               "name": {"type": "string"},
                               "reason": {"type": "string"}},
                "required": ["id", "name", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["names"],
    "additionalProperties": False,
}

EFFORTS = ("low", "medium", "high", "xhigh", "max")
# The model line asked when none is given. On the 178 library identifiers of
# the 2buntu fixture (tests/eval_suggest.py, 2026-12-09), opus gave 94.4% of
# the original names exactly and sonnet 81.5%, at about twice the cost.
DEFAULT_MODEL = "opus"
# USD per million input and output tokens: the list prices of the newest
# model of each line on 2026-12-09, for estimates only (price_in and
# price_out override them). The default line comes first.
PRICES = {"opus": (4.0, 20.0), "sonnet": (2.0, 10.0)}
# The research run measured 1.7 to 1.9 characters per input token for
# prompts like these (obfuscated names take several tokens each) and about
# 530 output tokens per request, thinking included, without reasons; the
# 20 output tokens per listed id for its reason are a guess.
CHARS_PER_TOKEN = 1.8
OUTPUT_TOKENS = (530, 20)  # per request and per listed id
CONFIRM_USD = 0.50  # ask before sending requests estimated above this
MAX_TOKENS = 16000
FALLBACK_BETA = "server-side-fallback-2026-07-01"
RESULT_KEYS = ("counter_fields_removed", "opaque_predicates_resolved",
               "candidates_kept")
ACC_SYNTHETIC, ACC_ABSTRACT, ACC_NATIVE = 0x1000, 0x0400, 0x0100
# Keywords and literals: obfuscators use them because Java source cannot.
JAVA_RESERVED = frozenset((
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char",
    "class", "const", "continue", "default", "do", "double", "else", "enum",
    "extends", "false", "final", "finally", "float", "for", "goto", "if",
    "implements", "import", "instanceof", "int", "interface", "long",
    "native", "new", "null", "package", "private", "protected", "public",
    "return", "short", "static", "strictfp", "super", "switch",
    "synchronized", "this", "throw", "throws", "transient", "true", "try",
    "void", "volatile", "while"))
WINDOWS_DEVICE = re.compile(r"con|prn|aux|nul|com[1-9]|lpt[1-9]",
                            re.IGNORECASE)

NO_CREDENTIALS = (
    "no Claude API credentials: set ANTHROPIC_API_KEY, or sign in with "
    "`ant auth login` (the Anthropic CLI)")
NO_CLIENT = (
    "suggest-names needs the Claude API client: pip install "
    "'deoptfuscator[llm]' (or add the anthropic package)")


# ---- the deobfuscated copy -------------------------------------------------


def default_cache_dir():
    """$DEOPTFUSCATOR_CACHE, else the user's cache folder."""
    if os.environ.get("DEOPTFUSCATOR_CACHE"):
        return os.environ["DEOPTFUSCATOR_CACHE"]
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or \
            os.path.join(home, "AppData", "Local")
        return os.path.join(base, "deoptfuscator", "cache")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Caches", "deoptfuscator")
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(home, ".cache")
    return os.path.join(base, "deoptfuscator")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def ensure_deobfuscated(ws, apk, cache_dir=None):
    """Deobfuscate `apk` with the default config, or reuse the result.

    Results are kept as the jadx plugin keeps them: CACHE/SHA256-VERSION/
    holds result.json (the pass's counts) and, if the pass removed counter
    fields, the deobfuscated copy under the APK's file name. Returns (the
    APK whose code to read, the counts, that directory): the copy if the
    pass removed counter fields, else `apk` itself. `apk` may be such a copy
    (jadx loads it in place of the APK): it is read as it is.
    """
    src = os.path.abspath(os.path.expanduser(apk))
    copy = _cached_copy(src)
    if copy:
        return src, copy, os.path.dirname(src)
    try:
        digest = sha256_file(src)
    except OSError as e:
        raise ToolError(f"cannot read {src}: {e.strerror}") from None
    version = re.sub(r"[^A-Za-z0-9._-]", "_", __version__)
    workdir = os.path.join(os.path.abspath(cache_dir or default_cache_dir()),
                           f"{digest}-{version}")
    output = os.path.join(workdir, os.path.basename(src))
    result_path = os.path.join(workdir, "result.json")
    counts = None
    if os.path.isfile(result_path):
        with open(result_path, encoding="utf-8") as f:
            counts = json.load(f)
        if counts.get("counter_fields_removed", 0) > 0 and \
                not os.path.isfile(output):
            counts = None  # the copy was deleted: make it again
    if counts is None:
        os.makedirs(workdir, exist_ok=True)
        fd, partial = tempfile.mkstemp(prefix="partial-", suffix=".apk",
                                       dir=workdir)
        os.close(fd)
        report = os.path.splitext(partial)[0] + ".report.json"
        try:
            summary = ws.run_deobfuscate(src, partial)["summary"]
            counts = {k: summary.get(k) or 0 for k in RESULT_KEYS}
            if counts["counter_fields_removed"] > 0:
                os.replace(partial, output)
                os.replace(report, os.path.join(workdir, "report.json"))
            _write_json(result_path, counts)
        finally:
            for path in (partial, report):
                if os.path.exists(path):
                    os.remove(path)
    code = output if counts["counter_fields_removed"] > 0 else src
    return code, counts, workdir


def _cached_copy(path):
    """The counts of the result `path` is the deobfuscated copy of (in a
    SHA256-VERSION directory), or None if it is not such a copy."""
    folder = os.path.dirname(path)
    result = os.path.join(folder, "result.json")
    if not (re.fullmatch(r"[0-9a-f]{64}-[A-Za-z0-9._-]+",
                         os.path.basename(folder))
            and os.path.isfile(result)):
        return None
    try:
        with open(result, encoding="utf-8") as f:
            counts = json.load(f)
    except (OSError, ValueError):
        return None
    return counts if counts.get("counter_fields_removed", 0) > 0 else None


# ---- what to ask -----------------------------------------------------------


def simple_name(desc):
    return desc[1:-1].rpartition("/")[2].rpartition("$")[2]


def outer(desc):
    """The outermost class of a class descriptor: Lo/a; for Lo/a$b$1;."""
    return desc.split("$", 1)[0].rstrip(";") + ";"


def obfuscated(name, cls=False):
    """Whether a name looks like an obfuscator's: non-ASCII, one or two
    characters long (ProGuard's a, b, ..., aa, ab, ...), a word Java source
    cannot declare, or for a class (`cls`) a Windows device name in any
    letter case (Con, aUX: their class files cannot be extracted there)."""
    return (len(name) <= 2 or not name.isascii() or name in JAVA_RESERVED
            or (cls and WINDOWS_DEVICE.fullmatch(name) is not None))


def families(program):
    """Outermost class descriptor -> its classes (Klass), outer first."""
    out = {}
    for name in sorted(program.classes, key=lambda c: (c.count("$"), c)):
        out.setdefault(outer(name), []).append(program.classes[name])
    return dict(sorted(out.items()))


def unnameable(p, n, x):
    """Why class or member `x` cannot be given a suggested name, or None."""
    if isinstance(x, Klass):
        if simple_name(x.name).isdigit():
            return "an anonymous class has no name of its own"
        if n.named(x.name):
            return f"it is already named ({n.cls(x.name, p.classes)})"
        return None
    if x.access & ACC_SYNTHETIC:
        return "it is synthetic (made by the compiler)"
    if n.named(x):
        return f"it is already named {n.member(x)!r}"
    if x.kind == "method":
        if x.name.startswith("<"):
            return ("constructors and static initializers have no name of "
                    "their own")
        fixed = p.family(x)[1]
        if fixed:
            return f"it overrides the platform method {fixed}"
    return None


def wanted(p, n, x, all_names=False):
    """Whether to ask for a name for `x` without being told to: it can be
    named, and its name looks obfuscated (any name with `all_names`)."""
    cls = isinstance(x, Klass)
    name = simple_name(x.name) if cls else x.name
    return unnameable(p, n, x) is None and (all_names
                                            or obfuscated(name, cls))


def _members(k):
    return (*sorted(k.fields.values(), key=_by_id),
            *sorted(k.methods.values(), key=_by_id))


@dataclass
class Request:
    family: str  # outermost class descriptor
    text: str  # the family's declarations and code
    targets: list  # Klass and Member objects to name

    def question(self):
        return "Name these ids: " + ", ".join(x.id for x in self.targets)

    def content(self):
        # Not marked for the prompt cache: each family is sent once per run
        # (a repeated request is answered from the answer cache on disk), so
        # in the measured runs nothing was read back, and every request paid
        # the cache-write premium (25% of its input) for nothing.
        return [{"type": "text", "text": self.text},
                {"type": "text", "text": self.question()}]

    def cache_key(self, model, effort):
        data = json.dumps([model, effort, SYSTEM, SCHEMA, self.text,
                           self.question()], ensure_ascii=False)
        return hashlib.sha256(data.encode()).hexdigest()[:24]


def render_family(r, classes, components):
    """A family's declarations and code, as a request shows them."""
    lines = []
    for k in classes:
        head = (f"{'interface' if k.interface else 'class'} {k.id} "
                f"{r.type(k.name)}")
        if k.super and k.super != "Ljava/lang/Object;":
            head += f" extends {r.type(k.super)}"
        if k.interfaces:
            head += " implements " + ", ".join(map(r.type, k.interfaces))
        if k.name in components:
            head += f"  // manifest {components[k.name]}"
        lines.append(head)
        for f in sorted(k.fields.values(), key=_by_id):
            static = "static " if f.static else ""
            lines.append(f"  field {f.id} {static}{r.n.member(f)}: "
                         f"{r.types(f.desc)}")
        for m in sorted(k.methods.values(), key=_by_id):
            flags = "".join(word + " " for flag, word in (
                (m.static, "static"), (m.access & ACC_ABSTRACT, "abstract"),
                (m.access & ACC_NATIVE, "native")) if flag)
            line = f"  method {m.id} {flags}{r.n.member(m)}{r.types(m.desc)}"
            over = r.p.overrides(m)
            if isinstance(over, str):
                line += f"  // overrides {over.split('->')[0]}"
            elif over is not None:
                line += f"  // overrides {over.id}"
            lines.append(line)
            if m.encoded.get_code() is not None:
                lines += r.method_code(m, refs=False)
        lines.append("")
    return "\n".join(lines)


def build_requests(p, n, r, components, targets=None, all_names=False):
    """One Request per family with something to name: every identifier
    whose name looks obfuscated (all of them with `all_names`), or the
    given targets (a class stands for itself and its obfuscated members)."""
    fams = families(p)
    asked = {}  # family -> [Klass or Member]
    if targets is None:
        for fam, classes in fams.items():
            for k in classes:
                for x in (k, *_members(k)):
                    if wanted(p, n, x, all_names):
                        asked.setdefault(fam, []).append(x)
    else:
        for x in targets:
            if isinstance(x, Klass):
                xs = [x] if unnameable(p, n, x) is None else []
                xs += [m for m in _members(x) if wanted(p, n, m, all_names)]
                if not xs:
                    raise ToolError(
                        f"{x.id} {r.type(x.name)}: nothing to name ("
                        f"{unnameable(p, n, x) or 'no member looks obfuscated'}"
                        "; --all-names asks for every member)")
                fam = outer(x.name)
            else:
                why = unnameable(p, n, x)
                if why:
                    raise ToolError(f"{x.id} {r.key(x)}: no suggestion: {why}")
                xs, fam = [x], outer(x.cls)
            group = asked.setdefault(fam, [])
            group += [y for y in xs if y not in group]
    return [Request(fam, render_family(r, fams[fam], components), xs)
            for fam, xs in sorted(asked.items())]


# ---- cost ------------------------------------------------------------------


def model_line(spec):
    """The model line ("sonnet") a model alias or id names."""
    s = (spec or "").lower()
    m = re.match(r"claude-([a-z]+)-", s)
    return m.group(1) if m else s


def estimate(requests, line=None, price=None):
    """Rough token counts and cost of sending `requests` (none from the
    answer cache). Cost: for `price` (USD per million input and output
    tokens), else for the line's list price, else for each line in
    PRICES."""
    chars = sum(len(SYSTEM) + len(q.text) + len(q.question())
                for q in requests)
    tokens_in = int(chars / CHARS_PER_TOKEN)
    tokens_out = sum(OUTPUT_TOKENS[0] + OUTPUT_TOKENS[1] * len(q.targets)
                     for q in requests)
    if price:
        prices = {line or "model": price}
    elif line:
        prices = {line: PRICES[line]} if line in PRICES else {}
    else:
        prices = PRICES
    return {
        "requests": len(requests),
        "identifiers": sum(len(q.targets) for q in requests),
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "cost_usd": {k: round(tokens_in / 1e6 * pin + tokens_out / 1e6 * pout,
                              2)
                     for k, (pin, pout) in prices.items()},
    }


# ---- the Claude API --------------------------------------------------------


def make_client():
    try:
        import anthropic
    except ImportError:
        raise ToolError(NO_CLIENT) from None
    try:
        return anthropic.Anthropic()
    except anthropic.AnthropicError as e:  # e.g. a profile that is missing
        raise ToolError(f"{NO_CREDENTIALS} ({e})") from None


class Unauthorized(Exception):
    """The API refused the credentials, or there were none: stop."""


def _call(fn):
    """fn(), with missing or refused credentials raised as Unauthorized."""
    try:
        import anthropic
        refused = (anthropic.AuthenticationError,
                   anthropic.PermissionDeniedError)
        missing = (anthropic.CredentialsError,)
    except ImportError:  # a stand-in client (the tests')
        refused = missing = ()
    try:
        return fn()
    except TypeError as e:  # the SDK found no credentials to send
        if "authentication method" in str(e):
            raise Unauthorized(NO_CREDENTIALS) from None
        raise
    except refused as e:
        raise Unauthorized("the Claude API refused the credentials: "
                           f"{getattr(e, 'message', e)}") from None
    except missing as e:
        raise Unauthorized(f"{NO_CREDENTIALS} ({e})") from None


def resolve_model(client, spec):
    """A model id: `spec` itself if it is one ("claude-..."), else the
    newest active model of the line it names ("sonnet", "opus")."""
    if spec.lower().startswith("claude-"):
        return spec
    line = spec.lower()
    found = [m for m in _call(lambda: list(client.models.list()))
             if getattr(m, "line", None) == line
             and getattr(m, "lifecycle", "active") == "active"]
    if not found:
        raise ToolError(f"no active {spec!r} model is available to these "
                        "credentials; give a model id (claude-...)")
    return max(found, key=lambda m: m.created_at).id


def ask(client, model, effort, req):
    """Send one request; returns a JSON-serializable record."""
    def create():
        return client.beta.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            betas=[FALLBACK_BETA],
            fallbacks="default",  # another model answers if this one declines
            output_config={"effort": effort,
                           "format": {"type": "json_schema",
                                      "schema": SCHEMA}},
            system=SYSTEM,
            messages=[{"role": "user", "content": req.content()}],
        )

    try:
        resp = _call(create)
    except Unauthorized:
        raise
    except Exception as e:  # noqa: BLE001  reported per request
        return {"error": f"{type(e).__name__}: {getattr(e, 'message', e)}"}
    usage = resp.usage
    rec = {"model": resp.model, "stop_reason": resp.stop_reason,
           "request_id": getattr(resp, "_request_id", None),
           "usage": {k: getattr(usage, k, 0) or 0 for k in (
               "input_tokens", "output_tokens", "cache_read_input_tokens",
               "cache_creation_input_tokens")}}
    if resp.stop_reason == "refusal":
        details = getattr(resp, "stop_details", None)
        rec["refusal"] = getattr(details, "category", None) or "refusal"
        return rec
    text = next((b.text for b in resp.content if b.type == "text"), None)
    if resp.stop_reason == "max_tokens" or text is None:
        rec["error"] = f"no complete answer (stop reason {resp.stop_reason})"
        return rec
    try:
        rec["names"] = {e["id"]: {"name": e["name"], "reason": e["reason"]}
                        for e in json.loads(text)["names"]}
    except (ValueError, KeyError, TypeError) as e:
        rec["error"] = f"unreadable answer: {e}"
    return rec


# ---- the command -----------------------------------------------------------


def suggest_names(ws, apk, targets=(), model=None, effort="medium",
                  dry_run=False, yes=False, confirm=None, all_names=False,
                  write=True, cache_dir=None, prompts_dir=None, workers=4,
                  price=None, client=None, log=None):
    """Suggest names for `targets` (ids, descriptors or Java names) or for
    every identifier whose name looks obfuscated; returns a dict (see
    format_result). `model` is a line ("opus", "sonnet") or a model id,
    DEFAULT_MODEL if none; a dry run without one estimates each line.
    `confirm(text)` -> bool is asked before requests estimated above
    CONFIRM_USD (or at an unknown price) are sent; without it they need
    `yes`."""
    log = log or (lambda *_: None)
    if effort not in EFFORTS:
        raise ToolError(f"effort must be one of {', '.join(EFFORTS)}")
    if not dry_run and not model:
        model = DEFAULT_MODEL
    src = os.path.abspath(os.path.expanduser(apk))
    code, counts, workdir = ensure_deobfuscated(ws, src, cache_dir)
    n = Names(names_path(src))
    # Requests show the code to read (p); targets and results use the ids of
    # `apk` itself (mine), as the other commands print them for it. Both
    # files have the same identifiers (the names file relies on that), but
    # removed counter fields shift the ids of the fields after them.
    p = ws.open(code)[0]
    mine = ws.open(src)[0] if code != src else p
    r, r_mine = Renderer(p, n), Renderer(mine, n)
    picked = None
    if targets:
        chosen = [resolve(mine, r_mine, t) for t in targets]
        for x in chosen:
            why = None if isinstance(x, Klass) else unnameable(mine, n, x)
            if why:
                raise ToolError(f"{x.id} {r_mine.key(x)}: no suggestion: "
                                f"{why}")
        picked = [_counterpart(p, x, True) for x in chosen]
    requests = build_requests(p, n, r, _components(p), picked, all_names)
    result = {
        "apk": src, "code": code,
        "counter_fields_removed": counts["counter_fields_removed"],
        "model": model, "effort": effort, "names_file": n.path,
        "requests": len(requests), "suggestions": [], "problems": [],
    }
    labels = {}  # id in the requests -> (id in apk, how apk's text shows it)
    for q in requests:
        for x in q.targets:
            y = _counterpart(mine, x) or x
            labels[x.id] = (y.id, r_mine.type(y.name) if isinstance(y, Klass)
                            else r_mine.key(y))
    if dry_run:
        folder = os.path.abspath(prompts_dir or os.path.join(workdir,
                                                             "prompts"))
        os.makedirs(folder, exist_ok=True)
        for old in os.listdir(folder):  # an earlier dry run's prompts
            if re.fullmatch(r"\d{4}\.txt", old):
                os.remove(os.path.join(folder, old))
        for i, q in enumerate(requests, 1):
            with open(os.path.join(folder, f"{i:04d}.txt"), "w",
                      encoding="utf-8") as f:
                f.write(f"# family {q.family}\n# system\n{SYSTEM}\n\n# user"
                        f"\n{q.text}\n{q.question()}\n")
        result["estimate"] = estimate(requests, model_line(model), price)
        if not model:
            result["default_model"] = DEFAULT_MODEL
        result["prompts"] = folder
        return result
    if not requests:
        return result

    answers = os.path.join(workdir, "answers")
    os.makedirs(answers, exist_ok=True)
    client = client or make_client()
    try:
        model_id = resolve_model(client, model)
    except Unauthorized as e:
        raise ToolError(str(e)) from None
    result["model"] = model_id
    records, todo = [None] * len(requests), []
    for i, q in enumerate(requests):
        path = os.path.join(answers, q.cache_key(model_id, effort) + ".json")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                records[i] = json.load(f)
        else:
            todo.append((i, path))
    result["cached"] = len(requests) - len(todo)
    if todo:
        # Priced by the line asked for ("opus"), or by the id's line.
        est = estimate([requests[i] for i, _ in todo], model_line(model),
                       price)
        cost = next(iter(est["cost_usd"].values()), None)
        text = (f"send {len(todo)} request(s) with the code of "
                f"{len(todo)} class famil{'y' if len(todo) == 1 else 'ies'} "
                f"to the Claude API ({model_id}): about "
                f"{est['input_tokens']} input and {est['output_tokens']} "
                "output tokens, " + (f"about ${cost:.2f}" if cost is not None
                                     else "cost unknown for this model"))
        result["estimate"] = est
        if not yes and (cost is None or cost > CONFIRM_USD):
            if confirm is None:
                raise ToolError(f"would {text}; pass --yes to send them")
            if not confirm(text[0].upper() + text[1:] + "?"):
                raise ToolError("cancelled")
        log(text[0].upper() + text[1:])
        _send(client, model_id, effort, requests, records, todo, workers,
              log)

    usage, answered_by = {}, {}
    for q, rec in zip(requests, records):
        rec = rec or {}
        for k, v in rec.get("usage", {}).items():
            usage[k] = usage.get(k, 0) + v
        if "names" in rec:  # another model, when a fallback answered
            who = rec.get("model") or model_id
            answered_by[who] = answered_by.get(who, 0) + 1
        if "names" not in rec:
            result["problems"].append({
                "family": q.family,
                **({"refusal": rec["refusal"]} if rec.get("refusal") else
                   {"error": rec.get("error", "no answer")})})
    result["usage"] = usage
    result["answered_by"] = answered_by
    result["written"] = _apply(p, src, requests, records, labels, write,
                               result["suggestions"])
    return result


def _send(client, model, effort, requests, records, todo, workers, log):
    """Send the requests in `todo` ([(index, cache path)]), `workers` at a
    time; cache each answer that is complete or a refusal."""
    with concurrent.futures.ThreadPoolExecutor(max(1, workers)) as pool:
        futures = {pool.submit(ask, client, model, effort, requests[i]):
                   (i, path) for i, path in todo}
        try:
            for done, fut in enumerate(
                    concurrent.futures.as_completed(futures), 1):
                i, path = futures[fut]
                rec = fut.result()
                records[i] = rec
                if "names" in rec or "refusal" in rec:
                    _write_json(path, rec)
                status = rec.get("error") or (
                    f"declined ({rec['refusal']})" if "refusal" in rec
                    else f"{len(rec['names'])} names")
                log(f"[{done}/{len(todo)}] {requests[i].family}: {status}")
        except Unauthorized as e:
            for f in futures:
                f.cancel()
            raise ToolError(str(e)) from None


def _apply(p, src, requests, records, labels, write, out):
    """Record the answers in the names file (when `write`); append one
    entry per target to `out`; return how many names were written."""
    n = Names(names_path(src))  # read again: it may have changed meanwhile
    written = 0
    for q, rec in zip(requests, records):
        answers = (rec or {}).get("names") or {}
        source = (rec or {}).get("model", "")
        for x in q.targets:
            entry = {"id": labels[x.id][0],
                     "kind": "class" if isinstance(x, Klass) else x.kind,
                     "target": labels[x.id][1],
                     "descriptor": x.name if isinstance(x, Klass) else x.key}
            out.append(entry)
            a = answers.get(x.id)
            if not a or not str(a.get("name", "")).strip():
                entry["status"] = "no answer"
                continue
            entry["name"], entry["reason"] = a["name"].strip(), a["reason"]
            if not write:
                entry["status"] = "suggested"
                continue
            if n.named(x.name if isinstance(x, Klass) else x):
                entry["status"] = "already named"  # e.g. a method family
                continue
            if isinstance(x, Klass) and re.search(r"[./$]", entry["name"]):
                # rename_class would take a package or refuse the '$'
                entry["status"] = "not written: not a simple class name"
                continue
            try:
                if isinstance(x, Klass):
                    n.rename_class(p, x, entry["name"], a["reason"], source)
                else:
                    n.rename_member(p, x, entry["name"], a["reason"], source)
            except RenameError as e:
                entry["status"] = f"not written: {e}"
                continue
            entry["status"] = "written"
            written += 1
    if written:
        try:
            n.save()
        except OSError as e:
            raise ToolError(f"cannot write {n.path}: {e.strerror}") from None
    return written


def format_result(res):
    """The result of suggest_names as text."""
    lines = []
    if res["counter_fields_removed"]:
        lines.append(f"code: the deobfuscated copy {res['code']} "
                     f"({res['counter_fields_removed']} counter fields "
                     "removed)")
    else:
        lines.append(f"code: {res['code']} (Deoptfuscator removed no counter "
                     "field)")
    est = res.get("estimate")
    if "prompts" in res:
        lines.append(f"dry run: {res['requests']} request(s) for "
                     f"{est['identifiers']} identifiers written to "
                     f"{res['prompts']}; nothing was sent")
        lines.append(f"estimate (rough): about {est['input_tokens']} input "
                     f"and {est['output_tokens']} output tokens")
        for line, cost in est["cost_usd"].items():
            mark = " (the default)" if line == res.get("default_model") else ""
            lines.append(f"  about ${cost:.2f} with {line}{mark}")
        return "\n".join(lines)
    if not res["requests"]:
        lines.append("nothing to name: every identifier that looks "
                     "obfuscated already has a name (--all-names asks for "
                     "the others too)")
        return "\n".join(lines)
    usage = res.get("usage", {})
    lines.append(f"model: {res['model']}, effort {res['effort']}; "
                 f"{res['requests']} request(s), {res.get('cached', 0)} "
                 f"answered from the cache; tokens: "
                 f"{usage.get('input_tokens', 0)} input "
                 f"(+{usage.get('cache_read_input_tokens', 0)} cache reads), "
                 f"{usage.get('output_tokens', 0)} output")
    for s in res["suggestions"]:
        if "name" in s:
            lines.append(f"{s['id']} {s['target']} -> {s['name']}  "
                         f"[{s['status']}] {s['reason']}")
        else:
            lines.append(f"{s['id']} {s['target']}: {s['status']}")
    for prob in res["problems"]:
        what = (f"declined ({prob['refusal']})" if "refusal" in prob
                else prob["error"])
        lines.append(f"family {prob['family']}: {what}")
    if res.get("written"):
        lines.append(f"{res['written']} names written to {res['names_file']} "
                     "(rename or export them like any other names)")
    return "\n".join(lines)


def _counterpart(p, x, required=False):
    """The class or member of program `p` with the identifier of `x` (from
    another file), or None; with `required`, a ToolError instead of None."""
    if isinstance(x, Klass):
        y = p.classes.get(x.name)
    else:
        k = p.classes.get(x.cls)
        table = k and (k.methods if x.kind == "method" else k.fields)
        y = table.get((x.name, x.desc)) if table else None
    if y is None and required:
        what = x.name if isinstance(x, Klass) else x.key
        raise ToolError(f"{x.id} {what} is not in Deoptfuscator's output "
                        "(a removed counter field?): nothing to name")
    return y


def _write_json(path, data):
    folder = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=folder)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def _by_id(member):
    return int(member.id[1:])
