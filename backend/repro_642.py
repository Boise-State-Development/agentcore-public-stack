# TEMPORARY (issue #642): before/after repro. Delete before this reaches main.
# Run from backend/:  uv run python repro_642.py  (with PYTHONPATH=src)
"""Issue #642: does caching_enabled=False remove cache controls on bedrock-responses?
Offline: builds the model and formats one request. No AWS call is made."""
import json, os
os.environ.setdefault("AWS_REGION", "us-west-2")
# Default the flag to off for a clean baseline; a value set in the shell wins.
os.environ.setdefault("BEDROCK_RESPONSES_EXPLICIT_CACHE_ENABLED", "false")

from agents.main_agent.core.model_config import ModelConfig, ModelProvider
from agents.main_agent.core.agent_factory import AgentFactory

MESSAGES = [{"role": "user", "content": [{"text": "hello"}]}]
TOOLS = [{"name": "echo", "description": "Echo", "inputSchema": {"json": {"type": "object", "properties": {}}}}]

for model_id in ("us.openai.gpt-5.6-sol",):
    for caching in (True, False):
        cfg = ModelConfig(model_id=model_id, provider=ModelProvider.BEDROCK_RESPONSES, caching_enabled=caching)
        model = AgentFactory._create_bedrock_responses_model(cfg)
        req = model._format_request(MESSAGES, TOOLS, "You are a test assistant.")
        first = (req.get("input") or [{}])[0]
        print(json.dumps({
            "model": model_id,
            "caching_enabled": caching,
            "prompt_cache_key": "prompt_cache_key" in req,
            "prompt_cache_options": (req.get("extra_body") or {}).get("prompt_cache_options"),
            "instructions_field": "instructions" in req,
            "first_input_role": first.get("role"),
            "breakpoint": any("prompt_cache_breakpoint" in c for c in first.get("content", []) if isinstance(c, dict)),
        }))
