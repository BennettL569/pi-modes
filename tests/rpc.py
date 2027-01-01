"""Loopback-only Pi RPC integration tests. Run with a path to the built extension."""
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import subprocess as sp,threading,queue,json,os,sys,shutil,time,tempfile,contextlib

ROOT=Path(__file__).resolve().parents[1]
PI=shutil.which("pi")
CHILDREN=20

class MockServer(ThreadingHTTPServer):
    # The standard backlog of five drops connections in a simultaneous batch.
    request_queue_size=CHILDREN*2

SCRIPT='export const meta = {name:"test_children",description:"Read-only scheduler test"};return await parallel(['+','.join('()=>agent("PI_MOCK_CHILD_%d",{agentType:"Explore",label:"review%d"})'%(i,i) for i in range(CHILDREN))+']);'
# A later phase must not start after the goal runs out of tokens.
BUDGET_SCRIPT=SCRIPT.split('return await parallel(')[0]+'await parallel([()=>agent("PI_MOCK_CHILD_0"),()=>agent("PI_MOCK_CHILD_1")]);return await agent("PI_MOCK_CHILD_LATE");'

class Fake(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_POST(self):
        s=self.server
        req=json.loads(self.rfile.read(int(self.headers['content-length'])))
        info=json.dumps(req['messages'])
        names=[t['function']['name'] for t in req.get('tools',[])]
        child='PI_MOCK_CHILD_' in info and 'workflow' not in names and 'update_goal' not in names
        tool=None
        if child:
            with s.lock:
                s.children+=1
                s.running+=1
                s.peak=max(s.running,s.peak)
                if s.running==CHILDREN: s.all_running.set()
            # Hold requests until every child is actually in flight. A fixed
            # semaphore smaller than the batch cannot pass this assertion.
            if s.mode!='parallel-limit': s.all_running.wait(3)
            time.sleep(.25)
            with s.lock:s.running-=1
        else:
            s.requests.append((names,req.get("reasoning_effort"),info))
            n=len(s.requests)
            if n>(16 if s.mode in ('stall','waves') else 7):return self.send_error(403)
            if s.mode=='waves':
                if n<=11:tool=('read',{'path':'check.sh'})
                elif n==12:tool=('update_goal',{'status':'complete'})
            if s.mode.startswith('parallel') and n==1:tool=('workflow',{'script':BUDGET_SCRIPT if s.mode=='parallel-limit' else SCRIPT})
            if s.mode=='check' and n==2:tool=('write',{'path':'passed.txt','content':'fixed'})
            if s.mode=='pause' and n==1:time.sleep(.6)
            if s.mode=='crash' and n==1:tool=('read',{'path':'check.sh'})
            if s.mode=='crash' and n==2: time.sleep(2)
            if s.mode=='finish' and n==1 or s.mode=='parallel-goal' and n==2: tool=('update_goal',{'status':'complete'})
        self.send_response(200)
        self.send_header('Content-type','text/event-stream')
        self.end_headers()
        if tool:
            delta={'tool_calls':[{'index':0,'id':f'call_{n}','type':'function','function':{'name':tool[0],'arguments':json.dumps(tool[1])}}]}
        else: delta={'content':'Read-only mock result.' if child else 'Done.'}
        try:
            for d,fr in [({'role':'assistant'},None),(delta,None),({},'tool_calls' if tool else 'stop')]:
                item={'id':f'chatcmpl-mock{time.time_ns()}','object':'chat.completion.chunk','created':int(time.time()),'model':'minimax-m4','choices':[{'index':0,'delta':d,'finish_reason':fr}]}
                if fr: item['usage']={'prompt_tokens':125,'completion_tokens':20,'total_tokens':145}
                self.wfile.write(('data: '+json.dumps(item)+'\n\n').encode())
            self.wfile.write(b'data: [DONE]\n\n')
        except (BrokenPipeError,ConnectionResetError):pass

def reset(s,mode):
    s.all_running=threading.Event()
    s.mode=mode;s.peak=s.children=s.running=0;s.requests=[]

def setup(root,ext,s):
    home=root/'home'
    a=home/'.pi/agent'
    shutil.copytree(ext,a/'extensions/pi-modes')
    work=root/'work'
    work.mkdir()
    (work/'check.sh').write_text('grep -q fixed passed.txt || { echo verify-proof; exit 1; }')
    model={'id':'minimax-m4','name':'Local test','reasoning':True,'contextWindow':1000000,'maxTokens':262144,'thinkingLevelMap':{'off':None,'minimal':None,'low':'low','medium':'medium','high':'high','xhigh':'xhigh','max':'max'}}
    (a/'models.json').write_text(json.dumps({'providers':{'cc-switch-a6-api':{'baseUrl':f'http://127.0.0.1:{s.server_port}/v1','apiKey':'dummy','api':'openai-completions','models':[model]}}}))
    (a/'settings.json').write_text(json.dumps({'defaultThinkingLevel':'high','retry':{'enabled':False},'lastChangelogVersion':'1.10.0'}))
    return dict(HOME=str(home),PATH=os.environ['PATH'],TMPDIR=str(root),PI_CODING_AGENT_DIR=str(a),PI_OFFLINE='1',PI_MODES_NOTIFY='0',LANG='en_US.UTF-8',TERM='xterm-256color')

class Client:
    def __init__(self,env,cwd,args):
        self.events=queue.Queue();self.notes=[];self.errors=[];self.settled=threading.Event()
        self.p=sp.Popen([PI,'--offline','--mode','rpc','--no-context-files','--no-mcp','--no-approve',*args],cwd=cwd,env=env,stdin=sp.PIPE,stdout=sp.PIPE,text=True)
        threading.Thread(target=self.stream,daemon=True).start()
    def stream(self):
        for line in self.p.stdout:
            try: x=json.loads(line)
            except ValueError: print(line[:200]);continue
            t=x['type']
            if t=='response':self.events.put(x)
            elif t=='agent_settled':self.settled.set()
            elif t=='extension_ui_request' and x.get('message'):
                self.notes.append(x['message']);print('  ',x['message'].splitlines()[0][:150])
            elif t=='extension_error' or t=='tool_execution_end' and x.get('isError'):
                self.errors.append(x);print('  DIAG',str(x)[:550])
            elif t=='message_end' and x['message'].get('errorMessage'): print('  ',x['message']['errorMessage'][:200])
        self.events.put(None)
    def cmd(self,kind='prompt',**kw):
        self.p.stdin.write(json.dumps({'type':kind,**kw})+'\n');self.p.stdin.flush()
        x=self.events.get(timeout=120 if kw.get('message')=='/test-limits' else 12)
        assert x and x['success'],x
        return x.get('data')
    def send(self,text):
        self.settled.clear()
        before=len(self.notes)
        self.cmd(message=text)
        return '\n'.join(self.notes[before:])
    def wait(self):
        if not self.settled.wait(0.5):
            for _ in range(100):
                if not self.cmd('get_state')['isStreaming']:break
                time.sleep(.1)
            else: raise AssertionError('not idle')
        time.sleep(.1)
    def close(self):
        self.p.stdin.close()
        try:self.p.wait(4)
        except sp.TimeoutExpired:self.p.kill();self.p.wait()
        self.p.stdout.close()

@contextlib.contextmanager
def run(s,env,work,mode,*args):
    print(mode, args[:1])
    reset(s,mode)
    c=Client(env,work,args)
    try:yield c
    finally:
        c.close()
        print('  parent/child/peak',len(s.requests),s.children,s.peak)

def main(ext):
    s=MockServer(('127.0.0.1',0),Fake)
    s.lock=threading.Lock()
    threading.Thread(target=s.serve_forever,daemon=True).start()
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);env=setup(root,ext,s);work=root/'work'
        with run(s,env,work,'modes') as c:
            allnames=[i['name'] for i in c.cmd("get_commands")['commands']]
            assert all(allnames.count(n)==1 for n in ('ultra','ultra-persistent','persistent','ultracode','goal','normal','modes','workflows'))
            assert c.cmd('get_state')['thinkingLevel']=='high'
            assert 'Agents 0/∞' in c.send('/ultra')
            assert c.cmd('get_state')['thinkingLevel']=='max'
            assert 'Agents 0/∞' in c.send('/ultra-persistent')
            assert 'PERSISTENT ∞' in c.send('/persistent')
            assert 'NORMAL' in c.send('/normal')
            assert not s.requests
        with run(s,env,work,'check') as c:
            c.send('/ultra-persistent --tokens 20k --wall 2m --verify "sh check.sh" --deliverable passed.txt Fix the file')
            c.wait()
            assert 'Goal complete' in c.send('/goal status')
            assert 'verify-proof' not in s.requests[0][2] and 'verify-proof' in s.requests[1][2]
            assert 'workflow' in s.requests[0][0] and s.requests[0][1]=='max'
            assert not c.errors
        with run(s,env,work,'finish','--persistent') as c:
            assert 'Ready' in c.send('/modes')
            c.send('Complete this simple task verbatim --verify "untrusted"')
            c.wait()
            assert 'Goal complete' in c.send('/goal status')
            assert 'update_goal' in s.requests[0][0] and 'workflow' not in s.requests[0][0]
            assert len(s.requests)==2 and not c.errors
        for mode in ('parallel','parallel-goal'):
            with run(s,env,work,mode) as c:
                c.send('/ultra example' if mode=='parallel' else '/ultra-persistent example')
                c.wait()
                note=c.send('/modes')
                assert s.all_running.is_set() and s.peak==s.children==CHILDREN,(s.peak,s.children)
                assert 'There is no concurrency cap' in s.requests[0][2]
                assert f'{CHILDREN*145} tokens' in note, note
                assert not c.errors
                if mode=='parallel-goal':
                    result=c.send('/goal status')
                    assert 'Goal complete' in result,result
                    session=Path(c.cmd('get_state')['sessionFile'])
                    entries=[json.loads(line) for line in session.read_text().splitlines()]
                    totals=[e['data']['goal']['tokensUsed'] for e in entries if e.get('customType')=='pi-persistent' and e.get('data',{}).get('goal')]
                    assert totals[-1]==(CHILDREN+3)*145,totals
        with run(s,env,work,'parallel-limit') as c:
            c.send('/ultra-persistent --tokens 300 exercise budget')
            c.wait()
            assert 'budget_limited' in c.send('/goal status')
            assert len(s.requests)==1 and s.children==2
        with run(s,env,work,'pause') as c:
            c.send('/persistent wait here')
            time.sleep(.17)
            c.send('/goal pause');time.sleep(.3)
            assert 'Goal paused' in c.send('/goal status')
            file=c.cmd('get_state')['sessionFile']
        with run(s,env,work,'finish','--session',file) as c:
            assert 'Goal paused' in c.send('/goal status')
            c.send('/goal resume')
            c.wait()
            assert 'Goal complete' in c.send('/goal status')
        with run(s,env,work,'crash') as c:
            c.send('/ultra-persistent Retain the last checkpoint')
            for _ in range(100):
                if len(s.requests)>=2:break
                time.sleep(.025)
            assert len(s.requests)==2
            file=c.cmd('get_state')['sessionFile']
            c.p.kill();c.p.wait()
        with run(s,env,work,'finish','--session',file) as c:
            assert 'Goal paused' in c.send('/goal status')
            assert not s.requests
            assert 'Agents 0/∞' in c.send('/modes')
            c.send('/goal resume');c.wait()
            assert 'Goal complete' in c.send('/goal status')
            assert 'workflow' in s.requests[0][0]
        with run(s,env,work,'normal') as c:
            c.send('/persistent')
            c.send('/goal clear')
            c.send('Normal single task')
            c.wait()
            names=s.requests[0][0]
            assert not any(n in names for n in ('workflow','create_goal','update_goal','get_goal'))
            assert len(s.requests)==1
        print('All checks passed')
    s.shutdown()

if __name__=='__main__':main(Path(sys.argv[1]).resolve())
