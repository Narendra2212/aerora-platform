# Helper for test_kimi_agent.py: drives the real main() with fakes: a call failing twice, then a good call, then the failing call again
import sys,types,asyncio,json,builtins,contextlib,io,os,tempfile
src=open(sys.argv[1],encoding='utf-8-sig').read()
f=tempfile.NamedTemporaryFile(delete=False).name
for k in('KONNECT_EXE','KONNECT_CONFIG','KICAD_BOARD'): os.environ[k]=f
class R: pass
def res(t,e=False):
    r=R(); c=R(); c.text=t; r.content=[c]; r.is_error=e; return r
calls=[]
class Sess:
    def __init__(s,*a):pass
    async def __aenter__(s):return s
    async def __aexit__(s,*a):pass
    async def initialize(s):pass
    async def list_tools(s):
        r=R(); r.tools=[]
        for n in('bad','good'):
            t=R(); t.name=n; t.description=n; t.inputSchema={'type':'object','properties':{'x':{}}}; r.tools.append(t)
        return r
    async def call_tool(s,n,i):
        calls.append(n); return res('boom',True) if n=='bad' else res('GOOD-TOOL-DATA')
@contextlib.asynccontextmanager
async def stdio(p): yield None,None
seq=['bad','bad','good','bad',None]; seen=[]; schema=[]
class Bed:
    def converse(s,**k):
        schema.append(k['toolConfig']['tools'][0]['toolSpec']['inputSchema'])
        last=k['messages'][-1]['content']
        if 'toolResult' in last[0]: seen.append(last[0]['toolResult']['content'][0]['text'])
        n=seq[len(schema)-1]
        c=[{'text':'done'}] if n is None else [{'toolUse':{'toolUseId':'1','name':n,'input':{}}}]
        return {'output':{'message':{'role':'assistant','content':c}}}
b=types.ModuleType('boto3'); b.client=lambda *a,**k:Bed()
m=types.ModuleType('mcp'); m.ClientSession=Sess; m.StdioServerParameters=lambda **k:None
mc=types.ModuleType('mcp.client'); ms=types.ModuleType('mcp.client.stdio'); ms.stdio_client=stdio
sys.modules.update({'boto3':b,'mcp':m,'mcp.client':mc,'mcp.client.stdio':ms})
inp=iter(['go','exit']); builtins.input=lambda *a:next(inp)
g={'__name__':'k'}; exec(compile(src,'kimi','exec'),g)
with contextlib.redirect_stdout(io.StringIO()): asyncio.run(g['main']())
print(seen[3])
