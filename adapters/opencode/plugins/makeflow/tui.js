/**
 * Makeflow OpenCode v2 TUI plugin for per-window DECSCNM terminal flashes (GH-925).
 *
 * Subscribes to typed `MakeflowRpc` `"alert"` events from the Makeflow server
 * plugin, verifies that the alerted `sessionID` belongs to this TUI window's
 * active route or open tabs, and writes a signal-safe three-pulse reverse-video
 * (`\x1b[?5h` / `\x1b[?5l`) flash directly to this TUI process's controlling TTY.
 */

import fs from "node:fs";
import tty from "node:tty";

import { MakeflowRpc } from "./rpc.js";

export const FLASH_REVERSE_ON = "\x1b[?5h";
export const FLASH_REVERSE_OFF = "\x1b[?5l";
export const DEFAULT_FLASH_PULSES = 3;
export const DEFAULT_FLASH_DURATION_MS = 250;
export const DEFAULT_FLASH_GAP_MS = 150;

const TRUTHY_ENV_VALUES = new Set(["1", "true", "yes", "on"]);

let defineTuiPlugin = (spec) => spec;
try {
  const mod = await import("@opencode/plugin/tui");
  if (mod?.Plugin && typeof mod.Plugin.define === "function") {
    defineTuiPlugin = (spec) => mod.Plugin.define(spec);
  }
} catch (err) {
  const code = err && typeof err === "object" ? err.code : "";
  if (
    code !== "ERR_MODULE_NOT_FOUND" &&
    code !== "MODULE_NOT_FOUND" &&
    !(err instanceof Error && /Cannot find (package|module)/i.test(err.message))
  ) {
    throw err;
  }
}

/**
 * Checks whether Makeflow terminal flashes are disabled via environment flags.
 *
 * @param {object} [env] Environment variable map (defaults to `process.env`).
 * @returns {boolean} True when alerts or terminal title/flash controls are disabled.
 */
function isFlashDisabledByEnv(env = process.env) {
  if (!env || typeof env !== "object") {
    return false;
  }
  for (const key of ["MAKEFLOW_DISABLE_ALERTS", "MAKEFLOW_DISABLE_TERMINAL_TITLE"]) {
    const raw = String(env[key] || "").trim().toLowerCase();
    if (TRUTHY_ENV_VALUES.has(raw)) {
      return true;
    }
  }
  return false;
}

/**
 * Clamps a numeric parameter into an explicit inclusive sanity envelope (SCAR-ARCH-0024).
 *
 * @param {unknown} raw Candidate numeric value.
 * @param {number} fallback Default value when `raw` is not finite.
 * @param {number} min Minimum inclusive bound.
 * @param {number} max Maximum inclusive bound.
 * @returns {number} Bounded numeric value.
 */
function clampNumber(raw, fallback, min, max) {
  const num = typeof raw === "number" ? raw : Number(raw);
  if (!Number.isFinite(num)) {
    return fallback;
  }
  return Math.max(min, Math.min(max, num));
}

/**
 * Resolves the root session identifier for `sessionId` when the TUI cache exposes it.
 *
 * @param {object} context OpenCode v2 TUI plugin context.
 * @param {string} sessionId Candidate session identifier.
 * @returns {string} Root session identifier, or `sessionId` when unavailable.
 */
function resolveRootSessionId(context, sessionId) {
  const sid = String(sessionId || "").trim();
  if (!sid) {
    return "";
  }
  const rootFn = context?.data?.session?.root;
  if (typeof rootFn === "function") {
    try {
      const root = rootFn(sid);
      if (typeof root === "string" && root.trim()) {
        return root.trim();
      }
    } catch {
      // Fall back to the direct session identifier.
    }
  }
  return sid;
}

/**
 * Determines whether `targetSessionId` is hosted in this OpenCode TUI window.
 *
 * Checks the active router session and all open tabs (including child-to-root
 * session matching) so multi-window OpenCode setups flash only the owning window.
 *
 * @param {object} context OpenCode v2 TUI plugin context.
 * @param {string} targetSessionId Alerted OpenCode session identifier.
 * @returns {boolean} True when this TUI window hosts the alerted session.
 */
