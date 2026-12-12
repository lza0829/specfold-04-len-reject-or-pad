#pragma once
#include <cstddef>
#include <string>
#include <vector>

namespace specfold {

struct Complex {
  double re{0.0};
  double im{0.0};
};

using Signal = std::vector<Complex>;

struct CaseMeta {
  int n{0};
  std::string window{"rect"};
  std::string scale{"ones_over_n"};
  std::string mid_event{"none"};
  std::string dual_lock{"a"};
  bool reject_non_pow2{true};
  // 可选的落点口径（reject / pad）；未写明时按 reject_non_pow2 兜底。
  std::string len_policy;
};

struct SpectrumPack {
  std::vector<double> mag;
  std::vector<double> phase;
};

struct SolveReport {
  bool ok{false};
  double max_abs_err{0.0};
  double err_cap{0.0};
  std::string summary;
  std::vector<std::string> lines;

  // 长度口径回执：观测面据此把五路锁定在同一口径上。
  std::string len_policy{"reject"};
  std::string len_disposition{"pass"};
  int input_len{0};
  int work_len{0};
  int bins{0};
  int peak_bin{-1};
  int golden_peak_bin{-1};
  bool delivered{false};
  bool legal_input{false};
  bool padded{false};
};

}  // namespace specfold
