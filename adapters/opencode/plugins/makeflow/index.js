/**
 * Makeflow native OpenCode v2 server plugin bridge (GH-480, GH-921, GH-925).
 *
 * Exports an OpenCode v2 plugin definition (`{ id: "makeflow", setup(ctx) }`)
 * with zero third-party npm dependencies. Registers domain hooks on `ctx.tool`,
 * `ctx.session`, `ctx.permission`, `ctx.rpc`, and `ctx.event.subscribe` to enforce
 * Makeflow's canonical Python guards (`scripts/pre_tool_guard.py`,
 * `scripts/stop_guard.py`, `scripts/session_start.py`, and
 * `scripts/pre_invocation.py`).
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { MakeflowRpc } from "./rpc.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PHASE_WORKERS = new Set([
  "archaeology-worker",
  "tdd-worker",
  "adversarial-critic",
  "triage-worker",
]);

const SUBAGENT_TOOL_NAMES = new Set(["subagent", "task"]);
const QUESTION_TOOL_NAMES = new Set(["question", "ask_question"]);
const TITLE_SYNC_TOOL_NAMES = new Set([
  "shell",
  "bash",
  "question",
  "ask_question",
]);
const EXECUTION_END_REASON_MAP = new Map([
  ["session.execution.succeeded", "NO_TOOL_CALL"],
  ["session.execution.failed", "ERROR"],
  ["session.execution.interrupted", "USER_CANCELED"],
]);
export const SUBSCRIBED_EVENT_TYPES = [
  "session.text.ended",
  "session.execution.succeeded",
  "session.execution.failed",
  "session.execution.interrupted",
];
const MAX_SEEN_PROMPT_IDS = 512;
const MAX_FINISHED_SESSIONS = 512;
const MAX_SESSION_PARENTS = 512;
const MAX_TRACKED_SESSIONS = 512;

/**
 * Resolves the Makeflow runtime root containing `scripts/pre_tool_guard.py`.
 *
 * @param {object} [options] Optional resolution overrides.
 * @param {string} [options.makeflowRoot] Explicit Makeflow root directory.
 * @param {string} [options.pluginDir] Directory containing this plugin file.
 * @returns {string} Absolute path to the Makeflow runtime root.
 */
export function resolveMakeflowRoot(options = {}) {
  const baseDir = options.pluginDir || __dirname;
  const candidates = [
    options.makeflowRoot,
    process.env.MAKEFLOW_PLUGIN_ROOT,
    path.resolve(baseDir, "../../plugin_data/makeflow/runtime"),
    path.resolve(baseDir, "../plugin_data/makeflow/runtime"),
    path.resolve(baseDir, "../../../.."),
    path.resolve(baseDir, "../../.."),
  ].filter((item) => typeof item === "string" && item.trim().length > 0);

  for (const candidate of candidates) {
    const absPath = path.resolve(candidate);
    if (fs.existsSync(path.join(absPath, "scripts", "pre_tool_guard.py"))) {
      return absPath;
    }
  }
  return path.resolve(candidates[0] || path.resolve(baseDir, "../../../.."));
}

/**
 * Sanitizes an OpenCode session identifier for safe filesystem filenames.
 *
 * @param {string} sessionId Raw OpenCode session identifier.
 * @returns {string} Safe filename stem without path separators.
 */
export function sanitizeSessionId(sessionId) {
  const cleaned = String(sessionId || "default")
    .trim()
    .replace(/[^a-zA-Z0-9._-]/g, "_");
  return cleaned || "default";
}

/**
 * Resolves a user-scoped default transcript directory to avoid multi-user EACCES.
 *
 * @returns {string} User-scoped temporary directory path for session transcripts.
 */
function resolveDefaultTranscriptDir() {
  let userTag = "user";
  if (typeof process.getuid === "function") {
    userTag = String(process.getuid());
  } else {
    try {
      userTag = sanitizeSessionId(os.userInfo().username || "user");
    } catch (err) {
      if (!(err && typeof err === "object" && "code" in err)) {
        throw err;
      }
      userTag = "user";
    }
  }
  return path.join(os.tmpdir(), `makeflow-opencode-transcripts-${userTag}`);
}

/**
 * Creates a per-session JSONL transcript store compatible with Makeflow guards.
 *
 * @param {string} [baseDir] Optional base directory for session transcripts.
 * @returns {object} Transcript store with `rootDir`, `getPath`, and `append` methods.
 */
