# SPDX-FileCopyrightText: 2026 AOT Technologies
# SPDX-License-Identifier: Apache-2.0
"""Circuit definitions: graph helpers, ctx paths, validation.

A definition is JSON::

    {"trigger": {"kind": "manual", "inputs": [{"key", "type", "required"}]},
     "steps": [Step], "edges": [{"from", "port", "to"}], "layout": {id: {"x", "y"}}}

Steps: ``connector`` (connector_id, action, config, inputs, on_error), ``llm`` (model, prompt,
reply, schema, on_error), ``condition`` (match, rules), ``transform`` (fields). An LLM step's
prompt is text that may hold ``{{ ctx.… }}`` placeholders; ``reply`` is ``text`` or ``json``, and an
optional ``schema`` (a JSON Schema) is checked against a json reply. Input values are a JSON
literal or ``{"$ref": "ctx.…"}``; transform fields may also be ``{"$template": "… {{ ctx.… }} …"}``
or a JSONata expression ``{"$expr": "…"}`` (see :mod:`playground.engine.expressions`).
The trigger is the pseudo-step ``trigger``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from playground.engine.expressions import expression_refs, is_expr, syntax_error

TRIGGER = "trigger"
PORTS = ("ok", "error", "true", "false")
STEP_KINDS = ("connector", "llm", "condition", "transform")
COND_OPS = ("equals", "not equals", "is empty", "is not empty", "greater than", "contains")
LLM_REPLIES = ("text", "json")
# A model id as saved in an LLM step: ``claude/<model>``, ``local/<provider>/<model>`` or a bare
# Claude alias saved before model ids. The model part becomes a ``claude --model`` argument, so it
# must not look like an option.
MODEL_ID_PATTERN = (
    r"^(?:claude/[A-Za-z0-9][A-Za-z0-9._:-]{0,99}"
    r"|local/[a-z0-9][a-z0-9_-]{0,63}/[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}"
    r"|sonnet|opus|haiku)$"
)
MODEL_ID = re.compile(MODEL_ID_PATTERN)

# What one circuit may hold. Saves over these are refused; they keep a definition (and every run
# that copies it) to a size the editor, the engine and a model's context can handle. Checked by
# the Pydantic schema in :func:`limit_problem`.
LIMITS = {
    "steps": 200,
    "edges": 1_000,
    "trigger_inputs": 50,
    "fields": 100,  # per transform step
    "rules": 50,  # per condition
    "inputs": 200,  # per connector step
    "title": 120,  # characters
    "prompt": 8_000,  # characters
    "string": 20_000,  # characters in any one value, key, template or rule
}
STEP_ID = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_PORT_RANK = {"ok": 0, "true": 0, "false": 1, "error": 2}
_TEMPLATE = re.compile(r"\{\{\s*(ctx(?:\.[A-Za-z0-9_\-]+|\[\d+\])*)\s*\}\}")
_PATH_TOKEN = re.compile(r"\.([A-Za-z0-9_\-]+)|\[(\d+)\]")


class DefinitionError(ValueError):
    """The definition can't be run (cycle, unknown step, bad edge)."""


@dataclass
class Issue:
    step: str | None
    kind: str  # cycle | edge | ref | inputs | action | errout | config | setup | id | rule | expr
    message: str
    blocking: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "kind": self.kind,
            "message": self.message,
            "blocking": self.blocking,
        }


