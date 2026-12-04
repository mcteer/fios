"""Private worker wire contract for structured coding completions."""

import json
import re
from hashlib import sha256

from .enrollment import Rejected

STUDIO_MODELS = {"flash-next-edge-a": "studio-a", "flash-next-edge-b": "studio-b"}
STUDIO_REQUEST_BYTES = 128 * 1024


def studio_review(revision, request, answer, *, image_policy=None):
    """Bind a worker's approval to both exact payloads of one coding grant."""
    from .job_ledger import encoded

    approval = {
        "revision": revision,
        "input": sha256(encoded(request).encode("ascii")).hexdigest(),
        "output": sha256(answer.encode("utf-8")).hexdigest(),
    }
    if image_policy is not None:
        approval["image_policy"] = image_policy
    return approval


def studio_policy_request(request):
    """Keep an image's role and position without presenting internal handles as user text."""
    from .coding_images import staged_image_refs

    if not staged_image_refs(request["messages"]):
        return request
    messages = []
    for message in request["messages"]:
        content = message["content"]
        if isinstance(content, list):
            content = [{"type": "image"} if part["type"] == "coding_image" else part for part in content]
        messages.append({**message, "content": content})
    return {**request, "messages": messages}


NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
CALL_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def decode(payload):
    try:
        return json.loads(payload, parse_constant=reject_constant, object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise Rejected("invalid_coding_payload") from None


def reject_constant(_value):
    raise ValueError("Non-finite number")


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key")
    return result


def schema_shape(schema, depth=0):
    """Accept the bounded object, array and scalar schemas used by Pi tools."""
    if not isinstance(schema, dict) or depth > 8:
        raise Rejected("unsupported_tool_schema")
    kind = schema.get("type")
    fields = {"type", "description", "title", "default", "enum"}
    if kind == "object":
        fields |= {"properties", "required", "additionalProperties"}
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if (not isinstance(properties, dict) or len(properties) > 64 or not isinstance(required, list)
                or any(not isinstance(key, str) or key not in properties for key in required)
                or schema.get("additionalProperties", False) is not False):
            raise Rejected("unsupported_tool_schema")
        for child in properties.values():
            schema_shape(child, depth + 1)
    elif kind == "array":
        fields.update({"items", "minItems", "maxItems"})
        minimum = schema.get("minItems", 0)
        maximum = schema.get("maxItems", 2**31 - 1)
        if type(minimum) is not int or type(maximum) is not int or not 0 <= minimum <= maximum:
            raise Rejected("unsupported_tool_schema")
        schema_shape(schema.get("items"), depth + 1)
    elif kind not in ("string", "integer", "number", "boolean", "null"):
        raise Rejected("unsupported_tool_schema")
    if schema.keys() - fields:
        raise Rejected("unsupported_tool_schema")
    if "enum" in schema:
        options = schema["enum"]
        if (not isinstance(options, list) or not 1 <= len(options) <= 128
                or any(type(option) not in (str, int, float, bool, type(None)) for option in options)):
            raise Rejected("unsupported_tool_schema")


def matches(value, schema):
    kind = schema["type"]
    if "enum" in schema and not any(type(value) is type(option) and value == option for option in schema["enum"]):
        return False
    if kind == "object":
        properties = schema.get("properties", {})
        return (type(value) is dict and set(schema.get("required", ())) <= value.keys() <= properties.keys()
                and all(matches(item, properties[key]) for key, item in value.items()))
    if kind == "array":
        return (type(value) is list and schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value))
                and all(matches(item, schema["items"]) for item in value))
    types = {"string": (str,), "integer": (int,), "number": (int, float),
             "boolean": (bool,), "null": (type(None),)}
    return type(value) in types[kind]


