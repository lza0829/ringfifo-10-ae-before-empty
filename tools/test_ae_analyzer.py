#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ae_check 核对器自测：用合成节拍验证绿态通过、三类红态与「两列拧花/改线值」
都必须判红且不得反相。纯标准库，直接 `python3 tools/test_ae_analyzer.py`。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.ae_check import analyze_ae, parse_ae_markers  # noqa: E402

LINES = {0: 2, 1: 3, 2: 4}


def build_trace(sel: int, line: int, start: int, *, ae_mode: str = "correct",
                marker_line: int | None = None, twist_ae_shift: int = 0):
    """构造与 tb ae_drain_scn 同构的 ROW 行 + AESCEN 标记。

    ae_mode:
      correct      : ae = 水位 <= line（硬件正确）
      same_cycle   : ae = 空（只在水位 0 同拍亮）——「同拍才亮」红态
      line_minus_1 : ae = 水位 <= line-1（中环线三实际按二判，线点该亮却灭）
      glitch       : ae = 水位 <= line+6（水位仍高已闪）
    twist_ae_shift: 把 ae 列按行整体错位 N 拍（模拟两列时序拧花）
    """
    rows: list[dict] = []
    markers: list[dict] = []
    b = 100 + sel * 1000
    cyc = b

    def row(level: int, rd: str, ae_value: bool | None = None):
        nonlocal cyc
        cyc += 1
        empty = level == 0
        if ae_value is None:
            if ae_mode == "correct":
                ae = level <= line
            elif ae_mode == "same_cycle":
                ae = empty
            elif ae_mode == "line_minus_1":
                ae = level <= line - 1
            elif ae_mode == "glitch":
                ae = level <= line + 6
            else:
                raise ValueError(ae_mode)
        else:
            ae = ae_value
        rows.append({
            "节拍": cyc, "深度档": sel, "写使能": "否", "写数据": "00",
            "读使能": rd, "读数据": "00",
            "满": "是" if level == 8 * (sel + 1) or (sel == 0 and level == 8) else "否",
            "空": "是" if empty else "否",
            "几乎满": "否",
            "几乎空": "是" if ae else "否",
            "水位": level,
        })

    markers.append({"类型": "BEGIN", "深度档": sel, "线值": marker_line or line,
                    "起始水位": start, "节拍": cyc})
    # 写入抬升段（复位后从 1 写到 start）
    for lvl in range(1, start + 1):
        row(lvl, "否")
    row(start, "否")  # 写完空闲拍
    drain_levels = list(range(start - 1, -1, -1))
    drain_start_cyc = cyc
    for lvl in drain_levels:
        row(lvl, "是")
    row(0, "否")  # 出空后空闲拍
    e = cyc
    lead = sum(1 for lvl in drain_levels if lvl <= line and lvl > 0
               and ({"correct": lvl <= line, "same_cycle": False,
                     "line_minus_1": lvl <= line - 1, "glitch": lvl <= line + 6}[ae_mode]))
    linepoint = 1 if any(lvl == line for lvl in drain_levels) else 0
    markers.append({"类型": "END", "深度档": sel, "线值": marker_line or line,
                    "起始水位": start, "TB自报先行": lead if ae_mode == "correct" else 999,
                    "TB自报线点": linepoint, "节拍": e})

    if twist_ae_shift:
        # 把几乎空列在节拍轴上平移：用前/后一行的 ae 覆盖，制造两列拧花
        aes = [r["几乎空"] for r in rows]
        shifted = aes[twist_ae_shift:] + aes[:twist_ae_shift] if twist_ae_shift > 0 \
            else aes[twist_ae_shift:] + aes[:twist_ae_shift]
        for r, v in zip(rows, shifted):
            r["几乎空"] = v
    return rows, markers


def check(name: str, cond: bool, detail: str = "") -> int:
    print(f"[{'OK ' if cond else 'BAD'}] {name} {detail}")
    return 0 if cond else 1