@dataclass
class Graph:
    steps: dict[str, dict[str, Any]]
    edges: list[dict[str, str]]
    layout: dict[str, dict[str, float]] = field(default_factory=dict)
    # Edges by endpoint, in edge order: every lookup is O(degree), not a scan of all edges
    # (validate walks ancestors per step, which made a scan O(V²·E)). ``edges`` is never
    # mutated after construction.
    _in: dict[str, list[dict[str, str]]] = field(
        init=False, repr=False, compare=False, default_factory=dict
    )
    _out: dict[str, list[dict[str, str]]] = field(
        init=False, repr=False, compare=False, default_factory=dict
    )

    def __post_init__(self) -> None:
        for e in self.edges:
            self._in.setdefault(e["to"], []).append(e)
            self._out.setdefault(e["from"], []).append(e)

    @classmethod
    def from_definition(cls, definition: Mapping[str, Any]) -> "Graph":
        steps: dict[str, dict[str, Any]] = {}
        for step in definition.get("steps") or []:
            sid = str(step.get("id") or "")
            if not sid or sid == TRIGGER or sid in steps:
                raise DefinitionError(f"duplicate or invalid step id {sid!r}")
            steps[sid] = dict(step)
        edges = []
        for e in definition.get("edges") or []:
            src, dst, port = str(e.get("from")), str(e.get("to")), str(e.get("port") or "ok")
            if port not in PORTS:
                raise DefinitionError(f"unknown port {port!r}")
            if src != TRIGGER and src not in steps or dst not in steps:
                raise DefinitionError(f"edge {src}->{dst} names an unknown step")
            edges.append({"from": src, "port": port, "to": dst})
        return cls(steps=steps, edges=edges, layout=dict(definition.get("layout") or {}))

    def incoming(self, sid: str) -> list[dict[str, str]]:
        return list(self._in.get(sid, ()))

    def outgoing(self, sid: str) -> list[dict[str, str]]:
        return list(self._out.get(sid, ()))

    def ancestors(self, sid: str) -> set[str]:
        out: set[str] = set()
        stack = [sid]
        while stack:
            cur = stack.pop()
            for e in self._in.get(cur, ()):
                if e["from"] not in out:
                    out.add(e["from"])
                    stack.append(e["from"])
        return out

    def after_error(self) -> set[str]:
        """Steps a failure can lead to: each error edge's target and everything downstream of
        it. ``ctx.error`` is only ever set for these."""
        out: set[str] = set()
        for e in self.edges:
            if e["port"] == "error" and e["to"] not in out:
                out.add(e["to"])
                out |= self.descendants(e["to"])
        return out

    def descendants(self, sid: str) -> set[str]:
        out: set[str] = set()
        stack = [sid]
        while stack:
            cur = stack.pop()
            for e in self._out.get(cur, ()):
                if e["to"] not in out:
                    out.add(e["to"])
                    stack.append(e["to"])
        return out

    def _pos(self, sid: str) -> tuple[float, float]:
        p = self.layout.get(sid) or {}
        return float(p.get("y", 0)), float(p.get("x", 0))

    def order(self) -> list[str]:
        """Topological order, following a branch to its end before the next (LIFO Kahn's).

        Matches the editor's numbering: true/ok branches first, then false, then error; ties by
        x position. Raises :class:`DefinitionError` on a cycle.
        """
        ids = [TRIGGER, *self.steps]
        indeg = {i: 0 for i in ids}
        for e in self.edges:
            indeg[e["to"]] += 1
        roots = [i for i in ids if indeg[i] == 0 and i != TRIGGER]
        roots.sort(key=self._pos, reverse=True)
        stack = roots + [TRIGGER]
        order: list[str] = []
        while stack:
            cur = stack.pop()
            order.append(cur)
            outs = sorted(
                self.outgoing(cur),
                key=lambda e: (_PORT_RANK.get(e["port"], 3), self._pos(e["to"])[1]),
            )
            ready = []
            for e in outs:
                indeg[e["to"]] -= 1
                if indeg[e["to"]] == 0:
                    ready.append(e["to"])
            stack.extend(reversed(ready))
        if len(order) != len(ids):
            raise DefinitionError("the circuit has a cycle")
        return order


# ---- values and ctx paths -------------------------------------------------------------


def is_ref(value: Any) -> bool:
    return isinstance(value, Mapping) and set(value) == {"$ref"} and isinstance(value["$ref"], str)


def is_template(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and set(value) == {"$template"}
        and isinstance(value["$template"], str)
    )


class MissingPath(LookupError):
    pass


