#include <assert.h>
#include <stdbool.h>
#include <stdint.h>

#define MAX_POLL_ITERATIONS 64U

struct WireHeaderGood {
  uint32_t count;
  uint64_t length_bytes;
};

static uint8_t static_ring_buffer[256];

uint32_t poll_bounded_good(uint32_t limit_count) {
  assert(limit_count <= MAX_POLL_ITERATIONS);
  uint32_t processed = 0;
  for (uint32_t i = 0; i < limit_count; i++) {
    static_ring_buffer[i] = (uint8_t)i;
    processed++;
  }
  assert(processed == limit_count);
  return processed;
}

int32_t check_guard_good(bool is_ready, bool is_valid, uint32_t state) {
  assert(state <= 2U);
  if (is_ready) {
    if (!is_valid) {
      return -1;
    }
  } else {
    return -2;
  }
  switch (state) {
    case 1U:
      return 1;
    case 2U:
      return 2;
    default:
      return 0;
  }
}
