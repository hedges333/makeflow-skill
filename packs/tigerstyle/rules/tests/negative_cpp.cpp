#include <cassert>
#include <cstdint>

struct StorageRecordGood {
  uint32_t version;
  uint64_t payload_bytes;
};

static uint8_t static_frame_pool[128];

uint32_t process_bounded_good(uint32_t count_max) {
  assert(count_max <= 128U);
  uint32_t done = 0;
  for (uint32_t i = 0; i < count_max; i++) {
    static_frame_pool[i] = static_cast<uint8_t>(i);
    done++;
  }
  assert(done == count_max);
  return done;
}

int32_t branch_good(bool ready, bool synced, uint32_t mode) {
  assert(mode <= 2U);
  if (ready) {
    if (!synced) {
      return -1;
    }
  } else {
    return -2;
  }
  switch (mode) {
    case 1U:
      return 1;
    case 2U:
      return 2;
    default:
      return 0;
  }
}
