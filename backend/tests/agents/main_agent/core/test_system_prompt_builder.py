"""
Tests for SystemPromptBuilder and DEFAULT_SYSTEM_PROMPT.

Requirements: 3.1–3.5
"""

from unittest.mock import patch


from agents.main_agent.core.system_prompt_builder import (
    DEFAULT_SYSTEM_PROMPT,
    SystemPromptBuilder,
)


# ---------------------------------------------------------------------------
# Requirement 3.5: DEFAULT_SYSTEM_PROMPT is a non-empty string
# ---------------------------------------------------------------------------
class TestDefaultSystemPrompt:
    """Verify DEFAULT_SYSTEM_PROMPT is defined and non-empty."""

    def test_is_non_empty_string(self):
        assert isinstance(DEFAULT_SYSTEM_PROMPT, str)
        assert len(DEFAULT_SYSTEM_PROMPT) > 0


# ---------------------------------------------------------------------------
# Requirement 3.1: build with include_date=True appends "Current date:" line
# ---------------------------------------------------------------------------
class TestBuildWithDateTrue:
    """When include_date is True, build appends a 'Current date:' line."""

    @patch(
        "agents.main_agent.core.system_prompt_builder.get_current_date_pacific",
        return_value="2024-06-15 (Saturday) PDT",
    )
    def test_appends_current_date_line(self, mock_date):
        builder = SystemPromptBuilder()
        result = builder.build(include_date=True)

        assert result.endswith("Current date: 2024-06-15 (Saturday) PDT")

    @patch(
        "agents.main_agent.core.system_prompt_builder.get_current_date_pacific",
        return_value="2024-06-15 (Saturday) PDT",
    )
    def test_includes_base_prompt(self, mock_date):
        builder = SystemPromptBuilder()
        result = builder.build(include_date=True)

        assert result.startswith(DEFAULT_SYSTEM_PROMPT)

    @patch(
        "agents.main_agent.core.system_prompt_builder.get_current_date_pacific",
        return_value="2024-01-01 (Monday) PST",
    )
    def test_date_separated_by_blank_line(self, mock_date):
        builder = SystemPromptBuilder()
        result = builder.build(include_date=True)

        expected = f"{DEFAULT_SYSTEM_PROMPT}\n\nCurrent date: 2024-01-01 (Monday) PST"
        assert result == expected


# ---------------------------------------------------------------------------
# Requirement 3.2: build with include_date=False returns base prompt unchanged
# ---------------------------------------------------------------------------
class TestBuildWithDateFalse:
    """When include_date is False, build returns the base prompt unchanged."""

    def test_returns_default_prompt_unchanged(self):
        builder = SystemPromptBuilder()
        result = builder.build(include_date=False)

        assert result == DEFAULT_SYSTEM_PROMPT

    def test_returns_custom_prompt_unchanged(self):
        custom = "You are a helpful assistant."
        builder = SystemPromptBuilder(base_prompt=custom)
        result = builder.build(include_date=False)

        assert result == custom

    def test_no_current_date_in_output(self):
        builder = SystemPromptBuilder()
        result = builder.build(include_date=False)

        assert "Current date:" not in result


# ---------------------------------------------------------------------------
# Requirement 3.3: custom base_prompt overrides DEFAULT_SYSTEM_PROMPT
# ---------------------------------------------------------------------------
class TestCustomBasePrompt:
    """When a custom base_prompt is provided, it replaces DEFAULT_SYSTEM_PROMPT."""

    def test_uses_custom_prompt(self):
        custom = "Custom system instructions for testing."
        builder = SystemPromptBuilder(base_prompt=custom)

        assert builder.base_prompt == custom

    @patch(
        "agents.main_agent.core.system_prompt_builder.get_current_date_pacific",
        return_value="2024-03-20 (Wednesday) PDT",
    )
    def test_build_with_date_uses_custom_prompt(self, mock_date):
        custom = "Custom prompt."
        builder = SystemPromptBuilder(base_prompt=custom)
        result = builder.build(include_date=True)

        assert result == "Custom prompt.\n\nCurrent date: 2024-03-20 (Wednesday) PDT"

    def test_none_base_prompt_falls_back_to_default(self):
        builder = SystemPromptBuilder(base_prompt=None)

        assert builder.base_prompt == DEFAULT_SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# Requirement 3.4: from_user_prompt wraps the user prompt with the platform
