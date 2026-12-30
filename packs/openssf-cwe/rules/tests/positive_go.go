// Positive Semgrep fixture triggering OpenSSF / CWE Top 25 Go rules.
package fixtures

import (
	"crypto/md5"
	"crypto/tls"
	"database/sql"
	"fmt"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
)

func VulnerableGoHandler(w http.ResponseWriter, r *http.Request, db *sql.DB) {
	user := r.URL.Query().Get("user")
	_ = exec.Command("sh", "-c", "id "+user).Run()
	_, _ = db.Query(fmt.Sprintf("SELECT * FROM users WHERE name = '%s'", user))
	_, _ = os.ReadFile(filepath.Join("/srv/uploads", r.URL.Query().Get("file")))
	_, _ = http.Get(r.URL.Query().Get("url"))
	_ = md5.New()
	_ = &tls.Config{InsecureSkipVerify: true}
	w.Header().Set("Access-Control-Allow-Origin", "*")
	_ = os.WriteFile("/tmp/report.txt", []byte("data"), 0600)
}
