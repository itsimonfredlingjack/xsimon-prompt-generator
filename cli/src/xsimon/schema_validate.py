"""Minimal JSON Schema validator for tool arguments (subset)."""

from __future__ import annotations

from typing import Any


class SchemaValidationError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def validate_schema(instance: Any, schema: dict[str, Any], *, path: str = "$") -> None:
    """Validate instance against a limited JSON Schema draft subset."""
    if not isinstance(schema, dict):
        raise SchemaValidationError(f"{path}: invalid schema")

    if "const" in schema and instance != schema["const"]:
        raise SchemaValidationError(f"{path}: must equal {schema['const']!r}")

    if "enum" in schema and instance not in schema["enum"]:
        raise SchemaValidationError(f"{path}: must be one of {schema['enum']!r}")

    expected_type = schema.get("type")
    if expected_type is not None:
        _check_type(instance, expected_type, path)

    if isinstance(instance, dict) and (
        expected_type == "object" or expected_type is None and "properties" in schema
    ):
        props = schema.get("properties") or {}
        required = schema.get("required") or []
        for key in required:
            if key not in instance:
                raise SchemaValidationError(f"{path}: missing required property {key!r}")
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            if key in props:
                validate_schema(value, props[key], path=f"{path}.{key}")
            elif additional is False:
                raise SchemaValidationError(f"{path}: unexpected property {key!r}")
            elif isinstance(additional, dict):
                validate_schema(value, additional, path=f"{path}.{key}")

    if isinstance(instance, list) and expected_type == "array":
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for i, item in enumerate(instance):
                validate_schema(item, item_schema, path=f"{path}[{i}]")
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if min_items is not None and len(instance) < min_items:
            raise SchemaValidationError(f"{path}: minItems {min_items}")
        if max_items is not None and len(instance) > max_items:
            raise SchemaValidationError(f"{path}: maxItems {max_items}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            raise SchemaValidationError(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            raise SchemaValidationError(f"{path}: above maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            raise SchemaValidationError(
                f"{path}: not greater than {schema['exclusiveMinimum']}"
            )
        if "exclusiveMaximum" in schema and instance >= schema["exclusiveMaximum"]:
            raise SchemaValidationError(
                f"{path}: not less than {schema['exclusiveMaximum']}"
            )

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            raise SchemaValidationError(f"{path}: shorter than minLength")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            raise SchemaValidationError(f"{path}: longer than maxLength")
        if "pattern" in schema:
            import re

            if re.search(schema["pattern"], instance) is None:
                raise SchemaValidationError(f"{path}: does not match pattern")


def _check_type(instance: Any, expected: str | list[str], path: str) -> None:
    types = [expected] if isinstance(expected, str) else list(expected)
    for t in types:
        if t == "object" and isinstance(instance, dict):
            return
        if t == "array" and isinstance(instance, list):
            return
        if t == "string" and isinstance(instance, str):
            return
        if t == "integer" and isinstance(instance, int) and not isinstance(instance, bool):
            return
        if t == "number" and isinstance(instance, (int, float)) and not isinstance(
            instance, bool
        ):
            return
        if t == "boolean" and isinstance(instance, bool):
            return
        if t == "null" and instance is None:
            return
    raise SchemaValidationError(
        f"{path}: expected type {expected!r}, got {type(instance).__name__}"
    )