def main() -> int:
    rc = 0
    # 1) 三档正确绿态（用真实线值 2/3/4 与各自起点）
    all_rows, all_markers = [], []
    for sel, start in ((0, 8), (1, 10), (2, 20)):
        r, m = build_trace(sel, LINES[sel], start)
        all_rows += r
        all_markers += m
    rep = analyze_ae(all_rows, all_markers)
    rc += check("绿态三档全过", rep["通过"], f"R16 lead={rep['中环主验']['先行拍数']}")
    rc += check("绿态 R16 先行=3 且 177 式顺序",
                rep["分档"]["1"]["先行核对"]["先行拍数"] == 3
                and rep["分档"]["1"]["先行核对"]["几乎空先于空"])
    rc += check("绿态线值不串档",
                [rep["分档"][k]["几乎空线"] for k in ("0", "1", "2")] == [2, 3, 4])

    # 2) 红态一：几乎空与空同拍才亮
    r, m = build_trace(1, 3, 10, ae_mode="same_cycle")
    rep = analyze_ae(r, m)
    seg = rep["分档"]["1"]
    rc += check("同拍才亮被判红", not rep["通过"] and not seg["通过"],
                f"lead={seg['先行核对']['先行拍数']} reds={seg['红因'][:1]}")
    rc += check("同拍红态先行拍数=0", seg["先行核对"]["先行拍数"] == 0)

    # 3) 红态二：中环水位三该亮却灭（线被改成 2 的口径）
    r, m = build_trace(1, 3, 10, ae_mode="line_minus_1")
    rep = analyze_ae(r, m)
    seg = rep["分档"]["1"]
    rc += check("水位三该亮却灭被判红", not seg["通过"], f"reds={seg['红因'][:2]}")
    rc += check("红因点名线点/到线未亮",
                any("线点" in x or "该亮却灭" in x for x in seg["红因"]))

    # 4) 红态三：水位仍高几乎空已闪
    r, m = build_trace(1, 3, 10, ae_mode="glitch")
    rep = analyze_ae(r, m)
    seg = rep["分档"]["1"]
    rc += check("高水位误闪被判红", not seg["通过"]
                and bool(seg["静态核对"]["高水位误闪"]),
                f"glitch={seg['静态核对']['高水位误闪'][:2]}")

    # 5) 负例：抽测时把标记线值改成 2 冒充（波形本身绿，但线值口径被改）
    r, m = build_trace(1, 3, 10, marker_line=2)
    rep = analyze_ae(r, m)
    seg = rep["分档"]["1"]
    rc += check("改线值冒充被判红（标记2≠队册3）", not seg["通过"]
                and any("线值" in x for x in seg["红因"]), f"reds={seg['红因'][:1]}")

    # 6) 负例：两列时序拧花（ae 列错位一拍）必须判红，绝不能反相成绿
    r, m = build_trace(1, 3, 10, twist_ae_shift=1)
    rep = analyze_ae(r, m)
    rc += check("两列拧花不反相（仍判红）", not rep["通过"],
                f"R16通过={rep['分档']['1']['通过']} reds={rep['分档']['1']['红因'][:2]}")

    # 7) 标记解析器对真实日志格式可用
    sample = ("AESCEN BEGIN sel=1 line=3 from=10 cyc=159\n"
              "ROW 177 sel=1 wr=0 wd=19 rd=1 rdv=16 full=0 empty=0 af=0 ae=1 lvl=3\n"
              "AESCEN END sel=1 line=3 from=10 lead=3 linepoint=1 cyc=181\n")
    mk = parse_ae_markers(sample)
    rc += check("标记解析 2 条且线值=3", len(mk) == 2 and mk[0]["线值"] == 3 and mk[1]["TB自报先行"] == 3)

    print("\n自测结果:", "全部通过" if rc == 0 else f"{rc} 项失败")
    return 1 if rc else 0


if __name__ == "__main__":
    raise SystemExit(main())
