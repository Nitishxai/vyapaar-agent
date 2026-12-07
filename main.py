import asyncio
import os

from apps.mcp_server.main import main

if __name__ == "__main__":
    if os.environ.get("HOST", "").strip() == "0.0.0.0":
        os.environ.setdefault("VYAPAAR_NITROCLOUD_MODE", "true")
    asyncio.run(main())
