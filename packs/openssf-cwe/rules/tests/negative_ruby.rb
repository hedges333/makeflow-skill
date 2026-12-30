# Negative Semgrep fixture demonstrating clean secure Ruby patterns.
require "digest"
require "json"
require "openssl"

def safe_ruby(user_model, http, name, payload)
  system("git", "--version")
  user_model.where(name: name)
  JSON.parse(payload)
  Digest::SHA256.hexdigest("payload")
  http.verify_mode = OpenSSL::SSL::VERIFY_PEER
end