def parse_path(path: str) -> list[str | int]:
    if not path.startswith("ctx"):
        raise MissingPath(path)
    rest = path[3:]
    parts: list[str | int] = []
    pos = 0
    for m in _PATH_TOKEN.finditer(rest):
        if m.start() != pos:
            raise MissingPath(path)
        parts.append(m.group(1) if m.group(1) is not None else int(m.group(2)))
        pos = m.end()
    if pos != len(rest):
        raise MissingPath(path)
    return parts


def lookup(ctx: Mapping[str, Any], path: str) -> Any:
    """Resolve ``ctx.a.b[0]`` (or ``ctx.a.b.0``) against ``ctx``. Raises :class:`MissingPath`."""
    cur: Any = ctx
    for part in parse_path(path):
        if isinstance(cur, Mapping):
            if isinstance(part, int):
                part = str(part)
            if part not in cur:
                raise MissingPath(path)
            cur = cur[part]
        elif isinstance(cur, list):
            try:
                idx = int(part)
                cur = cur[idx]
            except (ValueError, IndexError):
                raise MissingPath(path) from None
        else:
            raise MissingPath(path)
    return cur


def is_error_path(path: str) -> bool:
    """``ctx.error`` (the run's latest failure) or a path inside it."""
    return path == "ctx.error" or path.startswith(("ctx.error.", "ctx.error["))


def ref_step(path: str) -> str | None:
    m = re.match(r"^ctx\.steps\.([A-Za-z0-9_]+)", path)
    return m.group(1) if m else None


def template_paths(template: str) -> list[str]:
    return [m.group(1) for m in _TEMPLATE.finditer(template)]


def render_template(
    template: str,
    ctx: Mapping[str, Any],
    wrap: Callable[[str, str], str] | None = None,
) -> str:
    """Fill ``{{ ctx.… }}`` placeholders in one pass: a filled-in value is never read as a
    placeholder itself. ``wrap(path, text)``, when given, wraps each filled-in value."""

    def sub(m: re.Match[str]) -> str:
        value = lookup(ctx, m.group(1))
        if isinstance(value, (dict, list)):
            import json

            text = json.dumps(value, default=str, ensure_ascii=False)
        else:
            text = "" if value is None else str(value)
        return wrap(m.group(1), text) if wrap else text

    return _TEMPLATE.sub(sub, template)


def value_refs(value: Any) -> list[str]:
    if is_ref(value):
        return [value["$ref"]]
    if is_template(value):
        return template_paths(value["$template"])
    if is_expr(value):
        return expression_refs(value["$expr"])
    return []


def step_refs(step: Mapping[str, Any]) -> list[tuple[str, str]]:
    """``(field, path)`` for every ctx path a step reads."""
    out: list[tuple[str, str]] = []
    for key, value in (step.get("inputs") or {}).items():
        out.extend((key, p) for p in value_refs(value))
    for key, value in (step.get("fields") or {}).items():
        out.extend((key, p) for p in value_refs(value))
    for i, rule in enumerate(step.get("rules") or []):
        left = rule.get("left")
        if isinstance(left, str):
            out.append((f"rule {i + 1}", left))
        elif is_ref(left):
            out.append((f"rule {i + 1}", left["$ref"]))
    if isinstance(step.get("prompt"), str):
        out.extend(("prompt", p) for p in template_paths(step["prompt"]))
    return out


# ---- titles and step ids --------------------------------------------------------------
#
# A step's id is its title in snake_case ("Fetch users" -> ``ctx.steps.fetch_users``), so ctx
# paths read as the step they come from. Titles are required and unique (by id). The editor keeps
# id and title in step; :func:`normalize_titles` makes any stored definition conform.

_STEP_REF = re.compile(r"(ctx\.steps\.)([A-Za-z0-9_]+)")


def title_id(title: str) -> str:
    """The step id for a title ('' when the title has no letters or digits). Mirrors the editor."""
    clean = re.sub(r"[^a-z0-9_]+", "_", title.lower()).strip("_")
    clean = re.sub(r"^(\d)", r"s_\1", clean)
    return clean[:48].rstrip("_")


