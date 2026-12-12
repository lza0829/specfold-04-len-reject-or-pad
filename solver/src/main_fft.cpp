#include "specfold/batch_gate.hpp"
#include "specfold/buffer.hpp"
#include "specfold/butterfly.hpp"
#include "specfold/dual_book.hpp"
#include "specfold/err_metric.hpp"
#include "specfold/io_seal.hpp"
#include "specfold/len_gate.hpp"
#include "specfold/mid_event.hpp"
#include "specfold/normalize.hpp"
#include "specfold/spectrum.hpp"
#include "specfold/window.hpp"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

namespace fs = std::filesystem;
using namespace specfold;

static int peak_bin(const std::vector<double>& mag) {
  if (mag.empty()) return -1;
  int best = 0;
  for (size_t i = 1; i < mag.size(); ++i) {
    if (mag[i] > mag[static_cast<size_t>(best)]) best = static_cast<int>(i);
  }
  return best;
}

// 长度台账：每笔样条各记各账，邻槽补齐不得改写对侧登记。
static void write_ledger(const fs::path& out_dir, const SolveReport& rep, int slot_a, int slot_b) {
  fs::create_directories(out_dir);
  std::ofstream out(out_dir / "length_ledger.txt");
  if (!out) return;
  out << "input_len=" << rep.input_len << "\n";
  out << "work_len=" << rep.work_len << "\n";
  out << "policy=" << rep.len_policy << "\n";
  out << "disposition=" << rep.len_disposition << "\n";
  out << "delivered=" << (rep.delivered ? 1 : 0) << "\n";
  out << "bins=" << rep.bins << "\n";
  out << "slot_a_len=" << slot_a << "\n";
  out << "slot_b_len=" << slot_b << "\n";
}

static void purge_outputs(const fs::path& out_dir) {
  std::error_code ec;
  fs::remove(out_dir / "spectrum.csv", ec);
  fs::remove(out_dir / "bins.txt", ec);
}

static std::string read_policy_file(const fs::path& case_dir) {
  // 与观测面共用同一总闸：data/fixtures/len_policy.txt（位于 cases/<case> 之上两级）。
  const fs::path path = case_dir.parent_path().parent_path() / "len_policy.txt";
  std::ifstream in(path);
  if (!in) return "";
  std::string text;
  std::getline(in, text);
  while (!text.empty() && (text.back() == '\r' || text.back() == ' ' || text.back() == '\t')) {
    text.pop_back();
  }
  return text;
}

