"""Generate TypeScript contracts from the FastAPI OpenAPI schema.

Run ``python packages/api-client/generate.py`` to write the client types and
``python packages/api-client/generate.py --check`` to fail when they drift.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
_venv_candidates = (
    ROOT / ".venv" / "Scripts" / "python.exe",
    ROOT / ".venv" / "bin" / "python",
)
for _candidate in _venv_candidates:
    if _candidate.is_file() and Path(sys.executable).resolve() != _candidate.resolve():
        os.execv(str(_candidate), [str(_candidate), str(Path(__file__).resolve()), *sys.argv[1:]])
for _path in (ROOT, ROOT / "packages" / "contracts", ROOT / "packages" / "platform", ROOT / "apps" / "api"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
os.environ.setdefault("CROWDGUARD_DATABASE_PATH", ":memory:")

from crowdguard_api.main import app  # noqa: E402


OUTPUT = Path(__file__).resolve().parent / "src" / "generated.ts"
METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}


def _quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _literal(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return _quote(str(value))


def _type(schema: dict[str, Any] | None) -> str:
    if not schema:
        return "unknown"
    if "$ref" in schema:
        reference = schema["$ref"]
        if reference.startswith("#/components/schemas/"):
            return f"components[\"schemas\"][{_quote(reference.rsplit('/', 1)[-1])}]"
        return "unknown"
    if "const" in schema:
        return _literal(schema["const"])
    if "enum" in schema:
        return " | ".join(_literal(value) for value in schema["enum"])
    if "allOf" in schema:
        return " & ".join(f"({_type(item)})" for item in schema["allOf"])
    if "oneOf" in schema or "anyOf" in schema:
        variants = schema.get("oneOf", schema.get("anyOf", []))
        return " | ".join(f"({_type(item)})" for item in variants)
    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        return " | ".join(_type({**schema, "type": item}) for item in schema_type)
    if schema_type == "array":
        return f"Array<{_type(schema.get('items'))}>"
    if schema_type == "object" or "properties" in schema:
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))
        fields = [
            f"{_quote(key)}{' ' if key in required else '?'}: {_type(value)};"
            for key, value in properties.items()
        ]
        additional = schema.get("additionalProperties")
        if additional:
            value_type = "unknown" if additional is True else _type(additional)
            fields.append(f"[key: string]: {value_type};")
        return "{ " + " ".join(fields) + " }"
    return {
        "string": "string",
        "integer": "number",
        "number": "number",
        "boolean": "boolean",
        "null": "null",
    }.get(schema_type, "unknown")


def _content_schema(content: dict[str, Any] | None) -> str | None:
    if not content:
        return None
    media = content.get("application/json") or content.get("application/*+json")
    return _type(media.get("schema")) if media else None


def _operation(operation: dict[str, Any]) -> str:
    parts: list[str] = []
    parameters = operation.get("parameters", [])
    if parameters:
        groups: dict[str, list[tuple[str, str, bool]]] = {}
        for parameter in parameters:
            location = parameter.get("in", "query")
            groups.setdefault(location, []).append(
                (parameter["name"], _type(parameter.get("schema")), parameter.get("required", False))
            )
        param_fields = []
        for location, values in groups.items():
            fields = " ".join(
                f"{_quote(name)}{' ' if required else '?'}: {value_type};"
                for name, value_type, required in values
            )
            param_fields.append(f"{location}?: {{ {fields} }};")
        parts.append("parameters: { " + " ".join(param_fields) + " };")
    request_schema = _content_schema(operation.get("requestBody", {}).get("content"))
    if request_schema:
        parts.append(f"requestBody: {{ content: {{ \"application/json\": {request_schema} }} }};")
    responses = []
    for status, response in operation.get("responses", {}).items():
        content = response.get("content", {})
        response_schema = _content_schema(content)
        if response_schema:
            responses.append(f"{_quote(status)}: {{ content: {{ \"application/json\": {response_schema} }} }};")
        else:
            responses.append(f"{_quote(status)}: {{ headers: Record<string, unknown> }};")
    parts.append("responses: { " + " ".join(responses) + " };")
    return "{ " + " ".join(parts) + " }"


def render_types(openapi: dict[str, Any]) -> str:
    schemas = openapi.get("components", {}).get("schemas", {})
    lines = [
        "/* Generated from CrowdGuard FastAPI OpenAPI. Do not edit by hand. */",
        f"export type OpenApiVersion = {_quote(openapi.get('openapi', 'unknown'))};",
        "export interface components {",
        "  schemas: {",
    ]
    for name, schema in sorted(schemas.items()):
        lines.append(f"    {_quote(name)}: {_type(schema)};")
    lines.extend(["  };", "}", "", "export interface paths {"])
    for path, path_item in sorted(openapi.get("paths", {}).items()):
        lines.append(f"  {_quote(path)}: {{")
        for method in sorted(METHODS & path_item.keys()):
            operation = path_item[method]
            operation_type = _operation(operation)
            lines.append(f"    {method}: {operation_type};")
        lines.append("  };")
    lines.extend(["}", "", "export type ApiPath = keyof paths;", ""])
    return "\n".join(lines)


def expected_output() -> str:
    return render_types(app.openapi())


def check_generated() -> bool:
    return OUTPUT.is_file() and OUTPUT.read_text(encoding="utf-8") == expected_output()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail if generated output is stale")
    args = parser.parse_args()
    expected = expected_output()
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_text(encoding="utf-8") != expected:
            print(f"Generated API client is stale: run {Path(__file__).name}", file=sys.stderr)
            return 1
        print(f"Generated API client is current: {OUTPUT.relative_to(ROOT)}")
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(expected, encoding="utf-8", newline="\n")
    print(f"Generated {OUTPUT.relative_to(ROOT)} from OpenAPI {app.version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