export function isSessionHostedInTui(context, targetSessionId) {
  const target = String(targetSessionId || "").trim();
  if (!target || !context || typeof context !== "object") {
    return false;
  }
  const targetRoot = resolveRootSessionId(context, target);

  function matches(candidate) {
    const cid = String(candidate || "").trim();
    if (!cid) {
      return false;
    }
    if (cid === target || cid === targetRoot) {
      return true;
    }
    const candidateRoot = resolveRootSessionId(context, cid);
    return candidateRoot === target || candidateRoot === targetRoot;
  }

  try {
    const route = context?.ui?.router?.current?.();
    if (route && route.type === "session" && matches(route.sessionID)) {
      return true;
    }
  } catch {
    // Continue to tab inspection if router state is unavailable.
  }

  try {
    const tabsApi = context?.ui?.tabs;
    const tabsEnabled =
      typeof tabsApi?.enabled === "function" ? Boolean(tabsApi.enabled()) : false;
    if (tabsEnabled && typeof tabsApi?.list === "function") {
      const tabs = tabsApi.list();
      if (Array.isArray(tabs)) {
        for (const tab of tabs) {
          const tabId =
            typeof tab === "string"
              ? tab
              : tab && typeof tab === "object"
                ? tab.sessionID || tab.id || ""
                : "";
          if (matches(tabId)) {
            return true;
          }
        }
      }
    }
  } catch {
    // Fail closed to avoid flashing an unrelated window.
  }

  return false;
}

/**
 * Sleeps for `ms` milliseconds while honoring an optional `AbortSignal`.
 *
 * Calls `timer.unref()` so pending delays never block graceful exit (SCAR-LANG-JAVASCRIPT-ASYNC-0006).
 *
 * @param {number} ms Sleep duration in milliseconds.
 * @param {AbortSignal} [signal] Optional cancellation signal.
 * @returns {Promise<void>} Resolves when elapsed or aborted.
 */
function abortableSleep(ms, signal) {
  if (signal?.aborted) {
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    const onAbort = () => {
      clearTimeout(timer);
      resolve();
    };
    const timer = setTimeout(() => {
      if (signal) {
        signal.removeEventListener("abort", onAbort);
      }
      resolve();
    }, ms);
    if (typeof timer.unref === "function") {
      timer.unref();
    }
    if (signal) {
      signal.addEventListener("abort", onAbort, { once: true });
    }
  });
}

/**
 * Opens the TUI process's controlling POSIX TTY for direct escape-sequence writes.
 *
 * @returns {{ write: (seq: string) => boolean, close: () => void } | null} TTY handle or `null`.
 */
function openControllingTty() {
  if (process.platform === "win32") {
    return null;
  }
  const flags =
    fs.constants.O_WRONLY |
    (fs.constants.O_NOCTTY || 0) |
    (fs.constants.O_NONBLOCK || 0);
  let fd = -1;
  try {
    fd = fs.openSync("/dev/tty", flags);
    if (!tty.isatty(fd)) {
      fs.closeSync(fd);
      return null;
    }
  } catch {
    if (fd >= 0) {
      try {
        fs.closeSync(fd);
      } catch {
        // Ignore close failure on fallback.
      }
    }
    return null;
  }

  return {
    write(seq) {
      try {
        fs.writeSync(fd, seq, undefined, "utf8");
        return true;
      } catch {
        return false;
      }
    },
    close() {
      try {
        fs.closeSync(fd);
      } catch {
        // Ignore close failure during teardown.
      }
    },
  };
}

/**
 * Emits a bounded, signal-safe multi-pulse DEC reverse-video flash (`DECSCNM`).
 *
 * Always writes `\x1b[?5l` inside a `finally` block whenever reverse video is
 * active so aborts, errors, or signals never leave the terminal inverted (SCAR-SYS-0007).
 *
 * @param {object} [options] Flash timing and I/O overrides.
 * @param {number} [options.pulses] Number of reverse-video pulses (clamped 1..5).
 * @param {number} [options.durationMs] Pulse on duration in ms (clamped 10..2000).
 * @param {number} [options.gapMs] Inter-pulse gap in ms (clamped 10..2000).
 * @param {AbortSignal} [options.signal] Optional abort signal cancelling remaining pulses.
 * @param {object} [options.env] Optional environment override.
 * @param {(seq: string) => boolean} [options.writer] Optional injected TTY writer for tests.
 * @param {(ms: number, signal?: AbortSignal) => Promise<void>} [options.sleep] Optional sleep override.
 * @returns {Promise<boolean>} True when at least one pulse was emitted.
 */
