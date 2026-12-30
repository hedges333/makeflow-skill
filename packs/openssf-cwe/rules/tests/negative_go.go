// Negative Semgrep fixture demonstrating clean secure Go patterns.
package fixtures

import (
	"crypto/sha256"
	"crypto/tls"
	"database/sql"
	"net/http"
	"os"
	"os/exec"
)

func SafeGoHandler(w http.ResponseWriter, db *sql.DB, user string) {
	_ = exec.Command("git", "--version").Run()
	_, _ = db.Query("SELECT * FROM users WHERE name = $1", user)
	_ = sha256.New()
	_ = &tls.Config{MinVersion: tls.VersionTLS13}
	w.Header().Set("Access-Control-Allow-Origin", "https://app.example.com")
	f, err := os.CreateTemp("", "report-*.txt")
	if err == nil {
		_ = f.Close()
	}
}
