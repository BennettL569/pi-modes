// Pi Modes. Integrates the two pinned engines in a single Pi extension.
// All tasks, model selection, context and checkpoints stay in Pi's own session.
import { execFile } from "node:child_process";
import type {
  ExtensionAPI,
  ExtensionContext,
  ExtensionCommandContext,
} from "@earendil-works/pi-coding-agent";
import ultra, { runWorkflow } from "./vendor/ultra/ultracode.js";
import { GoalLoop, tokenDeltaFromUsage } from "./vendor/persist/src/harness/loop.ts";
import { registerCommands } from "./vendor/persist/src/harness/commands.ts";
import { registerTools } from "./vendor/persist/src/harness/tools.ts";
import { registerRenderer } from "./vendor/persist/src/ui/render.ts";
import { registerVirtualModels } from "./vendor/persist/src/model-layer/virtual-models.ts";
import { parseGoal } from "./vendor/persist/src/state/parse.ts";
import { activeWallSec, remainingWallMs } from "./vendor/persist/src/state/store.ts";
import { renderCompactGoalContract } from "./vendor/persist/src/harness/prompts.ts";
import { STATE_TYPE } from "./vendor/persist/src/types.ts";

type Ctx = ExtensionContext;
type Cmd = ExtensionCommandContext;
type Handler = (args: string, ctx: Cmd) => void | Promise<void>;
const fmt = (n: number) =>
  n >= 1e6 ? +(n / 1e6).toFixed(2) + "M" : n >= 1000 ? +(n / 1000).toFixed(1) + "k" : String(n);
const elapsed = (n: number) =>
  [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60].map((i) => String(i).padStart(2, "0")).join(":");
const stateKey = "pi-modes-v1";
const terminal = ["complete", "blocked", "budget_limited", "usage_limited"];

function desktop(status: string) {
  if (process.platform !== "darwin" || process.env.PI_MODES_NOTIFY === "0") return;
  const text: Record<string, string> = {
    complete: "Goal completed",
    blocked: "Goal blocked. Review the session.",
    budget_limited: "Goal budget reached",
    usage_limited: "Provider limit reached",
  };
  if (!Object.hasOwn(text, status)) return;
  // Only fixed strings, never task text, paths or model output.
  execFile(
    "/usr/bin/osascript",
    ["-e", 'display notification "' + text[status] + '" with title "Pi"'],
    { timeout: 4000 },
    () => {},
  ).unref();
}

