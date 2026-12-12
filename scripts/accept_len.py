#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""谱折·长度拒收/补齐 口径离线验收。

覆盖验收矩阵：
  1. 四档长度（略短一拍 / 严重偏离 / 奇数拍 / 合法对照）；
  2. 两种口径（reject / pad）下的五金句合取：长度页、折演页交箱说明、
     频箱对读是否交付、相位册页对齐、终卷合读；
  3. 拨口径后，略短一拍与严重偏离两样本"有无频箱"成对互换；
  4. 邻槽通道合法样条长度台账不被本路补齐改写（并发私有读取）；
  5. ASan 在三档非法样本 + 合法对照上均绿灯；
  6. 冷启动（重新导入 harness）后结论紧贴同一口径。

用法（Docker 内）：SPECFOLD_ROOT=/app python3 scripts/accept_len.py
本地：先在 /workspace 编好 build/{normal,asan}/fft_solve。
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("SPECFOLD_ROOT", "/app"))
sys.path.insert(0, str(ROOT))


def load_suite():
    """冷启动：清掉缓存重新导入，验证结论不依赖进程内缓存。"""
    for mod in ("harness.suite", "harness"):
        sys.modules.pop(mod, None)
    return importlib.import_module("harness.suite")


def check(cond: bool, msg: str, failures: list[str]) -> None:
    print(("  [过] " if cond else "  [灭] ") + msg)
    if not cond:
        failures.append(msg)


def five_pages(suite):
    return {
        "length": suite.length_view(),
        "transform": suite.run_transform(),
        "spectrum": suite.spectrum_view(),
        "phase": suite.phase_view(),
        "final": suite.suite_view(),
    }


def delivered_for(suite, case: str) -> bool:
    r = suite._run_case(case)
    return bool(r.get("delivered"))


def run(policy: str, failures: list[str]) -> dict[str, bool]:
    suite = load_suite()
    suite.set_len_policy(policy)
    pages = five_pages(suite)
    print(f"\n=== 口径={policy} ===")
    for key, page in pages.items():
        print(f"  页[{key}] ok={page.get('ok')} | {page.get('summary')}")

    # 五页口径锁定一致。
    reported = {
        "入库": suite.catalog_view().get("policy"),
        "折演": pages["transform"].get("len_policy"),
        "对读": pages["spectrum"].get("len_policy"),
        "相位": pages["phase"].get("len_policy"),
        "长度": pages["length"].get("len_policy"),
    }
    check(all(v == policy for v in reported.values()), f"五处口径锁定为 {policy}：{reported}", failures)

    # 入门说明不得另起相悖说法。
    guide = suite.guide_view()
    guide_text = "".join(guide.get("lines") or [])
    want = "零补齐" if policy == "pad" else "整笔拒收"
    check(want in guide_text, f"入门说明长度栏与口径一致（含『{want}』）", failures)

    delivered = {c: delivered_for(suite, c) for c in ("len_short15", "len_far21", "len_odd13", "len_pow2_16")}
    print(f"  交箱：{delivered}")

    if policy == "reject":
        check(not pages["length"].get("ok") or all(
            row[-1] in ("灭", "过") for row in pages["length"]["table"]["rows"]
        ), "长度页四档都有结论", failures)
        check(not pages["transform"].get("ok"), "折演页对非法默认样条判灭", failures)
        check(not pages["spectrum"].get("ok") and pages["spectrum"].get("bins") == 0, "频箱对读不交付任何频箱", failures)
        check(not pages["phase"].get("ok"), "相位册页无成品", failures)
        check(not pages["final"].get("ok"), "终卷合读判灭", failures)
        check(not delivered["len_short15"] and not delivered["len_far21"] and not delivered["len_odd13"], "三档非法样本均不交箱", failures)
        check(delivered["len_pow2_16"], "合法对照仍交箱", failures)
    else:
        check(pages["transform"].get("ok"), "折演页对非法默认样条补交付", failures)
        check(pages["spectrum"].get("ok") and pages["spectrum"].get("bins") > 0, "频箱对读交付完整频箱列", failures)
        check(pages["phase"].get("ok"), "相位册页对齐补齐后频箱", failures)
        check(pages["final"].get("ok"), "终卷合读不空过", failures)
        check(delivered["len_short15"] and delivered["len_far21"] and delivered["len_odd13"], "三档非法样本均交箱", failures)
        check(delivered["len_pow2_16"], "合法对照仍交箱", failures)
    return delivered


def main() -> int:
    failures: list[str] = []
    suite = load_suite()
    suite.set_len_policy("pad")
    pad_delivered = run("pad", failures)
    reject_delivered = run("reject", failures)

    # 拨对面后，略短一拍与严重偏离两份样本有无频箱成对互换。
    print("\n=== 口径互换 ===")
    for case in ("len_short15", "len_far21"):
        check(pad_delivered[case] != reject_delivered[case], f"{case} 交箱结果成对互换", failures)

    # 邻槽台账：本路补齐不改写对侧长度登记。
    print("\n=== 邻槽台账 ===")
    suite.set_len_policy("pad")
    neighbor = suite._dual_neighbor_report("pad")
    check(bool(neighbor.get("ok")), "对侧长度登记经并发私有读取保持一致", failures)

    # ASan 四档全绿。
    print("\n=== 内存安检 ===")
    for policy in ("pad", "reject"):
        suite.set_len_policy(policy)
        a = suite.asan_view()
        check(bool(a.get("ok")), f"口径={policy} 时 ASan 四档全绿", failures)

    # 冷启动后仍贴同一口径。
    print("\n=== 冷启动 ===")
    suite.set_len_policy("reject")
    fresh = load_suite()
    lv = fresh.length_view()
    check(lv.get("len_policy") == "reject", "冷启动后长度页仍按 reject 口径", failures)
    fresh.set_len_policy("pad")
    fresh2 = load_suite()
    lv2 = fresh2.length_view()
    check(lv2.get("len_policy") == "pad", "冷启动后长度页仍按 pad 口径", failures)

    print("\n" + ("全部验收通过" if not failures else f"未过 {len(failures)} 项："))
    for f in failures:
        print("  -", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
