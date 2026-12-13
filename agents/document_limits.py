"""Budgets for a single full-document request. Never shorten the submitted text."""
from functools import lru_cache
import json
import os


def document_output_tokens() -> int:
    value = int(os.getenv("EVREN_DOCUMENT_MAX_TOKENS", "8192"))
    if value < 1:
        raise ValueError("Invalid document output limit")
    return value


@lru_cache(maxsize=1)
def _tokenizer(path):
    from tokenizers import Tokenizer
    tokenizer = Tokenizer.from_file(path)
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return tokenizer


class DocumentContextLimit(ValueError):
    pass


def check_document_context(messages, max_tokens, schema=None):
    """Use deployment limits when known. Without a local tokenizer, reserve one token per UTF-8 byte."""
    configured = os.getenv("EVREN_DOCUMENT_CONTEXT_TOKENS")
    if not configured:
        return
    contents = [message["content"] if isinstance(message, dict) else message.content for message in messages]
    if schema:
        contents.append(json.dumps(schema.model_json_schema(), ensure_ascii=False))
    path = os.getenv("EVREN_DOCUMENT_TOKENIZER_PATH")
    if path:
        tokenizer = _tokenizer(path)
        count = sum(len(tokenizer.encode(text, add_special_tokens=False).ids) for text in contents)
    else:
        count = sum(len(text.encode("utf-8")) for text in contents)
    # Chat template, roles and structured-output envelope.
    if count + 256 + max_tokens > int(configured):
        raise DocumentContextLimit("Document exceeds configured context")


def generation_failure(error):
    """Classify known SDK refusal modes without exposing the prompt or provider error."""
    if isinstance(error, DocumentContextLimit):
        return "context_limit"
    if type(error).__name__ == "LengthFinishReasonError":
        return "output_limit"
    if isinstance(error, TimeoutError) or type(error).__name__ in {"APITimeoutError", "OpenAITimeoutError"}:
        return "timeout"
    if getattr(error, "status_code", None) in (400, 413, 422):
        message = str(error).lower()
        if any(term in message for term in ("context", "input length", "too many tokens", "prompt is too long")):
            return "context_limit"
        if "max_tokens" in message or "max_completion_tokens" in message:
            return "output_limit"
    return "unavailable"
