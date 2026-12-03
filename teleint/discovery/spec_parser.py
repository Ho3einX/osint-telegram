"""Parsers for API documentation: OpenAPI 3, Swagger 2 (JSON or YAML), Postman v2 collections, Swagger UI pages.

Documents are parsed with ``json`` and ``yaml.safe_load`` only. Nothing fetched is ever executed.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urljoin

import yaml

COST_RE = re.compile(r"(?i)\b(?:cost[:\s]*([\d.]+)|\[cost\s*([\d.]+)|free)\b")
COMMON_SPEC_PATHS = [
    "/swagger/v1/swagger.json",
    "/openapi.json",
    "/swagger.json",
    "/v3/api-docs",
    "/api-docs",
    "/openapi.yaml",
    "/swagger.yaml",
    "/api/openapi.json",
    "/docs/openapi.json",
]


@dataclass
class Parameter:
    name: str
    location: str
    required: bool
    type: str | None = None
    is_array: bool = False


@dataclass
class Operation:
    operation_id: str
    method: str
    path: str
    summary: str | None
    parameters: list[Parameter] = field(default_factory=list)
    has_body: bool = False
    response_schema: str | None = None
    cost_hint: str | None = None
    tags: list[str] = field(default_factory=list)


@dataclass
class ApiSpec:
    title: str
    version: str | None
    format: str
    base_url: str | None
    auth: list[dict[str, Any]]
    operations: list[Operation]
    description: str | None = None
    digest: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def auth_type(self) -> str:
        if not self.auth:
            return "none"
        a = self.auth[0]
        if a.get("type") == "http":
            return f"http_{a.get('scheme', 'bearer')}"
        if a.get("type") == "apiKey":
            return f"api_key_{a.get('in', 'header')}"
        return str(a.get("type"))


class SpecParseError(ValueError):
    pass


def load_document(text: str) -> Any:
    text = text.strip()
    if not text:
        raise SpecParseError("empty document")
    if text[0] == "<":
        raise SpecParseError("HTML document, not a spec")
    if text[0] in "{[":
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise SpecParseError(f"invalid JSON: {exc}") from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SpecParseError(f"invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise SpecParseError("not a mapping")
    return data


def _op_id(method: str, path: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_").lower()
    return f"{method.lower()}_{slug}" or method.lower()


def _cost(summary: str | None) -> str | None:
    if not summary:
        return None
    m = COST_RE.search(summary)
    if not m:
        return None
    return "free" if m.group(0).lower() == "free" else (m.group(1) or m.group(2))


def _ref_name(schema: dict[str, Any] | None) -> str | None:
    if not schema:
        return None
    if "$ref" in schema:
        return schema["$ref"].rsplit("/", 1)[-1]
    if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        inner = _ref_name(schema["items"])
        return f"{inner}[]" if inner else "array"
    return schema.get("type")


def parse_openapi(doc: dict[str, Any], source_url: str | None = None) -> ApiSpec:
    is_v3 = str(doc.get("openapi", "")).startswith("3")
    is_v2 = str(doc.get("swagger", "")).startswith("2")
    if not (is_v3 or is_v2):
        raise SpecParseError("not an OpenAPI 3 or Swagger 2 document")
    info = doc.get("info") or {}
    if is_v3:
        servers = doc.get("servers") or []
        base = servers[0].get("url") if servers else None
        if base and source_url and not base.startswith("http"):
            base = urljoin(source_url, base)
        if not base and source_url:
            m = re.match(r"^(https?://[^/]+)", source_url)
            base = m.group(1) if m else None
        schemes = (doc.get("components") or {}).get("securitySchemes") or {}
    else:
        host = doc.get("host")
        scheme = (doc.get("schemes") or ["https"])[0]
        base = f"{scheme}://{host}{doc.get('basePath', '')}" if host else None
        schemes = doc.get("securityDefinitions") or {}
    auth = [
        {"name": k, **{kk: vv for kk, vv in v.items() if kk in {"type", "scheme", "in", "name", "bearerFormat"}}}
        for k, v in schemes.items()
    ]
    ops: list[Operation] = []
    for path, item in (doc.get("paths") or {}).items():
        common = item.get("parameters") or []
        for method, op in item.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                continue
            params = []
            for p in [*common, *(op.get("parameters") or [])]:
                if "$ref" in p:
                    continue
                schema = p.get("schema") or p
                params.append(
                    Parameter(
                        name=p.get("name", ""),
                        location=p.get("in", "query"),
                        required=bool(p.get("required")),
                        type=schema.get("type"),
                        is_array=schema.get("type") == "array",
                    )
                )
            resp_schema = None
            for code in ("200", "201", 200, 201):
                r = (op.get("responses") or {}).get(code)
                if r:
                    if is_v3:
                        content = r.get("content") or {}
                        media = content.get("application/json") or next(iter(content.values()), {})
                        resp_schema = _ref_name(media.get("schema"))
                    else:
                        resp_schema = _ref_name(r.get("schema"))
                    break
            ops.append(
                Operation(
                    operation_id=op.get("operationId") or _op_id(method, path),
                    method=method.upper(),
                    path=path,
                    summary=(op.get("summary") or op.get("description") or "").strip() or None,
                    parameters=params,
                    has_body=bool(op.get("requestBody"))
                    or any(p.get("in") == "body" for p in op.get("parameters") or []),
                    response_schema=resp_schema,
                    cost_hint=_cost(op.get("summary")),
                    tags=op.get("tags") or [],
                )
            )
    digest = hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()
    return ApiSpec(
        title=info.get("title") or "untitled",
        version=info.get("version"),
        format="openapi3" if is_v3 else "swagger2",
        base_url=base,
        auth=auth,
        operations=ops,
        description=info.get("description"),
        digest=digest,
    )


def parse_postman(doc: dict[str, Any]) -> ApiSpec:
    info = doc.get("info") or {}
    if "schema" not in info or "postman" not in str(info.get("schema")):
        raise SpecParseError("not a Postman collection")
    ops: list[Operation] = []
    variables = {v.get("key"): v.get("value") for v in doc.get("variable") or [] if isinstance(v, dict)}

    def walk(items: list[dict[str, Any]], prefix: str = "") -> None:
        for item in items:
            if "item" in item:
                walk(item["item"], prefix + item.get("name", "") + "/")
                continue
            req = item.get("request")
            if not isinstance(req, dict):
                continue
            url = req.get("url")
            raw = url.get("raw") if isinstance(url, dict) else str(url or "")
            path = "/" + "/".join(url.get("path") or []) if isinstance(url, dict) and url.get("path") else raw
            params = [
                Parameter(name=q.get("key", ""), location="query", required=not q.get("disabled", False))
                for q in (url.get("query") or [] if isinstance(url, dict) else [])
            ]
            ops.append(
                Operation(
                    operation_id=_op_id(req.get("method", "GET"), prefix + item.get("name", path)),
                    method=(req.get("method") or "GET").upper(),
                    path=path,
                    summary=item.get("name"),
                    parameters=params,
                    has_body=bool(req.get("body")),
                )
            )

    walk(doc.get("item") or [])
    auth = []
    if isinstance(doc.get("auth"), dict):
        auth = [{"name": "collection", "type": doc["auth"].get("type")}]
    base = variables.get("baseUrl") or variables.get("base_url")
    digest = hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()
    return ApiSpec(
        title=info.get("name") or "postman collection",
        version=None,
        format="postman2",
        base_url=base,
        auth=auth,
        operations=ops,
        description=info.get("description") if isinstance(info.get("description"), str) else None,
        digest=digest,
    )


def parse_any(text: str, source_url: str | None = None) -> ApiSpec:
    doc = load_document(text)
    if isinstance(doc, dict) and ("openapi" in doc or "swagger" in doc):
        return parse_openapi(doc, source_url)
    if isinstance(doc, dict) and "info" in doc and "item" in doc:
        return parse_postman(doc)
    raise SpecParseError("unrecognised API document")


def find_spec_urls_in_swagger_ui(html: str, scripts: dict[str, str], page_url: str) -> list[str]:
    """Locate spec URLs referenced by a Swagger UI page and its scripts (``url:`` or ``urls:[{url:..}]``)."""
    found: list[str] = []
    texts = [html, *scripts.values()]
    for text in texts:
        for m in re.finditer(r'"url"\s*:\s*"([^"]+)"|\burl\s*:\s*["\']([^"\']+)["\']', text):
            candidate = m.group(1) or m.group(2)
            if not candidate or "petstore.swagger.io" in candidate:
                continue
            if re.search(r"\.(json|ya?ml)(\?|$)|api-docs|openapi|swagger", candidate, re.I):
                full = urljoin(page_url, candidate)
                if full not in found:
                    found.append(full)
    return found


def script_srcs(html: str, page_url: str) -> list[str]:
    return [
        urljoin(page_url, s)
        for s in re.findall(r'<script[^>]+src="([^"]+)"', html)
        if not re.search(r"swagger-ui-(bundle|standalone)", s)
    ]