export async function flashControllingTerminal(options = {}) {
  const env = options.env || process.env;
  if (isFlashDisabledByEnv(env)) {
    return false;
  }

  const pulses = Math.trunc(clampNumber(options.pulses, DEFAULT_FLASH_PULSES, 1, 5));
  const durationMs = clampNumber(
    options.durationMs,
    DEFAULT_FLASH_DURATION_MS,
    10,
    2000
  );
  const gapMs = clampNumber(options.gapMs, DEFAULT_FLASH_GAP_MS, 10, 2000);
  const signal = options.signal;
  const sleeper = typeof options.sleep === "function" ? options.sleep : abortableSleep;

  let ownedHandle = null;
  let writer = typeof options.writer === "function" ? options.writer : null;
  if (!writer) {
    ownedHandle = openControllingTty();
    if (!ownedHandle) {
      return false;
    }
    writer = ownedHandle.write;
  }

  let inverted = false;
  let emittedAny = false;
  const restoreNormalVideoSync = () => {
    if (!inverted) {
      return;
    }
    inverted = false;
    try {
      writer(FLASH_REVERSE_OFF);
    } catch {
      // Ignore write failures during final video restoration.
    }
  };

  if (signal) {
    signal.addEventListener("abort", restoreNormalVideoSync, { once: true });
  }
  process.on("exit", restoreNormalVideoSync);

  try {
    for (let idx = 0; idx < pulses; idx += 1) {
      if (signal?.aborted) {
        break;
      }
      if (!writer(FLASH_REVERSE_ON)) {
        break;
      }
      inverted = true;
      emittedAny = true;
      await sleeper(durationMs, signal);
      restoreNormalVideoSync();
      if (signal?.aborted) {
        break;
      }
      if (idx + 1 < pulses) {
        await sleeper(gapMs, signal);
      }
    }
    return emittedAny;
  } finally {
    if (signal) {
      signal.removeEventListener("abort", restoreNormalVideoSync);
    }
    process.off("exit", restoreNormalVideoSync);
    restoreNormalVideoSync();
    if (ownedHandle) {
      ownedHandle.close();
    }
  }
}

/**
 * OpenCode v2 TUI plugin definition subscribing to Makeflow server RPC alerts.
 */
export const MakeflowTuiPlugin = defineTuiPlugin({
  id: "makeflow.tui",

  /**
   * Registers the Makeflow RPC alert subscriber and signal-safe flash teardown.
   *
   * @param {object} [context] OpenCode v2 TUI plugin context (`@opencode/plugin/tui`).
   * @returns {Promise<() => Promise<void>>} Async cleanup callback detaching listeners.
   */
  async setup(context = {}) {
    const rpcFactory = context?.client?.rpc;
    if (typeof rpcFactory !== "function") {
      return async () => {};
    }

    const makeflowClient = rpcFactory(MakeflowRpc);
    const onEvent = makeflowClient?.events?.on;
    if (typeof onEvent !== "function") {
      return async () => {};
    }

    const testWriter =
      typeof context?.options?._flashWriter === "function"
        ? context.options._flashWriter
        : undefined;
    const testSleep =
      typeof context?.options?._flashSleep === "function"
        ? context.options._flashSleep
        : undefined;
    const testEnv =
      context?.options?._flashEnv && typeof context.options._flashEnv === "object"
        ? context.options._flashEnv
        : undefined;
    const reRaiseSignal =
      typeof context?.options?._reRaiseSignal === "function"
        ? context.options._reRaiseSignal
        : (sig) => {
            try {
              process.kill(process.pid, sig);
            } catch {
              process.exitCode = sig === "SIGINT" ? 130 : 143;
            }
          };

    let activeAbort = null;
    let disposed = false;

    const cancelActiveFlash = () => {
      if (activeAbort) {
        activeAbort.abort();
        activeAbort = null;
      }
    };

    const signalHandlers = new Map();
    for (const sig of ["SIGTERM", "SIGINT"]) {
      const handler = () => {
        cancelActiveFlash();
        if (process.listenerCount(sig) <= 1) {
          process.off(sig, handler);
          reRaiseSignal(sig);
        }
      };
      signalHandlers.set(sig, handler);
      process.on(sig, handler);
    }

    const unsubscribe = onEvent("alert", (event) => {
      if (disposed || !event || typeof event !== "object") {
        return;
      }
      const data = event.data && typeof event.data === "object" ? event.data : event;
      if (data.flash !== true) {
        return;
      }
      if (!isSessionHostedInTui(context, data.sessionID)) {
        return;
      }
      cancelActiveFlash();
      const controller = new AbortController();
      activeAbort = controller;
      void flashControllingTerminal({
        pulses: data.pulses,
        durationMs: data.durationMs,
        gapMs: data.gapMs,
        signal: controller.signal,
        env: testEnv,
        writer: testWriter,
        sleep: testSleep,
      })
        .catch(() => {})
        .finally(() => {
          if (activeAbort === controller) {
            activeAbort = null;
          }
        });
    });

    return async () => {
      disposed = true;
      cancelActiveFlash();
      for (const [sig, handler] of signalHandlers.entries()) {
        process.off(sig, handler);
      }
      signalHandlers.clear();
      if (typeof unsubscribe === "function") {
        unsubscribe();
      }
    };
  },
});

export default MakeflowTuiPlugin;
