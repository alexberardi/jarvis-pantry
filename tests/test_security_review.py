"""Tests for AI security review service."""

import json
from unittest.mock import patch, MagicMock, AsyncMock

import pytest

from app.services.security_review import (
    run_security_review,
    _parse_review_response,
    SecurityReviewResult,
)


class TestParseReviewResponse:
    def test_parse_json(self):
        text = json.dumps({
            "danger_score": 2,
            "summary": "Safe command",
            "concerns": ["uses network"],
            "recommendation": "approve",
        })
        result = _parse_review_response(text, {"raw": True})
        assert result.danger_score == 2
        assert result.summary == "Safe command"
        assert result.concerns == ["uses network"]
        assert result.recommendation == "approve"

    def test_parse_with_markdown_fences(self):
        text = '```json\n{"danger_score": 1, "summary": "Pure logic", "concerns": [], "recommendation": "approve"}\n```'
        result = _parse_review_response(text, {})
        assert result.danger_score == 1
        assert result.recommendation == "approve"

    def test_parse_invalid_json(self):
        with pytest.raises(RuntimeError, match="parse"):
            _parse_review_response("not json at all", {})

    def test_defaults_on_missing_fields(self):
        text = json.dumps({})
        result = _parse_review_response(text, {})
        assert result.danger_score == 5  # Default to most dangerous
        assert result.recommendation == "flag_for_review"


class TestRunSecurityReview:
    @pytest.mark.asyncio
    async def test_claude_review(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            # Current models answer with a thinking block before the text.
            "content": [
                {"type": "thinking", "thinking": ""},
                {"type": "text", "text": json.dumps({
                    "danger_score": 2,
                    "summary": "Uses API",
                    "concerns": [],
                    "recommendation": "approve",
                })},
            ],
            "stop_reason": "end_turn",
        }

        with patch("app.services.security_review.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__ = AsyncMock(return_value=MagicMock(
                post=AsyncMock(return_value=mock_response)
            ))
            mock_client.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await run_security_review("print('hello')", "claude", "sk-test")

        assert result.danger_score == 2
        assert result.recommendation == "approve"

    @pytest.mark.asyncio
    async def test_openai_review(self):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "choices": [{"message": {"content": json.dumps({
                "danger_score": 1,
                "summary": "Calculator",
                "concerns": [],
                "recommendation": "approve",
            })}}]
        }

        post = AsyncMock(return_value=mock_response)
        with patch("app.services.security_review.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__ = AsyncMock(return_value=MagicMock(post=post))
            mock_client.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await run_security_review("1+1", "openai", "sk-test")

        assert result.danger_score == 1
        body = post.call_args.kwargs["json"]
        # A gpt-6 reasoning model: max_tokens is a 400, the cap is max_completion_tokens.
        assert body["model"] == "gpt-6.2-sol"
        assert "max_tokens" not in body and body["max_completion_tokens"] >= 4096

    @pytest.mark.asyncio
    async def test_invalid_provider(self):
        with pytest.raises(ValueError, match="Unsupported"):
            await run_security_review("code", "gemini", "key")

    @pytest.mark.asyncio
    async def test_claude_api_error(self):
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.text = "Unauthorized"

        with patch("app.services.security_review.httpx.AsyncClient") as mock_client:
            mock_client.return_value.__aenter__ = AsyncMock(return_value=MagicMock(
                post=AsyncMock(return_value=mock_response)
            ))
            mock_client.return_value.__aexit__ = AsyncMock(return_value=False)

            with pytest.raises(RuntimeError, match="Claude API error"):
                await run_security_review("code", "claude", "bad-key")


class TestClaudeText:
    def test_skips_thinking_and_joins_text(self):
        from app.services.llm_client import claude_text
        data = {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}
        assert claude_text(data) == "ab"

    def test_refusal_and_empty_answers_raise(self):
        from app.services.llm_client import claude_text
        with pytest.raises(RuntimeError, match="declined"):
            claude_text({"content": [], "stop_reason": "refusal"})
        with pytest.raises(RuntimeError, match="max_tokens"):
            claude_text({"content": [{"type": "thinking", "thinking": ""}], "stop_reason": "max_tokens"})
