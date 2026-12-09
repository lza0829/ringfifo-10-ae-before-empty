#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""两条验收路径的真实 HTTP 驱动，全部断言留痕并写时间戳 transcript。

路径 A（题面第一条）：仿真 → 水位牌 → 波迹 → 导出 → 演阵（含邻档隔离）→ 综合
路径 B（题面第二条）：演阵（整批）→ 仿真 → 综合 → 波迹 → 导出

用法：
  python3 tools/acceptance.py --path both
  python3 tools/acceptance.py --path A --base http://127.0.0.1:13020
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "evidence" / "acceptance"
MD_PATH = ROOT / "evidence" / "验收两轮记录.md"


class Client:
    def __init__(self, base: str, timeout: int = 240):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def call(self, method: str, path: str, body=None):
        url = self.base + path
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif method == "POST":
            data = b""
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                status = resp.status
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            status = e.code
        except Exception as ex:  # noqa: BLE001
            ms = round((time.perf_counter() - t0) * 1000, 1)
            raise ConnectionError(f"{method} {path} 连接失败（{ms}ms）：{ex}") from ex
        ms = round((time.perf_counter() - t0) * 1000, 1)
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = {"_raw": raw}
        return status, payload, ms


class Recorder:
    def __init__(self, path_name: str, base: str):
        self.path_name = path_name
        self.base = base
        self.steps: list[dict] = []
        self.checks: list[dict] = []
        self.failures = 0
        self.ts = datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{datetime.now().microsecond // 1000:03d}"
        self.iso = datetime.now().isoformat(timespec="seconds")

    def step(self, name: str, method: str, path: str, status: int, ms: float, note: str = ""):
        self.steps.append({"步骤": name, "方法": method, "路径": path,
                           "HTTP": status, "耗时毫秒": ms, "备注": note})
        print(f"  · {name} {method} {path} -> HTTP {status} {ms}ms {note}")

    def expect(self, cond: bool, label: str, detail: str = ""):
        self.checks.append({"断言": label, "通过": bool(cond), "细节": detail})
        if not cond:
            self.failures += 1
            print(f"  [FAIL] {label} {detail}")
        else:
            print(f"  [OK]   {label} {detail}")

    def write(self) -> Path:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out = OUT_DIR / f"path-{self.path_name}-{self.ts}.json"
        out.write_text(json.dumps({
            "路径": self.path_name, "基址": self.base, "时间戳": self.iso, "戳": self.ts,
            "失败断言数": self.failures, "步骤": self.steps, "断言": self.checks,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        return out

    def append_md(self, transcript: Path, extras: dict):
        MD_PATH.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"\n## 验收路径 {self.path_name} · {self.iso}",
            "",
            f"- 基址：`{self.base}`；transcript：`{transcript.relative_to(ROOT)}`",
            f"- 断言 {len(self.checks)} 条，失败 {self.failures} 条 → "
            f"**{'通过' if self.failures == 0 else '未过'}**",
        ]
        for k, v in extras.items():
            lines.append(f"- {k}：{v}")
        lines.append("")
        with MD_PATH.open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def r16_facts(report: dict) -> dict:
    seg = (report or {}).get("分档", {}).get("1", {})
    lead = seg.get("先行核对", {})
    lp = lead.get("线点拍") or {}
    return {
        "线": seg.get("几乎空线"),
        "通过": seg.get("通过"),
        "线点节拍": lp.get("节拍"),
        "线点水位": lp.get("水位"),
        "先行节拍": [r["节拍"] for r in lead.get("勾证拍", [])],
        "首次AE": lead.get("首次几乎空节拍"),
        "首次空": lead.get("首次空节拍"),
        "先行拍数": lead.get("先行拍数"),
    }


def wait_health(c: Client, rec: Recorder, tries: int = 60) -> bool:
    for i in range(tries):
        try:
            st, data, ms = c.call("GET", "/api/health")
            if st == 200 and data.get("状态") == "正常":
                rec.step("健康探测", "GET", "/api/health", st, ms, data.get("服务", ""))
                return True
        except ConnectionError:
            time.sleep(1)
    return False


def check_budget_and_gates(rec: Recorder, c: Client, gates: dict, sim_ms: float | None, synth_ms: float | None):
    st, limits, ms = c.call("GET", "/api/limits")
    rec.step("机况预算", "GET", "/api/limits", st, ms)
    lim = (limits or {}).get("门槛", {})
    sim_lim = lim.get("仿真耗时", {}).get("上限毫秒", 15000)
    syn_lim = lim.get("综合耗时", {}).get("上限毫秒", 30000)
    if sim_ms is not None:
        rec.expect(sim_ms <= sim_lim, "仿真耗时不破预算", f"{sim_ms}ms ≤ {sim_lim}ms")
    if synth_ms is not None:
        rec.expect(synth_ms <= syn_lim, "综合耗时不破预算", f"{synth_ms}ms ≤ {syn_lim}ms")
    for name, g in (gates or {}).items():
        rec.expect(bool(g.get("通过")), f"门闩[{name}]通过", json.dumps(g, ensure_ascii=False)[:160])


def verify_export_text(rec: Recorder, export: dict, facts: dict):
    text = export.get("正文", "") or ""
    rec.expect("几乎空先于空=是" in text, "导出含「几乎空先于空=是」")
    rec.expect(f"线点 节拍{facts['线点节拍']} 水位{facts['线点水位']}" in text,
                "导出勾到中环线点拍", f"节拍{facts['线点节拍']} 水位{facts['线点水位']}")
    rec.expect("AE勾证JSON" in text, "导出含机器可勾 AE勾证JSON")
    machine_line = next((ln for ln in text.splitlines() if ln.startswith("AE勾证JSON ")), "")
    rec.expect(bool(machine_line), "导出 AE勾证JSON 行存在")
    if machine_line:
        try:
            machine = json.loads(machine_line[len("AE勾证JSON "):])
            r16m = machine.get("R16", {})
            rec.expect(r16m.get("线") == 3, "导出 R16 线值=3（未串用）")
            rec.expect([r["节拍"] for r in r16m.get("勾证拍", [])] == facts["先行节拍"],
                        "导出勾证拍与波迹同轮一致", str(r16m.get("先行拍数")))
            rec.expect(any(r.get("水位") == 3 and r.get("几乎空") == "是" and r.get("空") == "否"
                           for r in r16m.get("勾证拍", [])),
                        "导出能勾到水位三「几乎空且非空」拍")
        except json.JSONDecodeError as ex:
            rec.expect(False, "导出 AE勾证JSON 可解析", str(ex))
    rec.expect(bool(export.get("整包通过")), "导出整包门闩全过")


def run_path_a(c: Client) -> Recorder:
    rec = Recorder("A-仿真后核五面", c.base)
    if not wait_health(c, rec):
        rec.expect(False, "服务健康", "无法连接 /api/health，请先运行 tools/serve.sh")
        rec.write()
        return rec

    st, status0, ms = c.call("GET", "/api/status")
    rec.step("机况起点", "GET", "/api/status", st, ms,
             f"仿真{status0.get('仿真次数')} 综合{status0.get('综合次数')} 演阵{status0.get('演阵次数')}")

    # 1) 仿真
    st, sim_resp, ms = c.call("POST", "/api/sim/run")
    rec.step("跑仿真", "POST", "/api/sim/run", st, ms)
    sim = sim_resp.get("仿真", {}) if isinstance(sim_resp, dict) else {}
    rec.expect(st == 200 and sim.get("通过"), "仿真通过", sim.get("日志摘要", ""))
    rec.expect(sim.get("失败条数") == 0, "仿真失败条数=0", str(sim.get("失败条数")))
    rep = sim.get("几乎空时序") or {}
    rec.expect(rep.get("通过") is True, "仿真附带三档AE时序全绿", json.dumps(rep.get("分档", {}), ensure_ascii=False)[:200])
    for sel, line in (("0", 2), ("1", 3), ("2", 4)):
        seg = rep.get("分档", {}).get(sel, {})
        rec.expect(seg.get("几乎空线") == line and seg.get("通过"),
                    f"档{sel} 线值={line} 且时序过", f"实际线={seg.get('几乎空线')}")
    facts = r16_facts(rep)
    rec.expect(facts["线"] == 3 and facts["通过"], "中环 R16 线3核对通过", json.dumps(facts, ensure_ascii=False))
    rec.expect(facts["先行拍数"] >= 1 and facts["首次AE"] < facts["首次空"],
                "中环几乎空先于空（至少一拍AE且非空）", json.dumps(facts, ensure_ascii=False))
    rec.expect(facts["线点水位"] == 3 and facts["线点节拍"] in facts["先行节拍"],
                "水位三当拍点亮且非空", f"线点节拍={facts['线点节拍']}")
    sim_round = sim.get("轮次")
    rec.expect(bool(sim_round), "仿真有同轮轮次号", str(sim_round))

    # 2) 水位牌（与仿真同轮同行）
    st, level, ms = c.call("GET", "/api/level")
    rec.step("核水位牌", "GET", "/api/level", st, ms)
    last_row = (sim.get("节拍") or [])[-1] or {}
    rec.expect(level.get("轮次") == sim_round, "水位牌与仿真同轮",
                f"牌={level.get('轮次')} 仿={sim_round}")
    rec.expect(level.get("水位") == sim.get("末态水位"), "水位牌水位=仿真末态",
                f"{level.get('水位')} vs {sim.get('末态水位')}")
    rec.expect(level.get("空") == sim.get("末态空"), "水位牌空标志=仿真末态")
    rec.expect(level.get("几乎空") == last_row.get("几乎空"), "水位牌几乎空=波迹末拍同列",
                f"牌={level.get('几乎空')} 波迹={last_row.get('几乎空')}")
    rec.expect((level.get("几乎空时序") or {}).get("通过") is True, "水位牌携带AE核对全绿")

    # 3) 波迹
    st, wave, ms = c.call("GET", "/api/wave")
    rec.step("核波迹", "GET", "/api/wave", st, ms)
    rec.expect(wave.get("轮次") == sim_round, "波迹与仿真同轮", f"波={wave.get('轮次')}")
    rec.expect(len(wave.get("节拍") or []) == len(sim.get("节拍") or []), "波迹节拍数一致")
    rec.expect(wave.get("几乎空时序") == rep, "波迹AE报告与仿真同一份结论")
    wlast = (wave.get("节拍") or [])[-1] or {}
    rec.expect(wlast.get("几乎空") == level.get("几乎空") and wlast.get("空") == level.get("空"),
                "波迹末拍 AE/空 与水位牌一致")
    rec.expect(all("几乎空" in r and "空" in r for r in wave.get("节拍") or []),
                "波迹每行都有几乎空/空两列")

    # 4) 导出
    st, export, ms = c.call("GET", "/api/export/summary")
    rec.step("核导出", "GET", "/api/export/summary", st, ms, f"{len(export.get('正文',''))}字")
    verify_export_text(rec, export, facts)

    # 5) 演阵：A13 主验 + 邻档隔离
    st, d13resp, ms = c.call("POST", "/api/drill/run", {"编号": "A13"})
    rec.step("演阵 A13 中环几乎空先于空", "POST", "/api/drill/run", st, ms)
    d13 = d13resp.get("结果", {}) if isinstance(d13resp, dict) else {}
    rec.expect(d13.get("核对通过") is True, "A13 核对通过", d13.get("说明", ""))
    d13f = r16_facts({"分档": {"1": d13.get("几乎空核对") or {}}}) if d13.get("几乎空核对") else {}
    d13seg = d13.get("几乎空核对") or {}
    d13facts = r16_facts({"分档": {"1": d13seg}})
    rec.expect(d13facts.get("先行节拍") == facts["先行节拍"], "A13 核出的先行节拍与波迹一致",
                json.dumps(d13facts.get("先行节拍"), ensure_ascii=False))
    rec.expect(bool(d13.get("轮次")), "A13 结果带轮次")

    st, d02resp, ms = c.call("POST", "/api/drill/run", {"编号": "A02"})
    rec.step("邻演阵 A02 满写抑制", "POST", "/api/drill/run", st, ms)
    d02 = d02resp.get("结果", {}) if isinstance(d02resp, dict) else {}
    rec.expect(d02.get("核对通过") is True, "A02 满写抑制仍通过", d02.get("说明", ""))
    st, wave2, ms = c.call("GET", "/api/wave")
    rec.step("A02 后复查波迹AE列", "GET", "/api/wave", st, ms)
    r16_after_a02 = r16_facts(wave2.get("几乎空时序"))
    rec.expect(r16_after_a02["先行节拍"] == facts["先行节拍"] and r16_after_a02["通过"],
                "邻演阵满写抑制不改写本轮中环几乎空列", str(r16_after_a02["先行节拍"]))

    st, d15resp, ms = c.call("POST", "/api/drill/run", {"编号": "A15"})
    rec.step("切深环抽测 A15（线4）", "POST", "/api/drill/run", st, ms)
    d15 = d15resp.get("结果", {}) if isinstance(d15resp, dict) else {}
    seg15 = d15.get("几乎空核对") or {}
    rec.expect(d15.get("核对通过") is True and seg15.get("几乎空线") == 4
                and (seg15.get("先行核对") or {}).get("先行拍数") == 4,
                "深环按线4抽测通过（不串中环3）", d15.get("说明", ""))
    st, ae2, ms = c.call("GET", "/api/ae")
    rec.step("深环后查 /api/ae", "GET", "/api/ae", st, ms)
    r16_after_deep = r16_facts(ae2.get("几乎空时序"))
    r32 = (ae2.get("几乎空时序", {}).get("分档", {}).get("2", {}))
    rec.expect(r16_after_deep["先行节拍"] == facts["先行节拍"] and r16_after_deep["通过"],
                "切深环抽测不冲掉中环几乎空时序结论", str(r16_after_deep["先行节拍"]))
    rec.expect(r32.get("几乎空线") == 4 and r32.get("通过"), "深环结论独立保留（线4）")

    st, d14resp, ms = c.call("POST", "/api/drill/run", {"编号": "A14"})
    rec.step("浅环抽测 A14（线2）", "POST", "/api/drill/run", st, ms)
    d14 = d14resp.get("结果", {}) if isinstance(d14resp, dict) else {}
    seg14 = d14.get("几乎空核对") or {}
    rec.expect(d14.get("核对通过") is True and seg14.get("几乎空线") == 2
                and (seg14.get("先行核对") or {}).get("先行拍数") == 2,
                "浅环按线2抽测通过（不串中环3）", d14.get("说明", ""))

    # 6) 综合
    st, syn_resp, ms = c.call("POST", "/api/synth/run")
    rec.step("跑综合", "POST", "/api/synth/run", st, ms)
    syn = syn_resp.get("综合", {}) if isinstance(syn_resp, dict) else {}
    rec.expect(st == 200 and syn.get("通过"), "综合通过", syn.get("说明", ""))
    rec.expect(syn.get("锁存告警") == 0, "综合锁存告警=0", str(syn.get("锁存告警")))
    check_budget_and_gates(rec, c, syn_resp.get("门槛"), sim.get("耗时毫秒"), syn.get("耗时毫秒"))

    st, status1, ms = c.call("GET", "/api/status")
    rec.step("机况收尾", "GET", "/api/status", st, ms,
             f"仿真{status1.get('仿真次数')} 综合{status1.get('综合次数')} 演阵{status1.get('演阵次数')}")
    rec.expect(status1.get("仿真次数", 0) > status0.get("仿真次数", 0), "机况仿真次数往上走",
                f"{status0.get('仿真次数')} -> {status1.get('仿真次数')}")
    rec.expect(status1.get("综合次数", 0) > status0.get("综合次数", 0), "机况综合次数往上走",
                f"{status0.get('综合次数')} -> {status1.get('综合次数')}")
    rec.expect(status1.get("演阵次数", 0) >= status0.get("演阵次数", 0) + 4, "演阵次数累计",
                f"{status0.get('演阵次数')} -> {status1.get('演阵次数')}")
    rec.expect(status1.get("进程异常") == 0, "服务无进程异常", str(status1.get("进程异常")))
    rec.expect(status1.get("仿真器就绪") and status1.get("综合器就绪"), "工具链就绪")
    extras = {
        "中环线点/先行节拍": f"节拍{facts['线点节拍']}；先行 {facts['先行节拍']}；首空 {facts['首次空']}",
        "机况计数": f"仿真 {status0.get('仿真次数')}→{status1.get('仿真次数')}；"
                   f"综合 {status0.get('综合次数')}→{status1.get('综合次数')}；"
                   f"演阵 {status0.get('演阵次数')}→{status1.get('演阵次数')}",
    }
    return rec, extras


def run_path_b(c: Client) -> Recorder:
    rec = Recorder("B-演阵起手再接全链", c.base)
    if not wait_health(c, rec):
        rec.expect(False, "服务健康", "无法连接 /api/health")
        rec.write()
        return rec, {}

    st, status0, ms = c.call("GET", "/api/status")
    rec.step("机况起点", "GET", "/api/status", st, ms,
             f"仿真{status0.get('仿真次数')} 综合{status0.get('综合次数')} 演阵{status0.get('演阵次数')}")

    # 1) 从演阵起手：整批 15 条
    st, batch_resp, ms = c.call("POST", "/api/drill/run-all", {})
    rec.step("演阵整批起手", "POST", "/api/drill/run-all", st, ms,
             f"未过 {batch_resp.get('未过条数')}")
    rec.expect(st == 200, "run-all HTTP 200")
    rec.expect(batch_resp.get("未过条数") == 0, "整批演阵 15 条全过",
                f"未过={batch_resp.get('未过条数')}")
    rec.expect(batch_resp.get("整批通过") is True, "整批五门同轮全过")
    details = {d.get("编号"): d for d in batch_resp.get("明细", [])}
    rec.expect(len(details) == 15, "演阵条目=15（含 A13/A14/A15）", str(len(details)))
    for code, line, lead_n in (("A13", 3, 3), ("A14", 2, 2), ("A15", 4, 4)):
        d = details.get(code, {})
        seg = d.get("几乎空核对") or {}
        rec.expect(d.get("核对通过") is True and seg.get("几乎空线") == line
                    and (seg.get("先行核对") or {}).get("先行拍数") == lead_n,
                    f"{code} 演阵核对过（线{line} 先行{lead_n}拍）", d.get("说明", "")[:160])
    facts = r16_facts({"分档": {"1": (details.get("A13", {}).get("几乎空核对") or {})}})
    check_budget_and_gates(rec, c, batch_resp.get("门槛"), None, None)

    # 2) 接仿真
    st, sim_resp, ms = c.call("POST", "/api/sim/run")
    rec.step("接仿真", "POST", "/api/sim/run", st, ms)
    sim = sim_resp.get("仿真", {}) if isinstance(sim_resp, dict) else {}
    rep = sim.get("几乎空时序") or {}
    facts_sim = r16_facts(rep)
    rec.expect(sim.get("通过") and sim.get("失败条数") == 0 and rep.get("通过"),
                "仿真绿且AE全过", sim.get("日志摘要", ""))
    rec.expect(facts_sim["先行节拍"] == facts["先行节拍"], "仿真核出的中环先行节拍与演阵一致",
                str(facts_sim["先行节拍"]))
    sim_round = sim.get("轮次")

    # 3) 接综合
    st, syn_resp, ms = c.call("POST", "/api/synth/run")
    rec.step("接综合", "POST", "/api/synth/run", st, ms)
    syn = syn_resp.get("综合", {}) if isinstance(syn_resp, dict) else {}
    rec.expect(syn.get("通过") and syn.get("锁存告警") == 0, "综合无锁存通过", syn.get("说明", ""))
    check_budget_and_gates(rec, c, syn_resp.get("门槛"), sim.get("耗时毫秒"), syn.get("耗时毫秒"))

    # 4) 接波迹（与仿真同轮）
    st, wave, ms = c.call("GET", "/api/wave")
    rec.step("接波迹", "GET", "/api/wave", st, ms)
    rec.expect(wave.get("轮次") == sim_round, "波迹与刚跑仿真同轮", f"{wave.get('轮次')} vs {sim_round}")
    rec.expect(wave.get("几乎空时序") == rep, "波迹AE报告=仿真报告")
    rec.expect(any(r.get("几乎空") == "是" and r.get("空") == "否" and r.get("水位") == 3
                    for r in wave.get("节拍") or []), "波迹含水位三几乎空且非空拍")

    # 5) 接导出
    st, export, ms = c.call("GET", "/api/export/summary")
    rec.step("接导出", "GET", "/api/export/summary", st, ms)
    verify_export_text(rec, export, facts_sim)

    st, status1, ms = c.call("GET", "/api/status")
    rec.step("机况收尾", "GET", "/api/status", st, ms,
             f"仿真{status1.get('仿真次数')} 综合{status1.get('综合次数')} 演阵{status1.get('演阵次数')}")
    rec.expect(status1.get("仿真次数", 0) > status0.get("仿真次数", 0), "路径B仿真次数往上走")
    rec.expect(status1.get("综合次数", 0) > status0.get("综合次数", 0), "路径B综合次数往上走")
    rec.expect(status1.get("演阵次数", 0) >= status0.get("演阵次数", 0) + 15, "整批15演阵计数入账")
    rec.expect(status1.get("进程异常") == 0, "服务保持存活且无进程异常")
    extras = {
        "整批演阵": "15/15 通过（A13线3先行3拍、A14线2先行2拍、A15线4先行4拍）",
        "中环线点/先行节拍": f"节拍{facts_sim['线点节拍']}；先行 {facts_sim['先行节拍']}；首空 {facts_sim['首次空']}",
        "机况计数": f"仿真 {status0.get('仿真次数')}→{status1.get('仿真次数')}；"
                   f"综合 {status0.get('综合次数')}→{status1.get('综合次数')}；"
                   f"演阵 {status0.get('演阵次数')}→{status1.get('演阵次数')}",
    }
    return rec, extras


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", choices=["A", "B", "both"], default="both")
    ap.add_argument("--base", default=__import__("os").environ.get("RINGFIFO_BASE", "http://127.0.0.1:13020"))
    args = ap.parse_args()
    c = Client(args.base)
    rc = 0
    records = []
    if args.path in ("A", "both"):
        print("\n========== 验收路径 A：仿真 → 水位牌 → 波迹 → 导出 → 演阵 → 综合 ==========")
        rec_a, extras_a = run_path_a(c)
        out_a = rec_a.write()
        rec_a.append_md(out_a, extras_a)
        records.append((rec_a, out_a))
        rc += rec_a.failures
    if args.path in ("B", "both"):
        print("\n========== 验收路径 B：演阵 → 仿真 → 综合 → 波迹 → 导出 ==========")
        rec_b, extras_b = run_path_b(c)
        out_b = rec_b.write()
        rec_b.append_md(out_b, extras_b)
        records.append((rec_b, out_b))
        rc += rec_b.failures
    print("\n========== 汇总 ==========")
    for rec, out in records:
        print(f"路径 {rec.path_name}: 断言失败 {rec.failures}，transcript {out}")
    print("ACCEPTANCE", "ALL-PASS" if rc == 0 else f"FAILED({rc})")
    return 1 if rc else 0


if __name__ == "__main__":
    raise SystemExit(main())
