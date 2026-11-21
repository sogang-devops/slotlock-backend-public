"""Grafana end-to-end demo using fictional metrics."""
import asyncio
import os
import sys
from pathlib import Path
from secrets import compare_digest

import httpx
from fastapi import FastAPI, Header, HTTPException

app = FastAPI()


@app.post("/webhook")
async def webhook(payload: dict, authorization: str = Header(default="")):
    token = os.environ["AIOPS_WEBHOOK_TOKEN"]
    if not compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(status_code=401)
    if payload.get("status") != "firing":
        return {"status": "ignored"}

    process = await asyncio.create_subprocess_exec(
        sys.executable, str(Path(__file__).with_name("claude_smoke_test.py")),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=20)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise HTTPException(status_code=504, detail="Claude timeout") from None
    if process.returncode or not output.strip():
        raise HTTPException(status_code=502, detail="Claude test failed")

    message = "**[Grafana 테스트 · 가상 지표] SlotLock Claude 분석**\n" + output.decode().strip()
    if len(message) > 1900:
        raise HTTPException(status_code=502, detail="Summary too long")
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.post(
                os.environ["DISCORD_WEBHOOK_URL"],
                json={"content": message, "allowed_mentions": {"parse": []}},
            )
            response.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="Discord delivery failed") from None
    return {"status": "sent"}
