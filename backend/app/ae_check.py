# -*- coding: utf-8 -*-
"""几乎空 / 空 时序的唯一核对口径。

水位牌、波迹屏、导出摘要与演阵核对都消费本模块的同一份结论，避免
「两列时序拧花」「牌与波迹对是否先于空打架」时各写一套判定而反相。

契约（以中环 R16：深度 16、几乎空线 3 为主验，浅环 R08 线 2、深环 R32 线 4 同法抽测）：
1. 水位 > 线        => 几乎空必须为假（高水位不得误闪）；
2. 水位 <= 线       => 几乎空必须为真（到线必亮，含水位恰等于线的线点拍）；
3. 空为真           => 几乎空必真（空真则几乎空真）；
4. 出队到空的过程中，首次「空=是」之前至少有一拍「几乎空=是 且 空=否」
   （几乎空先于空，至少一拍先行）。

线值只从队册 ``SEL_TO_INSTANCE`` 按深度档取；本模块不接受任何运行时传入的
线值覆盖，波迹里 AESCEN 标记自带的线值只用于交叉核对，不一致即判红，
从根上杜绝「抽测时改线值冒充」与「中环线值串到邻档」。
"""
from __future__ import annotations

import json
import re
from typing import Any

from .catalog import SEL_TO_INSTANCE

AE_SELS: tuple[int, ...] = (0, 1, 2)

_BEGIN_RE = re.compile(
    r"AESCEN\s+BEGIN\s+sel=(\d+)\s+line=(\d+)\s+from=(\d+)\s+cyc=(\d+)"
)
_END_RE = re.compile(
    r"AESCEN\s+END\s+sel=(\d+)\s+line=(\d+)\s+from=(\d+)\s+"
    r"lead=(\d+)\s+linepoint=(\d+)\s+cyc=(\d+)"
)


def _is_yes(value: Any) -> bool:
    return str(value) == "是"


def parse_ae_markers(log: str) -> list[dict[str, int | str]]:
    """从仿真日志抽取 AESCEN 专演起止标记（与 ROW 节拍同一套 cycle 编号）。"""
    markers: list[dict[str, int | str]] = []
    for m in _BEGIN_RE.finditer(log or ""):
        markers.append(
            {
                "类型": "BEGIN",
                "深度档": int(m.group(1)),
                "线值": int(m.group(2)),
                "起始水位": int(m.group(3)),
                "节拍": int(m.group(4)),
            }
        )
    for m in _END_RE.finditer(log or ""):
        markers.append(
            {
                "类型": "END",
                "深度档": int(m.group(1)),
                "线值": int(m.group(2)),
                "起始水位": int(m.group(3)),
                "TB自报先行": int(m.group(4)),
                "TB自报线点": int(m.group(5)),
                "节拍": int(m.group(6)),
            }
        )
    return markers


def _evidence_row(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "节拍": int(r["节拍"]),
        "深度档": int(r["深度档"]),
        "水位": int(r["水位"]),
        "读使能": r.get("读使能", "否"),
        "几乎空": r.get("几乎空", "否"),
        "空": r.get("空", "否"),
    }


