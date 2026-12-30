<?php
// Positive Semgrep fixture triggering OpenSSF / CWE Top 25 PHP rules.
function vulnerablePhp($db, $ch) {
  shell_exec("ls " . $_GET["dir"]);
  $db->query("SELECT * FROM users WHERE id = " . $_GET["id"]);
  echo $_GET["name"];
  $content = file_get_contents("/srv/data/" . $_GET["file"]);
  $obj = unserialize($_POST["payload"]);
  curl_init($_GET["url"]);
  $hash = md5("secret");
  curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, false);
  return [$content, $obj, $hash];
}
