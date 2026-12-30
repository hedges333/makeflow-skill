<?php
// Negative Semgrep fixture demonstrating clean secure PHP patterns.
function safePhp($pdo, $ch, $id, $name, $payload) {
  $stmt = $pdo->prepare("SELECT * FROM users WHERE id = :id");
  $stmt->execute(["id" => $id]);
  echo htmlspecialchars($name, ENT_QUOTES, "UTF-8");
  $decoded = json_decode($payload, true);
  $hash = hash("sha256", "payload");
  curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, true);
  return [$stmt, $decoded, $hash];
}
