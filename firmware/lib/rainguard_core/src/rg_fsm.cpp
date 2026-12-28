#include "rg_fsm.h"

#include <string.h>

namespace rg {

static constexpr float kEndTolerance = 0.5f;

void CoverFsm::go(CoverState to, Reason r, uint32_t now, uint32_t travel_ms) {
  const Transition t = {state_, to, r, now, travel_ms};
  if (q_len_ == kQueue) { q_head_ = (q_head_ + 1) % kQueue; q_len_--; }  // drop the oldest
  q_[(q_head_ + q_len_) % kQueue] = t;
  q_len_++;
  state_ = to;
  entered_ms_ = now;
}

bool CoverFsm::popTransition(Transition& out) {
  if (q_len_ == 0) return false;
  out = q_[q_head_];
  q_head_ = (q_head_ + 1) % kQueue;
  q_len_--;
  return true;
}

void CoverFsm::drive(bool extend, Reason r, uint32_t now) {
  want_extend_ = extend;
  full_travel_ = extend ? pos_ <= kEndTolerance : pos_ >= 100.0f - kEndTolerance;
  go(extend ? CoverState::Extending : CoverState::Retracting, r, now);
}

CmdResult CoverFsm::command(Command c, uint32_t now, bool raining) {
  switch (c) {
    case Command::Extend:
    case Command::Retract: {
      if (state_ == CoverState::Fault) return CmdResult::RejectedFault;
      const bool extend = c == Command::Extend;
      if (!extend && raining) return CmdResult::RejectedRain;
      mode_ = Mode::Manual;
      manual_ms_ = now;
      want_extend_ = extend;
      return CmdResult::Ok;
    }
    case Command::Auto:
      mode_ = Mode::Auto;
      return CmdResult::Ok;
    case Command::Reset:
      mode_ = Mode::Auto;
      retries_ = 0;
      if (state_ == CoverState::Fault) drive(true, Reason::Reset, now);  // re-home to the safe end
      return CmdResult::Ok;
    default:
      return CmdResult::Invalid;
  }
}

int CoverFsm::tick(uint32_t now, float pos, bool raining) {
  pos_ = pos;
  if (!booted_) {
    booted_ = true;
    entered_ms_ = now;
    // After a reset, resume from the reported position; a half-way cover finishes its travel.
    if (pos >= 100.0f - kEndTolerance) { state_ = CoverState::Extended; want_extend_ = true; }
    else if (pos > kEndTolerance) drive(raining, Reason::Boot, now);
  }

  if (mode_ == Mode::Manual) {
    // Rain always wins over a cover left open by hand; old manual requests expire.
    const bool rain_started = raining && !last_rain_;
    if ((rain_started && !want_extend_) || now - manual_ms_ >= cfg_.manual_timeout_ms)
      mode_ = Mode::Auto;
  }
  last_rain_ = raining;
  const bool target = mode_ == Mode::Auto ? raining : want_extend_;
  const Reason why = mode_ == Mode::Manual ? Reason::Manual : (raining ? Reason::Rain : Reason::Dry);

  switch (state_) {
    case CoverState::Retracted:
      if (target) drive(true, why, now);
      break;
    case CoverState::Extended:
      if (!target) drive(false, why, now);
      break;
    case CoverState::Extending:
    case CoverState::Retracting: {
      const bool extending = state_ == CoverState::Extending;
      const bool arrived = extending ? pos >= 100.0f - kEndTolerance : pos <= kEndTolerance;
      if (arrived) {
        retries_ = 0;
        go(extending ? CoverState::Extended : CoverState::Retracted, Reason::EndStop, now,
           full_travel_ ? now - entered_ms_ : 0);
      } else if (target != extending) {
        drive(target, why, now);  // reverse mid-travel, e.g. rain returns while opening
      } else if (now - entered_ms_ >= cfg_.travel_timeout_ms) {
        go(CoverState::Fault, Reason::Jam, now);
      }
      break;
    }
    case CoverState::Fault:
      if (retries_ < cfg_.max_retries && now - entered_ms_ >= cfg_.retry_pause_ms) {
        retries_++;
        drive(target, Reason::Retry, now);
      }
      break;  // retries used up: stay latched until an operator sends RESET
  }
  if (state_ == CoverState::Extending) return 1;
  if (state_ == CoverState::Retracting) return -1;
  return 0;
}

const char* toString(CoverState s) {
  static const char* n[] = {"RETRACTED", "EXTENDING", "EXTENDED", "RETRACTING", "FAULT"};
  return n[(int)s];
}
const char* toString(Mode m) { return m == Mode::Auto ? "AUTO" : "MANUAL"; }
const char* toString(Reason r) {
  static const char* n[] = {"BOOT", "RAIN", "DRY", "MANUAL", "END_STOP", "JAM", "RETRY", "RESET"};
  return n[(int)r];
}
const char* toString(CmdResult r) {
  static const char* n[] = {"OK", "REJECTED_RAIN", "REJECTED_FAULT", "INVALID"};
  return n[(int)r];
}
Command parseCommand(const char* s) {
  if (!s) return Command::None;
  if (!strcmp(s, "EXTEND")) return Command::Extend;
  if (!strcmp(s, "RETRACT")) return Command::Retract;
  if (!strcmp(s, "AUTO")) return Command::Auto;
  if (!strcmp(s, "RESET")) return Command::Reset;
  return Command::None;
}

}  // namespace rg