def _analyze_segment(sel: int, rows: list[dict[str, Any]], markers: list[dict[str, Any]]) -> dict[str, Any]:
    inst = SEL_TO_INSTANCE[sel]
    line = int(inst["几乎空线"])
    sel_rows = [r for r in rows if int(r["深度档"]) == sel]

    begins = [m for m in markers if m["类型"] == "BEGIN" and int(m["深度档"]) == sel]
    ends = [m for m in markers if m["类型"] == "END" and int(m["深度档"]) == sel]
    begin = begins[-1] if begins else None
    end = ends[-1] if ends else None

    reds: list[str] = []

    # --- 标记线值必须与队册一致（防串档 / 改线值） ---
    if begin is None:
        reds.append(f"缺少 AESCEN BEGIN 专演标记（{inst['编号']} 档{sel}）")
    elif int(begin["线值"]) != line:
        reds.append(
            f"专演标记线值={begin['线值']} 与队册 {inst['编号']} 线值={line} 不一致，"
            "疑似串用邻档线值或抽测改线"
        )
    if end is None:
        reds.append(f"缺少 AESCEN END 专演标记（{inst['编号']} 档{sel}）")
    elif begin is not None and int(end["线值"]) != line:
        reds.append(f"END 标记线值={end['线值']} 与队册线值={line} 不一致")

    # --- 三条静态契约：遍历该档全部节拍（含写入抬升段与复位段） ---
    glitch: list[dict[str, int]] = []   # 水位高于线却亮几乎空（高水位误闪）
    miss: list[dict[str, int]] = []     # 水位不高于线却灭（到线该亮不亮）
    empty_impl: list[dict[str, int]] = []  # 空为真却几乎空假
    for r in sel_rows:
        cyc = int(r["节拍"])
        lvl = int(r["水位"])
        ae = _is_yes(r.get("几乎空"))
        empty = _is_yes(r.get("空"))
        if lvl > line and ae:
            glitch.append({"节拍": cyc, "水位": lvl})
        if lvl <= line and not ae:
            miss.append({"节拍": cyc, "水位": lvl})
        if empty and not ae:
            empty_impl.append({"节拍": cyc, "水位": lvl})

    if glitch:
        sample = "、".join(f"节拍{x['节拍']}(水位{x['水位']})" for x in glitch[:5])
        reds.append(f"水位高于线{line} 时几乎空误亮：{sample}")
    if miss:
        sample = "、".join(f"节拍{x['节拍']}(水位{x['水位']})" for x in miss[:5])
        reds.append(f"水位不高于线{line} 时几乎空该亮却灭：{sample}")
    if empty_impl:
        sample = "、".join(f"节拍{x['节拍']}" for x in empty_impl[:5])
        reds.append(f"空为真而几乎空为假：{sample}")

    # --- 专演窗口内的出队子列：核「几乎空先于空」 ---
    lead_rows: list[dict[str, Any]] = []
    linepoint: dict[str, Any] | None = None
    first_ae_drain: int | None = None
    first_empty_drain: int | None = None
    start_level: int | None = int(begin["起始水位"]) if begin else None
    lead_ok = False
    ordering_ok = False

    if begin is not None and end is not None:
        lo, hi = int(begin["节拍"]), int(end["节拍"])
        window = [r for r in sel_rows if lo < int(r["节拍"]) <= hi]
        drain = [r for r in window if r.get("读使能") == "是"]

        # 起点水位：出队列之前最后一个窗口节拍（写完后的空闲拍）
        if drain:
            first_drain_cyc = int(drain[0]["节拍"])
            pre = [r for r in window if int(r["节拍"]) < first_drain_cyc]
            if pre:
                start_level = int(pre[-1]["水位"])
            if start_level is not None and begin is not None and start_level != int(begin["起始水位"]):
                reds.append(
                    f"专演起点水位={start_level} 与标记 from={begin['起始水位']} 不一致"
                )

        first_empty_idx = next((i for i, r in enumerate(drain) if _is_yes(r.get("空"))), None)
        if first_empty_idx is None:
            reds.append(f"{inst['编号']} 专演出队列未走到空（未见空=是拍）")
        else:
            for r in drain[: first_empty_idx + 1]:
                cyc = int(r["节拍"])
                ae = _is_yes(r.get("几乎空"))
                empty = _is_yes(r.get("空"))
                if ae and first_ae_drain is None:
                    first_ae_drain = cyc
                if ae and not empty:
                    lead_rows.append(_evidence_row(r))
            fe_row = drain[first_empty_idx]
            first_empty_drain = int(fe_row["节拍"])
            ordering_ok = (
                first_ae_drain is not None and first_ae_drain < first_empty_drain and bool(lead_rows)
            )
            lead_ok = len(lead_rows) >= 1 and ordering_ok

            lp = next((r for r in drain if int(r["水位"]) == line), None)
            if lp is None:
                reds.append(f"{inst['编号']} 出队列未见水位恰为线值 {line} 的线点拍")
            else:
                linepoint = _evidence_row(lp)
                if not (_is_yes(lp.get("几乎空")) and not _is_yes(lp.get("空"))):
                    reds.append(
                        f"线点拍 节拍{int(lp['节拍'])} 水位{line} 不满足"
                        "「几乎空=是 且 空=否」（该亮却灭或与空同拍）"
                    )

        # 与测试台内部计数交叉对账；不一致说明两列时序在解析/节拍上拧花
        if end is not None:
            tb_lead = int(end["TB自报先行"])
            if tb_lead != len(lead_rows):
                reds.append(
                    f"测试台自报先行拍数={tb_lead} 与波迹同行核对={len(lead_rows)} 不一致"
                    "（两列时序可能拧花，核对反相风险）"
                )
            tb_lp = int(end["TB自报线点"])
            if tb_lp < 1 and linepoint is not None:
                reds.append("测试台线点计数为零但波迹可见线点拍")

    if not lead_ok and begin is not None and end is not None:
        if not any("未走到空" in x or "线点拍" in x for x in reds):
            reds.append(
                f"{inst['编号']}（线{line}）在空为真前没有任何「几乎空且非空」先行拍"
                "（典型红态：几乎空与空同拍才亮）"
            )

    segment_ok = not reds
    return {
        "编号": inst["编号"],
        "队名": inst["队名"],
        "深度档": sel,
        "深度": int(inst["深度"]),
        "几乎空线": line,
        "专演": {
            "起始节拍": int(begin["节拍"]) if begin else None,
            "结束节拍": int(end["节拍"]) if end else None,
            "标记线值": int(begin["线值"]) if begin else None,
            "起始水位": start_level,
            "测试台自报先行拍数": int(end["TB自报先行"]) if end else None,
            "测试台自报线点数": int(end["TB自报线点"]) if end else None,
        },
        "静态核对": {
            "高水位误闪": glitch,
            "到线未亮": miss,
            "空真而几乎空假": empty_impl,
        },
        "先行核对": {
            "通过": lead_ok,
            "先行拍数": len(lead_rows),
            "首次几乎空节拍": first_ae_drain,
            "首次空节拍": first_empty_drain,
            "几乎空先于空": ordering_ok,
            "线点拍": linepoint,
            "勾证拍": lead_rows,
        },
        "通过": segment_ok,
        "红因": reds,
    }


