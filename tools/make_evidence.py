#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""留下可分时间戳的红态 / 绿态证据。

绿态：当前 /workspace 的 rtl+tb 全量编译仿真（三档几乎空专演），并用 yosys 综合；
红态：在 evidence 目录内生成**变异副本**（不改工作树正本），复现题面两类红症
      （几乎空与空同拍才亮；中环水位三该亮却灭）外加高水位误闪，
      再用后端同一套 app.ae_check 口径判定，必须全部被判红。

产物：
  evidence/green/<slug>-<ts>/verdict.json + sim.log + synth.log + src/...
  evidence/red/<slug>-<ts>/verdict.json + sim.log + mutation.diff + src/...
  evidence/manifest.json
  evidence/红绿色态记录.md
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import platform
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.workspace import RingWorkspace  # noqa: E402
from app.ae_check import parse_ae_markers, analyze_ae  # noqa: E402

EVID = ROOT / "evidence"
GREEN_DIR = EVID / "green"
RED_DIR = EVID / "red"

# 本机用户态工具兜底路径（容器内无 root 时把 deb 解包到 /tmp/eda）
LOCAL_EDA_BIN = Path("/tmp/eda/usr/bin")
LOCAL_EDA_LIB = Path("/tmp/eda/usr/lib/x86_64-linux-gnu")


def build_env() -> dict[str, str]:
    env = os.environ.copy()
    if not shutil.which("iverilog") and (LOCAL_EDA_BIN / "iverilog").exists():
        env["PATH"] = f"{LOCAL_EDA_BIN}:{env.get('PATH', '')}"
        libs = str(LOCAL_EDA_LIB)
        extra = str(Path("/tmp/eda/usr/lib"))
        env["LD_LIBRARY_PATH"] = f"{libs}:{extra}:{env.get('LD_LIBRARY_PATH', '')}"
    return env


ENV = build_env()
IVERILOG = shutil.which("iverilog", path=ENV.get("PATH")) or str(LOCAL_EDA_BIN / "iverilog")
VVP = shutil.which("vvp", path=ENV.get("PATH")) or str(LOCAL_EDA_BIN / "vvp")
YOSYS = shutil.which("yosys", path=ENV.get("PATH")) or str(LOCAL_EDA_BIN / "yosys")

RTL_FIFO = ROOT / "rtl" / "ring_fifo.v"
RTL_TOP = ROOT / "rtl" / "ring_fifo_top.v"
TB = ROOT / "tb" / "tb_ring_fifo.v"

ws = RingWorkspace(ROOT)  # 仅复用 _parse_rows；其工具探测不影响本脚本


def ts_stamp() -> tuple[str, str]:
    now = datetime.now()
    compact = now.strftime("%Y%m%d-%H%M%S") + f"-{now.microsecond // 1000:03d}"
    return compact, now.isoformat(timespec="seconds")


def run_cmd(cmd: list[str], cwd: Path | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          env=ENV, cwd=str(cwd) if cwd else None)


def tool_version(cmd: list[str]) -> str:
    try:
        p = run_cmd(cmd[:1] + (["-V"] if cmd[0].endswith(("iverilog", "yosys")) else []))
        return (p.stdout or p.stderr).strip().splitlines()[0] if (p.stdout or p.stderr) else "unknown"
    except Exception as ex:  # noqa: BLE001
        return f"version-error:{ex}"


def parse_sim_log(log: str) -> dict:
    rows = ws._parse_rows(log)
    markers = parse_ae_markers(log)
    report = analyze_ae(rows, markers)
    m = re.search(r"FAIL\s+count=(\d+)", log)
    fail_count = int(m.group(1)) if m else len(re.findall(r"^FAIL", log, re.M))
    has_pass = "PASS all" in log
    fail_lines = [ln for ln in log.splitlines() if ln.startswith("FAIL")]
    return {
        "rows": len(rows),
        "fail_count": fail_count,
        "pass_all": has_pass and fail_count == 0,
        "fail_lines": fail_lines[:20],
        "report": report,
    }


def run_sim_bundle(bundle: Path, sources: list[Path], log_name: str = "sim.log") -> dict:
    bundle.mkdir(parents=True, exist_ok=True)
    vvp_out = bundle / "tb.vvp"
    c = run_cmd([IVERILOG, "-g2012", "-o", str(vvp_out), *[str(s) for s in sources]], timeout=120)
    (bundle / "compile.log").write_text((c.stdout or "") + (c.stderr or ""), encoding="utf-8")
    if c.returncode != 0:
        (bundle / log_name).write_text((c.stdout or "") + (c.stderr or ""), encoding="utf-8")
        return {"compile_ok": False, "sim_exit": None, "parse": None}
    r = run_cmd([VVP, str(vvp_out)], timeout=120)
    log = (r.stdout or "") + (r.stderr or "")
    (bundle / log_name).write_text(log, encoding="utf-8")
    parsed = parse_sim_log(log)
    return {"compile_ok": True, "sim_exit": r.returncode, "parse": parsed}


