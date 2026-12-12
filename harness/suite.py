# -*- coding: utf-8 -*-
"""谱折观测合取：编译折演、黄金对照、内存安检；只产出可展示字段。

长度口径（非二的整幂次样条）只有两种，且必须全程贯通：
  reject —— 整笔拒收，折演/对读/相位都不交任何频箱；
  pad    —— 补齐到下一档二的整幂次后再折演，频箱整列交付。
口径由 data/fixtures/len_policy.txt（或 policies/len_pad|len_reject 落点、
环境变量 SPECFOLD_LEN_POLICY）实时决定，冷启动不缓存。
"""
from __future__ import annotations

import concurrent.futures
import os
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("SPECFOLD_ROOT", "/app"))
FIX = ROOT / "data" / "fixtures"
RUNS = ROOT / "data" / "runs"
BUILD = ROOT / "build"

# 非法长度测试矩阵：四档配齐，前三条为非法，末条为合法对照。
LEN_MATRIX = [
    ("len_short15", "比整幂略短一拍"),
    ("len_far21", "严重偏离整幂"),
    ("len_odd13", "奇数拍长度"),
    ("len_pow2_16", "合法二的幂次对照"),
]
ILLEGAL_CASES = {"len_short15", "len_far21", "len_odd13"}
NEIGHBOR_CASE = "len_dual_neighbor16"

POLICY_LABEL = {"reject": "整笔拒收", "pad": "补齐再折"}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _err_cap() -> float:
    return float((_read(FIX / "err_cap.txt").strip() or "0.000001"))


def _default_case() -> str:
    return (_read(FIX / "default_case.txt").strip() or "tone16_k3")


def _marker_active(dir_path: Path) -> bool:
    if not dir_path.is_dir():
        return False
    for entry in dir_path.iterdir():
        if entry.name != ".gitkeep":
            return True
    return False


def _marker_text(dir_path: Path) -> str:
    """读取落点目录里的口径字样（文件名或内容含 pad/reject）。"""
    if not dir_path.is_dir():
        return ""
    for entry in dir_path.iterdir():
        if entry.name == ".gitkeep" or not entry.is_file():
            continue
        body = ""
        try:
            body = entry.read_text(encoding="utf-8").strip().lower()
        except OSError:
            body = ""
        for token in (body, entry.name.lower()):
            if "pad" in token:
                return "pad"
            if "reject" in token:
                return "reject"
    return ""


def _len_policy() -> str:
    """当前长度处置口径：reject 或 pad。每次调用实时解析，冷启动结论一致。

    优先级：环境变量 > policies/len_pad|len_reject 落点 > data/fixtures/len_policy.txt
    > solver/policies/len_reject_or_pad。任一开关拨到对面都会整体翻转。
    """
    env = os.environ.get("SPECFOLD_LEN_POLICY", "").strip().lower()
    if env in POLICY_LABEL:
        return env

    pad_on = _marker_active(ROOT / "policies" / "len_pad")
    reject_on = _marker_active(ROOT / "policies" / "len_reject")
    if pad_on and not reject_on:
        return "pad"
    if reject_on and not pad_on:
        return "reject"

    for name in ("len_policy.txt", "len_mode.txt", "len_policy"):
        val = _read(FIX / name).strip().lower()
        if val in POLICY_LABEL:
            return val

    # solver/policies/len_reject_or_pad 也是可拨的落点。
    solver_marker = _marker_text(ROOT / "solver" / "policies" / "len_reject_or_pad")
    if solver_marker:
        return solver_marker
    return "reject"


def set_len_policy(mode: str) -> str:
    """把处置口径总闸拨到 mode（reject / pad），并清掉可能压制它的落点标记。"""
    mode = mode.strip().lower()
    if mode not in POLICY_LABEL:
        raise ValueError(f"未知长度口径: {mode}")
    FIX.mkdir(parents=True, exist_ok=True)
    (FIX / "len_policy.txt").write_text(mode + "\n", encoding="utf-8")
    os.environ["SPECFOLD_LEN_POLICY"] = mode
    other = "len_reject" if mode == "pad" else "len_pad"
    other_dir = ROOT / "policies" / other
    if other_dir.is_dir():
        for entry in other_dir.iterdir():
            if entry.name != ".gitkeep" and entry.is_file():
                try:
                    entry.unlink()
                except OSError:
                    pass
    return mode


