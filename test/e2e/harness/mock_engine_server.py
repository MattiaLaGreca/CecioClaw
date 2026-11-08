"""In-process mock llama-server HTTP service for E2E supervisor & probe testing."""

import asyncio
from typing import Dict, Any, Optional
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


class MockLlamaServer:
    """Simulates llama-server.exe HTTP endpoints on 127.0.0.1:<port>."""

    def __init__(self, port: int = 8089, active_model: str = "spark-x2.6-4b"):
        self.port = port
        self.active_model = active_model
        self.is_running = False
        self.health_status_code = 200
        self.request_count = 0
        self.last_request_headers: Dict[str, str] = {}
        self.app = self._build_app()

    def _build_app(self) -> Starlette:
        async def health_endpoint(request):
            self.request_count += 1
            if self.health_status_code == 200:
                return JSONResponse({"status": "ok", "model": self.active_model})
            return Response(status_code=self.health_status_code)

        async def models_endpoint(request):
            self.request_count += 1
            return JSONResponse({
                "data": [
                    {"id": self.active_model, "object": "model", "owned_by": "llamacpp"}
                ]
            })

        async def chat_endpoint(request):
            self.request_count += 1
            payload = await request.json()
            model = payload.get("model", self.active_model)
            messages = payload.get("messages", [])
            last_prompt = messages[-1].get("content", "") if messages else ""

            return JSONResponse({
                "id": "chatcmpl-mock-123",
                "object": "chat.completion",
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": f"<think>Pensiero sintetico per {model}</think>Risposta mock per: {last_prompt}",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 15,
                    "completion_tokens": 25,
                    "total_tokens": 40,
                },
            })

        routes = [
            Route("/health", health_endpoint, methods=["GET"]),
            Route("/v1/models", models_endpoint, methods=["GET"]),
            Route("/v1/chat/completions", chat_endpoint, methods=["POST"]),
        ]
        return Starlette(routes=routes)

    def set_active_model(self, model_key: str):
        self.active_model = model_key
