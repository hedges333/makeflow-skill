/* Negative Semgrep fixture demonstrating clean secure C/C++ patterns. */
#include <stdlib.h>
#include <unistd.h>

void safe_c(void *curl) {
  char tmpl[] = "work-XXXXXX";
  int fd = mkstemp(tmpl);
  if (fd >= 0) {
    close(fd);
  }
  (void)EVP_sha256();
  curl_easy_setopt(curl, CURLOPT_SSL_VERIFYPEER, 1L);
}