def _id_title(sid: str) -> str:
    words = sid.replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else "Step"


def rewrite_paths(definition: dict[str, Any], path: Callable[[str], str]) -> None:
    """Apply ``path`` to the text of every ctx reference, in place: inputs, transform fields,
    condition rules and LLM prompts."""

    def value(v: Any) -> Any:
        if is_ref(v):
            return {"$ref": path(v["$ref"])}
        if is_template(v):
            return {"$template": path(v["$template"])}
        if is_expr(v):
            return {"$expr": path(v["$expr"])}
        return v

    for step in definition.get("steps") or []:
        for key in ("inputs", "fields"):
            if isinstance(step.get(key), dict):
                step[key] = {k: value(v) for k, v in step[key].items()}
        for rule in step.get("rules") or []:
            left = rule.get("left")
            if isinstance(left, str):
                rule["left"] = path(left)
            elif is_ref(left):
                rule["left"] = value(left)
        if isinstance(step.get("prompt"), str):
            step["prompt"] = path(step["prompt"])


def rename_steps(definition: dict[str, Any], mapping: Mapping[str, str]) -> None:
    """Rename step ids in place: the steps, edges, layout and every ctx path that reads them."""
    if not mapping:
        return
    rewrite_paths(
        definition,
        lambda p: _STEP_REF.sub(lambda m: m.group(1) + mapping.get(m.group(2), m.group(2)), p),
    )
    for step in definition.get("steps") or []:
        step["id"] = mapping.get(step.get("id"), step.get("id"))
    for e in definition.get("edges") or []:
        e["from"] = mapping.get(e.get("from"), e.get("from"))
        e["to"] = mapping.get(e.get("to"), e.get("to"))
    layout = definition.get("layout")
    if isinstance(layout, dict):
        definition["layout"] = {mapping.get(k, k): v for k, v in layout.items()}


def normalize_titles(definition: dict[str, Any]) -> dict[str, Any]:
    """Give every step a unique title and the id it implies, in place (and return it).

    A step with no title gets one from its id (so its id stays). A title whose id is taken by an
    earlier step gets a number ("Fetch users 2"). A step whose id doesn't match its title is
    renamed, with every reference to it.
    """
    taken: set[str] = {TRIGGER}
    mapping: dict[str, str] = {}
    for step in definition.get("steps") or []:
        sid = str(step.get("id") or "")
        title = str(step.get("title") or "").strip() or _id_title(sid)
        base, n = title, 2
        new = title_id(title) or sid or "step"
        while new in taken:
            title = f"{base} {n}"
            new = title_id(title) or f"step_{n}"
            n += 1
        taken.add(new)
        step["title"] = title
        if new != sid:
            mapping[sid] = new
    rename_steps(definition, mapping)
    return definition


# ---- LLM steps saved before custom prompts ----------------------------------------------
#
# LLM steps used to pick a built-in action: ``summarize`` (inputs text, max_lines; output
# ``summary``) or ``extract`` (inputs text, schema; output ``data``). :func:`normalize_llm_steps`
# turns them into the prompt they stood for (an extract step keeps its ``schema``, which the reply
# is still checked against), and points ``output.summary`` reads at ``output.text``.


def _as_prompt_text(value: Any) -> str:
    import json

    if is_ref(value):
        return "{{ " + str(value["$ref"]) + " }}"
    if is_template(value):
        return str(value["$template"])
    if isinstance(value, str):
        return value
    return json.dumps(value)