export function createTranscriptStore(baseDir) {
  const rootDir =
    baseDir ||
    process.env.MAKEFLOW_OPENCODE_TRANSCRIPT_DIR ||
    resolveDefaultTranscriptDir();
  const stepCounters = new Map();

  function getPath(sessionId) {
    return path.join(rootDir, `${sanitizeSessionId(sessionId)}.jsonl`);
  }

  function nextStepIndex(sessionId, filePath) {
    if (stepCounters.has(sessionId)) {
      const idx = stepCounters.get(sessionId);
      stepCounters.set(sessionId, idx + 1);
      return idx;
    }
    let count = 0;
    try {
      if (fs.existsSync(filePath)) {
        const text = fs.readFileSync(filePath, "utf8");
        count = text.split("\n").filter((line) => line.trim().length > 0).length;
      }
    } catch (err) {
      if (err?.code === "ENOENT" || err?.code === "EACCES") {
        count = 0;
      } else {
        throw err;
      }
    }
    stepCounters.set(sessionId, count + 1);
    return count;
  }

  function append(sessionId, record) {
    const filePath = getPath(sessionId);
    try {
      fs.mkdirSync(rootDir, { recursive: true, mode: 0o700 });
      const stepIndex = nextStepIndex(sessionId, filePath);
      const entry = { step_index: stepIndex, ...record };
      fs.appendFileSync(filePath, `${JSON.stringify(entry)}\n`, "utf8");
    } catch (err) {
      if (err?.code === "ENOENT" || err?.code === "EACCES" || err?.code === "EROFS") {
        return filePath;
      }
      throw err;
    }
    return filePath;
  }

  return { rootDir, getPath, append };
}

/**
 * Invokes a Makeflow Python hook script with a JSON stdin payload.
 *
 * Fails open to `{}` when Python cannot spawn or returns malformed JSON.
 *
 * @param {string} scriptPath Absolute path to the Python hook script.
 * @param {object} payload JSON-serializable payload written to stdin.
 * @param {object} [options] Optional runtime overrides.
 * @param {string} [options.pythonBin] Python interpreter executable.
 * @param {string} [options.cwd] Working directory for subprocess execution.
 * @param {number} [options.timeoutMs] Subprocess timeout in milliseconds.
 * @param {object} [options.env] Extra environment variables merged into subprocess env.
 * @returns {object} Decoded JSON object from stdout, or `{}` on error.
 */
export function invokePythonHook(scriptPath, payload, options = {}) {
  if (!scriptPath || !fs.existsSync(scriptPath)) {
    return {};
  }
  const pythonBin = options.pythonBin || process.env.MAKEFLOW_PYTHON || "python3";
  const timeoutMs = options.timeoutMs || 15000;
  const env = {
    ...process.env,
    MAKEFLOW_AGENT: process.env.MAKEFLOW_AGENT || "opencode",
    ...(options.env || {}),
  };

  let proc;
  try {
    proc = spawnSync(pythonBin, [scriptPath], {
      input: JSON.stringify(payload || {}),
      encoding: "utf8",
      cwd: options.cwd || undefined,
      timeout: timeoutMs,
      env,
    });
  } catch (err) {
    if (err instanceof TypeError || (err && typeof err === "object" && "code" in err)) {
      return {};
    }
    throw err;
  }

  if (proc.error || typeof proc.stdout !== "string") {
    return {};
  }
  const raw = proc.stdout.trim();
  if (!raw) {
    return {};
  }
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (err) {
    if (err instanceof SyntaxError) {
      return {};
    }
    throw err;
  }
}

/**
 * Invokes a Makeflow Python CLI script with arguments and parses JSON stdout.
 *
 * @param {string} scriptPath Absolute path to the Python CLI script.
 * @param {string[]} cliArgs CLI argument array.
 * @param {object} [options] Optional runtime overrides.
 * @returns {object} Decoded JSON object from stdout, or `{}` on error.
 */
function invokePythonCliJson(scriptPath, cliArgs, options = {}) {
  if (!scriptPath || !fs.existsSync(scriptPath)) {
    return {};
  }
  const pythonBin = options.pythonBin || process.env.MAKEFLOW_PYTHON || "python3";
  const timeoutMs = options.timeoutMs || 5000;
  const env = {
    ...process.env,
    MAKEFLOW_AGENT: process.env.MAKEFLOW_AGENT || "opencode",
    ...(options.env || {}),
  };
  let proc;
  try {
    proc = spawnSync(pythonBin, [scriptPath, ...cliArgs], {
      encoding: "utf8",
      cwd: options.cwd || undefined,
      timeout: timeoutMs,
      env,
    });
  } catch (err) {
    if (err instanceof TypeError || (err && typeof err === "object" && "code" in err)) {
      return {};
    }
    throw err;
  }
  if (proc.error || proc.status !== 0 || typeof proc.stdout !== "string") {
    return {};
  }
  const raw = proc.stdout.trim();
  if (!raw) {
    return {};
  }
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (err) {
    if (err instanceof SyntaxError) {
      return {};
    }
    throw err;
  }
}

/**
 * Sanitizes a directory basename for idle `<dir>/` titles.
 *
 * @param {string} dirPath Workspace directory path.
 * @returns {string} Sanitized basename without control characters or slashes.
 */
function sanitizeDirectoryBaseName(dirPath) {
  const base = path.basename(String(dirPath || "").trim());
  return base.replace(/[\x00-\x1f\x7f/\\]/g, "").trim();
}

/**
 * Extracts plain text from an OpenCode v2 `session` `"prompt"` event.
 *
 * @param {object} event OpenCode v2 `SessionPrompt` hook event.
 * @returns {string} Trimmed user prompt text.
 */
function extractPromptText(event) {
  if (typeof event?.prompt?.text === "string") {
    return event.prompt.text.trim();
  }
  if (typeof event?.text === "string") {
    return event.text.trim();
  }
  return "";
}

/**
 * Extracts injected system message strings from Makeflow hook JSON output.
 *
 * @param {object} hookOutput Decoded JSON object from a Python hook script.
 * @returns {string[]} Non-empty system message strings.
 */
