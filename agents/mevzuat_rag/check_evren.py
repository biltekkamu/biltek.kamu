"""OCR-free Evren check. Defaults to a fully offline SDK/transport mock.

  python -B -m agents.mevzuat_rag.check_evren
  python -B -m agents.mevzuat_rag.check_evren --simulate timeout
  python -B -m agents.mevzuat_rag.check_evren --live --max-tokens 1536
  python -B -m agents.mevzuat_rag.check_evren --live --max-tokens 2048

The optional live check sends only a synthetic no-source question. It does not
import rag_service, initialize retrieval/OCR models, or print response content.
"""

import argparse
import ast
import asyncio
import json
import logging
import os
from pathlib import Path
import re
import sys
import time

from openai import AsyncOpenAI

from .evren_runtime import complete_with_retry, EvrenRequestPolicy, EvrenServiceError, httpx


def expert_probe_messages():
    source = Path(__file__).with_name("rag_service.py").read_text(encoding="utf-8")
    prompt = next(
        ast.literal_eval(node.value)
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "EXPERT_SYSTEM_PROMPT" for target in node.targets
        )
    )
    return [
        {"role": "system", "content": prompt.format(context="Bu teknik testte mevzuat kaynağı sağlanmamıştır.")},
        {"role": "user", "content": "Kamu kurumuna iletilen bir başvuru hakkında hukuki görüş isteniyor. Olay bilgisi ve mevzuat kaynağı sağlanmamıştır. Bu eksikliği raporun altı bölümünde kısaca belirt; kanun veya madde tahmin etme."},
    ]


async def check(args):
    policy = EvrenRequestPolicy.from_env()
    if args.live:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[2] / ".env")
        policy = EvrenRequestPolicy.from_env()
        key = os.getenv("EVREN_API_KEY", "")
        if not key or key == "API_KEY":
            print(json.dumps({"ok": False, "code": "missing_key", "message": "EVREN_API_KEY yapılandırılmamış."}, ensure_ascii=False))
            return 2
        client_options = {"api_key": key, "base_url": os.getenv("EVREN_BASE_URL", "https://evren-llmapi.ssyz.org.tr/v1")}
    else:
        async def handler(request):
            if args.simulate == "timeout":
                raise httpx.ReadTimeout("Offline simulated timeout", request=request)
            status = {"rate-limit": 429, "unavailable": 503}.get(args.simulate)
            if status:
                return httpx.Response(status, json={"error": {"message": "Offline simulated failure"}}, headers={"Retry-After": "1"})
            headings = ["KONU", "YÖNETİCİ ÖZETİ", "HUKUKİ DAYANAKLAR", "DETAYLI HUKUKİ DEĞERLENDİRME", "RİSKLER VE EKSİKLİKLER", "SONUÇ VE ÖNERİLEN İŞLEM"]
            text = "\n\n".join(f"## {heading}\nKaynak ve olay bilgisi bulunmadığından kesin sonuç verilemez." for heading in headings)
            if args.simulate == "truncated":
                text = text[:100]
            return httpx.Response(200, json={
                "id": "offline-probe", "object": "chat.completion", "created": 0, "model": "offline",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "length" if args.simulate == "truncated" else "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            })
        client_options = {"api_key": "offline-test-key", "base_url": "https://offline.invalid/v1",
                          "http_client": httpx.AsyncClient(transport=httpx.MockTransport(handler))}

    started = time.monotonic()
    try:
        async with AsyncOpenAI(**client_options, max_retries=0) as client:
            result = await complete_with_retry(client, policy=policy, operation="probe", source_count=0,
                model=os.getenv("EVREN_MODEL", "qwen3.8-flash-next") if args.live else "offline",
                messages=expert_probe_messages(), temperature=0.0, max_tokens=args.max_tokens,
                extra_body={"chat_template_kwargs": {"enable_thinking": False}})
        choice = result.choices[0]
        text = choice.message.content or ""
        expected = re.findall(r"^## .+$", expert_probe_messages()[0]["content"], flags=re.MULTILINE)
        actual = re.findall(r"^## .+$", text, flags=re.MULTILINE)
        complete = choice.finish_reason == "stop" and actual == expected
        print(json.dumps({"ok": complete, "live": args.live, "elapsed_seconds": round(time.monotonic() - started, 3),
            "max_tokens": args.max_tokens, "finish_reason": choice.finish_reason,
            "report_sections": len(actual), "sections_complete": actual == expected,
            "input_tokens": getattr(result.usage, "prompt_tokens", None),
            "output_tokens": getattr(result.usage, "completion_tokens", None)}, ensure_ascii=False))
        return 0 if complete else 3
    except EvrenServiceError as error:
        print(json.dumps({"ok": False, "live": args.live, "elapsed_seconds": round(time.monotonic() - started, 3),
            "code": error.code, "status": error.status_code, "message": error.public_message}, ensure_ascii=False))
        return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="Gerçek Evren API çağrısını açıkça etkinleştir.")
    parser.add_argument("--max-tokens", type=int, choices=(1536, 2048), default=1536)
    parser.add_argument("--simulate", choices=("success", "timeout", "rate-limit", "unavailable", "truncated"), default="success")
    args = parser.parse_args()
    if args.live and args.simulate != "success":
        parser.error("--live ile --simulate birlikte kullanılamaz.")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    return asyncio.run(check(args))


if __name__ == "__main__":
    sys.exit(main())