def _expr_input_step(definition: dict[str, Any], step: dict[str, Any], expr: Any) -> str:
    """Put a transform that computes ``expr`` in front of ``step`` (a prompt can only fill in ctx
    paths, not evaluate an expression); return the ctx path of its result."""
    sid = str(step.get("id") or "")
    title = f"{str(step.get('title') or '').strip() or _id_title(sid)} input"
    tid = title_id(title) or f"{sid}_input"
    steps = definition["steps"]
    steps.insert(
        steps.index(step),
        {"id": tid, "kind": "transform", "title": title, "fields": {"text": expr}},
    )
    edges = definition.get("edges")
    if isinstance(edges, list):
        for e in edges:
            if isinstance(e, dict) and e.get("to") == sid:
                e["to"] = tid
        edges.append({"from": tid, "port": "ok", "to": sid})
    layout = definition.get("layout")
    if isinstance(layout, dict) and isinstance(layout.get(sid), dict):
        pos = layout[sid]
        if isinstance(pos.get("x"), (int, float)) and isinstance(pos.get("y"), (int, float)):
            layout[tid] = {"x": pos["x"] - 280, "y": pos["y"]}
    return f"ctx.steps.{tid}.output.text"


def normalize_llm_steps(definition: dict[str, Any]) -> dict[str, Any]:
    """Convert summarize/extract LLM steps to prompts, in place (and return it)."""
    import json

    summaries: set[str] = set()
    for step in list(definition.get("steps") or []):
        if not isinstance(step, dict) or step.get("kind") != "llm" or "prompt" in step:
            continue
        action = step.pop("action", None)
        inputs = step.pop("inputs", None) or {}
        raw = inputs.get("text", "")
        if is_expr(raw):
            text = "{{ " + _expr_input_step(definition, step, raw) + " }}"
        else:
            text = _as_prompt_text(raw)
        if action == "extract":
            schema = inputs.get("schema") or {}
            step["prompt"] = (
                f"Extract fields from {text}. Reply with JSON that matches this JSON schema:\n"
                f"{json.dumps(schema, indent=2)}"
            )
            step["reply"] = "json"
            if isinstance(schema, Mapping) and schema:
                step["schema"] = dict(schema)
        else:
            lines = inputs.get("max_lines")
            limit = (
                f" in at most {int(lines)} lines"
                if isinstance(lines, (int, float)) and lines
                else ""
            )
            step["prompt"] = f"Summarize {text}{limit}."
            step["reply"] = "text"
            summaries.add(str(step.get("id")))
    if summaries:
        old = re.compile(
            r"\bctx\.steps\.(" + "|".join(map(re.escape, summaries)) + r")\.output\.summary\b"
        )
        rewrite_paths(definition, lambda p: old.sub(r"ctx.steps.\1.output.text", p))
    return definition


def llm_schema_problem(schema: Any) -> str | None:
    """Why an LLM step's ``schema`` can't be checked against its reply, or None. (A text reply
    ignores it.)"""
    if not isinstance(schema, Mapping):
        return "schema must be a JSON object (a JSON Schema)"
    try:
        import jsonschema  # type: ignore[import-untyped]
    except ImportError:  # pragma: no cover - jsonschema ships with the MCP extra
        return None
    try:
        jsonschema.validators.validator_for(schema).check_schema(schema)
    except jsonschema.SchemaError as exc:
        return f"schema isn't a valid JSON Schema: {exc.message}"
    return None


def normalize_definition(definition: dict[str, Any]) -> dict[str, Any]:
    """Bring a stored definition up to date, in place: LLM prompts, then titles and ids."""
    return normalize_titles(normalize_llm_steps(definition))


# ---- validation -----------------------------------------------------------------------