static SolveReport run_one(const fs::path& case_dir, const fs::path& out_dir, double err_cap,
                           const std::string& cli_mode) {
  CaseMeta meta = load_meta((case_dir / "meta.txt").string());
  Signal sig = load_signal((case_dir / "signal.txt").string());
  if (meta.n > 0 && static_cast<int>(sig.size()) != meta.n) {
    throw std::runtime_error("signal length != meta.n");
  }

  // 先登记两槽原始长度，再谈处置；补齐只作用于本路工作样条。
  const int slot_a_len = static_cast<int>(sig.size());
  int slot_b_len = 0;
  const bool has_slot_b = fs::exists(case_dir / "signal_b.txt");
  if (has_slot_b) {
    slot_b_len = static_cast<int>(load_signal((case_dir / "signal_b.txt").string()).size());
  }

  const std::string env_mode = [] {
    const char* raw = std::getenv("SPECFOLD_LEN_POLICY");
    return raw == nullptr ? std::string() : std::string(raw);
  }();
  const std::string file_mode = read_policy_file(case_dir);
  const std::string policy_text = !cli_mode.empty()       ? cli_mode
                                  : !env_mode.empty()     ? env_mode
                                  : !file_mode.empty()    ? file_mode
                                                          : meta.len_policy;
  const LenMode requested = resolve_len_mode(policy_text, meta.reject_non_pow2);

  if (has_slot_b) {
    Signal b = load_signal((case_dir / "signal_b.txt").string());
    sig = pick_dual_book(sig, b, meta.dual_lock);
  }

  LenPlan plan = plan_length(sig, requested);

  SolveReport rep;
  rep.err_cap = err_cap;
  rep.len_policy = requested == LenMode::Pad ? "pad" : "reject";
  rep.input_len = plan.in_len;
  rep.work_len = plan.work_len;
  rep.legal_input = plan.legal_input;
  rep.padded = (plan.mode == LenMode::Pad);

  // 拒收旁路钩：显式熄灭，清掉任何遗留频箱，不落 spectrum.csv。
  if (plan.mode == LenMode::Reject) {
    purge_outputs(out_dir);
    rep.ok = false;
    rep.delivered = false;
    rep.len_disposition = "reject";
    rep.bins = 0;
    rep.summary = "长度不是二的幂，整笔拒收";
    rep.lines.push_back("长度=" + std::to_string(plan.in_len));
    rep.lines.push_back("处置=整笔拒收，未交频箱");
    write_ledger(out_dir, rep, slot_a_len, slot_b_len);
    return rep;
  }

  // 补齐钩：接上真正的零补齐，工作长度升到下一档二的整幂次。
  if (plan.mode == LenMode::Pad) {
    apply_zero_pad(sig, plan.work_len);
  }

  apply_mid_event(sig, meta.mid_event);
  apply_window(sig, meta.window);
  Signal work = sig;
  radix2_forward(work);
  apply_scale(work, meta.scale);
  SpectrumPack got = to_spectrum(work);

  fs::create_directories(out_dir);
  save_spectrum_csv(got, (out_dir / "spectrum.csv").string());
  save_signal(work, (out_dir / "bins.txt").string());

  SpectrumPack ref = load_spectrum(
      (case_dir / "golden_mag.txt").string(),
      (case_dir / "golden_phase.txt").string());

  // 补齐后黄金对读钩：与补齐长度的黄金频箱整列比对，并核主峰箱号。
  SolveReport cmp = compare_spectrum(got, ref, err_cap);
  rep.ok = cmp.ok;
  rep.max_abs_err = cmp.max_abs_err;
  rep.summary = cmp.summary;
  rep.lines = cmp.lines;
  rep.delivered = true;
  rep.bins = static_cast<int>(got.mag.size());
  rep.peak_bin = peak_bin(got.mag);
  rep.golden_peak_bin = peak_bin(ref.mag);
  rep.len_disposition = plan.mode == LenMode::Pass ? "pass" : "pad";

  if (plan.mode == LenMode::Pad) {
    rep.lines.push_back("输入长度=" + std::to_string(plan.in_len) +
                        "，补齐后长度=" + std::to_string(plan.work_len));
    rep.lines.push_back("主峰箱号=" + std::to_string(rep.peak_bin) +
                        "，黄金主峰箱号=" + std::to_string(rep.golden_peak_bin));
    if (rep.ok && rep.peak_bin != rep.golden_peak_bin) {
      rep.ok = false;
      rep.summary = "补齐后主峰偏离黄金主峰";
    } else if (rep.ok) {
      rep.summary = "已补齐至 " + std::to_string(plan.work_len) + " 拍，频箱整列交付且落帽";
    }
  }

  write_ledger(out_dir, rep, slot_a_len, slot_b_len);
  return rep;
}

static void emit(const SolveReport& rep) {
  std::cout << "OK=" << (rep.ok ? 1 : 0) << "\n";
  std::cout << "MAX_ABS_ERR=" << rep.max_abs_err << "\n";
  std::cout << "ERR_CAP=" << rep.err_cap << "\n";
  std::cout << "SUMMARY=" << rep.summary << "\n";
  std::cout << "LEN_POLICY=" << rep.len_policy << "\n";
  std::cout << "LEN_DISPOSITION=" << rep.len_disposition << "\n";
  std::cout << "LEN_INPUT=" << rep.input_len << "\n";
  std::cout << "LEN_WORK=" << rep.work_len << "\n";
  std::cout << "LEGAL_INPUT=" << (rep.legal_input ? 1 : 0) << "\n";
  std::cout << "PADDED=" << (rep.padded ? 1 : 0) << "\n";
  std::cout << "DELIVERED=" << (rep.delivered ? 1 : 0) << "\n";
  std::cout << "BINS=" << rep.bins << "\n";
  std::cout << "PEAK_BIN=" << rep.peak_bin << "\n";
  std::cout << "GOLDEN_PEAK_BIN=" << rep.golden_peak_bin << "\n";
  for (const auto& line : rep.lines) std::cout << "LINE=" << line << "\n";
}

int main(int argc, char** argv) {
  try {
    if (argc < 3) {
      std::cerr << "usage: fft_solve <case_dir> <out_dir> [err_cap] [len_mode]\n";
      return 2;
    }
    const fs::path case_dir = argv[1];
    const fs::path out_dir = argv[2];
    const double err_cap = argc >= 4 ? std::stod(argv[3]) : 1e-6;
    const std::string len_mode = argc >= 5 ? argv[4] : "";
    SolveReport rep = run_one(case_dir, out_dir, err_cap, len_mode);
    emit(rep);
    return rep.ok ? 0 : 1;
  } catch (const std::exception& e) {
    std::cerr << "error: " << e.what() << "\n";
    return 3;
  }
}
