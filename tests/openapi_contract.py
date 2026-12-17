"""Check HTTP requests and responses against an OpenAPI 3.1 document.

The same small helper is copied into each repository that uses it: the API
uses it to prove it keeps its own contract, a client to prove that its requests,
and its fake of the API, match the contract it pins. It is copied rather than
shared as a package, so the repositories stay independent.

Two levels of checking:
- check_response(): full JSON Schema validation of a response body.
- check_request(): "shape" validation of a request: the path and method exist,
  query parameters are declared, and the body has the right fields and types.
  Value rules (patterns, min/max) are skipped on purpose: sending a badly typed
  email is a user error the API must reject with 422, not a contract violation.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

VALUE_KEYWORDS = {
    "pattern",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "format",
}
DOC_URI = "urn:shopstack:openapi"


class ContractViolation(AssertionError):  # noqa: N818 - reads better in test output
    """A request or response does not match the OpenAPI contract."""


@dataclass(frozen=True)
class Operation:
    method: str
    template: str
    spec: dict


def _strip_value_rules(node):
    if isinstance(node, dict):
        return {k: _strip_value_rules(v) for k, v in node.items() if k not in VALUE_KEYWORDS}
    if isinstance(node, list):
        return [_strip_value_rules(v) for v in node]
    return node


class OpenApiContract:
    def __init__(self, document: dict):
        self.document = document
        self.version = document.get("info", {}).get("version", "?")
        self._registry = Registry().with_resource(DOC_URI, Resource(document, DRAFT202012))
        shape_doc = _strip_value_rules(copy.deepcopy(document))
        self._shape_registry = Registry().with_resource(DOC_URI, Resource(shape_doc, DRAFT202012))
        self._routes = []
        for template, item in document.get("paths", {}).items():
            pattern = re.compile("^" + re.sub(r"\{[^/]+\}", "[^/]+", template) + "$")
            self._routes.append((pattern, template, item))
        # Literal paths first, so /orders never matches a templated sibling by accident.
        self._routes.sort(key=lambda r: r[1].count("{"))

    def operation(self, method: str, path: str) -> Operation:
        for pattern, template, item in self._routes:
            if pattern.match(path):
                spec = item.get(method.lower())
                if spec is None:
                    raise ContractViolation(f"{method} {path}: method not in contract (path {template})")
                return Operation(method.upper(), template, spec)
        raise ContractViolation(f"{method} {path}: path not in contract v{self.version}")

    def _validate(self, schema: dict, instance, where: str, shape_only: bool) -> None:
        registry = self._shape_registry if shape_only else self._registry
        if shape_only:
            schema = _strip_value_rules(schema)
        validator = Draft202012Validator(schema, registry=registry)
        errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.path))
        if errors:
            first = errors[0]
            location = "/".join(str(p) for p in first.path) or "(root)"
            raise ContractViolation(f"{where}: {location}: {first.message}")

    @staticmethod
    def _absolute(schema: dict) -> dict:
        """Point local refs (#/components/...) at the registered document."""
        if isinstance(schema, dict):
            return {
                k: (
                    DOC_URI + v
                    if k == "$ref" and isinstance(v, str) and v.startswith("#")
                    else OpenApiContract._absolute(v)
                )
                for k, v in schema.items()
            }
        if isinstance(schema, list):
            return [OpenApiContract._absolute(v) for v in schema]
        return schema

    def check_request(self, method: str, path: str, query: dict | None = None, body=None) -> Operation:
        op = self.operation(method, path)
        where = f"request {op.method} {op.template}"
        declared = {p["name"]: p for p in op.spec.get("parameters", []) if p.get("in") == "query"}
        for name in query or {}:
            if name not in declared:
                raise ContractViolation(f"{where}: query parameter {name!r} is not in the contract")
        for name, param in declared.items():
            if param.get("required") and name not in (query or {}):
                raise ContractViolation(f"{where}: required query parameter {name!r} is missing")
        request_body = op.spec.get("requestBody")
        if request_body is None:
            if body is not None:
                raise ContractViolation(f"{where}: sends a body but the contract defines none")
        elif body is None:
            if request_body.get("required"):
                raise ContractViolation(f"{where}: body is required")
        else:
            schema = request_body["content"]["application/json"]["schema"]
            self._validate(self._absolute(schema), body, where, shape_only=True)
        return op

    def request_body_errors(self, method: str, path: str, body) -> list[str]:
        """Full validation of a request body, value rules included, the way the real
        API validates it. Used by fakes to answer 422 like the real API would."""
        op = self.operation(method, path)
        schema = op.spec["requestBody"]["content"]["application/json"]["schema"]
        validator = Draft202012Validator(self._absolute(schema), registry=self._registry)
        return [f"{'.'.join(str(p) for p in e.path) or 'body'}: {e.message}" for e in validator.iter_errors(body)]

    def check_response(self, method: str, path: str, status: int, body) -> Operation:
        op = self.operation(method, path)
        where = f"response {status} to {op.method} {op.template}"
        responses = op.spec.get("responses", {})
        declared = responses.get(str(status)) or responses.get(f"{str(status)[0]}XX") or responses.get("default")
        if declared is None:
            if status == 500:  # an unexpected crash; never part of a contract
                return op
            raise ContractViolation(f"{where}: status {status} is not in the contract")
        schema = declared.get("content", {}).get("application/json", {}).get("schema")
        if schema is not None:
            self._validate(self._absolute(schema), body, where, shape_only=False)
        return op
