/* Positive test fixture: triggers strict-embedded-c-no-dynamic-heap-alloc. */
#include <stdlib.h>

int allocate_telemetry_packet(size_t count) {
  unsigned char *buf = (unsigned char *)malloc(count);
  if (buf == NULL) {
    return -1;
  }
  buf[0] = 0x5AU;
  free(buf);
  return 0;
}
