// Positive Semgrep fixture triggering OpenSSF / CWE Top 25 JavaScript rules.
const childProcess = require("child_process");
const crypto = require("crypto");
const fs = require("fs");
const path = require("path");

const api_key = "live_test_key_9f8e7d6c5b4a3210";

function vulnerableHandler(req, res, db, el, serializer, axios) {
  childProcess.exec("ls " + req.query.dir);
  db.query(`SELECT * FROM users WHERE id = ${req.query.id}`);
  el.innerHTML = req.query.bio;
  fs.readFile(path.join("/srv/data", req.params.file), () => {});
  serializer.unserialize(req.body.payload);
  axios.get(req.query.webhook);
  const digest = crypto.createHash("md5").update("payload").digest("hex");
  const sessionToken = Math.random().toString(36);
  const tlsOptions = { rejectUnauthorized: false };
  const corsConfig = { origin: "*" };
  fs.writeFileSync("/tmp/export_cache.txt", digest + sessionToken);
  return { tlsOptions, corsConfig, api_key };
}

module.exports = { vulnerableHandler };
