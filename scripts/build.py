"""Build the version-locked local Pi extension without running npm lifecycle scripts."""
import argparse, hashlib, pathlib, shutil, subprocess, tarfile, tempfile
ROOT = pathlib.Path(__file__).resolve().parents[1]
PINS = {
 'ultra': ('pi-ultracode','0.11.2','085d96b6c093e86f514a999ac9da6d89bb072562e96c95801f800d44a7f99283'),
 'persist': ('pi-persistent','1.2.0','5ff5be9a44407bf94f0da864b665c02a0b401a1cfef554d45844bb38571dbeb8'),
}

def patch(path, before, after):
    data = path.read_text()
    if data.count(before) != 1:
        raise RuntimeError(f'Unexpected upstream code in {path}: {before}')
    path.write_text(data.replace(before, after))

def build(out, cache):
    shutil.copytree(ROOT/'src',out)
    for folder,(name,version,expected) in PINS.items():
        archive=cache/f'{name}-{version}.tgz'
        if not archive.exists():
            subprocess.run(['npm','pack',f'{name}@{version}','--ignore-scripts','--silent',
                            '--registry=https://registry.npmjs.org'],cwd=cache,check=True)
        if hashlib.sha256(archive.read_bytes()).hexdigest()!=expected:
            raise RuntimeError(f'Checksum failed: {archive.name}')
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                path=pathlib.PurePosixPath(m.name)
                if path.parts[0]!='package' or '..' in path.parts or not m.isfile():
                    raise RuntimeError(f'Unexpected package member: {path}')
                target=out/'vendor'/folder/path.relative_to('package')
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(t.extractfile(m).read())
    # Keep the native scheduler, including its queue cleanup and cancellation.
    # My() drains queued entries while held < limit and stops on an empty queue.
    # Infinity therefore releases every admitted child without a numeric ceiling.
    ultra=out/'vendor/ultra/ultracode.js'
    patch(ultra,'export{g3 as default};','export{g3 as default,_y as runWorkflow};')
    patch(ultra,'function Ay(e,t){if(e===void 0)return t;',
          'function Ay(e,t){if(e===Number.POSITIVE_INFINITY)return e;if(e===void 0)return t;')
    # A missing lifetime budget is unlimited. Infinity is for arithmetic only.
    # Journal headers and resume records explicitly use null for round trips.
    # Keep positive user limits and the separate per-panel reservation validation.
    patch(ultra,
          'function Mg(e,t=`maxAgents`){if(e==null)return 128;'
          'if(typeof e!=`number`||!Number.isInteger(e))throw new Y(`workflow ${t} must be an integer between 1 and ${wg}`);'
          'if(e<1||e>1024)throw new Y(`workflow ${t} must be between 1 and ${wg} (got ${e})`);return e}',
          'function Mg(e,t=`maxAgents`){if(e==null||e===Infinity)return Infinity;'
          'if(!Number.isSafeInteger(e)||e<1)throw new Y(`workflow ${t} must be a positive safe integer`);return e}'
          'function piModesLimit(e){return e===Infinity?null:e}')
    patch(ultra,'projectTrusted:n.projectTrusted,maxAgents:r};u0(i)',
          'projectTrusted:n.projectTrusted,maxAgents:piModesLimit(r)};u0(i)')
    patch(ultra,'startedAt:r.startedAt,maxAgents:s};l0(c)',
          'startedAt:r.startedAt,maxAgents:piModesLimit(s)};l0(c)')
    patch(ultra,'maxAgents:S.Optional(S.Integer({minimum:1,maximum:wg,description:'
          '`Lifetime live-agent admission cap for this run across resumes. Defaults to 128; absolute range is 1..${wg}. Cache replay is free. This is not a token budget.`',
          'maxAgents:S.Optional(S.Integer({minimum:1,description:'
          '`Optional positive lifetime agent limit across resumes. Omit for unlimited calls on new runs. Cache replay is free.`')
    patch(ultra,'The tool accepts maxAgents (default 128, max 1024) as a lifetime live-agent admission cap across resumes, not a token or depth budget; cache replay is free.',
          'New workflows have unlimited cumulative agent calls by default. Omit maxAgents unless the user specifies a lifetime limit. Replaying cached results is free.')
    patch(ultra,'c.maxAgents=s,c.agentsUsed=n.agentsUsed','c.maxAgents=piModesLimit(s),c.agentsUsed=n.agentsUsed')
    patch(ultra,'n.snapshot.maxAgents=t.maxAgents??a','n.snapshot.maxAgents=piModesLimit(t.maxAgents??a)')
    patch(ultra,'source:c,maxAgents:t.maxAgents??i','source:c,maxAgents:piModesLimit(t.maxAgents??i)')
    for limit in ('i','a'):
        patch(ultra,'${t.maxAgents??'+limit+'}', '${piModesLimit(t.maxAgents??'+limit+')??"∞"}')
    # Carry the original Pi usage shape for accurate per-model records.
    patch(ultra,'usage:u1(n.message.usage),',
          'usage:u1(n.message.usage),piUsage:n.message.usage,provider:n.message.provider,model:n.message.model,')
    # No implicit prompt forwarding to an outside effort selector. A user can still
    # opt in explicitly via /ultracode model.
    patch(ultra,'this.read().selectorBackend??sg','this.read().selectorBackend??{disabled:true}')
    patch(ultra,'if(!t.length||!n?.getAvailableOfType)','if(e.backend?.disabled||!t.length||!n?.getAvailableOfType)')
    persist=out/'vendor/persist/src'
    # Goals start from user commands or the explicitly armed next prompt, never
    # from a model tool. Keep the upstream verifier and lifecycle in charge.
    patch(persist/'harness/tools.ts','  registerCreation(loop);','')
    patch(persist/'harness/tools.ts','  desired.add("create_goal");','')
    # The upstream wire switch is distinct from the cross-provider goal mode.
    for prefix in ['pi.registerFlag(', 'pi.getFlag(']:
        patch(persist/'harness/commands.ts',prefix+'"persistent"',prefix+'"astra-persistent"')
    # Keep upstream null defaults for tokens and wall time. Zero means unlimited
    # waves with automatic rotation still enabled. Explicit goal flags win.
    patch(persist/'state/store.ts','maxWaves: 10,','maxWaves: 0,')
    patch(persist/'state/store.ts','maxNoProgress: 3,','maxNoProgress: 10,')
    patch(persist/'ui/render.ts','g.tokenBudget}` : String(g.tokensUsed);',
          'g.tokenBudget}` : `${g.tokensUsed}/∞`;')
    patch(persist/'ui/render.ts',': `${seconds}s`;',': `${seconds}s/∞`;')
    patch(persist/'ui/render.ts','g.lastVerifySummary && `Last check',
          '`No-progress threshold · ${g.maxNoProgress}`, g.lastVerifySummary && `Last check')
    # A previous process may have crashed. Never resume its shell checks simply
    # because someone opens its history or forks it into a different directory.
    patch(persist/'state/store.ts','reason === "reload" && this.goal?.status === "active"',
          'this.goal?.status === "active"')
    patch(persist/'state/store.ts','if (paused) this.transition("paused", now);',
          'if (paused && this.goal) { this.goal.wallPausedAccumMs = Math.max(this.goal.wallPausedAccumMs, this.goal.timeUsedSeconds * 1000); this.goal.wallStartedAt = now; this.transition("paused", now); }')
    patch(persist/'harness/loop.ts','Goal paused after reload.', 'Goal restored in paused state.')
    patch(persist/'harness/loop.ts','&& remainingWallMs(goal) === 0;', '&& !!hardLimit(goal);')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('out',type=pathlib.Path)
    p.add_argument('--cache',type=pathlib.Path)
    args=p.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        build(args.out,args.cache or pathlib.Path(temp))
