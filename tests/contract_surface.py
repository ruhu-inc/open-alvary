"""What an existing consumer can depend on in an interface document, and what changed between two of them.

Used by API-T10 (S3 M10a step 5). `openapi_surface` and `tools_surface` reduce a document to the parts a
consumer written against it relies on. `compare` sorts every difference into `breaking` (an old consumer
can fail or misread: DEV-05 applies), `notice` (an old consumer keeps working but may meet something it
has not seen, such as a new enum value) and `additive`.
"""

BOUNDS = ("type", "format", "enum", "minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems")


def _resolve(document, schema, seen=()):
    while isinstance(schema, dict) and "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        if name in seen:
            return {"$recursive": name}
        seen = (*seen, name)
        schema = document["components"]["schemas"][name]
    return schema, seen


def _shape(document, schema, seen=(), depth=0):
    """A schema as nested plain data: type, bounds, required and properties, with references followed."""
    resolved = _resolve(document, schema, seen)
    if isinstance(resolved, dict):
        return resolved
    schema, seen = resolved
    if not isinstance(schema, dict) or depth > 12:
        return {}
    out = {key: schema[key] for key in BOUNDS if key in schema}
    for many in ("anyOf", "oneOf", "allOf"):
        if many in schema:
            out[many] = [_shape(document, each, seen, depth + 1) for each in schema[many]]
    if "properties" in schema:
        out["required"] = sorted(schema.get("required", []))
        out["properties"] = {
            name: _shape(document, value, seen, depth + 1)
            for name, value in sorted(schema["properties"].items())
        }
    if "items" in schema:
        out["items"] = _shape(document, schema["items"], seen, depth + 1)
    return out


def openapi_surface(document: dict) -> dict:
    surface = {}
    for path, methods in sorted(document["paths"].items()):
        for method, operation in sorted(methods.items()):
            parameters = {}
            for parameter in operation.get("parameters", []):
                if "$ref" in parameter:
                    parameter = document["components"]["parameters"][parameter["$ref"].rsplit("/", 1)[-1]]
                parameters[f"{parameter['in']}:{parameter['name']}"] = {
                    "must": bool(parameter.get("required")),
                    **_shape(document, parameter.get("schema", {})),
                }
            body = operation.get("requestBody", {}).get("content", {}).get("application/json", {})
            responses = {}
            for status, response in sorted(operation["responses"].items()):
                content = response.get("content", {})
                kind = next(iter(sorted(content)), None)
                responses[status] = {
                    "content_type": kind,
                    "headers": sorted(response.get("headers", {})),
                    "body": _shape(document, content[kind].get("schema", {})) if kind else {},
                }
            surface[f"{method.upper()} {path}"] = {
                "operationId": operation.get("operationId"),
                "parameters": parameters,
                "request": _shape(document, body.get("schema", {})) if body else {},
                "responses": responses,
            }
    return surface


def tools_surface(tools: list) -> dict:
    return {
        tool["name"]: {
            "input": _shape({}, tool["inputSchema"]),
            "closed": tool["inputSchema"].get("additionalProperties") is False,
            "output": _shape(
                {"components": {"schemas": tool.get("outputSchema", {}).get("$defs", {})}}, _defs(tool)
            ),
        }
        for tool in sorted(tools, key=lambda tool: tool["name"])
    }


def _defs(tool):
    """A tool's output schema with its local definitions reachable as components (JSON Schema $defs)."""
    schema = tool.get("outputSchema") or {}

    def rewrite(node):
        if isinstance(node, dict):
            return {
                key: ("#/components/schemas/" + value.rsplit("/", 1)[-1] if key == "$ref" else rewrite(value))
                for key, value in node.items()
                if key != "$defs"
            }
        return [rewrite(each) for each in node] if isinstance(node, list) else node

    return rewrite(schema)


def _tighter(old, new):
    """Whether an input the old bounds took is refused by the new ones."""
    for low in ("minLength", "minimum", "minItems"):
        if new.get(low, float("-inf")) > old.get(low, float("-inf")):
            return low
    for high in ("maxLength", "maximum", "maxItems"):
        if new.get(high, float("inf")) < old.get(high, float("inf")):
            return high
    if "enum" in new and ("enum" not in old or not set(old["enum"]) <= set(new["enum"])):
        return "enum"
    if old.get("type") != new.get("type") and old.get("type") is not None:
        return "type"
    return None


def _inputs(where, old, new, found):
    """Compare what a consumer may send: a tightened bound or a new required field breaks it."""
    if reason := _tighter(old, new):
        found["breaking"].append(f"{where}: accepts less ({reason})")
    for name in sorted(set(new.get("required", [])) - set(old.get("required", []))):
        found["breaking"].append(f"{where}.{name}: now required")
    old_props, new_props = old.get("properties", {}), new.get("properties", {})
    for name in sorted(set(old_props) - set(new_props)):
        found["breaking"].append(f"{where}.{name}: no longer accepted")
    for name in sorted(set(new_props) - set(old_props)):
        found["additive"].append(f"{where}.{name}: new optional input")
    for name in sorted(set(old_props) & set(new_props)):
        _inputs(f"{where}.{name}", old_props[name], new_props[name], found)
    if "items" in old and "items" in new:
        _inputs(f"{where}[]", old["items"], new["items"], found)


