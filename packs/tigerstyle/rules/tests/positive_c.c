#include <stdbool.h>
#include <stddef.h>
#include <stdlib.h>

struct WireHeaderBad {
  int count;
  size_t length_bytes;
};

void poll_forever_bad(void) {
  while (1) {
    break;
  }
}

void *alloc_bad(size_t n_bytes) {
  return malloc(n_bytes);
}

int recurse_bad(int depth) {
  if (depth <= 0) {
    return 0;
  }
  return recurse_bad(depth - 1);
}

int check_guard_bad(bool a, bool b, int state) {
  if (!(a && b)) {
    return -1;
  }
  switch (state) {
    case 1:
      return 1;
    case 2:
      return 2;
  }
  return 0;
}
