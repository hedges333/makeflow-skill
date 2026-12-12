/**
 * Makeflow native OpenCode plugin bridge (GH-480).
 *
 * Bridges OpenCode lifecycle hooks (`tool.execute.before`, `tool.execute.after`,
 * `permission.ask`, `chat.message`, `event`, `experimental.chat.system.transform`,
 * and `experimental.session.compacting`) to Makeflow's canonical Python guards
 * (`scripts/pre_tool_guard.py`, `scripts/session_start.py`, and
 * `scripts/pre_invocation.py`) with zero third-party npm dependencies.
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PHASE_WORKERS = new Set([
  "archaeology-worker",
  "tdd-worker",
  "adversarial-critic",
  "triage-worker",
]);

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
    path.resolve(baseDir, "../plugin_data/makeflow/runtime"),
    path.resolve(baseDir, "../../.."),
  ].filter((item) => typeof item === "string" && item.trim().length > 0);

  for (const candidate of candidates) {
    const absPath = path.resolve(candidate);
    if (fs.existsSync(path.join(absPath, "scripts", "pre_tool_guard.py"))) {
      return absPath;
    }
  }
  return path.resolve(candidates[0] || path.resolve(baseDir, "../../.."));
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
 * @returns {object} Transcript store with `getPath` and `append` methods.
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
 * Extracts plain text from an OpenCode chat.message payload.
 *
 * @param {object} output OpenCode `chat.message` output object.
 * @returns {string} Concatenated user text content.
 */
function extractMessageText(output) {
  const parts = Array.isArray(output?.parts) ? output.parts : [];
  const texts = parts
    .filter((part) => part && typeof part.text === "string")
    .map((part) => part.text.trim())
    .filter(Boolean);
  if (texts.length > 0) {
    return texts.join("\n");
  }
  if (typeof output?.message?.content === "string") {
    return output.message.content.trim();
  }
  return "";
}

/**
 * Extracts injected system message strings from Makeflow hook JSON output.
 *
 * Supports both canonical `injectSteps[*].systemMessage.systemMessage`
 * envelopes emitted by `session_start.py` / `pre_invocation.py` and flat
 * `systemMessage` fields.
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
 * Maps an OpenCode `permission.ask` input to a Makeflow `toolCall` object.
 *
 * @param {object} input OpenCode `permission.ask` input object.
 * @returns {object|null} Normalized `{ name, args }` tool call or null.
 */
function buildPermissionToolCall(input) {
  const perm = String(input?.permission || input?.type || "").trim().toLowerCase();
  const metadata = input?.metadata && typeof input.metadata === "object" ? input.metadata : {};
  const patterns = Array.isArray(input?.patterns) ? input.patterns : [];
  const firstPattern = typeof patterns[0] === "string" ? patterns[0] : "";

  if (perm === "bash" || perm === "shell") {
    const command = String(metadata.command || firstPattern || "").trim();
    return command ? { name: "bash", args: { command } } : null;
  }
  if (perm === "write" || perm === "edit" || perm === "patch") {
    const filePath = String(metadata.filePath || metadata.path || firstPattern || "").trim();
    return filePath ? { name: perm, args: { filePath } } : null;
  }
  if (perm === "read") {
    const filePath = String(metadata.filePath || metadata.path || firstPattern || "").trim();
    return filePath ? { name: "read", args: { filePath } } : null;
  }
  return null;
}

/**
 * Resolves a Makeflow phase worker name from OpenCode `task` tool arguments.
 *
 * @param {object} args Tool arguments object.
 * @returns {string} Matched phase worker name, or empty string.
 */
function extractPhaseWorker(args) {
  const candidate = String(
    args?.subagent_type || args?.agent || args?.TypeName || ""
  ).trim();
  return PHASE_WORKERS.has(candidate) ? candidate : "";
}

/**
 * Extracts readable completion text from a `tool.execute.after` output payload.
 *
 * @param {object} output OpenCode `tool.execute.after` output object.
 * @returns {string} Non-empty completion response string.
 */
function extractToolResultText(output) {
  if (typeof output === "string" && output.trim()) {
    return output.trim();
  }
  if (output && typeof output === "object") {
    for (const key of ["output", "result", "content", "title"]) {
      if (typeof output[key] === "string" && output[key].trim()) {
        return output[key].trim();
      }
    }
  }
  return "Question answered.";
}

/**
 * OpenCode plugin entrypoint wiring Makeflow guards, session start, and compaction reload.
 *
 * @param {object} [ctx] OpenCode plugin initialization context.
 * @param {string} [ctx.directory] Active workspace directory path.
 * @param {string} [ctx.worktree] Git worktree root directory path.
 * @returns {Promise<object>} OpenCode plugin hook handlers map.
 */
