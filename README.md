# RackEye BMS 报告生成工具

RackEye 提供“一键式”脚本与图形界面两种方式，将 BMS 采集到的 Cell / Aux / Temp / Fault 等日志合并成单页 HTML 报告（可选导出 PDF、长图）。最新版本已经适配 2025 新格式日志（`Time,V1…`、温度直接以 ℃ 输出等），旧格式也保持兼容。

## 目录结构

请将脚本、`bms_mod/` 与数据目录放在同一层级：

```
run_bms_report.py
run_bms_report.bat / run_bms_report.ps1      # Windows 启动器（可选）
run_batch_gui.py / run_batch_gui.pyw         # GUI 批量工具
bms_mod/                                     # 模块代码
data/
  CellVoltageLogs/
  AuxDataLogs/
  Temp1Logs/ Temp2Logs/ Temp3Logs/           # 或散落的 TempXLog*.csv
  FaultLogs/                                 # 可选
```

> 新版上位机会额外导出 `StringDataLogs/`、`GlobalDataStoreLogs/`、`ConnectionLog_*.log` 等目录，目前脚本会忽略它们，不影响报告生成。

## 快速开始

### 命令行

```bash
python run_bms_report.py
```

脚本会在同级目录生成 `<start-time>_test.html`。若安装了 Playwright 或 WeasyPrint，会额外导出 `<start-time>_test.pdf` 与 `<start-time>_test.png`（整页长图）。

首次使用 Playwright 时需要：

```
pip install playwright
python -m playwright install chromium
```

### 图形界面（Batch GUI）

1. 双击 `run_batch_gui.pyw`（或 `python run_batch_gui.py --no-gui`）。
2. 将包含 `CellVoltageLogs/` 等目录的“数据根”拖入或添加，可一次处理多个批次。
3. 可为每个批次指定输出目录，程序会记住上一次选择的路径，方便下次直接复用。
4. 日志窗口会实时输出处理进度，完成后可直接打开结果文件夹。

## 数据格式要点

- **CellVoltage**：自动检测时间列是否在首列；若检测到旧格式（首列为索引、时间藏在第二列），会自动左移，避免把时间当作电压。
- **AuxData**：若 `Time` 缺失会自动用前后值补齐；`SystemSOC` 支持 0–100 或 0–1000（0.1%）两种写法。
- **Temp1/Temp2/Temp3**：会在计算前丢弃 `_Time` 为 NaT 的行，以免跨组合并时报 “null merge key”。
- **Fault**：日志放在 `FaultLogs/` 即可自动嵌入报告，并与充/放电结束事件匹配。

## 近期改动（2025）

- CellVoltage 表头智能识别：兼容 2025 新文件及旧文件，不再出现单体电压错位。
- Aux/Temp 时间轴容错：缺失时间戳会自动填充，避免 “Out of bounds nanosecond timestamp”。
- GUI 记忆输出目录：上一次选择的路径会在下次启动时自动填充。
- 报告首页增加“几分之 P / 几分之 C”功率提示、能量效率校验、故障匹配等摘要信息。

## 构建独立可执行文件（可选）

```bash
pyinstaller -F -n RackEyeReport run_bms_report.py \
  --collect-submodules matplotlib \
  --collect-data matplotlib \
  --add-data "bms_mod;./bms_mod"
```

注意事项：

- 若需中文字体，请确保运行环境可找到字体，或在 PyInstaller 中一并打包。
- 如遇 matplotlib 后端缺失，添加 `--hidden-import matplotlib.backends.backend_agg`。

---

英文版（`RackEye_en/`）提供同样的功能与目录结构，详见该目录下的 README。***
