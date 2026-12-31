/**
 * Shared OpenCode v2 RPC contract between Makeflow's server and TUI plugins (GH-925).
 *
 * Uses `@opencode/plugin/rpc` (`Rpc.define`) inside OpenCode v2 runtimes and falls
 * back to returning the plain contract specification in standalone Node.js tests.
 */

const MAKEFLOW_RPC_SPEC = {
  id: "makeflow",
  methods: {},
  events: {
    alert: {
      schema: {
        type: "object",
        properties: {
          sessionID: { type: "string" },
          flash: { type: "boolean" },
          pulses: { type: "number" },
          durationMs: { type: "number" },
          gapMs: { type: "number" },
          hook: { type: "string" },
          ticketId: { type: "string" },
        },
        required: ["sessionID", "flash"],
        additionalProperties: false,
      },
    },
  },
};

let defineRpc = (spec) => spec;
try {
  const mod = await import("@opencode/plugin/rpc");
  if (mod?.Rpc && typeof mod.Rpc.define === "function") {
    defineRpc = (spec) => mod.Rpc.define(spec);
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
 * Typed Makeflow RPC contract carrying per-session alert events from server to TUI.
 */
export const MakeflowRpc = defineRpc(MAKEFLOW_RPC_SPEC);

export default MakeflowRpc;