export function extractSystemMessages(hookOutput) {
  if (!hookOutput || typeof hookOutput !== "object") {
    return [];
  }
  const messages = [];
  const pushIfString = (value) => {
    if (typeof value === "string" && value.trim()) {
      messages.push(value.trim());
    }
  };
  if (Array.isArray(hookOutput.injectSteps)) {
    for (const step of hookOutput.injectSteps) {
      if (!step || typeof step !== "object") {
        continue;
      }
      if (typeof step.systemMessage === "string") {
        pushIfString(step.systemMessage);
      } else if (step.systemMessage && typeof step.systemMessage === "object") {
        pushIfString(step.systemMessage.systemMessage);
      }
    }
  }
  if (typeof hookOutput.systemMessage === "string") {
    pushIfString(hookOutput.systemMessage);
  } else if (hookOutput.systemMessage && typeof hookOutput.systemMessage === "object") {
    pushIfString(hookOutput.systemMessage.systemMessage);
  }
  return messages;
}

/**
 * Appends Makeflow system messages to an OpenCode v2 `event.system` array.
 *
 * @param {unknown} systemParts Mutable `SystemPart[]` array on a V2 session event.
 * @param {string[]} messages Non-empty system message strings.
 */
function appendSystemParts(systemParts, messages) {
  if (!Array.isArray(systemParts)) {
    return;
  }
  for (const text of messages) {
    systemParts.push({ type: "text", text });
  }
}

/**
 * Maps an OpenCode v2 `permission` `"evaluate"` event to Makeflow `toolCall` objects.
 *
 * @param {object} event OpenCode v2 `PermissionEvaluation` event object.
 * @returns {object[]} Normalized `{ name, args }` tool calls to evaluate.
 */
function buildPermissionToolCalls(event) {
  const action = String(event?.action || "").trim().toLowerCase();
  const metadata =
    event?.metadata && typeof event.metadata === "object" ? event.metadata : {};
  const resources = Array.isArray(event?.resources)
    ? event.resources
        .filter((item) => typeof item === "string" && item.trim().length > 0)
        .map((item) => item.trim())
    : [];

  if (action === "shell" || action === "bash") {
    const metaCmd =
      typeof metadata.command === "string" ? metadata.command.trim() : "";
    if (metaCmd) {
      return [{ name: "shell", args: { command: metaCmd } }];
    }
    return resources.map((command) => ({ name: "shell", args: { command } }));
  }
  if (action === "edit" || action === "write" || action === "patch") {
    const metaPath = String(metadata.filePath || metadata.path || "").trim();
    if (metaPath) {
      return [{ name: action, args: { filePath: metaPath } }];
    }
    return resources.map((filePath) => ({ name: action, args: { filePath } }));
  }
  if (action === "read") {
    const metaPath = String(metadata.filePath || metadata.path || "").trim();
    if (metaPath) {
      return [{ name: "read", args: { filePath: metaPath } }];
    }
    return resources.map((filePath) => ({ name: "read", args: { filePath } }));
  }
  return [];
}

/**
 * Resolves a Makeflow phase worker name from OpenCode `subagent` or `task` tool inputs.
 *
 * @param {unknown} args Tool input object.
 * @returns {string} Matched phase worker name, or empty string.
 */
function extractPhaseWorker(args) {
  if (!args || typeof args !== "object") {
    return "";
  }
  const candidate = String(
    args.agent || args.subagent_type || args.TypeName || ""
  ).trim();
  return PHASE_WORKERS.has(candidate) ? candidate : "";
}

/**
 * Extracts a background child session identifier from an OpenCode v2 `subagent` tool result.
 *
 * @param {unknown} result OpenCode v2 `Tool.Result` object.
 * @returns {string} Child session identifier, or empty string when absent.
 */
function extractChildSessionId(result) {
  if (!result || typeof result !== "object") {
    return "";
  }
  for (const container of [result.output, result.metadata, result]) {
    if (!container || typeof container !== "object") {
      continue;
    }
    for (const key of ["childSessionID", "sessionID", "childSessionId", "sessionId"]) {
      const value = container[key];
      if (typeof value === "string" && value.trim()) {
        return value.trim();
      }
    }
  }
  return "";
}

/**
 * Extracts readable completion text from an OpenCode v2 `Tool.Result` payload.
 *
 * @param {unknown} result OpenCode v2 `Tool.Result` or raw string output.
 * @returns {string} Non-empty completion response string.
 */
function extractToolResultText(result) {
  if (typeof result === "string" && result.trim()) {
    return result.trim();
  }
  if (result && typeof result === "object") {
    if (Array.isArray(result.content)) {
      const texts = result.content
        .filter((part) => part && part.type === "text" && typeof part.text === "string")
        .map((part) => part.text.trim())
        .filter(Boolean);
      if (texts.length > 0) {
        return texts.join("\n");
      }
    }
    for (const key of ["content", "output", "result", "title"]) {
      if (typeof result[key] === "string" && result[key].trim()) {
        return result[key].trim();
      }
    }
  }
  return "Question answered.";
}