export const MakeflowPlugin = async (ctx = {}) => {
  const workspaceDir = path.resolve(ctx.directory || ctx.worktree || process.cwd());
  const makeflowRoot = resolveMakeflowRoot();
  const preToolScript = path.join(makeflowRoot, "scripts", "pre_tool_guard.py");
  const sessionStartScript = path.join(makeflowRoot, "scripts", "session_start.py");
  const preInvocationScript = path.join(makeflowRoot, "scripts", "pre_invocation.py");

  const transcriptStore = createTranscriptStore();
  const sessionInjected = new Set();
  const pendingAssistantText = new Map();
  const messageRoles = new Map();
  const activeTaskWorkers = new Map();

  function flushPendingAssistantProse(sessionId) {
    const prose = pendingAssistantText.get(sessionId);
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

  return {
    event: async ({ event }) => {
      if (!event || typeof event !== "object") {
        return;
      }
      if (event.type === "message.updated") {
        const info = event.properties?.info;
        const msgId = String(info?.id || "").trim();
        const role = String(info?.role || "").trim().toLowerCase();
        if (msgId && role) {
          messageRoles.set(msgId, role);
        }
        return;
      }
      if (event.type === "message.part.updated") {
        const part = event.properties?.part;
        const sessionId = String(part?.sessionID || event.properties?.sessionID || "").trim();
        const msgId = String(part?.messageID || "").trim();
        const explicitRole = String(part?.role || "").trim().toLowerCase();
        const resolvedRole = explicitRole || (msgId ? messageRoles.get(msgId) || "" : "");
        if (resolvedRole !== "assistant") {
          return;
        }
        if (sessionId && part?.type === "text" && typeof part.text === "string" && part.text.trim()) {
          pendingAssistantText.set(sessionId, part.text.trim());
        }
      }
    },

    "chat.message": async (input, output) => {
      const sessionId = String(input?.sessionID || "default");
      const msgId = String(output?.message?.id || "").trim();
      const role = String(output?.message?.role || "user").toLowerCase();
      if (msgId && role) {
        messageRoles.set(msgId, role);
      }
      if (role !== "user") {
        return;
      }
      flushPendingAssistantProse(sessionId);
      transcriptStore.append(sessionId, {
        type: "USER_INPUT",
        source: "USER_EXPLICIT",
        content: extractMessageText(output),
      });
    },

    "experimental.chat.system.transform": async (input, output) => {
      const sessionId = String(input?.sessionID || "default");
      if (sessionInjected.has(sessionId)) {
        return;
      }
      sessionInjected.add(sessionId);
      const result = invokePythonHook(
        sessionStartScript,
        { workspacePaths: [workspaceDir] },
        { cwd: workspaceDir }
      );
      if (Array.isArray(output?.system)) {
        for (const msg of extractSystemMessages(result)) {
          output.system.push(msg);
        }
      }
    },

    "experimental.session.compacting": async (input, output) => {
      const sessionId = String(input?.sessionID || "default");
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
        },
        { cwd: workspaceDir }
      );
      if (Array.isArray(output?.context)) {
        for (const msg of extractSystemMessages(result)) {
          output.context.push(msg);
        }
      }
    },

    "tool.execute.before": async (input, output) => {
      const sessionId = String(input?.sessionID || "default");
      const toolName = String(input?.tool || "").trim();
      const args = output?.args && typeof output.args === "object" ? output.args : {};

      flushPendingAssistantProse(sessionId);
      const transcriptPath = transcriptStore.getPath(sessionId);

      const decision = invokePythonHook(
        preToolScript,
        {
          toolCall: { name: toolName, args },
          workspacePaths: [workspaceDir],
          conversationId: sessionId,
          transcriptPath,
        },
        { cwd: workspaceDir }
      );

      if (decision.decision === "deny") {
        throw new Error(decision.reason || "Blocked by Makeflow PreToolUse guard.");
      }

      if (toolName === "task") {
        const worker = extractPhaseWorker(args);
        if (worker && input?.callID) {
          activeTaskWorkers.set(String(input.callID), worker);
        }
      }

      transcriptStore.append(sessionId, {
        type: "PLANNER_RESPONSE",
        content: "",
        tool_calls: [{ name: toolName, args }],
      });
    },

    "tool.execute.after": async (input, output) => {
      const sessionId = String(input?.sessionID || "default");
      const toolName = String(input?.tool || "").trim();
      if (toolName === "question" || toolName === "ask_question") {
        transcriptStore.append(sessionId, {
          type: "TOOL_RESULT",
          content: extractToolResultText(output),
        });
        return;
      }
      if (toolName !== "task") {
        return;
      }
      const callKey = input?.callID ? String(input.callID) : "";
      const worker =
        (callKey && activeTaskWorkers.get(callKey)) ||
        extractPhaseWorker(input?.args || {});
      if (callKey) {
        activeTaskWorkers.delete(callKey);
      }
      if (worker) {
        transcriptStore.append(sessionId, {
          type: "SYSTEM_MESSAGE",
          content: `Subagent ${worker} completed.`,
        });
      }
    },

    "permission.ask": async (input, output) => {
      const toolCall = buildPermissionToolCall(input);
      if (!toolCall) {
        return;
      }
      const sessionId = String(input?.sessionID || "default");
      const transcriptPath = transcriptStore.getPath(sessionId);
      const decision = invokePythonHook(
        preToolScript,
        {
          toolCall,
          workspacePaths: [workspaceDir],
          conversationId: sessionId,
          transcriptPath,
          readOnly: true,
        },
        { cwd: workspaceDir }
      );
      if (decision.decision === "deny") {
        output.status = "deny";
      } else if (decision.decision === "force_ask") {
        output.status = "ask";
      }
    },
  };
};

export default MakeflowPlugin;
