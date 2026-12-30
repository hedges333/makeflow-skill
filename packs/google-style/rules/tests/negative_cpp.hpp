#ifndef GOOGLE_STYLE_NEGATIVE_CPP_HPP_
#define GOOGLE_STYLE_NEGATIVE_CPP_HPP_

#include <string_view>

namespace google_style_example {

constexpr int kDefaultCount = 0;
constexpr std::string_view kDefaultLabel = "clean";

class Counter {
 public:
  explicit Counter(int initial) : value_(initial) {}
  Counter(const Counter& other) : value_(other.value_) {}

  double AsDouble() const {
    return static_cast<double>(value_);
  }

  std::string_view
  DescribeValue(int code) const {
    return code >= 0 ? kDefaultLabel : std::string_view("negative");
  }

 private:
  int value_;
};

std::string_view
FormatStatus(int code);

}  // namespace google_style_example

#endif  // GOOGLE_STYLE_NEGATIVE_CPP_HPP_
