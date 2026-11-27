import sys,unittest
try:
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession=None

@unittest.skipUnless(ClientSession,"Install the mcp extra for protocol integration tests")
class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_protocol(self):
        record={"text":"---\nname: documentation\ndescription: Review docs.\n---\nCheck headings.\n"}
        async with stdio_client(StdioServerParameters(command=sys.executable,args=["-m","skillledger.server"])) as (read,write):
            async with ClientSession(read,write) as session:
                init=await session.initialize()
                self.assertEqual(init.serverInfo.name,"SkillLedger")
                tools=await session.list_tools()
                self.assertEqual({t.name for t in tools.tools},{"review_skill","compare_skills","inventory_skills"})
                review=await session.call_tool("review_skill",{"submission":record})
                self.assertFalse(review.isError)
                self.assertTrue(review.structuredContent["valid"])
                compare=await session.call_tool("compare_skills",{"before":record,"after":record})
                self.assertTrue(compare.structuredContent["same_content"])
                inventory=await session.call_tool("inventory_skills",{"submissions":[record,record]})
                self.assertEqual(inventory.structuredContent["name_collisions"][0]["indices"],[0,1])
                invalid=await session.call_tool("review_skill",{"submission":{"text":""}})
                self.assertTrue(invalid.isError)