def _outputs(where, old, new, found):
    """Compare what a consumer may receive: a field gone or retyped breaks it; a new enum value is a notice."""
    if old.get("type") != new.get("type") and old.get("type") is not None:
        found["breaking"].append(f"{where}: type {old.get('type')} became {new.get('type')}")
    if "enum" in old:
        if "enum" not in new:
            found["notice"].append(f"{where}: no longer a closed list of values")
        elif added := sorted(set(new["enum"]) - set(old["enum"]), key=str):
            found["notice"].append(f"{where}: new value(s) {added}")
    for name in sorted(set(old.get("required", [])) - set(new.get("required", []))):
        if name in new.get("properties", {}):
            found["breaking"].append(f"{where}.{name}: may now be absent")
    old_props, new_props = old.get("properties", {}), new.get("properties", {})
    for name in sorted(set(old_props) - set(new_props)):
        found["breaking"].append(f"{where}.{name}: no longer returned")
    for name in sorted(set(new_props) - set(old_props)):
        found["additive"].append(f"{where}.{name}: new field")
    for name in sorted(set(old_props) & set(new_props)):
        _outputs(f"{where}.{name}", old_props[name], new_props[name], found)
    if "items" in old and "items" in new:
        _outputs(f"{where}[]", old["items"], new["items"], found)
    for many in ("anyOf", "oneOf", "allOf"):
        if many in old and many in new and len(old[many]) == len(new[many]):
            for index, (before, after) in enumerate(zip(old[many], new[many], strict=True)):
                _outputs(f"{where}<{index}>", before, after, found)
        elif (many in old) != (many in new) or len(old.get(many, [])) != len(new.get(many, [])):
            found["notice"].append(f"{where}: its alternatives changed")


def compare(old: dict, new: dict) -> dict:
    """Differences between two OpenAPI surfaces, sorted by what they do to a consumer of the old one."""
    found = {"breaking": [], "notice": [], "additive": []}
    for name in sorted(set(old) - set(new)):
        found["breaking"].append(f"{name}: removed")
    for name in sorted(set(new) - set(old)):
        found["additive"].append(f"{name}: new operation")
    for name in sorted(set(old) & set(new)):
        before, after = old[name], new[name]
        for key in sorted(set(before["parameters"]) - set(after["parameters"])):
            found["breaking"].append(f"{name} {key}: no longer accepted")
        for key in sorted(set(after["parameters"]) - set(before["parameters"])):
            kind = "breaking" if after["parameters"][key]["must"] else "additive"
            found[kind].append(f"{name} {key}: new {'required ' if kind == 'breaking' else ''}parameter")
        for key in sorted(set(before["parameters"]) & set(after["parameters"])):
            if after["parameters"][key]["must"] and not before["parameters"][key]["must"]:
                found["breaking"].append(f"{name} {key}: now required")
            _inputs(f"{name} {key}", before["parameters"][key], after["parameters"][key], found)
        _inputs(f"{name} body", before["request"], after["request"], found)
        for status in sorted(set(before["responses"]) - set(after["responses"])):
            found["notice"].append(f"{name} {status}: no longer documented")
        for status in sorted(set(after["responses"]) - set(before["responses"])):
            found["notice"].append(f"{name} {status}: new documented answer")
        for status in sorted(set(before["responses"]) & set(after["responses"])):
            then, now = before["responses"][status], after["responses"][status]
            if then["content_type"] != now["content_type"]:
                found["breaking"].append(f"{name} {status}: content type changed")
            for header in sorted(set(then["headers"]) - set(now["headers"])):
                found["breaking"].append(f"{name} {status} {header}: header no longer sent")
            for header in sorted(set(now["headers"]) - set(then["headers"])):
                found["additive"].append(f"{name} {status} {header}: new header")
            _outputs(f"{name} {status}", then["body"], now["body"], found)
    return found


def compare_tools(old: dict, new: dict) -> dict:
    found = {"breaking": [], "notice": [], "additive": []}
    for name in sorted(set(old) - set(new)):
        found["breaking"].append(f"{name}: tool removed")
    for name in sorted(set(new) - set(old)):
        found["additive"].append(f"{name}: new tool")
    for name in sorted(set(old) & set(new)):
        _inputs(name, old[name]["input"], new[name]["input"], found)
        if new[name]["closed"] and not old[name]["closed"]:
            found["breaking"].append(f"{name}: unknown arguments now refused")
        _outputs(f"{name} result", old[name]["output"], new[name]["output"], found)
    return found
