"""Kimi on bedrock-runtime refuses tool schemas with a ``format`` it does not know.

Every turn of a dev user with Google's Gmail MCP server connected failed on
Kimi K3.1 with "The task request was rejected by the target": ``create_draft``
and four other compose tools reach ``Attachment.content``, which Google types
``{"type": "string", "format": "byte"}``. The request is accepted (HTTP 200)
and the stream fails before any token. The kept and dropped sets were measured
on dev; see ``TOOL_SCHEMA_FORMAT_SANITIZED_FAMILIES``.

These drive the real model class through the real ``_format_request``.
"""

import copy
import json

import pytest

from apis.shared.models.bedrock_responses import (
    build_bedrock_responses_model,
    sanitize_request_tool_formats,
    sanitizes_tool_schema_formats,
    strip_unsupported_schema_formats,
)

KIMI = "us.moonshotai.kimi-k3.1"
MESSAGES = [{"role": "user", "content": [{"text": "hi"}]}]

# Google's Gmail MCP ``create_draft`` schema, trimmed to the parts that matter
# (descriptions shortened); the shape is the one ``tools/list`` returned on dev.
CREATE_DRAFT_SCHEMA = {
    "$defs": {
        "Attachment": {
            "description": "Represents an attachment to be included in an email.",
            "properties": {
                "content": {"description": "Base64 content.", "format": "byte", "type": "string"},
                "filename": {"description": "File name.", "type": "string"},
                "id": {"description": "Output only.", "readOnly": True, "type": "string"},
            },
            "required": ["content"],
            "type": "object",
        }
    },
    "description": "Request message for CreateDraft RPC.",
    "properties": {
        "attachments": {"items": {"$ref": "#/$defs/Attachment"}, "type": "array"},
        "subject": {"type": "string"},
        "to": {"items": {"type": "string"}, "type": "array"},
    },
    "type": "object",
}

CREATE_DRAFT = {
    "name": "create_draft",
    "description": "Create a Gmail draft.",
    "inputSchema": {"json": CREATE_DRAFT_SCHEMA},
}


def _function_tool(request, name):
    return next(t for t in request["tools"] if t.get("name") == name)


class TestFamilyMatch:
    @pytest.mark.parametrize(
        "model_id",
        ["us.moonshotai.kimi-k3.1", "global.moonshotai.kimi-k3.1", "moonshotai.kimi-k3", "us.moonshotai.kimi-k3"],
    )
    def test_kimi_ids_are_sanitized(self, model_id):
        assert sanitizes_tool_schema_formats(model_id)

    @pytest.mark.parametrize(
        "model_id",
        [
            "us.openai.gpt-6.2-sol",
            "us.openai.gpt-6.3-astra",
            "us.amazon.ergo-1.0",
            "moonshotai.kimi-k2.5",
            "us.moonshotai.kimi-k31",
            "",
            None,
        ],
    )
    def test_other_models_are_not(self, model_id):
        assert not sanitizes_tool_schema_formats(model_id)


class TestConvertedSpec:
    def test_kimi_create_draft_is_pinned(self):
        model = build_bedrock_responses_model(KIMI, region="us-west-2")
        request = model._format_request(MESSAGES, [CREATE_DRAFT], "system")

        expected = copy.deepcopy(CREATE_DRAFT_SCHEMA)
        del expected["$defs"]["Attachment"]["properties"]["content"]["format"]
        assert _function_tool(request, "create_draft") == {
            "type": "function",
            "name": "create_draft",
            "description": "Create a Gmail draft.",
            "parameters": expected,
        }
        assert '"format"' not in json.dumps(request["tools"])

    def test_registry_spec_is_not_mutated(self):
        before = copy.deepcopy(CREATE_DRAFT)
        model = build_bedrock_responses_model(KIMI, region="us-west-2")
        model._format_request(MESSAGES, [CREATE_DRAFT], "system")
        assert CREATE_DRAFT == before

    def test_conversion_is_byte_stable_between_turns(self):
        model = build_bedrock_responses_model(KIMI, region="us-west-2")
        first = json.dumps(model._format_request(MESSAGES, [CREATE_DRAFT], "system")["tools"])
        second = json.dumps(model._format_request(MESSAGES, [CREATE_DRAFT], "system")["tools"])
        assert first == second

    @pytest.mark.parametrize("model_id", ["us.openai.gpt-6.2-sol", "us.openai.gpt-6.3-astra"])
    def test_other_models_send_the_schema_verbatim(self, model_id):
        model = build_bedrock_responses_model(model_id, region="us-west-2")
        request = model._format_request(MESSAGES, [CREATE_DRAFT], "system")
        assert _function_tool(request, "create_draft")["parameters"] == CREATE_DRAFT_SCHEMA


class TestStripRules:
    @pytest.mark.parametrize(
        "fmt", ["date-time", "date", "time", "duration", "email", "hostname", "ipv4", "ipv6", "uri", "uuid"]
    )
    def test_accepted_string_formats_are_kept(self, fmt):
        schema = {"type": "object", "properties": {"o": {"type": "object", "properties": {"c": {"type": "string", "format": fmt}}}}}
        assert strip_unsupported_schema_formats(schema) is schema

    @pytest.mark.parametrize("fmt", ["byte", "binary", "int64", "regex", "uri-reference", "zzz"])
    def test_refused_string_formats_are_dropped(self, fmt):
        schema = {"type": "object", "properties": {"o": {"anyOf": [{"type": "string", "format": fmt}, {"type": "null"}]}}}
        assert strip_unsupported_schema_formats(schema) == {
            "type": "object",
            "properties": {"o": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
        }

    def test_untyped_node_loses_an_unknown_format(self):
        assert strip_unsupported_schema_formats({"format": "byte"}) == {}

    @pytest.mark.parametrize("node", [{"type": "integer", "format": "int32"}, {"type": "number", "format": "double"}])
    def test_numeric_formats_are_kept(self, node):
        assert strip_unsupported_schema_formats(node) is node

    def test_a_property_named_format_is_kept(self):
        schema = {"type": "object", "properties": {"format": {"type": "string", "enum": ["csv", "json"]}}}
        assert strip_unsupported_schema_formats(schema) is schema

    def test_data_keywords_are_not_walked(self):
        schema = {"type": "object", "default": {"format": "byte"}, "examples": [{"format": "byte"}]}
        assert strip_unsupported_schema_formats(schema) is schema


class TestWireShapes:
    """The gateway hands the client's own body, in either OpenAI shape."""

    BYTE = {"type": "object", "properties": {"o": {"type": "object", "properties": {"c": {"type": "string", "format": "byte"}}}}}
    CLEAN = {"type": "object", "properties": {"o": {"type": "object", "properties": {"c": {"type": "string"}}}}}

    def test_chat_completions_tool_is_sanitized_without_touching_the_client_body(self):
        tool = {"type": "function", "function": {"name": "t", "parameters": self.BYTE}}
        body = {"tools": [tool, {"type": "web_search"}]}
        before = copy.deepcopy(body)
        out = dict(body)
        sanitize_request_tool_formats(out)
        assert out["tools"] == [{"type": "function", "function": {"name": "t", "parameters": self.CLEAN}}, {"type": "web_search"}]
        assert body == before

    def test_responses_tool_is_sanitized(self):
        out = {"tools": [{"type": "function", "name": "t", "parameters": self.BYTE}]}
        sanitize_request_tool_formats(out)
        assert out["tools"] == [{"type": "function", "name": "t", "parameters": self.CLEAN}]

    def test_no_tools_is_a_no_op(self):
        assert sanitize_request_tool_formats({"input": "hi"}) == {"input": "hi"}
