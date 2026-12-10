import asyncio, fastmcp, json
from fastmcp import Client
async def main():
    async with Client('/tmp/feas/mcp/server.py') as c:
        tools=await c.list_tools()
        ol=[{"type":"function","function":{"name":t.name,"description":t.description,"parameters":t.inputSchema}} for t in tools]
        print('fastmcp',fastmcp.__version__,'| tools->ollama schema:',json.dumps(ol,ensure_ascii=False)[:300])
        r=await c.call_tool('top_sites',{'n':3}); print('call result:',str(r.data if hasattr(r,'data') else r)[:400])
asyncio.run(main())
