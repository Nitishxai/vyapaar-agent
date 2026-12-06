import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from mcp import types

from apps.mcp_server.app_module import AppModule
from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.orders.order_parser import OllamaOrderParser
from nitrostack import NitroTestingModule


class OllamaStubHandler(BaseHTTPRequestHandler):
    received_request: dict[str, object] | None = None

    def do_POST(self) -> None:
        content_length = int(self.headers["Content-Length"])
        type(self).received_request = json.loads(self.rfile.read(content_length))
        content = json.dumps(
            {
                "items": [
                    {
                        "product_text": "चाय",
                        "quantity_text": "दो",
                        "unit_text": "kg",
                    },
                    {
                        "product_text": "कॉफी",
                        "quantity_text": "3",
                        "unit_text": "piece",
                    },
                    {
                        "product_text": "Maggi",
                        "quantity_text": "1",
                        "unit_text": None,
                    },
                ]
            },
            ensure_ascii=False,
        )
        response = json.dumps(
            {
                "model": "llama3.2:3b",
                "message": {"content": content},
                "done": True,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, _format: str, *_args: object) -> None:
        _ = _format, _args
        return


@pytest.mark.asyncio
async def test_order_parser_mcp_tool_uses_local_ollama_and_preserves_inventory(
    tmp_path,
) -> None:
    OllamaStubHandler.received_request = None
    server = ThreadingHTTPServer(("127.0.0.1", 0), OllamaStubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    parser = OllamaOrderParser(
        api_url=f"http://127.0.0.1:{server.server_port}/api/chat"
    )
    repository = ProductRepository(tmp_path / "inventory.sqlite3")

    try:
        async with await NitroTestingModule.create(
            AppModule,
            overrides={
                ProductRepository: repository,
                OllamaOrderParser: parser,
            },
        ) as harness:
            result = await harness.call_tool(
                "parse_customer_order",
                {
                    "order_text": (
                        "मुझे दो kg चाय और 3 piece कॉफी और 1 Maggi चाहिए"
                    )
                },
            )

            assert result["status"] == "parsed"
            assert result["items"] == [
                {
                    "product_name": "चाय",
                    "quantity": 2,
                    "product_evidence": "चाय",
                    "quantity_evidence": "दो",
                    "unit": "kg",
                    "unit_evidence": "kg",
                },
                {
                    "product_name": "कॉफी",
                    "quantity": 3,
                    "product_evidence": "कॉफी",
                    "quantity_evidence": "3",
                    "unit": "piece",
                    "unit_evidence": "piece",
                },
                {
                    "product_name": "Maggi",
                    "quantity": 1,
                    "product_evidence": "Maggi",
                    "quantity_evidence": "1",
                    "unit": None,
                    "unit_evidence": None,
                },
            ]
            assert repository.list_products() == []
            assert OllamaStubHandler.received_request is not None
            assert OllamaStubHandler.received_request["model"] == "llama3.2:3b"

            handler = harness.app.mcp_server.request_handlers[types.ListToolsRequest]
            response = await handler(types.ListToolsRequest(method="tools/list"))
            tools = {item.name: item for item in response.root.tools}
            assert "parse_customer_order" in tools
            annotations = tools["parse_customer_order"].annotations
            assert annotations is not None
            assert annotations.read_only_hint is True
            assert annotations.open_world_hint is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