def run_synth_bundle(bundle: Path) -> dict:
    ys = bundle / "synth.ys"
    ys.write_text(
        f"read_verilog {RTL_FIFO} {RTL_TOP}\n"
        "hierarchy -check -top ring_fifo_top\n"
        "proc; opt\n"
        "synth -top ring_fifo_top\n"
        "stat\n",
        encoding="utf-8",
    )
    r = run_cmd([YOSYS, "-Q", "-s", str(ys)], timeout=180)
    log = (r.stdout or "") + (r.stderr or "")
    (bundle / "synth.log").write_text(log, encoding="utf-8")
    latch_cells = len(re.findall(r"(?m)^\s*\$_DLATCH[A-Z0-9_]*\s+\d+\s*$", log))
    latch_warns = len(re.findall(r"inferr(?:ing|ed)?\s+latch", log, re.I))
    return {
        "synth_exit": r.returncode,
        "latch_cells": latch_cells,
        "latch_warns": latch_warns,
        "latch_hits": latch_cells + latch_warns,
        "ms": None,  # 证据脚本不计时预算，预算由 API 门闩记录
    }


def copy_sources(bundle: Path) -> Path:
    src = bundle / "src"
    src.mkdir(parents=True, exist_ok=True)
    shutil.copy2(RTL_FIFO, src / "ring_fifo.v")
    shutil.copy2(RTL_TOP, src / "ring_fifo_top.v")
    shutil.copy2(TB, src / "tb_ring_fifo.v")
    return src


def mutate(src_dir: Path, kind: str) -> list[str]:
    """对副本源码做变异，返回变异说明；工作树正本不动。"""
    changes: list[str] = []
    fifo = src_dir / "ring_fifo.v"
    top = src_dir / "ring_fifo_top.v"
    text = fifo.read_text(encoding="utf-8")
    if kind == "same_cycle":
        old = "assign almost_empty = (level <= ALMOST_EMPTY);"
        new = "assign almost_empty = (level == 0); // RED-MUTATION same-cycle-only"
        assert old in text
        fifo.write_text(text.replace(old, new, 1), encoding="utf-8")
        changes.append("ring_fifo.v: almost_empty 改为 (level == 0)，AE 与空同拍才亮")
    elif kind == "high_glitch":
        old = "assign almost_empty = (level <= ALMOST_EMPTY);"
        new = "assign almost_empty = (level <= ALMOST_EMPTY + 6); // RED-MUTATION high-glitch"
        assert old in text
        fifo.write_text(text.replace(old, new, 1), encoding="utf-8")
        changes.append("ring_fifo.v: AE 阈值线上抬 6，水位仍高时几乎空误闪")
    elif kind == "line3_missing":
        t = top.read_text(encoding="utf-8")
        old = ".ALMOST_EMPTY(3)) u16 ("
        new = ".ALMOST_EMPTY(2)) u16 /* RED-MUTATION R16 line 3->2 */ ("
        assert old in t
        top.write_text(t.replace(old, new, 1), encoding="utf-8")
        changes.append("ring_fifo_top.v: 中环 u16 ALMOST_EMPTY 3→2，水位三该亮却灭（串用浅环线值）")
    else:
        raise ValueError(kind)
    return changes


def diff_source(original: Path, mutated: Path, label: str) -> str:
    import difflib
    a = original.read_text(encoding="utf-8").splitlines(keepends=True)
    b = mutated.read_text(encoding="utf-8").splitlines(keepends=True)
    return "".join(difflib.unified_diff(a, b, fromfile=str(original.relative_to(ROOT)),
                                        tofile=label, n=3))


RED_CASES = [
    ("red-same-cycle", "同拍才亮（几乎空与空总在同一拍）", "same_cycle",
     lambda rep: (not rep["通过"]) and rep["分档"]["1"]["先行核对"]["先行拍数"] == 0),
    ("red-line3-missing", "中环水位三该亮却灭（线值被改成二）", "line3_missing",
     lambda rep: (not rep["分档"]["1"]["通过"])
     and any(("线点" in x or "该亮却灭" in x) for x in rep["分档"]["1"]["红因"])),
    ("red-high-glitch", "水位仍高几乎空已闪（阈值上抬）", "high_glitch",
     lambda rep: bool(rep["分档"]["1"]["静态核对"]["高水位误闪"])),
]


