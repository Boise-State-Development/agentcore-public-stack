# TEMPORARY (issue #642): before/after repro. Delete before this reaches main.
# Run from backend/:  uv run python repro_642_gemini.py  (with PYTHONPATH=src)
"""Issue #642: are Gemini's cached tokens counted twice? Offline, no API call."""
import json, os
os.environ.setdefault("GOOGLE_GEMINI_API_KEY", "placeholder-not-used")
from google.genai import types
from agents.main_agent.core.model_config import ModelConfig, ModelProvider
from agents.main_agent.core.agent_factory import AgentFactory

model = AgentFactory._create_gemini_model(ModelConfig(model_id="gemini-2.5-flash", provider=ModelProvider.GEMINI))
print("model class:", type(model).__name__)
usage = types.GenerateContentResponseUsageMetadata(
    prompt_token_count=5000, cached_content_token_count=4000,
    candidates_token_count=10, total_token_count=5010)
chunk = model._format_chunk({"chunk_type": "metadata", "data": usage})
u = chunk["metadata"]["usage"]
print(json.dumps(u))
print("input buckets sum:", u["inputTokens"] + u.get("cacheReadInputTokens", 0), "(the prompt was 5000 tokens)")
