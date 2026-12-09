# tools/ — 环队几乎空先于空 · 验证工具

所有工具只依赖 Python 标准库（`make_evidence.py` 与验收驱动除外的说明见下），
EDA 工具链优先用系统 `iverilog/yosys`；本机无 root 时 `make_evidence.py` 与
`serve.sh` 会自动兜底到用户态解包目录 `/tmp/eda`（PATH + LD_LIBRARY_PATH）。

## 一条命令复现全部证据与验收

```bash
# 0) （仅本机无系统 EDA 时）用户态工具链已解包在 /tmp/eda；若缺失需先准备 iverilog/yosys
# 1) 核对器自测：合成绿/红/拧花/改线值用例，11 项
python3 tools/test_ae_analyzer.py

# 2) 红/绿证据：真实编译运行当前正本（绿+综合）与三个变异副本（红），
#    同一套 backend/app/ae_check.py 判定；产物带毫秒时间戳，互不覆盖
PATH=/tmp/eda/usr/bin:$PATH LD_LIBRARY_PATH=/tmp/eda/usr/lib/x86_64-linux-gnu:/tmp/eda/usr/lib \
  python3 tools/make_evidence.py
# 期望末行：EVIDENCE ALL-GREEN-AND-RED-CAUGHT
# 索引：evidence/manifest.json；人读记录：evidence/红绿色态记录.md

# 3) 启动后端活服务（13020；自动注入 环队目录=/workspace 与 15000/30000ms 预算）
bash tools/serve.sh            # 前台；脱离会话可用：
setsid nohup bash tools/serve.sh > evidence/service.log 2>&1 < /dev/null &

# 4) （可选）生产页面边缘：8020 托管 frontend/dist 并反代 /api -> 13020
setsid nohup python3 tools/serve_frontend.py --port 8020 \
  > evidence/frontend.log 2>&1 < /dev/null &

# 5) 两条验收顺序（对活服务发真实 HTTP；transcript 落 evidence/acceptance/，
#    并追加 evidence/验收两轮记录.md）
python3 tools/acceptance.py --path both
#    也可单跑：--path A（仿真→水位牌→波迹→导出→演阵→综合）
#              --path B（演阵整批→仿真→综合→波迹→导出）
```

## 文件职责

| 文件 | 职责 |
| --- | --- |
| `test_ae_analyzer.py` | `ae_check` 纯函数自测：正确/同拍才亮/线点缺失/高水位误闪/改线值/列错位拧花，全部要求不反相 |
| `make_evidence.py` | 生成 `evidence/green|red/<slug>-<毫秒戳>/` 证据包（verdict.json、sim.log、compile.log、synth.log、mutation.diff、src/ 副本），重建 `evidence/manifest.json` 与 `evidence/红绿色态记录.md`。变异只改证据目录副本，工作树 RTL 正本不动 |
| `serve.sh` | 后端启动脚本（uvicorn `app.main:app`，0.0.0.0:13020），中文环境变量名经 `env` 注入 |
| `serve_frontend.py` | 生产构建静态托管 + `/api` 反代的本地边缘（与 `frontend/nginx.conf` 同构），端口 8020 |
| `acceptance.py` | 两条验收路径的 HTTP 驱动：同轮号、节拍/报告一致、导出 `AE勾证JSON` 可勾「几乎空且非空」拍、A13/A14/A15 线值不串档、A02 隔离、计数单调、预算与五门 |

## 关键确定性节拍（当前 TB，跨轮恒定）

- R08（sel=0，线 2，起点 8）：线点拍 **110**（水位 2），先行拍 110/111，首次空 112。
- R16（sel=1，线 3，起点 10，主验）：线点拍 **177**（水位 3、AE=是、空=否），先行拍 **177/178/179**，首次空 **180**。
- R32（sel=2，线 4，起点 20）：线点拍 **152**（水位 4），先行拍 152–155，首次空 156。
- 全量 ROW 181 行，TB 末行属于最后一个场景 R16（sel=1）。
