# Positive Semgrep fixture triggering OpenSSF / CWE Top 25 Ruby rules.
require "digest"
require "net/http"
require "openssl"
require "yaml"

def vulnerable_ruby(params, user_model, http)
  system("ls #{params[:dir]}")
  user_model.where("name = '#{params[:name]}'")
  _html = "<b>#{params[:bio]}</b>".html_safe
  File.read(File.join("/srv/files", params[:file]))
  Marshal.load(params[:blob])
  Net::HTTP.get(URI(params[:webhook]))
  Digest::MD5.hexdigest("payload")
  http.verify_mode = OpenSSL::SSL::VERIFY_NONE
end
