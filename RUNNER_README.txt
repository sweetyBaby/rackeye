
RackEye 一键报告运行指南
========================

概述
----
`run_bms_report.py` / `.bat` / `.ps1` 提供“一键”命令行入口，将 `CellVoltageLogs / AuxDataLogs / Temp1~3Logs / FaultLogs` 等目录合并为单页 HTML（可选导出 PDF 和长图）。新版脚本已自动兼容 2025 新格式（`Time,V1...`、温度直接以 ℃ 输出）与旧格式（需要左移表头、温度需 `/10` 的 CSV）。

目录布局
--------
请把以下文件放在同一层级：

```
run_bms_report.py
run_bms_report.bat / run_bms_report.ps1      # Windows 启动器
bms_mod/                                     # 解压得到的模块
data/
  CellVoltageLogs/
  AuxDataLogs/
  Temp1Logs / Temp2Logs / Temp3Logs          # 或散落的 TempXLog*.csv
  FaultLogs/（可选）
```

> 说明：上位机若额外生成 `StringDataLogs/`、`GlobalDataStoreLogs/`、`ConnectionLog_*.log` 等目录，可保持原状；当前版本会忽略它们。

运行方式
--------
1. Windows 推荐双击 `run_bms_report.bat`；Linux/macOS 直接执行 `python run_bms_report.py`。
2. 默认输出 `<start-time>_test.html` 与同名 PDF/PNG（若系统已安装 Playwright 或 WeasyPrint）。首次使用 Playwright 时需要：
   ```
   pip install playwright
   python -m playwright install chromium
   ```
3. 若只生成 HTML，可忽略上一步；导出失败不会影响 HTML 结果。

Batch GUI（可选）
----------------
若需批量、可视化操作，可运行 `run_batch_gui.pyw`（或 `python run_batch_gui.py --no-gui`）：
1. 在 GUI 中添加一个或多个“数据根目录”（含 `CellVoltageLogs/` 等子目录）。
2. 为每个批次选择输出位置，程序会记住最近一次使用的目录。
3. 进度日志会实时滚动，完成后可直接打开生成的报告。

PyInstaller（可选打包）
-----------------------
从当前目录执行：
```
pyinstaller -F -n RackEyeReport run_bms_report.py ^
  --collect-submodules matplotlib ^
  --collect-data matplotlib ^
  --add-data "bms_mod;./bms_mod"
```
注意事项：
- 若报告需要中文字体，请确保运行环境具备相应字体，或在打包时一并加入。
- 如遇 matplotlib 后端缺失，追加 `--hidden-import matplotlib.backends.backend_agg`。
- 打包后的 EXE 如未加 `--add-data`，仍需把 `bms_mod/` 放在同级目录。
