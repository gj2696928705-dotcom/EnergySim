# EnergySim 光储充微电网仿真与智能调度平台

本地演示版 0.3.0 使用“晴天办公园区”合成场景。全天 96 个 15 分钟时段，交流侧计量，单站离线仿真。无需密钥，不连接设备，不提供控制接口。

新增[日前协作工作区](docs/day-ahead.md)，可从策略对比页进入。默认离线，五角色实时展示邀约、驳回、重算和四景复核。可在同一邀约下比较 4 和 3 kW，选定后确认并导出复算。可选的模型 API 能提出不同的减量步数，需要服务端和页面分别启用。

## 首次启动（Windows PowerShell）

已验证的环境为 Python 3.13.5、Node.js 24.14.0 和 npm 11.9.0。首次安装需要访问依赖源。在项目根目录执行以下命令，创建 Python 虚拟环境并构建前端。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix web ci
npm.cmd --prefix web run build
.\start.cmd
```

打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。服务仅监听本机回环地址，在启动窗口按 Ctrl+C 停止。再次运行只需执行 `.\start.cmd`。如已启动同一服务，直接打开页面即可。

`start.cmd` 会检查 `.venv\Scripts\python.exe` 和 `web\dist\index.html`。两者都需要在本地生成。前端构建会先运行 TypeScript 类型检查，再用 Vite 生成静态文件。更改前端源码后请重新构建并刷新页面。

## 做一次复算

1. 打开页面，默认计算三种策略。切换 A、B、C，拖动时间轴或点“逐时明细”。回放只改变显示时刻。储能 SOC 与累计费用取所选时段末值。
2. 点击“导出结果”，先保存“场景 JSON”。也可导出各可行方案的逐时 CSV、汇总 CSV 和完整结果 JSON。
3. 把 EV-01 的离站从 16:00 提前到 11:00，点击“对比策略”。C 的电费应从 132.56 变为 148.56 元。修改后重算前，旧结果与导出保留原输入快照。
4. 点击“导入场景”，选择第 2 步的场景 JSON，点击“对比策略”。C 应恢复为 132.56 元。要编辑电价、可用光伏、基础负荷或并网限额，可展开“电价与功率曲线”，选择变量、时段和数值，再点“应用到所选时段”。
5. 对照下表检查结果。要逐段复核，可下载“完整结果 JSON”，再用下方的独立复核命令检查。

| 策略 | 购电量 kWh | 峰值 kW | 光伏消纳率 | 按时交付 | 电费 元 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A 随到随充，储能待机 | 250.0 | 30 | 33.33% | 2/2 | 184.00 |
| B 固定随到随充，仅优化储能 | 233.8 | 30 | 55.56% | 2/2 | 164.56 |
| C 联合优化车辆和储能 | 193.8 | 10 | 100.00% | 2/2 | 132.56 |

B、C 以各自约束下的全天分时购电费最低为目标。光伏先满足当前负荷，仅余量能充储，禁止网充与反送。同一最优费用允许多条轨迹。合成场景节费率不能外推到实际场站。

## 命令行复算与测试

在项目根目录另开 PowerShell 窗口。以下命令运行默认场景，将完整结果写入临时目录的新文件，再从原始输入和计划独立复算功率平衡、储能轨迹、车辆交付、电费和节费率。

```powershell
$env:PYTHONUTF8='1'
$run = Join-Path $env:TEMP ("energysim-" + [guid]::NewGuid() + ".json")
.\.venv\Scripts\python.exe -m backend examples\sunny.json --json $run
.\.venv\Scripts\python.exe -m backend.validation $run --input examples\sunny.json
```

要复核浏览器导出结果，将最后一条命令的 `$run` 换成完整结果文件路径，`--input` 指向对应的场景 JSON。复核器不调用求解器，不能证明最优性。默认要求三组方案均有可复算的计划，遇到缺失或违规时退出码为 1。可加 `--allow-partial` 检查其余方案和缺失项的空字段，至少需有一组有效计划。

以下命令分别运行后端测试、浏览器测试和源码指纹计算。Playwright 默认使用已安装的 Edge，也可设 `$env:BROWSER_CHANNEL='chrome'`。测试会复用 8765 端口上的服务，运行前请确认该端口空闲或正在运行本次构建的 EnergySim。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
npm.cmd --prefix web test
.\.venv\Scripts\python.exe tools\fingerprint.py
```

首次提交的源码 SHA-256 为 `d0bcd253d6bde2a74ec6667d61ec6f479344e15406efcd8ece6f98cc1f371249`。计算范围见 [tools/fingerprint.py](tools/fingerprint.py)，包括代码、测试、示例、依赖清单、启动脚本和 `.gitignore`。

## 数据与接口

- [examples/sunny.json](examples/sunny.json) 是默认合成场景。`version` 为场景格式版本 1。功率用 kW，电量用 kWh，价格用元/kWh，SOC 和效率为比例。`base_kw`、`pv_kw`、`price`、`grid_limit_kw` 均为 96 点数组。
- `orders` 为固定端口订单。`arrival` 包含起点，`departure` 不含终点，二者为 15 分钟时段编号，32 对应 08:00，96 对应当天结束。相同端口在重叠窗口内不能重复占用。接口限制为 64 单，功率、电量和电价取 0 至 1,000,000，效率大于 0 且不超过 1。
- `GET /api/example` 读取合成场景。`POST /api/validate` 与 `POST /api/compare` 都接收完整场景 JSON。前者返回规范化输入，后者包含 `scope`、输入快照、指纹和 `results.A/B/C`。`GET /openapi.json` 提供本机接口定义。
- 输入错误返回 HTTP 422，`detail` 为带字段路径的字符串。合法场景按策略返回 `rule`、`optimal`、`feasible`、`infeasible`、`timeout`、`invalid` 或 `error`。只有独立复核通过才附指标和曲线。A 不可行时无基准节费，基准费为 0 时仅显示差额。无光伏时消纳率为 `null`。
- `backend/simulation` 定义冻结输入和计划，`backend/strategies` 实现随到随充与共同优化模型，`backend/validation` 独立复算，`backend/api` 提供本机 API 与静态文件。`web/src` 包含 React、TypeScript、ECharts 和 SVG 界面。`tests` 与 `web/tests` 分别存放后端和浏览器测试。
