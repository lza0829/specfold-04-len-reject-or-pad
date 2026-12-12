#include "specfold/len_gate.hpp"

#include <stdexcept>

namespace specfold {

namespace {
bool is_pow2(int n) { return n > 0 && (n & (n - 1)) == 0; }
}  // namespace

int next_pow2(int n) {
  if (n <= 1) return 1;
  int p = 1;
  while (p < n) p <<= 1;
  return p;
}

LenMode resolve_len_mode(const std::string& requested, bool reject_meta) {
  if (requested == "reject") return LenMode::Reject;
  if (requested == "pad") return LenMode::Pad;
  if (requested == "pass") return LenMode::Pass;
  if (!requested.empty()) throw std::runtime_error("unknown len mode: " + requested);
  return reject_meta ? LenMode::Reject : LenMode::Pad;
}

LenPlan plan_length(const Signal& sig, LenMode mode) {
  LenPlan plan;
  plan.in_len = static_cast<int>(sig.size());
  plan.legal_input = is_pow2(plan.in_len);
  plan.work_len = plan.in_len;
  if (plan.legal_input) {
    plan.mode = LenMode::Pass;
    plan.detail = "长度合法，原样折演";
    return plan;
  }
  plan.mode = mode;
  if (mode == LenMode::Reject) {
    plan.detail = "长度不是二的幂，整笔拒收";
    return plan;
  }
  if (mode == LenMode::Pad) {
    plan.work_len = next_pow2(plan.in_len);
    plan.detail = "长度不是二的幂，补齐至 " + std::to_string(plan.work_len) + " 后再折演";
    return plan;
  }
  plan.detail = "长度合法，原样折演";
  return plan;
}

void apply_zero_pad(Signal& sig, int target_len) {
  if (target_len < static_cast<int>(sig.size())) {
    throw std::runtime_error("pad target shorter than signal");
  }
  sig.resize(static_cast<size_t>(target_len), Complex{0.0, 0.0});
}

}  // namespace specfold
