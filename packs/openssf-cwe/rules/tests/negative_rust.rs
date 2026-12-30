// Negative Semgrep fixture demonstrating clean secure Rust patterns.
pub fn safe_rust() {
    let _hasher = Sha256::new();
    let _client = ClientBuilder::new().danger_accept_invalid_certs(false);
    let _dir = tempfile::tempdir();
}
