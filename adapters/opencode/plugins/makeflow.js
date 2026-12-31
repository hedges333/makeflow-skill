/**
 * Makeflow native OpenCode v2 server plugin bridge (GH-480, GH-921).
 *
 * Exports an OpenCode v2 plugin definition (`{ id: "makeflow", setup(ctx) }`)
 * with zero third-party npm dependencies. Registers domain hooks on `ctx.tool`,
 * `ctx.session`, `ctx.permission`, and `ctx.event.subscribe` to enforce
 * Makeflow's canonical Python guards (`scripts/pre_tool_guard.py`,
 * `scripts/session_start.py`, and `scripts/pre_invocation.py`).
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

const SUBAGENT_TOOL_NAMES = new Set(["subagent", "task"]);
const QUESTION_TOOL_NAMES = new Set(["question", "ask_question"]);
const EXECUTION_END_EVENTS = new Set([
  "session.execution.succeeded",
  "session.execution.failed",
  "session.execution.interrupted",
]);
const SUBSCRIBED_EVENT_TYPES = [
  "session.text.ended",
  "session.message.content.updated",
  "session.execution.succeeded",
  "session.execution.failed",
  "session.execution.interrupted",
];
const MAX_SEEN_PROMPT_IDS = 512;
const MAX_FINISHED_SESSIONS = 512;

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
 * When metadata omits `command` or `filePath`/`path`, emits one tool call per
 * non-empty string in `event.resources` so multi-resource checks evaluate every item.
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
 * Extracts assistant text parts from an OpenCode v2 `session.message.content.updated` array.
 *
 * @param {unknown} content Array of V2 assistant message content parts.
 * @returns {string} Joined non-empty text content.
 */
function extractAssistantContentText(content) {
  if (!Array.isArray(content)) {
    return "";
  }
  const texts = content
    .filter((part) => part && part.type === "text" && typeof part.text === "string")
    .map((part) => part.text.trim())
    .filter(Boolean);
  return texts.join("\n");
}

/**
 * OpenCode v2 plugin definition wiring Makeflow guards, session start, and compaction reload.
 *
 * @type {{ id: string, setup: (ctx?: object) => Promise<() => Promise<void>> }}
 */
export const MakeflowPlugin = {
  id: "makeflow",

  /**
   * Registers Makeflow lifecycle hooks and event subscriptions on an OpenCode v2 context.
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
    const sessionStartScript = path.join(makeflowRoot, "scripts", "session_start.py");
    const preInvocationScript = path.join(makeflowRoot, "scripts", "pre_invocation.py");

    const transcriptStore = createTranscriptStore();
    const sessionInjected = new Set();
    const seenPromptIds = new Set();
    const finishedChildSessions = new Set();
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

    function addBounded(setObj, value, maxSize) {
      if (!value) {
        return;
      }
      setObj.add(value);
      if (setObj.size > maxSize) {
        const oldest = setObj.values().next().value;
        setObj.delete(oldest);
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
      transcriptStore.append(sessionId, {
        type: "SYSTEM_MESSAGE",
        content: `Subagent ${worker} completed.`,
      });
    }

    function releaseOrphanedChildSessions() {
      for (const [childId, tracked] of activeChildSessions.entries()) {
        activeChildSessions.delete(childId);
        appendSubagentCompleted(tracked.parentSessionId, tracked.worker);
      }
    }

    async function disposeRegistrations() {
      while (registrations.length > 0) {
        const reg = registrations.pop();
        if (reg && typeof reg.dispose === "function") {
          await reg.dispose();
        }
      }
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

    function handleServerEvent(event) {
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
      if (event.type === "session.message.content.updated") {
        const sessionId = String(data.sessionID || "").trim();
        const messageId = String(data.messageID || "").trim();
        const role = String(data.role || "").trim().toLowerCase();
        if ((role && role !== "assistant") || (messageId && seenPromptIds.has(messageId))) {
          return;
        }
        const text = extractAssistantContentText(data.content);
        if (sessionId && text) {
          pendingAssistantParts.delete(sessionId);
          pendingAssistantText.set(sessionId, text);
        }
        return;
      }
      if (EXECUTION_END_EVENTS.has(event.type)) {
        const childSessionId = String(data.sessionID || "").trim();
        if (!childSessionId) {
          return;
        }
        const tracked = activeChildSessions.get(childSessionId);
        if (tracked) {
          activeChildSessions.delete(childSessionId);
          appendSubagentCompleted(tracked.parentSessionId, tracked.worker);
          return;
        }
        addBounded(finishedChildSessions, childSessionId, MAX_FINISHED_SESSIONS);
      }
    }

    try {
      if (ctx?.session && typeof ctx.session.hook === "function") {
        registrations.push(
          await ctx.session.hook("prompt", async (event) => {
            const sessionId = String(event?.sessionID || "default");
            const messageId = String(event?.messageID || "").trim();
            if (recordSeenPromptId(messageId)) {
              return;
            }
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
            sessionInjected.add(sessionId);
            const result = invokePythonHook(
              sessionStartScript,
              { workspacePaths: [workspaceDir] },
              { cwd: workspaceDir }
            );
            appendSystemParts(event?.system, extractSystemMessages(result));
          })
        );

        registrations.push(
          await ctx.session.hook("compaction", async (event) => {
            const sessionId = String(event?.sessionID || "default");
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
              throw new Error(
                decision.reason || "Blocked by Makeflow PreToolUse guard."
              );
            }

            if (SUBAGENT_TOOL_NAMES.has(toolName)) {
              const worker = extractPhaseWorker(args);
              const callKey = event?.id ? String(event.id) : "";
              if (worker && callKey) {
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
              if (event?.status === "error") {
                return;
              }
              transcriptStore.append(sessionId, {
                type: "TOOL_RESULT",
                content: extractToolResultText(event?.result),
              });
              return;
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
            if (!worker) {
              return;
            }

            const childSessionId =
              event?.status === "completed"
                ? extractChildSessionId(event?.result)
                : "";
            if (
              childSessionId &&
              childSessionId !== sessionId &&
              eventStreamActive
            ) {
              if (finishedChildSessions.has(childSessionId)) {
                finishedChildSessions.delete(childSessionId);
                appendSubagentCompleted(sessionId, worker);
                return;
              }
              activeChildSessions.set(childSessionId, {
                parentSessionId: sessionId,
                worker,
              });
              return;
            }

            appendSubagentCompleted(sessionId, worker);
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
            handleServerEvent(event);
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
