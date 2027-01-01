// Test-only Pi extension. tests/limits.py copies this file and exports internal
// journal functions in a disposable profile. No real provider or subagents.
import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { runWorkflow, TestJournal, testIdentity } from "./vendor/ultra/ultracode.js";
import { SessionState, hardLimit, remainingWallMs } from "./vendor/persist/src/state/store.ts";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
  pi.registerCommand("test-limits", {
    description: "Check unlimited budgets and journal replay",
    handler: async (_args, ctx) => {
      const state = new SessionState();
      const now = Date.now();
      const g = state.create({ objective: "test", config: {} }, now);
      assert.equal(g.maxNoProgress, 10);
      assert.equal(g.maxQuotaWaits, 3);
      assert.equal(g.tokenBudget, null);
      assert.equal(g.wallBudgetSec, null);
      assert.equal(g.maxWaves, 0);
      assert.equal(g.wavesDisabled, false);
      g.tokensUsed = 9_000_000;
      assert.equal(remainingWallMs(g, now + 86400000), null);
      assert.equal(hardLimit(g, now + 86400000), undefined);

      const dir = join(ctx.cwd, "journal");
      const header = {
        type: "run",
        runId: "limit-probe",
        name: "limit_probe",
        startedAt: now,
        scriptHash: "test",
        projectTrusted: false,
        targetIdentity: testIdentity(ctx.cwd).identity,
      };
      const script =
        'export const meta={name:"limit_probe",description:"test"}; let count=0; for(let i=0;i<1025;i++){const v=await agent("test "+i); if(v==="ok")count++;}return count;';
      let calls = 0;
      const runner = {
        async run() {
          calls++;
          return { value: "ok", usage: { inputTokens: 1, outputTokens: 1 } };
        },
      };
      for (const replay of [false, true]) {
        const journal = replay
          ? TestJournal.resume(dir, header.runId, header)
          : TestJournal.create(dir, header);
        try {
          assert.equal(journal.effectiveMaxAgents, Infinity);
          const result = await runWorkflow(script, {
            cwd: ctx.cwd,
            projectTrusted: false,
            runner,
            journal,
            concurrency: Infinity,
          });
          assert.equal(result.result, 1025);
          assert.equal(calls, 1025);
          assert.equal(journal.agentsUsed, 1025);
          assert.equal(result.cachedCount, replay ? 1025 : 0);
          journal.recordResult({
            ok: true,
            result: result.result,
            agentCount: result.agentCount,
            durationMs: result.durationMs,
          });
        } finally {
          journal.close();
        }
      }
      const entries = readFileSync(join(dir, header.runId + ".jsonl"), "utf8")
        .trim()
        .split("\n")
        .map((line) => JSON.parse(line));
      assert.equal(entries.filter((e) => e.type === "admit").length, 1025);
      assert.deepEqual(
        entries.filter((e) => e.type === "run" || e.type === "resume").map((e) => e.maxAgents),
        [null, null],
      );
      assert.equal(TestJournal.readEffectiveMaxAgents(dir, header.runId), Infinity);
      const finite = { ...header, runId: "explicit", maxAgents: 1 };
      const j = TestJournal.create(dir, finite);
      try {
        j.recordAdmission("a", "x", 1);
        assert.throws(() => j.recordAdmission("b", "y", 2), /maxAgents=1/);
      } finally {
        j.close();
      }
      assert.equal(TestJournal.readEffectiveMaxAgents(dir, finite.runId), 1);
      ctx.ui.notify("PASS 1025 calls, 1025 cache hits, 9M tokens, 24h and explicit budgets", "info");
    },
  });
}
