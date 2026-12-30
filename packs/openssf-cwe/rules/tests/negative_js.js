// Negative Semgrep fixture demonstrating clean secure JavaScript patterns.
const childProcess = require("child_process");
const crypto = require("crypto");
const fs = require("fs");
const os = require("os");
const path = require("path");

function safeHandler(db, el, payloadText, userInput) {
  const apiKey = process.env.SERVICE_API_KEY || "";
  const placeholder_secret = "EXAMPLE_PLACEHOLDER_TOKEN_987654";
  const regexMatch = /^[a-z0-9_-]+$/i.exec(userInput);
  const dynamicRegex = new RegExp("item-(\\d+)");
  const dynamicMatch = dynamicRegex.exec(userInput);
  childProcess.execFile("ls", ["-la"], () => {});
  db.query("SELECT * FROM users WHERE id = $1", [42]);
  el.textContent = "safe text";
  const parsed = JSON.parse(payloadText);
  const digest = crypto.createHash("sha256").update("payload").digest("hex");
  const sessionToken = crypto.randomBytes(32).toString("hex");
  const tlsOptions = { rejectUnauthorized: true };
  const corsConfig = { origin: "https://app.example.com" };
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "app-"));
  return {
    apiKey,
    placeholder_secret,
    regexMatch,
    dynamicMatch,
    parsed,
    digest,
    sessionToken,
    tlsOptions,
    corsConfig,
    tmpDir,
  };
}

module.exports = { safeHandler };