def analyze_ae(rows: list[dict[str, Any]], markers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """对一份 ROW 节拍表做三档几乎空时序核对，返回可直接 JSON 化的结论。"""
    markers = markers or []
    segments = {str(sel): _analyze_segment(sel, rows or [], markers) for sel in AE_SELS}
    r16 = segments["1"]
    return {
        "口径": (
            "线值唯一取自队册 R08=2 / R16=3 / R32=4；同一节拍行内取几乎空与空两列，"
            "按节拍升序核对，不跨列错位、不接受运行时改线值"
        ),
        "分档": segments,
        "中环主验": {
            "编号": r16["编号"],
            "几乎空线": r16["几乎空线"],
            "通过": r16["通过"],
            "先行拍数": r16["先行核对"]["先行拍数"],
            "首次几乎空节拍": r16["先行核对"]["首次几乎空节拍"],
            "首次空节拍": r16["先行核对"]["首次空节拍"],
            "线点拍": r16["先行核对"]["线点拍"],
            "勾证拍": r16["先行核对"]["勾证拍"],
            "红因": r16["红因"],
        },
        "通过": all(seg["通过"] for seg in segments.values()),
    }


def ae_export_lines(report: dict[str, Any], round_tag: str = "") -> list[str]:
    """把核对结论落成导出摘要里可人工勾核、也可机器解析的行。"""
    head = "几乎空时序" + (f"（同轮 {round_tag}）" if round_tag else "")
    lines = [head + "：线值只认队册 R08=2 / R16=3 / R32=4，按节拍同行核对。"]
    for key in ("0", "1", "2"):
        seg = report.get("分档", {}).get(key)
        if not seg:
            continue
        lead = seg["先行核对"]
        mark = "过" if seg["通过"] else "红"
        lp = lead.get("线点拍")
        lp_text = (
            f"节拍{lp['节拍']} 水位{lp['水位']} 几乎空={lp['几乎空']} 空={lp['空']}"
            if lp else "线点拍缺失"
        )
        cycles = "、".join(
            f"节拍{x['节拍']}(水位{x['水位']})" for x in lead.get("勾证拍", [])
        ) or "无"
        lines.append(
            f"- 〔{seg['编号']}〕{seg['队名']} · 深{seg['深度']} · 几乎空线={seg['几乎空线']}"
            f" · 核对{mark}：线点 {lp_text}；"
            f"「几乎空=是 且 空=否」先行拍 {lead['先行拍数']} 个（{cycles}）；"
            f"首次几乎空节拍={lead['首次几乎空节拍']}，首次空节拍={lead['首次空节拍']}，"
            f"几乎空先于空={'是' if lead['几乎空先于空'] else '否'}。"
        )
        for reason in seg.get("红因", []):
            lines.append(f"  · 红因：{reason}")
    machine = {
        "R08": _machine_seg(report, "0"),
        "R16": _machine_seg(report, "1"),
        "R32": _machine_seg(report, "2"),
    }
    lines.append("AE勾证JSON " + json.dumps(machine, ensure_ascii=False, sort_keys=True))
    return lines


def _machine_seg(report: dict[str, Any], key: str) -> dict[str, Any]:
    seg = report.get("分档", {}).get(key, {})
    lead = seg.get("先行核对", {})
    return {
        "线": seg.get("几乎空线"),
        "通过": seg.get("通过"),
        "先行拍数": lead.get("先行拍数"),
        "首次几乎空节拍": lead.get("首次几乎空节拍"),
        "首次空节拍": lead.get("首次空节拍"),
        "线点拍": lead.get("线点拍"),
        "勾证拍": lead.get("勾证拍"),
        "红因": seg.get("红因", []),
    }