# safety floor.
# ---------------------------------------------------------------------------
class TestFromUserPrompt:
    """from_user_prompt sandwiches a user-supplied prompt below the platform
    safety floor and wraps it in <user_instructions> tags.
    """

    def test_assembled_prompt_starts_with_safety_floor(self):
        from agents.main_agent.core.system_prompt_builder import PLATFORM_SAFETY_FLOOR

        user_prompt = "You are a research assistant for biology."
        builder = SystemPromptBuilder.from_user_prompt(user_prompt)

        assert builder.base_prompt.startswith(PLATFORM_SAFETY_FLOOR)

    def test_assembled_prompt_contains_user_text_inside_tags(self):
        user_prompt = "You are a research assistant for biology."
        builder = SystemPromptBuilder.from_user_prompt(user_prompt)

        assert "<user_instructions>" in builder.base_prompt
        assert "</user_instructions>" in builder.base_prompt
        # User text appears inside the tags.
        opening = builder.base_prompt.index("<user_instructions>")
        closing = builder.base_prompt.index("</user_instructions>")
        assert opening < builder.base_prompt.index(user_prompt) < closing

    def test_returns_system_prompt_builder_instance(self):
        builder = SystemPromptBuilder.from_user_prompt("Any prompt")

        assert isinstance(builder, SystemPromptBuilder)

    def test_build_without_date_includes_floor_and_user_prompt(self):
        from agents.main_agent.core.system_prompt_builder import PLATFORM_SAFETY_FLOOR

        user_prompt = "User-provided prompt with date already."
        builder = SystemPromptBuilder.from_user_prompt(user_prompt)
        result = builder.build(include_date=False)

        assert result.startswith(PLATFORM_SAFETY_FLOOR)
        assert user_prompt in result


# ---------------------------------------------------------------------------
# KaTeX guidance: the SPA does not treat a bare "$" as a math delimiter
# ---------------------------------------------------------------------------
class TestKatexGuidance:
    """The prompt must not resurrect the HTML-entity workaround for "$".

    The prompt once told the model to write other uses of "$" as "&#36;".
    That never worked: marked emits the entity into innerHTML, the browser
    decodes it to a literal "$" in the text node, and KaTeX walks the DOM
    afterwards -- so the entity form broke identically. It did, however, leak
    the 9-character string "&#36;100K" into generated .pptx/.xlsx cells. The
    real fix is in the SPA (see katex-delimiters.ts), which drops the bare
    "$...$" delimiter, so the model should write currency as a plain "$".
    """

    def test_does_not_tell_the_model_to_escape_dollar_signs(self):
        assert "&#36;" not in DEFAULT_SYSTEM_PROMPT

    def test_names_the_supported_inline_math_delimiters(self):
        assert r"$...$ or \(...\) for inline math" in DEFAULT_SYSTEM_PROMPT

    def test_still_offers_katex_for_equations(self):
        assert "KaTeX" in DEFAULT_SYSTEM_PROMPT


class TestMissingToolsGuidance:
    """The missing-tools section must not name a knowledge base search tool.

    No such tool exists: an Agent's or a project's knowledge base is searched
    for every message by the turn route (``_search_and_augment``) or sent whole
    (``kb_full_context``). A prompt that named one sent users to Customize →
    Tools and had the model draft "ask your administrator" messages when the
    toggle changed nothing.
    """

    def test_names_no_knowledge_base_search_tool(self):
        assert "knowledge base search tool" not in DEFAULT_SYSTEM_PROMPT
        assert '"knowledge base search"' not in DEFAULT_SYSTEM_PROMPT

    def test_says_the_knowledge_base_is_searched_automatically(self):
        assert "searched for every message automatically" in DEFAULT_SYSTEM_PROMPT

    def test_forbids_relaying_to_an_administrator(self):
        assert "relay" in DEFAULT_SYSTEM_PROMPT and "administrator" in DEFAULT_SYSTEM_PROMPT


class TestImageRequestGuidance:
    """Image requests must point at code-drawn images, not an invented tool.

    There is no image-generation tool (issue #1306). The missing-tools section
    tells the model to name the capability and send the user to Customize →
    Tools, so with no intent line for images it named one that does not exist.
    Testing on dev (2026-12-22) showed what else the line must say: GPT Luna 6
    skipped the "no image generation" sentence, pasted SVG instead of naming
    the drawing tools when it had neither, saved Run Code's PNG outside
    outputs/, and linked a Code Interpreter PNG as ``sandbox:/mnt/data/…``.
    """

    @staticmethod
    def _line() -> str:
        return DEFAULT_SYSTEM_PROMPT.split("Generating an image", 1)[1].split("\n- ", 1)[0]

    def test_says_there_is_no_image_generation_tool(self):
        assert "there is no image-generation" in self._line()
        assert "Never suggest enabling an image-generation tool" in self._line()

    def test_tells_the_user_first(self):
        assert "Start your reply by telling the user" in self._line()
        assert "not photographic" in self._line()

    def test_run_code_writes_under_outputs(self):
        line = self._line()
        assert 'If you have "Run Code"' in line
        assert "outputs/drawing.png" in line

    def test_without_either_tool_it_names_both(self):
        line = self._line()
        assert 'If you have neither, suggest enabling "Run Code" or "Code Interpreter"' in " ".join(line.split())

    def test_forbids_links_to_a_drawn_picture(self):
        assert "never write a link or" in " ".join(self._line().split())


class TestFailedToolGuidance:
    """A tool that errors is already enabled; don't send the user to enable it.

    Seen while testing #1306: Code Interpreter was on and failed to start, and
    the reply told the user to enable Code Interpreter under Customize → Tools.
    """

    def test_separates_a_failed_tool_from_a_missing_one(self):
        section = DEFAULT_SYSTEM_PROMPT.split("HANDLING MISSING TOOLS:", 1)[1]
        section = section.split("Common user intents", 1)[0]
        assert "If a tool you have returns an" in section
        assert "do not tell the user to enable it" in section
