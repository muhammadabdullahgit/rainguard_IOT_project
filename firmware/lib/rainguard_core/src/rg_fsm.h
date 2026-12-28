#pragma once
#include <stdint.h>

namespace rg {

// RETRACTED: sky open, area exposed. EXTENDED: cover closed over the area.
enum class CoverState : uint8_t { Retracted = 0, Extending, Extended, Retracting, Fault };
enum class Mode : uint8_t { Auto = 0, Manual };
enum class Command : uint8_t { None = 0, Extend, Retract, Auto, Reset };
enum class CmdResult : uint8_t { Ok = 0, RejectedRain, RejectedFault, Invalid };
enum class Reason : uint8_t { Boot = 0, Rain, Dry, Manual, EndStop, Jam, Retry, Reset };

struct FsmConfig {
  uint32_t travel_timeout_ms = 8000;    // nominal full travel is 4 s
  uint32_t retry_pause_ms = 5000;
  uint8_t max_retries = 2;
  uint32_t manual_timeout_ms = 900000;  // forgotten manual mode returns to AUTO
};

struct Transition {
  CoverState from, to;
  Reason reason;
  uint32_t t_ms;
  uint32_t travel_ms;  // set when an end stop is reached, else 0
};

class CoverFsm {
 public:
  explicit CoverFsm(const FsmConfig& cfg = FsmConfig()) : cfg_(cfg) {}

  // Call periodically (100 ms). pos_pct: 0 = retracted, 100 = extended.
  // Returns the motor direction: +1 extend, -1 retract, 0 stop.
  int tick(uint32_t now, float pos_pct, bool raining);
  CmdResult command(Command c, uint32_t now, bool raining);

  CoverState state() const { return state_; }
  Mode mode() const { return mode_; }
  uint8_t retries() const { return retries_; }
  bool popTransition(Transition& out);

 private:
  void go(CoverState to, Reason r, uint32_t now, uint32_t travel_ms = 0);
  void drive(bool extend, Reason r, uint32_t now);

  FsmConfig cfg_;
  CoverState state_ = CoverState::Retracted;
  Mode mode_ = Mode::Auto;
  bool booted_ = false, want_extend_ = false, full_travel_ = false, last_rain_ = false;
  uint8_t retries_ = 0;
  uint32_t entered_ms_ = 0, manual_ms_ = 0;
  float pos_ = 0;
  static constexpr int kQueue = 8;
  Transition q_[kQueue] = {};
  int q_head_ = 0, q_len_ = 0;
};

const char* toString(CoverState s);
const char* toString(Mode m);
const char* toString(Reason r);
const char* toString(CmdResult r);
Command parseCommand(const char* s);

}  // namespace rg
