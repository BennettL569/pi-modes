"""Drive the real macOS Pi TUI with an isolated home and local fake model."""
import os,pty,termios,fcntl,struct,time,select,signal,re,threading,sys,tempfile
from pathlib import Path
from rpc import CHILDREN,PI,setup,MockServer,Fake,reset

def main(ext):
    s=MockServer(('127.0.0.1',0),Fake)
    s.lock=threading.Lock()
    threading.Thread(target=s.serve_forever,daemon=True).start()
    reset(s,'parallel-goal')
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        env=setup(root,ext,s)
        pid,fd=pty.fork()
        if pid==0:
            os.chdir(root/'work')
            fcntl.ioctl(0,termios.TIOCSWINSZ,struct.pack("HHHH",42,128,0,0))
            os.execve(PI,[PI,'--offline','--no-context-files','--no-mcp','--no-approve'],env)
        history=''
        def expect(text,timeout=8):
            nonlocal history
            buf=b''
            till=time.time()+timeout
            while time.time()<till and select.select([fd],[],[],max(till-time.time(),0))[0]:
                try:d=os.read(fd,65536)
                except OSError:break
                if not d:break
                buf+=d
                out=re.sub(r'\x1b\[[0-9;:?<>!]*[a-zA-Z~]|\x1b\].*?(?:\x07|\x1b\\)','',buf.decode('utf8','replace'))
                if text in out:
                    history+=out
                    print('  TUI:',text)
                    return
            raise AssertionError((text,buf.decode('utf8','replace')[-500:]))
        def send(text):
            time.sleep(.15)
            os.write(fd,text.encode()+b'\r')
        try:
            expect('NORMAL')
            send('/ultra-persistent');expect('Agents 0/∞')
            send('Complete the local test')
            expect(f'Agents {CHILDREN}/∞')
            expect('complete · W1')
            send('/goal status');expect('Goal complete')
            send('/normal');expect('NORMAL')
            send('/quit')
            assert s.children==s.peak==CHILDREN
            assert 'update_goal' in s.requests[0][0]
            print('  TUI complete')
        finally:
            # Drain the final TUI repaint so the slave can flush and close.
            end=time.monotonic()+3
            while time.monotonic()<end:
                if select.select([fd],[],[],.1)[0]:
                    try:
                        if not os.read(fd,65536):break
                    except OSError:break
            os.close(fd)
            for _ in range(20):
                if os.waitpid(pid,os.WNOHANG)!=(0,0):break
                time.sleep(.05)
            else:
                os.kill(pid,signal.SIGKILL)
                os.waitpid(pid,0)
                raise AssertionError('TUI did not exit after /quit')
    s.shutdown()
if __name__=='__main__':main(Path(sys.argv[1]).resolve())