/**
 * Normalizes a hook `alertEvent` into a schema-valid Makeflow RPC alert payload.
 *
 * @param {string} sessionId Alerted OpenCode session identifier.
 * @param {unknown} alertEvent Structured `alertEvent` metadata from a Python guard.
 * @returns {object | null} Valid RPC alert payload when flash is requested, else `null`.
 */
function buildRpcAlertPayload(sessionId, alertEvent) {
  if (!sessionId || !alertEvent || typeof alertEvent !== "object") {
    return null;
  }
  if (alertEvent.flash !== true) {
    return null;
  }
  const payload = {
    sessionID: sessionId,
    flash: true,
  };
  if (typeof alertEvent.pulses === "number" && Number.isFinite(alertEvent.pulses)) {
    payload.pulses = alertEvent.pulses;
  }
  if (typeof alertEvent.durationMs === "number" && Number.isFinite(alertEvent.durationMs)) {
    payload.durationMs = alertEvent.durationMs;
  }
  if (typeof alertEvent.gapMs === "number" && Number.isFinite(alertEvent.gapMs)) {
    payload.gapMs = alertEvent.gapMs;
  }
  if (typeof alertEvent.hook === "string" && alertEvent.hook.trim()) {
    payload.hook = alertEvent.hook.trim();
  }
  if (typeof alertEvent.ticketId === "string" && alertEvent.ticketId.trim()) {
    payload.ticketId = alertEvent.ticketId.trim();
  }
  return payload;
}

/**
 * OpenCode v2 plugin definition wiring Makeflow guards, alerts, subagent isolation, and RPC.
 *
 * @type {{ id: string, setup: (ctx?: object) => Promise<() => Promise<void>> }}
 */
