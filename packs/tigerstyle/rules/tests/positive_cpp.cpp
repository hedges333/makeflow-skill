#include <cstddef>
#include <cstdint>

struct StorageRecordBad {
  int version;
  size_t payload_bytes;
};

void spin_forever_bad() {
  while (true) {
    break;
  }
}

uint8_t *allocate_bad() {
  uint8_t *buf = new uint8_t[64];
  delete[] buf;
  return nullptr;
}

uint32_t recurse_bad(uint32_t n) {
  if (n == 0) {
    return 0;
  }
  return recurse_bad(n - 1);
}

int32_t branch_bad(bool ready, bool synced, uint32_t mode) {
  if (!(ready || synced)) {
    return -1;
  }
  switch (mode) {
    case 1:
      return 1;
    case 2:
      return 2;
  }
  return 0;
}