def flip_len_policy() -> str:
    """把处置口径拨到对面，返回拨后的口径。"""
    return set_len_policy("reject" if _len_policy() == "pad" else "pad")


def _is_pow2(n: int) -> bool:
    return n > 0 and (n & (n - 1)) == 0


def _next_pow2(n: int) -> int:
    p = 1
    while p < n:
        p <<= 1
    return p


def _disposition_for(n: int, policy: str) -> str:
    if _is_pow2(n):
        return "原样折演"
    if policy == "pad":
        return f"补齐至{_next_pow2(n)}拍再折"
    return "整笔拒收"


def _sample_verdict(name: str, policy: str, r: dict[str, Any]) -> str:
    """单笔样条的处置结论：拒收口径下非法样条亮灭灯，其余按成品是否落帽判过。"""
    illegal = _case_is_illegal(name)
    delivered = bool(r.get("delivered"))
    if illegal and policy == "reject":
        return "灭"
    if illegal and policy == "pad":
        ok = delivered and bool(r.get("ok")) and int(r.get("bins") or 0) == int(r.get("work_len") or 0)
        return "过" if ok else "灭"
    ok = delivered and bool(r.get("ok"))
    return "过" if ok else "灭"


def _ensure_built() -> dict[str, Any]:
    normal = BUILD / "normal" / "fft_solve"
    asan = BUILD / "asan" / "fft_solve"
    if normal.exists() and asan.exists():
        return {"ok": True, "summary": "折演算子已就绪", "lines": [str(normal), str(asan)]}
    proc = subprocess.run(
        ["bash", str(ROOT / "scripts" / "build_solver.sh")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=600,
    )
    lines = [ln for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()][-12:]
    ok = proc.returncode == 0 and normal.exists() and asan.exists()
    return {"ok": ok, "summary": "编译完成" if ok else "编译未通过", "lines": lines or ["无编译输出"]}


def _parse(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ok": None,
        "max_abs_err": None,
        "err_cap": None,
        "summary": "",
        "lines": [],
        "len_policy": "",
        "len_disposition": "",
        "input_len": 0,
        "work_len": 0,
        "legal_input": None,
        "padded": False,
        "delivered": None,
        "bins": 0,
        "peak_bin": -1,
        "golden_peak_bin": -1,
    }
    for ln in text.splitlines():
        if "=" not in ln:
            continue
        key, raw = ln.split("=", 1)
        val = raw.strip()
        if key == "OK":
            out["ok"] = val == "1"
        elif key == "MAX_ABS_ERR":
            try:
                out["max_abs_err"] = float(val)
            except ValueError:
                pass
        elif key == "ERR_CAP":
            try:
                out["err_cap"] = float(val)
            except ValueError:
                pass
        elif key == "SUMMARY":
            out["summary"] = val
        elif key == "LINE":
            out["lines"].append(val)
        elif key == "LEN_POLICY":
            out["len_policy"] = val
        elif key == "LEN_DISPOSITION":
            out["len_disposition"] = val
        elif key in ("LEN_INPUT", "LEN_WORK", "BINS", "PEAK_BIN", "GOLDEN_PEAK_BIN"):
            try:
                target = {
                    "LEN_INPUT": "input_len",
                    "LEN_WORK": "work_len",
                    "BINS": "bins",
                    "PEAK_BIN": "peak_bin",
                    "GOLDEN_PEAK_BIN": "golden_peak_bin",
                }[key]
                out[target] = int(val)
            except ValueError:
                pass
        elif key == "LEGAL_INPUT":
            out["legal_input"] = val == "1"
        elif key == "PADDED":
            out["padded"] = val == "1"
        elif key == "DELIVERED":
            out["delivered"] = val == "1"
    return out


def _purge_outputs(out_dir: Path) -> None:
    for name in ("spectrum.csv", "bins.txt"):
        try:
            (out_dir / name).unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def _run_case(case: str, bin_path: Path | None = None, len_mode: str | None = None) -> dict[str, Any]:
    RUNS.mkdir(parents=True, exist_ok=True)
    build = _ensure_built()
    if not build["ok"]:
        return {"title": "折演取样", "summary": "折演算子未就绪", "lines": build["lines"], "ok": False}
    bin_path = bin_path or (BUILD / "normal" / "fft_solve")
    policy = len_mode or _len_policy()
    case_dir = FIX / "cases" / case
    out_dir = RUNS / case
    cap = _err_cap()
    proc = subprocess.run(
        [str(bin_path), str(case_dir), str(out_dir), str(cap), policy],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    parsed = _parse(proc.stdout)
    delivered = bool(parsed["delivered"]) if parsed["delivered"] is not None else False
    if not delivered:
        # 拒收旁路：任何遗留频箱都不得被下游页面读到。
        _purge_outputs(out_dir)
    lines = list(parsed["lines"])
    if proc.stderr.strip():
        lines.extend([ln for ln in proc.stderr.splitlines() if ln.strip()][-4:])
    ok = parsed["ok"] if parsed["ok"] is not None else proc.returncode == 0
    return {
        "title": "折演取样",
        "summary": parsed["summary"] or ("折演完成" if ok else "折演未过"),
        "lines": lines or [f"样条={case}", f"返回码={proc.returncode}"],
        "ok": bool(ok),
        "max_abs_err": parsed["max_abs_err"],
        "err_cap": parsed["err_cap"] if parsed["err_cap"] is not None else cap,
        "case": case,
        "len_policy": parsed["len_policy"] or policy,
        "len_disposition": parsed["len_disposition"],
        "input_len": parsed["input_len"],
        "work_len": parsed["work_len"],
        "legal_input": parsed["legal_input"],
        "padded": parsed["padded"],
        "delivered": delivered,
        "bins": parsed["bins"],
        "peak_bin": parsed["peak_bin"],
        "golden_peak_bin": parsed["golden_peak_bin"],
        "returncode": proc.returncode,
        "stderr": proc.stderr,
    }


def _case_is_illegal(name: str) -> bool:
    return name in ILLEGAL_CASES


def catalog_view() -> dict[str, Any]:
    names = [ln.strip() for ln in _read(FIX / "catalog.txt").splitlines() if ln.strip()]
    for name, _label in LEN_MATRIX:
        if name not in names:
            names.append(name)
    policy = _len_policy()
    rows = []
    illegal_seen = 0
    for name in names:
        label = _read(FIX / "cases" / name / "label.txt").strip() or name
        meta = _read(FIX / "cases" / name / "meta.txt")
        n = "?"
        for ln in meta.splitlines():
            if ln.startswith("n "):
                n = ln.split()[1]
                break
        try:
            n_int = int(n)
        except ValueError:
            n_int = 0
        if n_int and not _is_pow2(n_int):
            illegal_seen += 1
        rows.append([name, label, n, _disposition_for(n_int, policy) if n_int else "?"])
    return {
        "title": "样条入库",
        "summary": f"已登记 {len(rows)} 条时域样条，默认用 {_default_case()}，长度口径={policy}",
        "lines": [
            f"默认样条={_default_case()}",
            f"误差帽={_err_cap()}",
            f"长度口径={policy}（{POLICY_LABEL[policy]}）",
            f"非二的幂长度登记={illegal_seen} 条",
        ],
        "table": {"headers": ["编号", "说明", "长度", "处置"], "rows": rows},
        "ok": len(rows) > 0 and illegal_seen >= 3,
        "policy": policy,
    }


def run_transform() -> dict[str, Any]:
    case = _default_case()
    policy = _len_policy()
    r = _run_case(case)
    r["title"] = "折演取样"
    delivered = bool(r.get("delivered"))
    bins = int(r.get("bins") or 0)
    illegal = _case_is_illegal(case)
    # 拒收口径下非法样条整笔灭灯；补齐口径下必须交出成品频箱。
    if illegal and policy == "reject":
        verdict = False
    elif illegal and policy == "pad":
        verdict = delivered and bool(r.get("ok")) and bins == int(r.get("work_len") or 0)
    else:
        verdict = bool(r.get("ok")) and delivered
    note = f"交付频箱={'是' if delivered else '否'}（{bins} 箱）"
    r["lines"] = [
        f"样条={case}",
        f"长度口径={r.get('len_policy')}（{POLICY_LABEL.get(str(r.get('len_policy')), '')}）",
        f"输入长度={r.get('input_len')}，工作长度={r.get('work_len')}",
        note,
    ] + list(r.get("lines") or [])
    r["ok"] = verdict
    return r


def spectrum_view() -> dict[str, Any]:
    policy = _len_policy()
    case = _default_case()
    r = _run_case(case)
    out_csv = RUNS / case / "spectrum.csv"
    rows = []
    delivered = bool(r.get("delivered")) and out_csv.exists()
    if delivered:
        data_lines = out_csv.read_text(encoding="utf-8").splitlines()[1:]
        padded = bool(r.get("padded"))
        for i, ln in enumerate(data_lines):
            parts = ln.split(",")
            if len(parts) >= 3:
                rows.append([parts[0], parts[1], parts[2]])
            if not padded and i >= 15:
                rows.append(["…", "其余箱略", ""])
                break
    illegal = _case_is_illegal(case)
    if illegal and policy == "reject":
        summary = "长度不合二的幂，本页不交付任何频箱"
        verdict = False
    elif illegal and policy == "pad":
        summary = r.get("summary") or "补齐后频箱整列交付"
        verdict = delivered and len(rows) == int(r.get("work_len") or 0) and bool(r.get("ok"))
    else:
        summary = r.get("summary") or "尚未折演"
        verdict = delivered and bool(r.get("ok"))
    lines = [
        f"样条={case}",
        f"长度口径={policy}（{POLICY_LABEL.get(policy, '')}）",
        f"输入长度={r.get('input_len')}，工作长度={r.get('work_len')}",
        f"交付频箱={'是' if delivered else '否'}（{r.get('bins') if delivered else 0} 箱）",
        f"最大偏差={r.get('max_abs_err')}",
        f"误差帽={r.get('err_cap')}",
    ]
    lines += list(r.get("lines") or [])[:6]
    return {
        "title": "频箱对读",
        "summary": summary,
        "lines": lines,
        "table": {"headers": ["箱号", "幅值", "相位"], "rows": rows},
        "ok": verdict,
        "delivered": delivered,
        "bins": int(r.get("bins") or 0) if delivered else 0,
        "shown": len(rows) if delivered else 0,
        "len_policy": policy,
        "case": case,
    }


def bitrev_view() -> dict[str, Any]:
    # observational: confirm permute order for n=8 by reading signal length + stating expected
    case = "tone8_k1"
    sig = _read(FIX / "cases" / case / "signal.txt").strip().splitlines()
    n = len(sig)
    bits = n.bit_length() - 1
    mapping = []
    for i in range(n):
        j = int(f"{i:0{bits}b}"[::-1], 2) if bits else 0
        mapping.append([str(i), str(j)])
    r = _run_case(case)
    return {
        "title": "位序翻检",
        "summary": "八拍样条的位序重排对照；折演须与黄金频箱同过",
        "lines": [f"样条={case}", f"长度={n}", f"折演结论={r.get('summary')}"],
        "table": {"headers": ["原位", "重排后"], "rows": mapping},
        "ok": bool(r.get("ok")),
    }


def window_view() -> dict[str, Any]:
    rows = []
    for name in ("tone16_k3", "hann16_k2", "hamming16_k2"):
        meta = _read(FIX / "cases" / name / "meta.txt")
        win = "?"
        for ln in meta.splitlines():
            if ln.startswith("window "):
                win = ln.split()[1]
        label = _read(FIX / "cases" / name / "label.txt").strip()
        rows.append([name, label, win])
    return {
        "title": "窗权清册",
        "summary": "登记各样条采用的窗权口径（矩形 / 汉窗 / 海明）",
        "lines": ["窗权改变后黄金频箱必须同步，否则对读必红"],
        "table": {"headers": ["编号", "说明", "窗权"], "rows": rows},
        "ok": True,
    }


def _phase_target(policy: str) -> str:
    # 相位册页必须与折演/对读锁定同一处置口径，故跟随默认观测样条。
    return _default_case()


def phase_view() -> dict[str, Any]:
    policy = _len_policy()
    case = _phase_target(policy)
    r = _run_case(case)
    delivered = bool(r.get("delivered"))
    illegal = _case_is_illegal(case)
    align = (
        f"已对齐补齐后频箱（{r.get('work_len')} 拍）"
        if r.get("padded")
        else ("已对齐原长度频箱" if delivered else "未交付频箱，无相位册可读")
    )
    if illegal and policy == "reject":
        verdict = False
    elif illegal and policy == "pad":
        verdict = delivered and bool(r.get("ok")) and int(r.get("bins") or 0) == int(r.get("work_len") or 0)
    else:
        verdict = bool(r.get("ok")) and delivered
    return {
        "title": "相位册页",
        "summary": r.get("summary") or "相位密样尚未折演",
        "lines": [
            f"样条={case}",
            f"长度口径={policy}（{POLICY_LABEL.get(policy, '')}）",
            f"输入长度={r.get('input_len')}，工作长度={r.get('work_len')}",
            f"相位对齐={align}",
            f"交付频箱={'是' if delivered else '否'}（{r.get('bins') if delivered else 0} 箱）",
        ] + list(r.get("lines") or []),
        "ok": verdict,
        "len_policy": policy,
        "case": case,
        "delivered": delivered,
        "bins": r.get("bins") if delivered else 0,
        "report": "相位偏差按主值折叠后与幅值偏差一并进误差帽。",
    }


def length_view() -> dict[str, Any]:
    policy = _len_policy()
    rows = []
    consistent = True
    delivered_count = 0
    for name, label in LEN_MATRIX:
        r = _run_case(name)
        legal = bool(r.get("legal_input"))
        delivered = bool(r.get("delivered"))
        bins = int(r.get("bins") or 0) if delivered else 0
        if delivered:
            delivered_count += 1
        disposition = _disposition_for(int(r.get("input_len") or 0), policy)
        verdict = _sample_verdict(name, policy, r)
        if legal:
            expect_ok = verdict == "过" and delivered and r.get("work_len") == r.get("input_len")
        elif policy == "reject":
            expect_ok = verdict == "灭" and (not delivered) and bins == 0
        else:
            expect_ok = (
                verdict == "过"
                and delivered
                and r.get("work_len") == _next_pow2(int(r.get("input_len") or 0))
                and bins == r.get("work_len")
            )
        consistent = consistent and expect_ok
        rows.append(
            [
                name,
                label,
                str(r.get("input_len")),
                str(r.get("work_len")),
                disposition,
                "是" if delivered else "否",
                str(bins),
                verdict,
            ]
        )
    if policy == "reject":
        summary = "长度口径=整笔拒收：非法长度一律灭灯，不交任何频箱"
        lines = [
            f"长度口径={policy}（{POLICY_LABEL[policy]}）",
            "拒收开启：非二的幂长度整笔失败，折演与对读都不出频箱",
            "略短一拍=不交箱；严重偏离=不交箱（拨到补齐口径后成对翻成交箱）",
            f"合法对照 len_pow2_16 维持绿灯，误差帽={_err_cap()}",
        ]
    else:
        summary = "长度口径=补齐再折：非法长度零补齐至下一档整幂次，频箱整列交付"
        lines = [
            f"长度口径={policy}（{POLICY_LABEL[policy]}）",
            "补齐开启：非法长度补齐后折演，频箱整列交付且主峰落帽",
            "略短一拍=交16箱；严重偏离=交32箱（拨到拒收口径后成对翻成不交箱）",
            f"合法对照 len_pow2_16 维持绿灯，误差帽={_err_cap()}",
        ]
    return {
        "title": "长度拒收",
        "summary": summary,
        "lines": lines,
        "table": {
            "headers": ["编号", "说明", "输入长度", "工作长度", "处置", "交箱", "箱数", "结论"],
            "rows": rows,
        },
        "ok": consistent,
        "len_policy": policy,
        "delivered_count": delivered_count,
    }


def _asan_memory_clean(stderr: str, returncode: int) -> bool:
    bad = ("AddressSanitizer", "LeakSanitizer", "runtime error:", "ERROR: AddressSanitizer")
    if any(token in stderr for token in bad):
        return False
    # 返回码 3 是求解器自身的异常（例如宽度/IO），不算内存越界但也不算绿灯。
    return returncode in (0, 1)


def asan_view() -> dict[str, Any]:
    build = _ensure_built()
    if not build["ok"]:
        return {"title": "内存安检", "summary": "无法开检", "lines": build["lines"], "ok": False}
    policy = _len_policy()
    rows = []
    all_clean = True
    for name, label in LEN_MATRIX:
        r = _run_case(name, BUILD / "asan" / "fft_solve")
        clean = _asan_memory_clean(str(r.get("stderr") or ""), int(r.get("returncode") or 0))
        legal = name not in ILLEGAL_CASES
        # 合法对照无论口径都必须保持绿灯；非法样本只查内存，不要求交付。
        if legal:
            all_clean = all_clean and clean and bool(r.get("ok"))
        else:
            all_clean = all_clean and clean
        rows.append(
            [
                name,
                label,
                "通过" if clean else "越界",
                "是" if r.get("delivered") else "否",
                str(r.get("bins") or 0),
            ]
        )
    if all_clean:
        summary = "四档长度（含三档非法与合法对照）在内存安检下均为绿灯"
    else:
        summary = "内存安检存在越界或异常"
    return {
        "title": "内存安检",
        "summary": summary,
        "lines": [
            f"长度口径={policy}（{POLICY_LABEL.get(policy, '')}）",
            "略短一拍 / 严重偏离 / 奇数拍三档非法样本逐条开检",
            "合法对照 len_pow2_16 同步保持绿灯",
        ],
        "table": {"headers": ["编号", "说明", "内存", "交箱", "箱数"], "rows": rows},
        "ok": all_clean,
        "len_policy": policy,
    }


def _read_ledger(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for ln in path.read_text(encoding="utf-8").splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _signal_len(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and ln[0] != "#")


def _dual_neighbor_report(policy: str) -> dict[str, Any]:
    """邻槽台账：本路补齐不得改写对侧合法槽位的长度登记。"""
    case_dir = FIX / "cases" / NEIGHBOR_CASE
    if not case_dir.exists():
        return {"ok": True, "rows": [], "lines": ["邻槽夹具缺省，跳过"], "delivered": False}
    out_dir = RUNS / NEIGHBOR_CASE
    r = _run_case(NEIGHBOR_CASE)
    ledger = out_dir / "length_ledger.txt"
    # 并发私有读取：每路各开各的句柄，核验对侧长度登记一致。
    readings: list[dict[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_read_ledger, ledger) for _ in range(4)]
        for fut in futures:
            readings.append(fut.result())
    # 对侧槽位的合法长度直接量自源样条，不单凭台账自证。
    expected_b = _signal_len(case_dir / "signal_b.txt")
    agree = [rd for rd in readings if rd]
    peer_sealed = (
        len(agree) == len(readings)
        and expected_b > 0
        and _is_pow2(expected_b)
        and all(str(rd.get("slot_b_len")) == str(expected_b) for rd in agree)
        and all(str(rd.get("slot_a_len")) == str(r.get("input_len")) for rd in agree)
    )
    rows = [
        [NEIGHBOR_CASE, "本路输入长度", str(r.get("input_len"))],
        [NEIGHBOR_CASE, "本路工作长度", str(r.get("work_len"))],
        [NEIGHBOR_CASE, "对侧槽位长度登记", str(expected_b)],
        [NEIGHBOR_CASE, "并发私有读取一致", "是" if peer_sealed else "否"],
    ]
    lines = [
        f"邻槽长度口径={policy}（{POLICY_LABEL.get(policy, '')}）",
        f"本路 {r.get('input_len')}→{r.get('work_len')}，对侧登记保持 {expected_b}",
        "各记各账：补齐只作用于本路工作样条",
    ]
    return {
        "ok": peer_sealed,
        "rows": rows,
        "lines": lines,
        "delivered": bool(r.get("delivered")),
        "ledger": readings[0] if readings else {},
    }


def dual_view() -> dict[str, Any]:
    a = _run_case("dual_slot16")
    b = _run_case("dual_slot16_b")
    policy = _len_policy()
    neighbor = _dual_neighbor_report(policy)
    ok = bool(a.get("ok")) and bool(b.get("ok")) and bool(neighbor.get("ok"))
    return {
        "title": "双槽互证",
        "summary": "甲槽听左册、乙槽听右册，两套频箱须各自落帽且互不串册",
        "lines": [
            f"长度口径={policy}（{POLICY_LABEL.get(policy, '')}）",
            f"听甲：{a.get('summary')}",
            f"听乙：{b.get('summary')}",
            f"甲偏差={a.get('max_abs_err')}",
            f"乙偏差={b.get('max_abs_err')}",
        ]
        + list(neighbor.get("lines") or []),
        "table": {
            "headers": ["槽位", "项目", "数值"],
            "rows": list(neighbor.get("rows") or []),
        },
        "ok": ok,
        "len_policy": policy,
    }


def batch_view() -> dict[str, Any]:
    names = [ln.strip() for ln in _read(FIX / "batch_list.txt").splitlines() if ln.strip()]
    parts = []
    rows = []
    for name in names:
        r = _run_case(name)
        parts.append(r)
        rows.append([name, "过" if r.get("ok") else "未过", str(r.get("max_abs_err"))])
    bad = sum(1 for p in parts if not p.get("ok"))
    mode = _read(FIX / "batch_mode.txt").strip() or "all_must_pass"
    if mode == "all_must_pass":
        ok = bad == 0
        summary = "成批全部过关" if ok else "成批存在未过条目"
    else:
        ok = bad < len(parts)
        summary = "成批切除坏条后仍有存活" if ok else "成批全灭"
    return {
        "title": "成批抽检",
        "summary": summary,
        "lines": [f"口径={mode}", f"条目={len(parts)}", f"未过={bad}"],
        "table": {"headers": ["编号", "结果", "最大偏差"], "rows": rows},
        "ok": ok,
    }


def suite_view() -> dict[str, Any]:
    policy = _len_policy()
    catalog = catalog_view()
    transform = run_transform()
    spectrum = spectrum_view()
    phase = phase_view()
    length = length_view()
    asan = asan_view()
    dual = dual_view()
    batch = batch_view()

    # 五处口径贯通：入库、折演、对读、相位、长度页必须报同一口径。
    reported = {
        "样条入库": catalog.get("policy") or policy,
        "折演取样": transform.get("len_policy") or policy,
        "频箱对读": spectrum.get("len_policy") or policy,
        "相位册页": phase.get("len_policy") or policy,
        "长度拒收": length.get("len_policy") or policy,
    }
    locked = all(v == policy for v in reported.values())

    default_illegal = _default_case() in ILLEGAL_CASES
    delivered = bool(transform.get("delivered")) and int(transform.get("bins") or 0) > 0
    if default_illegal and policy == "reject":
        artifact_ok = not delivered  # 拒收口径下必须彻底不交箱
    elif default_illegal and policy == "pad":
        artifact_ok = delivered  # 补齐口径下不得无成品空过
    else:
        artifact_ok = True

    checks = [
        ("样条入库", catalog),
        ("折演取样", transform),
        ("频箱对读", spectrum),
        ("相位册页", phase),
        ("长度拒收", length),
        ("内存安检", asan),
        ("双槽互证", dual),
        ("成批抽检", batch),
    ]
    rows = [[name, "过" if v.get("ok") else "未过", v.get("summary") or ""] for name, v in checks]
    rows.append(["口径贯通", "过" if locked else "未过", f"口径={policy}"])
    rows.append(
        [
            "成品频箱",
            "过" if artifact_ok else "未过",
            f"{'已交付' if delivered else '未交付'}（{transform.get('bins')} 箱）",
        ]
    )
    ok = all(v.get("ok") for _, v in checks) and locked and artifact_ok
    return {
        "title": "终卷合读",
        "summary": "全部合取页通过" if ok else "仍有合取页未过",
        "lines": [
            f"长度口径={policy}（{POLICY_LABEL.get(policy, '')}）",
            f"合取项={len(checks) + 2}",
            f"通过项={sum(1 for _, v in checks if v.get('ok')) + (1 if locked else 0) + (1 if artifact_ok else 0)}",
            f"默认样条={_default_case()}，交付频箱={'是' if delivered else '否'}",
        ],
        "table": {"headers": ["合取页", "结果", "摘要"], "rows": rows},
        "ok": ok,
        "len_policy": policy,
    }


def guide_view() -> dict[str, Any]:
    policy = _len_policy()
    if policy == "pad":
        length_rule = "非二的幂长度：零补齐至下一档二的整幂次后再折演，频箱整列交付"
    else:
        length_rule = "非二的幂长度：整笔拒收，折演与对读都不交任何频箱"
    return {
        "title": "入门说明",
        "summary": "谱折用于时域样条的频域折演观测：入库、折演、对读、安检、双槽与成批须同时成立。",
        "lines": [
            "左侧主画布看表与结论，右侧竖条切换页面",
            "页面只展示标题、摘要、条目与表格，不展示原始结构包",
            length_rule,
            "改动折演算子后请重新编译并重跑终卷合读",
        ],
        "ok": True,
        "len_policy": policy,
        "report": "本观测面不提供音乐播放、报表导出或命令行玩具入口。",
    }
