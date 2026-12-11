"""Anthropic / Magentic LLM client (callAgent parity)."""

from rtb_backend.llm.client import call_agent
from rtb_backend.llm.fake import FakeLlmTransport
from rtb_backend.llm.urls import resolve_claude_model

__all__ = ["call_agent", "resolve_claude_model", "FakeLlmTransport"]