export const MakeflowPlugin = {
  id: "makeflow",

  /**
   * Registers Makeflow lifecycle hooks, RPC events, and event subscriptions on OpenCode v2.
   *
   * @param {object} [ctx] OpenCode v2 plugin context (`@opencode/plugin`).
   * @returns {Promise<() => Promise<void>>} Async cleanup callback aborting subscriptions.
   */
  async setup(ctx = {}) {
    const rawDir =
      (typeof ctx?.location?.directory === "string" && ctx.location.directory) ||
      (typeof ctx?.directory === "string" && ctx.directory) ||
      process.cwd();
    const workspaceDir = path.resolve(rawDir);
    const makeflowRoot = resolveMakeflowRoot();
    const preToolScript = path.join(makeflowRoot, "scripts", "pre_tool_guard.py");
    const stopGuardScript = path.join(makeflowRoot, "scripts", "stop_guard.py");
    const sessionStartScript = path.join(makeflowRoot, "scripts", "session_start.py");
    const preInvocationScript = path.join(makeflowRoot, "scripts", "pre_invocation.py");
    const terminalTitleScript = path.join(makeflowRoot, "scripts", "terminal_title.py");

    const transcriptStore = createTranscriptStore();
    const sessionInjected = new Set();
    const seenPromptIds = new Set();
    const finishedChildSessions = new Set();
    const sessionParents = new Map();
    const continuationActive = new Map();
    const lastAppliedTitle = new Map();
    const pendingAssistantParts = new Map();
    const pendingAssistantText = new Map();
    const activeSubagentCalls = new Map();
    const activeChildSessions = new Map();
    const registrations = [];
    const eventAbortController = new AbortController();
    const hasEventSubscription = Boolean(
      ctx?.event && typeof ctx.event.subscribe === "function"
    );
    let eventStreamActive = false;
    let rpcRegistration = null;
    let cachedTitleFingerprint = "";
    let cachedTitleInfo = { managed: false, active: false, title: "" };
    const rawMaxTracked = Number(ctx?.options?._maxTrackedSessions);
    const maxTrackedSessions =
      Number.isInteger(rawMaxTracked) && rawMaxTracked >= 1
        ? Math.min(rawMaxTracked, MAX_TRACKED_SESSIONS)
        : MAX_TRACKED_SESSIONS;

    function addBounded(setObj, value, maxSize) {
      if (!value) {
        return;
      }
      if (setObj.has(value)) {
        setObj.delete(value);
      }
      setObj.add(value);
      if (setObj.size > maxSize) {
        const oldest = setObj.values().next().value;
        setObj.delete(oldest);
      }
    }

    function setBoundedMap(mapObj, key, value, maxSize) {
      if (!key) {
        return;
      }
      if (mapObj.has(key)) {
        mapObj.delete(key);
      }
      mapObj.set(key, value);
      if (mapObj.size > maxSize) {
        const oldest = mapObj.keys().next().value;
        mapObj.delete(oldest);
      }
    }

    function recordSeenPromptId(messageId) {
      if (!messageId) {
        return false;
      }
      if (seenPromptIds.has(messageId)) {
        return true;
      }
      addBounded(seenPromptIds, messageId, MAX_SEEN_PROMPT_IDS);
      return false;
    }

    function appendSubagentCompleted(sessionId, worker) {
      if (!worker) {
        return;
      }
      transcriptStore.append(sessionId, {
        type: "SYSTEM_MESSAGE",
        content: `Subagent ${worker} completed.`,
      });
    }

    function releaseOrphanedChildSessions() {
      for (const [childId, tracked] of activeChildSessions.entries()) {
        activeChildSessions.delete(childId);
        if (tracked.worker) {
          appendSubagentCompleted(tracked.parentSessionId, tracked.worker);
        }
      }
    }

    async function disposeRegistrations() {
      while (registrations.length > 0) {
        const reg = registrations.pop();
        if (reg && typeof reg.dispose === "function") {
          await reg.dispose();
        }
      }
      rpcRegistration = null;
    }

    function emitAlertIfRequested(sessionId, alertEvent) {
      const emitFn = rpcRegistration?.events?.emit;
      if (typeof emitFn !== "function") {
        return;
      }
      const rpcPayload = buildRpcAlertPayload(sessionId, alertEvent);
      if (!rpcPayload) {
        return;
      }
      Promise.resolve()
        .then(() => emitFn("alert", rpcPayload))
        .catch(() => {});
    }

    function computeMakeflowTitle() {
      const stateDir = path.join(workspaceDir, ".workflow", "state");
      const activePath = path.join(stateDir, "active_target.json");
      if (!fs.existsSync(activePath)) {
        cachedTitleFingerprint = "";
        cachedTitleInfo = { managed: false, active: false, title: "" };
        return cachedTitleInfo;
      }
      let activeRaw = "";
      try {
        activeRaw = fs.readFileSync(activePath, "utf8");
      } catch {
        return { managed: false, active: false, title: "" };
      }
      const ticketPath = path.join(stateDir, "10_ticket.json");
      let ticketStamp = "none";
      try {
        if (fs.existsSync(ticketPath)) {
          const st = fs.statSync(ticketPath);
          ticketStamp = `${st.mtimeMs}:${st.size}`;
        }
      } catch {
        ticketStamp = "none";
      }
      const fingerprint = `${activeRaw}|${ticketStamp}`;
      if (fingerprint === cachedTitleFingerprint && cachedTitleInfo.managed) {
        return cachedTitleInfo;
      }

      let stateObj = null;
      try {
        stateObj = JSON.parse(activeRaw);
      } catch {
        return { managed: false, active: false, title: "" };
      }
      if (!stateObj || typeof stateObj !== "object") {
        return { managed: false, active: false, title: "" };
      }

      const status = String(stateObj.status || "").trim().toUpperCase();
      const isComplete =
        stateObj.complete === true ||
        status === "COMPLETE" ||
        status === "CANCELED";
      const dirName = sanitizeDirectoryBaseName(workspaceDir);

      let title = "";
      if (isComplete) {
        title = dirName ? `${dirName}/` : "";
      } else {
        const info = invokePythonCliJson(
          terminalTitleScript,
          ["info", "--repo-root", workspaceDir, "--json"],
          {
            cwd: workspaceDir,
            env: { MAKEFLOW_DISABLE_TERMINAL_TITLE: "1" },
          }
        );
        if (typeof info.title === "string" && info.title.trim()) {
          title = info.title.trim();
        } else if (dirName) {
          const fallbackTicket = String(stateObj.ticketId || "").trim();
          title = fallbackTicket ? `${dirName}/: ${fallbackTicket}` : `${dirName}/`;
        }
      }

      cachedTitleFingerprint = fingerprint;
      cachedTitleInfo = {
        managed: Boolean(title),
        active: !isComplete,
        title,
      };
      return cachedTitleInfo;
    }

    async function syncSessionTitle(sessionId) {
      if (!ctx?.session || typeof ctx.session.update !== "function") {
        return;
      }
      const parentId = await resolveParentSessionId(sessionId);
      if (parentId) {
        return;
      }
      const info = computeMakeflowTitle();
      if (!info.managed || !info.title) {
        return;
      }
      if (lastAppliedTitle.get(sessionId) === info.title) {
        return;
      }
      try {
        await ctx.session.update({ sessionID: sessionId, title: info.title });
        setBoundedMap(lastAppliedTitle, sessionId, info.title, MAX_SESSION_PARENTS);
      } catch {
        // Fail open if OpenCode rejects a session title update.
      }
    }

    async function resolveParentSessionId(sessionId) {
      const sid = String(sessionId || "").trim();
      if (!sid) {
        return "";
      }
      const tracked = activeChildSessions.get(sid);
      if (tracked?.parentSessionId) {
        return tracked.parentSessionId;
      }
      if (sessionParents.has(sid)) {
        return sessionParents.get(sid);
      }
      if (ctx?.session && typeof ctx.session.get === "function") {
        try {
          const info = await ctx.session.get({ sessionID: sid });
          const rawParent = info?.parentID ?? info?.data?.parentID ?? "";
          const parentId = typeof rawParent === "string" ? rawParent.trim() : "";
          setBoundedMap(sessionParents, sid, parentId, MAX_SESSION_PARENTS);
          return parentId;
        } catch {
          return "";
        }
      }
      return "";
    }

    function hasActiveTrackedChildren(parentSessionId) {
      for (const tracked of activeChildSessions.values()) {
        if (tracked.parentSessionId === parentSessionId) {
          return true;
        }
      }
      for (const callInfo of activeSubagentCalls.values()) {
        if (callInfo.sessionId === parentSessionId) {
          return true;
        }
      }
      return false;
    }

    function hasInFlightSubagentCallForParent(parentSessionId) {
      if (!parentSessionId) {
        return false;
      }
      for (const callInfo of activeSubagentCalls.values()) {
        if (callInfo.sessionId === parentSessionId) {
          return true;
        }
      }
      return false;
    }

    function hasInFlightSubagentCallForOtherSession(sessionId) {
      for (const callInfo of activeSubagentCalls.values()) {
        if (callInfo.sessionId && callInfo.sessionId !== sessionId) {
          return true;
        }
      }
      return false;
    }

    async function isDescendantSession(candidateId, ancestorId) {
      let current = String(candidateId || "").trim();
      const target = String(ancestorId || "").trim();
      if (!current || !target) {
        return false;
      }
      const visited = new Set();
      for (let hop = 0; hop < 8; hop += 1) {
        if (visited.has(current)) {
          return false;
        }
        visited.add(current);
        const parentId = await resolveParentSessionId(current);
        if (!parentId) {
          return false;
        }
        if (parentId === target) {
          return true;
        }
        current = parentId;
      }
      return false;
    }

    async function computeFullyIdle(sessionId) {
      if (hasActiveTrackedChildren(sessionId)) {
        return false;
      }
      const listJobs = ctx?.experimental?.job?.list;
      if (typeof listJobs === "function") {
        try {
          const res = await listJobs({
            sessionID: sessionId,
            status: "running",
            descendants: true,
          });
          const jobs = Array.isArray(res)
            ? res
            : Array.isArray(res?.data)
              ? res.data
              : [];
          for (const job of jobs) {
            if (!job || typeof job !== "object") {
              continue;
            }
            if (job.status !== "running") {
              continue;
            }
            if (job.persistent === true) {
              continue;
            }
            if (job.sessionID && job.sessionID !== sessionId) {
              const isDescendant = await isDescendantSession(
                job.sessionID,
                sessionId
              );
              if (!isDescendant) {
                continue;
              }
            }
            return false;
          }
        } catch {
          // Fail open if job listing is unavailable.
        }
      }
      return true;
    }

    function flushPendingAssistantProse(sessionId) {
      const prose = pendingAssistantText.get(sessionId);
      pendingAssistantParts.delete(sessionId);
      if (!prose) {
        return;
      }
      pendingAssistantText.delete(sessionId);
      transcriptStore.append(sessionId, {
        type: "PLANNER_RESPONSE",
        content: prose,
        tool_calls: [],
      });
    }

    function recordAssistantTextPart(sessionId, messageId, ordinal, text) {
      if (!sessionId || !text) {
        return;
      }
      let entry = pendingAssistantParts.get(sessionId);
      if (!entry || (messageId && entry.messageId !== messageId)) {
        entry = { messageId: messageId || "", parts: new Map() };
        pendingAssistantParts.set(sessionId, entry);
      }
      const key = Number.isInteger(ordinal) ? ordinal : entry.parts.size;
      entry.parts.set(key, text);
      const ordered = [...entry.parts.entries()]
        .sort((a, b) => a[0] - b[0])
        .map(([, val]) => val)
        .filter(Boolean);
      if (ordered.length > 0) {
        pendingAssistantText.set(sessionId, ordered.join("\n"));
      }
    }

    async function handleServerEvent(event) {
      if (!event || typeof event !== "object") {
        return;
      }
      const data = event.data && typeof event.data === "object" ? event.data : {};
      if (event.type === "session.text.ended") {
        const sessionId = String(data.sessionID || "").trim();
        const messageId = String(data.assistantMessageID || "").trim();
        const text = typeof data.text === "string" ? data.text.trim() : "";
        recordAssistantTextPart(sessionId, messageId, data.ordinal, text);
        return;
      }
      if (!EXECUTION_END_REASON_MAP.has(event.type)) {
        return;
      }
      const sessionId = String(data.sessionID || "").trim();
      if (!sessionId) {
        return;
      }

      const tracked = activeChildSessions.get(sessionId);
      if (tracked) {
        activeChildSessions.delete(sessionId);
        if (tracked.worker) {
          appendSubagentCompleted(tracked.parentSessionId, tracked.worker);
        }
        if (
          tracked.provisional &&
          hasInFlightSubagentCallForParent(tracked.parentSessionId)
        ) {
          addBounded(finishedChildSessions, sessionId, MAX_FINISHED_SESSIONS);
        }
        return;
      }

      const parentId = await resolveParentSessionId(sessionId);
      if (parentId) {
        if (hasInFlightSubagentCallForParent(parentId)) {
          addBounded(finishedChildSessions, sessionId, MAX_FINISHED_SESSIONS);
        }
        return;
      }
      if (hasInFlightSubagentCallForOtherSession(sessionId)) {
        addBounded(finishedChildSessions, sessionId, MAX_FINISHED_SESSIONS);
      }

      flushPendingAssistantProse(sessionId);
      await syncSessionTitle(sessionId);
      const terminationReason =
        EXECUTION_END_REASON_MAP.get(event.type) || "NO_TOOL_CALL";
      const fullyIdle = await computeFullyIdle(sessionId);
      const transcriptPath = transcriptStore.getPath(sessionId);
      const isContinuing = Boolean(continuationActive.get(sessionId));

      const stopDecision = invokePythonHook(
        stopGuardScript,
        {
          workspacePaths: [workspaceDir],
          conversationId: sessionId,
          transcriptPath,
          terminationReason,
          fullyIdle,
          continuationActive: isContinuing,
          delegateFlash: true,
          includeAlertMeta: true,
        },
        { cwd: workspaceDir }
      );

      if (
        stopDecision.decision === "continue" &&
        typeof stopDecision.reason === "string" &&
        stopDecision.reason.trim()
      ) {
        setBoundedMap(continuationActive, sessionId, true, maxTrackedSessions);
        if (ctx?.session && typeof ctx.session.synthetic === "function") {
          try {
            await ctx.session.synthetic({
              sessionID: sessionId,
              text: stopDecision.reason.trim(),
            });
          } catch {
            // Fail open if synthetic continuation fails.
          }
        }
        return;
      }

      emitAlertIfRequested(sessionId, stopDecision.alertEvent);
    }

    try {
      if (ctx?.rpc && typeof ctx.rpc.register === "function") {
        rpcRegistration = await ctx.rpc.register(MakeflowRpc, {});
        if (rpcRegistration) {
          registrations.push(rpcRegistration);
        }
      }

      if (ctx?.session && typeof ctx.session.hook === "function") {
        registrations.push(
          await ctx.session.hook("prompt", async (event) => {
            const sessionId = String(event?.sessionID || "default");
            const messageId = String(event?.messageID || "").trim();
            if (recordSeenPromptId(messageId)) {
              return;
            }
            const parentId = await resolveParentSessionId(sessionId);
            if (parentId) {
              finishedChildSessions.delete(sessionId);
              if (eventStreamActive && !activeChildSessions.has(sessionId)) {
                activeChildSessions.set(sessionId, {
                  parentSessionId: parentId,
                  worker: "",
                  provisional: true,
                });
              }
              transcriptStore.append(sessionId, {
                type: "USER_INPUT",
                source: "SUBAGENT_PROMPT",
                content: extractPromptText(event),
              });
              return;
            }
            continuationActive.delete(sessionId);
            flushPendingAssistantProse(sessionId);
            transcriptStore.append(sessionId, {
              type: "USER_INPUT",
              source: "USER_EXPLICIT",
              content: extractPromptText(event),
            });
          })
        );

        registrations.push(
          await ctx.session.hook("context", async (event) => {
            const sessionId = String(event?.sessionID || "default");
            if (sessionInjected.has(sessionId)) {
              return;
            }
            addBounded(sessionInjected, sessionId, maxTrackedSessions);
            const result = invokePythonHook(
              sessionStartScript,
              { workspacePaths: [workspaceDir] },
              {
                cwd: workspaceDir,
                env: { MAKEFLOW_DISABLE_TERMINAL_TITLE: "1" },
              }
            );
            appendSystemParts(event?.system, extractSystemMessages(result));
            await syncSessionTitle(sessionId);
          })
        );

        registrations.push(
          await ctx.session.hook("title", async (event) => {
            const sessionId = String(event?.sessionID || "").trim();
            if (!sessionId) {
              return;
            }
            const parentId = await resolveParentSessionId(sessionId);
            if (parentId) {
              return;
            }
            const info = computeMakeflowTitle();
            if (info.managed && info.title) {
              event.result = info.title;
              setBoundedMap(lastAppliedTitle, sessionId, info.title, MAX_SESSION_PARENTS);
            }
          })
        );

        registrations.push(
          await ctx.session.hook("compaction", async (event) => {
            const sessionId = String(event?.sessionID || "default");
            const parentId = await resolveParentSessionId(sessionId);
            flushPendingAssistantProse(sessionId);
            const transcriptPath = transcriptStore.append(sessionId, {
              type: "CHECKPOINT",
              status: "DONE",
            });
            const result = invokePythonHook(
              preInvocationScript,
              {
                workspacePaths: [workspaceDir],
                conversationId: sessionId,
                transcriptPath,
                ...(parentId
                  ? { isSubagent: true, parentConversationId: parentId }
                  : {}),
              },
              {
                cwd: workspaceDir,
                env: { MAKEFLOW_DISABLE_TERMINAL_TITLE: "1" },
              }
            );
            appendSystemParts(event?.system, extractSystemMessages(result));
          })
        );
      }

      if (ctx?.tool && typeof ctx.tool.hook === "function") {
        registrations.push(
          await ctx.tool.hook("execute.before", async (event) => {
            const sessionId = String(event?.sessionID || "default");
            const toolName = String(event?.tool || "").trim();
            const args =
              event?.input && typeof event.input === "object" ? event.input : {};
            const parentId = await resolveParentSessionId(sessionId);

            flushPendingAssistantProse(sessionId);
            const transcriptPath = transcriptStore.getPath(sessionId);

            const decision = invokePythonHook(
              preToolScript,
              {
                toolCall: { name: toolName, args },
                workspacePaths: [workspaceDir],
                conversationId: sessionId,
                transcriptPath,
                delegateFlash: true,
                includeAlertMeta: true,
                ...(parentId
                  ? { isSubagent: true, parentConversationId: parentId }
                  : {}),
              },
              { cwd: workspaceDir }
            );

            if (decision.decision === "deny") {
              throw new Error(
                decision.reason || "Blocked by Makeflow PreToolUse guard."
              );
            }

            if (!parentId) {
              emitAlertIfRequested(sessionId, decision.alertEvent);
            }

            if (SUBAGENT_TOOL_NAMES.has(toolName)) {
              const worker = extractPhaseWorker(args);
              const resumedChildId = String(
                args.sessionID || args.sessionId || ""
              ).trim();
              if (resumedChildId) {
                finishedChildSessions.delete(resumedChildId);
              }
              const callKey = event?.id ? String(event.id) : "";
              if (callKey) {
                activeSubagentCalls.set(callKey, { sessionId, worker });
              }
            }

            transcriptStore.append(sessionId, {
              type: "PLANNER_RESPONSE",
              content: "",
              tool_calls: [{ name: toolName, args }],
            });
          })
        );

        registrations.push(
          await ctx.tool.hook("execute.after", async (event) => {
            const sessionId = String(event?.sessionID || "default");
            const toolName = String(event?.tool || "").trim();

            if (QUESTION_TOOL_NAMES.has(toolName)) {
              if (event?.status !== "error") {
                transcriptStore.append(sessionId, {
                  type: "TOOL_RESULT",
                  content: extractToolResultText(event?.result),
                });
              }
              await syncSessionTitle(sessionId);
              return;
            }

            if (
              TITLE_SYNC_TOOL_NAMES.has(toolName) ||
              toolName.startsWith("makeflow_")
            ) {
              await syncSessionTitle(sessionId);
            }

            if (!SUBAGENT_TOOL_NAMES.has(toolName)) {
              return;
            }

            const callKey = event?.id ? String(event.id) : "";
            const trackedCall = callKey ? activeSubagentCalls.get(callKey) : null;
            if (callKey) {
              activeSubagentCalls.delete(callKey);
            }
            const worker = trackedCall?.worker || extractPhaseWorker(event?.input);

            const childSessionId =
              event?.status === "completed"
                ? extractChildSessionId(event?.result)
                : "";
            if (
              childSessionId &&
              childSessionId !== sessionId &&
              eventStreamActive
            ) {
              setBoundedMap(
                sessionParents,
                childSessionId,
                sessionId,
                MAX_SESSION_PARENTS
              );
              if (finishedChildSessions.has(childSessionId)) {
                finishedChildSessions.delete(childSessionId);
                if (worker) {
                  appendSubagentCompleted(sessionId, worker);
                }
                return;
              }
              activeChildSessions.set(childSessionId, {
                parentSessionId: sessionId,
                worker,
                provisional: false,
              });
              return;
            }

            if (worker) {
              appendSubagentCompleted(sessionId, worker);
            }
          })
        );
      }

      if (ctx?.permission && typeof ctx.permission.hook === "function") {
        registrations.push(
          await ctx.permission.hook("evaluate", async (event) => {
            const toolCalls = buildPermissionToolCalls(event);
            if (toolCalls.length === 0) {
              return;
            }
            const sessionId = String(event?.sessionID || "default");
            const parentId = await resolveParentSessionId(sessionId);
            const transcriptPath = transcriptStore.getPath(sessionId);
            let askReason = "";
            let shouldAsk = false;

            for (const toolCall of toolCalls) {
              const decision = invokePythonHook(
                preToolScript,
                {
                  toolCall,
                  workspacePaths: [workspaceDir],
                  conversationId: sessionId,
                  transcriptPath,
                  readOnly: true,
                  ...(parentId
                    ? { isSubagent: true, parentConversationId: parentId }
                    : {}),
                },
                { cwd: workspaceDir }
              );
              const reason =
                typeof decision.reason === "string" ? decision.reason.trim() : "";
              if (decision.decision === "deny") {
                event.effect = "deny";
                if (reason) {
                  event.message = reason;
                }
                return;
              }
              if (decision.decision === "force_ask") {
                shouldAsk = true;
                if (!askReason && reason) {
                  askReason = reason;
                }
              }
            }

            if (shouldAsk) {
              event.effect = "ask";
              if (askReason) {
                event.message = askReason;
              }
            }
          })
        );
      }
    } catch (err) {
      eventAbortController.abort();
      await disposeRegistrations();
      throw err;
    }

    if (hasEventSubscription) {
      eventStreamActive = true;
      void (async () => {
        try {
          const stream = ctx.event.subscribe({
            types: SUBSCRIBED_EVENT_TYPES,
            signal: eventAbortController.signal,
          });
          for await (const event of stream) {
            if (eventAbortController.signal.aborted) {
              break;
            }
            await handleServerEvent(event);
          }
        } catch (err) {
          const isExpectedAbort =
            err?.name === "AbortError" || eventAbortController.signal.aborted;
          const isDisconnect =
            Boolean(err && typeof err === "object" && "code" in err);
          if (!isExpectedAbort && !isDisconnect) {
            console.error("[makeflow] OpenCode event stream error:", err);
          }
        } finally {
          eventStreamActive = false;
          releaseOrphanedChildSessions();
        }
      })();
    }

    return async () => {
      eventAbortController.abort();
      eventStreamActive = false;
      await disposeRegistrations();
    };
  },
};

export default MakeflowPlugin;