def calls(value, definitions):
    result = set()
    if not isinstance(value, list) or not 1 <= len(value) <= 16:
        raise Rejected("invalid_tool_calls")
    for call in value:
        if (not isinstance(call, dict) or call.keys() != {"id", "type", "function"}
                or call["type"] != "function" or not isinstance(call["id"], str)
                or not CALL_ID.fullmatch(call["id"]) or call["id"] in result):
            raise Rejected("invalid_tool_calls")
        function = call["function"]
        if (not isinstance(function, dict) or function.keys() != {"name", "arguments"}
                or not isinstance(function["name"], str) or function["name"] not in definitions
                or not isinstance(function["arguments"], str) or len(function["arguments"]) > 16 * 1024
                or not matches(decode(function["arguments"]), definitions[function["name"]])):
            raise Rejected("invalid_tool_arguments")
        result.add(call["id"])
    return result


def normalize_messages(messages):
    """Fold leading instruction blocks into the template's single system turn."""
    instructions = []
    for index, message in enumerate(messages):
        if message["role"] != "system":
            break
        instructions.append(message["content"])
    else:
        index = len(messages)
    history = messages[index:]
    if any(message["role"] == "system" for message in history):
        raise Rejected("unsupported_instruction_order")
    if not instructions:
        return history
    return [{"role": "system", "content": "\n\n".join(instructions)}, *history]


def request(value, *, staged_images=False):
    if (not isinstance(value, dict) or value.keys() != {"messages", "tools"}
            or not isinstance(value["tools"], list) or len(value["tools"]) > 32
            or not isinstance(value["messages"], list) or not 1 <= len(value["messages"]) <= 128):
        raise Rejected("invalid_coding_request")
    definitions = {}
    for tool in value["tools"]:
        if not isinstance(tool, dict) or tool.keys() != {"type", "function"} or tool["type"] != "function":
            raise Rejected("invalid_tools")
        function = tool["function"]
        if not isinstance(function, dict) or function.keys() - {"name", "description", "parameters"}:
            raise Rejected("invalid_tools")
        name = function.get("name")
        if (not isinstance(name, str) or not NAME.fullmatch(name) or name in definitions
                or not isinstance(function.get("description", ""), str)
                or not isinstance(function.get("parameters"), dict)):
            raise Rejected("invalid_tools")
        schema = function["parameters"]
        schema_shape(schema)
        if schema["type"] != "object":
            raise Rejected("unsupported_tool_schema")
        definitions[name] = schema
    pending = set()
    seen = set()
    if staged_images:
        from .coding_images import staged_image_refs

        staged_image_refs(value["messages"])
    for message in value["messages"]:
        if not isinstance(message, dict) or "content" not in message:
            raise Rejected("invalid_messages")
        role = message.get("role")
        content = message["content"]
        valid_content = isinstance(content, str) or (staged_images and isinstance(content, list)
                                                     and role in ("user", "tool"))
        if role == "tool":
            identifier = message.get("tool_call_id")
            if (message.keys() != {"role", "content", "tool_call_id"} or not isinstance(identifier, str)
                    or identifier not in pending or not valid_content):
                raise Rejected("unmatched_tool_result")
            pending.remove(identifier)
        elif pending:
            raise Rejected("missing_tool_result")
        elif role == "assistant" and "tool_calls" in message:
            if message.keys() != {"role", "content", "tool_calls"} or (
                content is not None and not isinstance(content, str)
            ):
                raise Rejected("invalid_messages")
            pending = calls(message["tool_calls"], definitions)
            if seen & pending:
                raise Rejected("duplicate_tool_call")
            seen.update(pending)
        elif (role not in ("system", "user", "assistant") or not valid_content
              or message.keys() != {"role", "content"}):
            raise Rejected("invalid_messages")
    if pending or value["messages"][-1]["role"] not in ("user", "tool"):
        raise Rejected("invalid_final_message")
    return definitions


def result(value, definitions):
    if (not isinstance(value, dict) or value.keys() != {"content", "finish_reason", "tool_calls"}
            or not isinstance(value["content"], str) or not isinstance(value["tool_calls"], list)):
        raise Rejected("invalid_coding_result")
    if value["finish_reason"] == "tool_calls":
        calls(value["tool_calls"], definitions)
    elif value["finish_reason"] not in ("stop", "length") or value["tool_calls"] or not value["content"].strip():
        raise Rejected("invalid_coding_result")
    return value
