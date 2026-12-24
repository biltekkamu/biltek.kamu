"""Transport timeouts for Evren. Read limits apply per idle interval."""
import math
import os

from openai import Timeout


def evren_generation_options(model):
    # Only Qwen deployments use this chat-template extension.
    if model.lower().startswith("qwen3"):
        return {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
    return {}


def evren_timeout(*, streaming=False):
    key = "EVREN_STREAM_IDLE_SECONDS" if streaming else "EVREN_DOCUMENT_IDLE_SECONDS"
    default = 90 if streaming else 120
    try:
        idle = float(os.getenv(key, str(default)))
    except ValueError:
        idle = default
    if not math.isfinite(idle) or idle <= 0:
        idle = default
    return Timeout(None, connect=10, read=idle, write=90, pool=30)