export default function modes(pi: ExtensionAPI) {
  let ctx: Ctx | undefined,
    armed = false,
    notifications = true,
    depth = "off";
  let childTokens = 0,
    pendingParent = 0,
    lastAlert = "",
    firstContract = "";
  let timer: ReturnType<typeof setInterval> | undefined,
    lastLine = "";
  let workflowBusy = false,
    cancelWorkflow: AbortController | undefined;
  const executing = new Set<number>();
  const commands: Record<string, Handler> = {};
  // Keep the original command handlers, including their validation, confirmation
  // and cancellation. Never submit an internal /command as a model message.
  const engine = Object.create(pi) as ExtensionAPI;
  engine.registerCommand = (name, def) => {
    commands[name] = def.handler;
    pi.registerCommand(name, {
      ...def,
      handler: async (args, c) => {
        if (name === "goal" && ["clear", "pause"].includes(parseGoal(args).kind)) disarm();
        await def.handler(args, c);
        if (name === "ultracode") depth = getDepth(c);
        if (name === "goal" && loop.state.goal?.status === "active") disarm();
        refresh();
      },
    });
  };
  engine.registerTool = (tool: any) => {
    if (tool.name === "workflow") pi.registerTool({ ...tool, executionMode: "sequential" });
    else pi.registerTool(tool);
  };
  const loop = new GoalLoop(engine);
  const goal = () => loop.state.goal;
  const isUltra = () => depth !== "off";
  const active = () => goal()?.status === "active";
  function getDepth(c: Ctx) {
    if (!pi.getActiveTools().includes("workflow")) return "off";
    for (const entry of c.sessionManager.getBranch().reverse()) {
      if (entry.type === "custom" && entry.customType === "ultracode-mode")
        return (entry.data as any)?.mode || "auto";
    }
    return "auto";
  }
  function save() {
    pi.appendEntry(stateKey, { armed, notifications });
  }
  function disarm() {
    if (armed) {
      armed = false;
      save();
    }
  }
  function name() {
    const pursuing = armed || active();
    return isUltra() ? (pursuing ? "ULTRA ∞" : "ULTRA") : pursuing ? "PERSISTENT ∞" : "NORMAL";
  }
  function info() {
    const g = goal();
    const m = [name()];
    if (isUltra()) m.push(depth, "Agents " + executing.size + "/∞");
    if (armed) m.push("Ready");
    else if (g && loop.state.data.statusBarEnabled) {
      m.push(
        g.status.replaceAll("_", " ") + " · W" + g.currentWave,
        elapsed(activeWallSec(g)),
        fmt(g.tokensUsed + (active() ? pendingParent : 0)) +
          (g.tokenBudget ? "/" + fmt(g.tokenBudget) : "/∞") +
          " tok",
      );
      if (g.lastVerifyStatus) m.push("Check " + g.lastVerifyStatus.toUpperCase());
    }
    if (loop.state.persistent.enabled) m.push("Wire on");
    return m.join(" · ");
  }
  function refresh() {
    if (!ctx?.hasUI) return;
    const line = info();
    if (line === lastLine) return;
    lastLine = line;
    const color = armed || active() ? "success" : isUltra() ? "accent" : "muted";
    ctx.ui.setStatus("pi-modes", ctx.ui.theme.fg(color, line));
  }
  function status(c: Ctx) {
    c.ui.notify(
      [
        info(),
        "Effort " + pi.getThinkingLevel() + " · Child usage in branch " + childTokens + " tokens",
        "Notifications " + (notifications ? "on" : "off"),
        "New goals · Unlimited tokens, time and waves · Stop after 10 no-progress checks",
        "New workflows · Unlimited cumulative agent calls",
        "/normal   /ultra   /persistent   /ultra-persistent",
        "/goal status | pause | resume | clear   /workflows",
      ].join("\n"),
      "info",
    );
  }

  // A single native scheduler per workflow, serialized across tool calls.
  // Usage comes from completed assistant messages only. Replayed cache hits
  // never create a new model message and are not charged a second time.
  async function schedule(script: string, opts: any) {
    if (workflowBusy || !isUltra())
      throw Error("Workflow unavailable. Wait for the active run or enable /ultra.");
    workflowBusy = true;
    const g = active() ? goal() : null,
      controller = new AbortController();
    cancelWorkflow = controller;
    const signal = opts.signal ? AbortSignal.any([opts.signal, controller.signal]) : controller.signal;
    let wallTimer: ReturnType<typeof setTimeout> | undefined;
    function expired() {
      return (
        !!g &&
        (goal() !== g ||
          !active() ||
          remainingWallMs(g) === 0 ||
          (g.tokenBudget !== null && g.tokensUsed + pendingParent >= g.tokenBudget))
      );
    }
    function checkTime() {
      if (!g || signal.aborted) return;
      if (expired()) return controller.abort();
      const left = remainingWallMs(g);
      if (left != null) wallTimer = setTimeout(checkTime, Math.min(2147483647, left));
    }
    try {
      checkTime();
      if (signal.aborted) throw Error("Workflow stopped before execution.");
      return await runWorkflow(script, {
        ...opts,
        concurrency: Number.POSITIVE_INFINITY,
        signal,
        onAgentTelemetry(ev: any) {
          if (ev.kind === "model_resolved") {
            executing.add(ev.id);
            refresh();
          }
          if (ev.kind === "message_end" && ev.piUsage) {
            const count = tokenDeltaFromUsage(ev.piUsage);
            childTokens += count;
            if (g && goal() === g) g.tokensUsed += count;
            try {
              pi.appendUsage({
                kind: "subagent",
                provider: ev.provider ?? opts.model.provider,
                model: ev.model ?? opts.model.id,
                usage: ev.piUsage,
                note: "Pi Modes",
              });
              if (g && goal() === g) pi.appendEntry(STATE_TYPE, loop.state.snapshot());
            } catch {
              ctx?.ui.notify("Cannot save child usage. Stopping workflow.", "error");
              controller.abort();
            }
            if (expired()) controller.abort();
            refresh();
          }
          opts.onAgentTelemetry?.(ev);
        },
        onAgentEnd(ev: any) {
          executing.delete(ev.id);
          refresh();
          opts.onAgentEnd?.(ev);
        },
      });
    } finally {
      clearTimeout(wallTimer);
      workflowBusy = false;
      cancelWorkflow = undefined;
      executing.clear();
      refresh();
    }
  }

  ultra(engine, { runWorkflowFn: schedule });
  registerVirtualModels(engine);
  registerRenderer(engine);
  registerTools(loop);
  registerCommands(loop);
  loop.register();

  async function setUltra(c: Ctx, enabled: boolean) {
    if (enabled !== isUltra()) {
      const quiet = Object.create(c);
      Object.defineProperty(quiet, "ui", {
        value: { ...c.ui, theme: c.ui.theme, notify: () => {}, setStatus: () => {} },
      });
      await commands.ultracode(enabled ? "auto" : "off", quiet);
      depth = getDepth(c);
      if (enabled !== isUltra()) throw Error("Could not switch workflow mode.");
    }
    pi.setThinkingLevel(enabled ? "max" : "high");
  }

  async function select(mode: string, args: string, c: Cmd) {
    args = args.trim();
    const wantsGoal = mode === "persistent" || mode === "ultra-persistent";
    const wantsUltra = mode === "ultra" || mode === "ultra-persistent";
    if (args === "status") return status(c);
    if (args === "off") return select("normal", "", c);
    if (mode === "normal" && args) return c.ui.notify("Use /normal without arguments.", "warning");
    const g = goal();
    if (wantsGoal && (args === "pause" || args === "clear")) {
      disarm();
      if (g || loop.pendingCreate) await commands.goal(args, c);
      else c.ui.notify("Pending goal cancelled.", "info");
      return refresh();
    }
    if (mode === "normal" && (active() || g?.status === "usage_limited" || loop.pendingCreate)) {
      await commands.goal("pause", c);
    } else if (!c.isIdle() || workflowBusy || loop.pendingCreate) {
      return c.ui.notify("Wait for idle or use /goal pause before changing modes.", "warning");
    }
    if (wantsGoal && /^(resume|wave)(\s|$)/.test(args)) {
      if (args.startsWith("resume") && g && !active()) await setUltra(c, wantsUltra);
      await commands.goal(args, c);
      if (active()) disarm();
      return refresh();
    }
    if (wantsGoal && g && g.status !== "complete" && !(active() && !args)) {
      return c.ui.notify(
        "Unfinished goal. Use /goal status, /goal resume or /goal clear before starting another.",
        "warning",
      );
    }
    if (wantsGoal && args) {
      const parsed = parseGoal(args);
      if (parsed.kind !== "create")
        return c.ui.notify(
          parsed.kind === "error" ? parsed.error : "Use /goal for goal controls.",
          "warning",
        );
    }
    await setUltra(c, wantsUltra);
    armed = wantsGoal && !args && !active();
    save();
    if (wantsGoal && args) await commands.goal(args, c);
    else if (mode === "ultra" && args) pi.sendUserMessage(args);
    else
      c.ui.notify(
        info() +
          " · " +
          pi.getThinkingLevel() +
          (armed ? " · Send your next task." : "") +
          (active() && !wantsGoal ? " · Goal remains active." : ""),
        "info",
      );
    refresh();
  }
  for (const [id, description] of Object.entries({
    normal: "High effort. Pause the current goal and turn off workflows",
    ultra: "Max effort with uncapped agent concurrency. Optional task",
    persistent: "High effort. Set a checked goal or arm the next prompt",
    "ultra-persistent": "Max effort with uncapped agent concurrency and a persistent goal",
  })) {
    pi.registerCommand(id, { description, handler: (args, c) => select(id, args, c) });
    if (id !== "normal") pi.registerFlag(id, { type: "boolean", description });
  }
  pi.registerCommand("modes", {
    description: "Inspect modes and usage or set notifications on/off",
    handler: async (args, c) => {
      if (/^notify (on|off)$/.test(args)) {
        notifications = args.endsWith(" on");
        save();
      } else if (args && args !== "status") return c.ui.notify("Usage: /modes [notify on|off]", "warning");
      status(c);
    },
  });

  function restore(c: Ctx) {
    ctx = c;
    depth = getDepth(c);
    childTokens = 0;
    pendingParent = 0;
    armed = false;
    notifications = true;
    firstContract = "";
    lastLine = "";
    for (const e of c.sessionManager.getBranch()) {
      if (e.type === "custom" && e.customType === stateKey) {
        armed = (e.data as any)?.armed === true;
        notifications = (e.data as any)?.notifications !== false;
      }
      if (e.type === "usage" && e.kind === "subagent" && e.note === "Pi Modes")
        childTokens += tokenDeltaFromUsage(e.usage);
    }
    const g = goal();
    if (g && g.status !== "complete") armed = false;
    lastAlert = g ? g.id + ":" + g.status : "";
    refresh();
  }
  pi.on("session_start", async (event, c) => {
    restore(c);
    if (event.reason === "startup") {
      const flag = ["ultra-persistent", "persistent", "ultra"].find((k) => pi.getFlag(k) === true);
      if (flag) await select(flag, "", c as Cmd);
    }
    if (c.mode === "tui") {
      clearInterval(timer);
      timer = setInterval(() => {
        if (active()) refresh();
      }, 1000);
      timer.unref();
    }
  });
  pi.on("session_tree", (_e, c) => restore(c));
  pi.on("session_shutdown", () => {
    clearInterval(timer);
    cancelWorkflow?.abort();
    ctx = undefined;
  });
  // Plain input is an objective, never a set of shell flags. Preserve attachments,
  // user wording, and Pi's normal handling of steering messages and slash commands.
  pi.on("input", (ev, c) => {
    if (
      !armed ||
      ev.source === "extension" ||
      ev.streamingBehavior ||
      !ev.text.trim() ||
      ev.text.trimStart().startsWith("/")
    )
      return;
    if (goal() && goal()?.status !== "complete") return;
    const g = loop.state.create({ objective: ev.text.trim(), config: {} });
    disarm();
    loop.persist(c);
    firstContract = g.id;
    refresh();
  });
  pi.on("before_agent_start", (ev) => {
    const g = goal();
    if (isUltra())
      ev.systemPromptOptions.sections.pi_modes =
        "For substantive tasks with independent work, use the workflow tool for concurrent investigation or verification. " +
        "There is no concurrency cap. Choose a proportionate number of agents for the independent work and available budget. " +
        "Prefer Explore or Plan for read-only work. Use separate Git worktrees for parallel writers. " +
        "Keep integration and final checks in the parent session. No delegation for trivial tasks.";
    if (g && firstContract === g.id && active()) {
      firstContract = "";
      return {
        message: { customType: "pi-modes-objective", content: renderCompactGoalContract(g), display: false },
      };
    }
  });
  pi.on("message_end", (ev) => {
    if (ev.message.role === "assistant" && active()) pendingParent = tokenDeltaFromUsage(ev.message.usage);
  });
  pi.on("turn_end", () => {
    pendingParent = 0;
    refresh();
  });
  pi.on("agent_start", () => {
    if (active()) lastAlert = "";
    refresh();
  });
  pi.on("agent_settled", (_e, c) => {
    pendingParent = 0;
    refresh();
    const g = goal();
    if (!g || !terminal.includes(g.status) || g.nextRetryAt || lastAlert === g.id + ":" + g.status) return;
    lastAlert = g.id + ":" + g.status;
    if (notifications && c.mode === "tui") desktop(g.status);
  });
  pi.on("thinking_level_select", () => refresh());
}