def _limit_schema() -> Any:
    """The size and shape limits as a Pydantic schema (built once, on first use)."""
    from typing import Annotated, Optional, Union

    from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter
    from typing_extensions import TypeAliasType

    text = Annotated[str, StringConstraints(max_length=LIMITS["string"])]
    # Any JSON value whose strings (and keys) are all within the limit.
    value = TypeAliasType(  # type: ignore[misc]
        "LimitedValue",
        Union[text, bool, int, float, None, list["LimitedValue"], dict[text, "LimitedValue"]],  # type: ignore[valid-type]  # noqa: F821 - the alias's own name
    )

    class Step(BaseModel):
        model_config = ConfigDict(extra="allow")
        title: Optional[Annotated[str, StringConstraints(max_length=LIMITS["title"])]] = None
        prompt: Optional[Annotated[str, StringConstraints(max_length=LIMITS["prompt"])]] = None
        model: Optional[Annotated[str, StringConstraints(pattern=MODEL_ID_PATTERN)]] = None
        inputs: Optional[dict[text, value]] = Field(None, max_length=LIMITS["inputs"])  # type: ignore[valid-type]
        fields: Optional[dict[text, value]] = Field(None, max_length=LIMITS["fields"])  # type: ignore[valid-type]
        rules: Optional[list[dict[text, value]]] = Field(None, max_length=LIMITS["rules"])  # type: ignore[valid-type]
        schema_: Optional[dict[text, value]] = Field(None, alias="schema")  # type: ignore[valid-type]

    class Trigger(BaseModel):
        model_config = ConfigDict(extra="allow")
        inputs: Optional[list[dict[text, value]]] = Field(None, max_length=LIMITS["trigger_inputs"])  # type: ignore[valid-type]

    class Definition(BaseModel):
        model_config = ConfigDict(extra="allow")
        trigger: Optional[Trigger] = None
        steps: Optional[list[Step]] = Field(None, max_length=LIMITS["steps"])
        edges: Optional[list[dict[str, Any]]] = Field(None, max_length=LIMITS["edges"])

    return TypeAdapter(Definition)


_SCHEMA: Any = None
_LIMIT_ERRORS = {"string_too_long", "too_long", "string_pattern_mismatch"}
_UNION_TAG = re.compile(r"^(constrained-str|str|bool|int|float|none|list\[.*\]|dict\[.*\])$")


def limit_problem(definition: Mapping[str, Any]) -> str | None:
    """Why a definition can't be saved (too big, or a model id that isn't valid), or None."""
    from pydantic import ValidationError

    global _SCHEMA
    if _SCHEMA is None:
        _SCHEMA = _limit_schema()
    try:
        _SCHEMA.validate_python(definition)
    except ValidationError as exc:
        errors = exc.errors(include_url=False)
        # A value is a union (string, number, list, …): report the limit it broke, not the
        # branches it didn't match, and leave the union's branch names out of the location.
        err = next((e for e in errors if e["type"] in _LIMIT_ERRORS), errors[0])
        loc = [
            p if len(str(p)) <= 40 else f"{str(p)[:40]}…"
            for p in err["loc"]
            if not (isinstance(p, str) and _UNION_TAG.match(p))
        ]
        where = ".".join(str(p) for p in loc)
        if len(loc) > 1 and loc[0] == "steps" and isinstance(loc[1], int):
            # The step itself may be what's malformed (a string, number or list), not a dict.
            step = (definition.get("steps") or [])[loc[1]]
            sid = (step.get("id") if isinstance(step, Mapping) else None) or f"step {loc[1] + 1}"
            where = ".".join([str(sid), *(str(p) for p in loc[2:])])
        message = (
            "the model id isn't valid"
            if loc[-1:] == ["model"]
            else err["msg"][:1].lower() + err["msg"][1:]
        )
        return f"{where}: {message}"
    return None


def signature(step: Mapping[str, Any]) -> Any:
    """What makes a step "unchanged" for retry-from-step reuse."""
    keys = (
        "kind",
        "connector_id",
        "action",
        "config",
        "inputs",
        "model",
        "rules",
        "match",
        "fields",
        "prompt",
        "reply",
        "schema",
    )
    return tuple((k, _freeze(step.get(k))) for k in keys)


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return tuple(sorted((k, _freeze(v)) for k, v in value.items()))
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


