// Positive Semgrep fixture triggering OpenSSF / CWE Top 25 Rust rules.
pub fn vulnerable_rust() {
    let _hasher = Md5::new();
    let _client = ClientBuilder::new().danger_accept_invalid_certs(true);
    let _ = std::fs::write("/tmp/rust_export.txt", b"data");
}
