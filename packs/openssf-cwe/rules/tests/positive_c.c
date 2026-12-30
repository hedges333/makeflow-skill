/* Positive Semgrep fixture triggering OpenSSF / CWE Top 25 C/C++ rules. */
#include <stdio.h>
#include <stdlib.h>

void vulnerable_c(const char *cmd, void *curl, void *ctx) {
  char buf[64];
  system(cmd);
  (void)EVP_md5();
  curl_easy_setopt(curl, CURLOPT_SSL_VERIFYPEER, 0L);
  SSL_CTX_set_verify(ctx, SSL_VERIFY_NONE, NULL);
  tmpnam(buf);
}
