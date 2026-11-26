import asyncio
import re
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

pid = 15188

with open(f"/proc/{pid}/environ", "rb") as f:
    env = dict(
        item.split(b"=", 1)
        for item in f.read().split(b"\0")
        if b"=" in item
    )

token = env[b"KAIVOR_MCP_BEARER_TOKEN"].decode()

def show(label, result):
    print(f"\n===== {label} =====")
    for item in result.content:
        print(getattr(item, "text", str(item)))

async def main():
    async with streamablehttp_client(
        "http://127.0.0.1:8001/mcp",
        headers={"Authorization": f"Bearer {token}"},
    ) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            search = await session.call_tool(
                "kaivor_search_knowledge",
                {"query": "Kaivor", "limit": 3},
            )
            show("KNOWLEDGE SEARCH", search)

            submitted = await session.call_tool(
                "kaivor_submit_task",
                {
                    "objective": "FP050 integration test: confirm receipt of this harmless test request.",
                    "task_type": "research",
                    "constraints": ["Do not use external services or perform external actions."]
                },
            )
            show("TASK SUBMISSION", submitted)

            combined = "\n".join(
                item.text for item in submitted.content
                if hasattr(item, "text")
            )
            match = re.search(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                combined,
            )

            if not match:
                print("\nCould not extract task ID. Stop here.")
                return

            task_id = match.group(0)
            print("\nTEST TASK ID:", task_id)

            status = await session.call_tool(
                "kaivor_get_task_status",
                {"task_id": task_id},
            )
            show("TASK STATUS", status)

            result = await session.call_tool(
                "kaivor_get_task_result",
                {"task_id": task_id},
            )
            show("PRE-COMPLETION RESULT ACCESS", result)

asyncio.run(main())
