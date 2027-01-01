"""Boundary tests against a disposable copy of the generated extension."""
from pathlib import Path
import json, sys, tempfile, threading
from rpc import MockServer, Fake, setup, run

def snapshots(client):
    path=Path(client.cmd("get_state")["sessionFile"])
    entries=[json.loads(line) for line in path.read_text().splitlines()]
    return [e["data"]["goal"] for e in entries if e.get("customType")=="pi-persistent" and e.get("data",{}).get("goal")]

def main(ext):
    s=MockServer(("127.0.0.1",0),Fake)
    s.lock=threading.Lock()
    threading.Thread(target=s.serve_forever,daemon=True).start()
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        env=setup(root,ext,s)
        work=root/"work"
        with run(s,env,work,"stall") as c:
            assert "Unlimited tokens" in c.send("/modes")
            c.send('/persistent --verify "exit 1" repeat the same failed check')
            c.wait()
            status=c.send("/goal status")
            assert "Goal blocked" in status and "threshold · 10" in status,status
            g=snapshots(c)[-1]
            assert g["noProgressStreak"]==g["maxNoProgress"]==len(s.requests)==10,g
            assert g["maxWaves"]==0 and not g["wavesDisabled"]
            assert g["tokenBudget"] is None and g["wallBudgetSec"] is None
        with run(s,env,work,"waves") as c:
            c.send('/ultra-persistent --wave-turns 1 exercise automatic handoffs')
            c.wait()
            status=c.send("/goal status")
            g=snapshots(c)[-1]
            assert g["currentWave"]>10 and "Goal complete" in status,(status,g["currentWave"])
            assert f'Wave {g["currentWave"]}/∞' in status,status
            print("  reached wave",g["currentWave"])
        with run(s,env,work,"stall") as c:
            c.send('/goal --no-progress 2 --wall 30m --tokens 90k --waves 8 --verify "exit 1" verify overrides')
            c.wait()
            g=snapshots(c)[-1]
            assert g["status"]=="blocked" and [g[k] for k in ("maxNoProgress","wallBudgetSec","tokenBudget","maxWaves")]==[2,1800,90000,8]
        # No production code is changed. Only this final probe needs engine internals.
        test=Path(env["PI_CODING_AGENT_DIR"])/"extensions/pi-modes"
        with (test/"vendor/ultra/ultracode.js").open("a") as f:
            f.write("\nexport {o0 as TestJournal,Q1 as testIdentity};\n")
        (test/"index.ts").write_text(Path(__file__).with_name("limits-probe.ts").read_text())
        with run(s,env,work,"probe") as c:
            assert "PASS 1025" in c.send("/test-limits")
            assert not s.requests
    s.shutdown()
    print("All limit checks passed")

if __name__=="__main__":main(Path(sys.argv[1]).resolve())