def write_verdict(bundle: Path, verdict: dict) -> None:
    (bundle / "verdict.json").write_text(
        json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")


def run_green() -> tuple[Path, dict, bool]:
    ts, iso = ts_stamp()
    slug = "green-ae-lead"
    bundle = GREEN_DIR / f"{slug}-{ts}"
    bundle.mkdir(parents=True, exist_ok=True)
    sim = run_sim_bundle(bundle, [RTL_FIFO, RTL_TOP, TB])
    synth = run_synth_bundle(bundle)
    parsed = sim.get("parse") or {}
    report = parsed.get("report") or {}
    ok = bool(sim.get("compile_ok")) and parsed.get("pass_all") and report.get("通过") \
        and synth["synth_exit"] == 0 and synth["latch_hits"] == 0
    verdict = {
        "颜色": "绿",
        "slug": slug,
        "形态": "当前修复后正本：R16 水位十逐步出到空，几乎空先于空",
        "时间戳": iso,
        "戳": ts,
        "工具": {"iverilog": tool_version([IVERILOG]), "yosys": tool_version([YOSYS]),
                 "python": platform.python_version(), "platform": platform.platform()},
        "仿真": {k: v for k, v in sim.items() if k != "parse"},
        "仿真核对": {
            "PASS_all": parsed.get("pass_all"),
            "失败条数": parsed.get("fail_count"),
            "节拍数": parsed.get("rows"),
            "报告通过": report.get("通过"),
            "中环": report.get("中环主验"),
        },
        "综合": synth,
        "结论": "绿态成立" if ok else "绿态异常",
        "通过": ok,
    }
    write_verdict(bundle, verdict)
    return bundle, verdict, ok


def run_red(slug: str, title: str, kind: str, expect) -> tuple[Path, dict, bool]:
    ts, iso = ts_stamp()
    bundle = RED_DIR / f"{slug}-{ts}"
    bundle.mkdir(parents=True, exist_ok=True)
    src = copy_sources(bundle)
    changes = mutate(src, kind)
    (bundle / "mutation.txt").write_text("\n".join(changes) + "\n", encoding="utf-8")
    diffs = []
    if kind in ("same_cycle", "high_glitch"):
        diffs.append(diff_source(RTL_FIFO, src / "ring_fifo.v", "evidence-mut/ring_fifo.v"))
    if kind == "line3_missing":
        diffs.append(diff_source(RTL_TOP, src / "ring_fifo_top.v", "evidence-mut/ring_fifo_top.v"))
    (bundle / "mutation.diff").write_text("\n".join(diffs), encoding="utf-8")

    sim = run_sim_bundle(bundle, [src / "ring_fifo.v", src / "ring_fifo_top.v", src / "tb_ring_fifo.v"])
    parsed = sim.get("parse") or {}
    report = parsed.get("report") or {}
    detected = False
    expect_ok = False
    try:
        expect_ok = bool(expect(report))
    except Exception:  # noqa: BLE001
        expect_ok = False
    detected = (not report.get("通过", True)) and expect_ok
    verdict = {
        "颜色": "红",
        "slug": slug,
        "形态": title,
        "变异": changes,
        "时间戳": iso,
        "戳": ts,
        "工具": {"iverilog": tool_version([IVERILOG]), "yosys": tool_version([YOSYS])},
        "仿真": {k: v for k, v in sim.items() if k != "parse"},
        "仿真核对": {
            "PASS_all": parsed.get("pass_all"),
            "失败条数": parsed.get("fail_count"),
            "失败行": parsed.get("fail_lines"),
            "报告通过": report.get("通过"),
            "中环": report.get("中环主验"),
            "分档红因": {k: v.get("红因") for k, v in (report.get("分档") or {}).items()},
        },
        "核对器按预期判红": detected,
        "结论": "红态已留存且被核对器捕获" if detected else "警告：红态未被预期规则捕获",
        "通过": detected,  # 证据生成器的“通过”=红态确实可被识别
    }
    write_verdict(bundle, verdict)
    return bundle, verdict, detected


def rebuild_manifest_and_md() -> None:
    entries = []
    for vf in sorted(EVID.glob("*/*/verdict.json")):
        try:
            v = json.loads(vf.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        entries.append({
            "颜色": v.get("颜色"),
            "slug": v.get("slug"),
            "形态": v.get("形态"),
            "时间戳": v.get("时间戳"),
            "戳": v.get("戳"),
            "目录": str(vf.parent.relative_to(ROOT)),
            "通过": v.get("通过"),
            "结论": v.get("结论"),
        })
    manifest = {"schema": 1, "生成时间": datetime.now().isoformat(timespec="seconds"),
                "说明": "红/绿证据包索引；每次运行追加新时间戳目录，互不覆盖。",
                "证据包": entries}
    (EVID / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# 几乎空先于空 · 红/绿态证据记录",
        "",
        f"生成时间：{manifest['生成时间']}",
        "",
        "本记录由 `tools/make_evidence.py` 真实编译运行生成；红态来自 evidence 目录内的",
        "变异副本（工作树 RTL 正本保持绿态），绿态来自当前修复正本。每个证据包带毫秒级",
        "时间戳目录，红与绿、轮与轮之间时间戳可分、互不覆盖。",
        "",
        "## 证据包索引",
        "",
        "| 时间戳 | 色态 | 形态 | 核对结论 | 目录 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for e in entries:
        color = "🟢 绿" if e["颜色"] == "绿" else "🔴 红"
        lines.append(f"| {e['戳']} | {color} | {e['形态']} | {e['结论']} | `{e['目录']}` |")
    lines += ["", "## 最新绿态关键节拍（中环 R16，线=3，水位 10→空）", ""]
    greens = [e for e in entries if e["颜色"] == "绿"]
    if greens:
        gdir = ROOT / greens[-1]["目录"]
        gv = json.loads((gdir / "verdict.json").read_text(encoding="utf-8"))
        r16 = gv["仿真核对"]["中环"]
        lp = r16.get("线点拍") or {}
        lines += [
            f"- 证据包：`{greens[-1]['目录']}`（{gv['时间戳']}）",
            f"- 线点拍：节拍 {lp.get('节拍')}，水位 {lp.get('水位')}，几乎空={lp.get('几乎空')}，空={lp.get('空')}（水位不高于三必亮）",
            f"- 先行拍（几乎空=是 且 空=否）：{r16.get('先行拍数')} 个，节拍 "
            + "、".join(str(x["节拍"]) for x in r16.get("勾证拍", [])),
            f"- 首次几乎空节拍={r16.get('首次几乎空节拍')}，首次空节拍={r16.get('首次空节拍')}（几乎空先于空）",
            f"- 仿真 PASS_all={gv['仿真核对']['PASS_all']}，失败条数={gv['仿真核对']['失败条数']}，节拍数={gv['仿真核对']['节拍数']}",
            f"- 综合：exit={gv['综合']['synth_exit']}，锁存单元={gv['综合']['latch_cells']}，"
            f"锁存警告={gv['综合']['latch_warns']}",
        ]
    lines += ["", "## 红态捕获明细", ""]
    for e in [x for x in entries if x["颜色"] == "红"]:
        v = json.loads((ROOT / e["目录"] / "verdict.json").read_text(encoding="utf-8"))
        r16 = (v.get("仿真核对") or {}).get("中环") or {}
        lines += [
            f"### 🔴 {e['戳']} {e['形态']}",
            f"- 目录：`{e['目录']}`；核对器按预期判红：{v.get('核对器按预期判红')}",
            f"- 仿真失败条数：{v['仿真核对'].get('失败条数')}；报告通过：{v['仿真核对'].get('报告通过')}",
            f"- R16 先行拍数：{r16.get('先行拍数')}；红因："
            + "；".join((v["仿真核对"].get("分档红因") or {}).get("1") or [])[:500],
            f"- 变异 diff：`{e['目录']}/mutation.diff`；原始日志：`{e['目录']}/sim.log`",
            "",
        ]
    (EVID / "红绿色态记录.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    if not Path(IVERILOG).exists() or not Path(VVP).exists() or not Path(YOSYS).exists():
        print(f"缺少 EDA 工具：iverilog={IVERILOG} vvp={VVP} yosys={YOSYS}")
        print("可在 Debian 上 `apt-get install iverilog yosys`，或解包到 /tmp/eda。")
        return 2
    EVID.mkdir(parents=True, exist_ok=True)
    print(f"[green] 运行绿态证据 ...")
    g_bundle, gv, g_ok = run_green()
    print(f"  -> {g_bundle.relative_to(ROOT)} 通过={g_ok}")
    rc = 0 if g_ok else 1
    for slug, title, kind, expect in RED_CASES:
        print(f"[red]  运行红态变异 {slug} ...")
        b, v, detected = run_red(slug, title, kind, expect)
        print(f"  -> {b.relative_to(ROOT)} 判红={detected}")
        if not detected:
            rc = 1
    rebuild_manifest_and_md()
    print(f"[manifest] {EVID / 'manifest.json'}")
    print(f"[record]   {EVID / '红绿色态记录.md'}")
    print("EVIDENCE", "ALL-GREEN-AND-RED-CAUGHT" if rc == 0 else "HAS-FAILURE")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
