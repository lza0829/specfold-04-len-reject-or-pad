#pragma once
#include "specfold/types.hpp"

#include <string>

namespace specfold {

// 样条长度处置口径（全局唯一，禁止页间各说各话）：
//   pass   —— 长度已是二的整幂次，原样折演（合法样条判定不变）；
//   reject —— 整笔拒收，不产出任何频箱；
//   pad    —— 补齐到下一档二的整幂次后再折演，交付补齐长度的完整频箱序列。
enum class LenMode {
  Pass,
  Reject,
  Pad,
};

struct LenPlan {
  LenMode mode{LenMode::Pass};
  int in_len{0};
  int work_len{0};
  bool legal_input{false};
  std::string detail;
};

// 登记口径：meta 里未写明时，按 policies/len_reject 与 policies/len_pad 的落点决定。
LenMode resolve_len_mode(const std::string& requested, bool reject_meta);
int next_pow2(int n);
LenPlan plan_length(const Signal& sig, LenMode mode);
void apply_zero_pad(Signal& sig, int target_len);

}  // namespace specfold
