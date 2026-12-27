/* Negative test fixture: uses fixed static storage and triggers zero findings. */
#include <stddef.h>
#include <stdint.h>

#define TELEMETRY_BUFFER_CAPACITY 64U

static uint8_t telemetry_buffer[TELEMETRY_BUFFER_CAPACITY];

int write_telemetry_header(size_t index, uint8_t value) {
  if (index >= TELEMETRY_BUFFER_CAPACITY) {
    return -1;
  }
  telemetry_buffer[index] = value;
  return 0;
}