def validate(
    definition: Mapping[str, Any],
    *,
    required_inputs: Mapping[tuple[str, str], Iterable[str]] | None = None,
    configs: Mapping[str, list[str]] | None = None,
    tenant: str | None = None,
) -> list[Issue]:
    """Problems with a definition. ``blocking`` issues stop a run; the rest are warnings.

    ``required_inputs`` maps (connector, action) → required input keys; ``configs`` maps
    connector → the tenant's config names (config pre-flight warns, never blocks).
    """
    issues: list[Issue] = []
    try:
        graph = Graph.from_definition(definition)
        graph.order()
    except DefinitionError as exc:
        return [Issue(None, "cycle" if "cycle" in str(exc) else "edge", str(exc), blocking=True)]
    trigger_keys = {
        str(i.get("key")) for i in (definition.get("trigger") or {}).get("inputs") or []
    }
    after_error = graph.after_error()
    for sid, step in graph.steps.items():
        kind = step.get("kind")
        if not STEP_ID.match(sid):
            issues.append(Issue(sid, "id", "step ids are snake_case", blocking=True))
        if kind not in STEP_KINDS:
            issues.append(Issue(sid, "action", f"unknown step kind {kind!r}", blocking=True))
            continue
        if not graph.incoming(sid):
            issues.append(Issue(sid, "edge", "not connected: this step never runs"))
        ups = graph.ancestors(sid)
        for fld, path in step_refs(step):
            target = ref_step(path)
            if path.startswith("ctx.trigger."):
                key = path.split(".")[2].split("[")[0]
                if key not in trigger_keys:
                    issues.append(Issue(sid, "ref", f"{fld}: trigger has no input {key!r}"))
            elif target is not None and target not in ups:
                issues.append(Issue(sid, "ref", f"{fld}: {target} is not upstream"))
            elif is_error_path(path):
                if sid not in after_error:
                    issues.append(Issue(sid, "ref", f"{fld}: no error output leads here"))
            elif (
                target is None
                and path not in ("ctx.tenant",)
                and not path.startswith("ctx.trigger")
            ):
                issues.append(Issue(sid, "ref", f"{fld}: unknown path {path}"))
        if kind == "connector" and not step.get("action"):
            issues.append(Issue(sid, "action", "choose an action"))
        if (
            kind in ("connector", "llm", "transform")
            and step.get("on_error") == "error_output"
            and not any(e["port"] == "error" for e in graph.outgoing(sid))
        ):
            issues.append(Issue(sid, "errout", "error output not connected (acts like Stop)"))
        if kind == "transform":
            for name, value in (step.get("fields") or {}).items():
                if is_expr(value):
                    problem = syntax_error(value["$expr"])
                    if problem:
                        issues.append(Issue(sid, "expr", f"{name}: {problem}", blocking=True))
        if kind == "connector" and step.get("action"):
            req = list(
                (required_inputs or {}).get((step.get("connector_id"), step["action"])) or []
            )
            inputs = step.get("inputs") or {}
            missing = [k for k in req if inputs.get(k) in (None, "")]
            if missing:
                issues.append(
                    Issue(
                        sid,
                        "inputs",
                        f"{len(missing)} input{'s' if len(missing) != 1 else ''} missing",
                    )
                )
            if configs is not None:
                have = configs.get(str(step.get("connector_id"))) or []
                cfg = step.get("config") or "tenant_default"
                if not have:
                    issues.append(
                        Issue(sid, "setup", f"{step.get('connector_id')} isn't set up for {tenant}")
                    )
                elif cfg != "tenant_default" and cfg not in have:
                    issues.append(Issue(sid, "config", f"config missing: {cfg}"))
        if kind == "condition":
            for i, rule in enumerate(step.get("rules") or []):
                if rule.get("op") not in COND_OPS:
                    issues.append(
                        Issue(sid, "rule", f"rule {i + 1}: unknown operator", blocking=True)
                    )
        if kind == "llm":
            if not str(step.get("prompt") or "").strip():
                issues.append(Issue(sid, "action", "write a prompt", blocking=True))
            if (step.get("reply") or "text") not in LLM_REPLIES:
                issues.append(Issue(sid, "action", "reply is text or json", blocking=True))
            if step.get("schema") is not None and step.get("reply") == "json":
                problem = llm_schema_problem(step.get("schema"))
                if problem:
                    # Not blocking (the editor can't edit a schema): the run fails on it instead.
                    issues.append(Issue(sid, "action", problem))
    return issues
