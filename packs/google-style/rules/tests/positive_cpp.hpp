#ifndef GOOGLE_STYLE_POSITIVE_CPP_HPP_
#define GOOGLE_STYLE_POSITIVE_CPP_HPP_

#include <string>

using namespace std;

static std::string kGlobalLabel = "mutable";

class Counter {
 public:
  Counter(int initial) : value_(initial) {}

  double AsDouble() const {
    return (double)value_;
  }

 private:
  int value_;
};

#endif  // GOOGLE_STYLE_POSITIVE_CPP_HPP_
