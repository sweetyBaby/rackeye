RackEye CLI (Linux) 使用说明
============================

目录内容
--------
- RackEye_CLI        # 可执行文件
- README_linux.txt   # 本说明

在新机器准备环境（示例：Ubuntu）
------------------------------
1) 更新软件源  
   sudo apt update
2) 安装运行依赖（WeasyPrint/Playwright 所需）  
   sudo apt install -y libcairo2 libpango-1.0-0 libgdk-pixbuf-2.0-0 libffi-dev libxml2 libxslt1.1
3) 安装中文字体（避免中文方框）  
   sudo apt install -y fonts-noto-cjk
   # 或将自有 TTF/OTF 拷贝到 ~/.local/share/fonts 后运行 fc-cache -f
4) 可选：导出 PDF/PNG 需要浏览器内核  
   python3 -m pip install --user playwright  
   python3 -m playwright install chromium
5) 可选：保障英文管线的 tkinter 依赖  
   sudo apt install -y python3-tk

使用方法
--------
1) 给可执行文件执行权限  
   chmod +x RackEye_CLI
2) 查看帮助  
   ./RackEye_CLI --help
3) 仅生成中文报告（示例）  
   ./RackEye_CLI /path/to/data \
     --tables-dir /path/to/csv_tables \
     --output-dir /path/to/out_report_cn
4) 同时生成中英文报告（示例）  
   ./RackEye_CLI /path/to/data \
     --tables-dir /path/to/csv_tables \
     --output-dir /path/to/out_report_cn \
     --dual-en \
     --partner-outdir /path/to/out_report_en
5) 需要 PDF/PNG 时再加参数：  
   --export-pdf --export-png

当前范例（可直接参考）
----------------------
数据：      /home/zhihao/rackeye_run/data  
表格CSV：   /home/zhihao/rackeye_run/csv  
中文输出：  /home/zhihao/rackeye_run/out_report_cn  
英文输出：  /home/zhihao/rackeye_run/out_report_en  
命令：  
./RackEye_CLI /home/zhihao/rackeye_run/data \
  --tables-dir /home/zhihao/rackeye_run/csv \
  --output-dir /home/zhihao/rackeye_run/out_report_cn \
  --dual-en \
  --partner-outdir /home/zhihao/rackeye_run/out_report_en

说明
----
- 仅支持 x86_64 Linux（Ubuntu/WSL 已验证）。其它架构需重新打包。  
- 英文版管线已内置，无需额外仓库；如缺 tkinter，安装 python3-tk 可避免子进程告警。  
- 未安装字体时中文可能显示方块，不影响功能但建议安装字体。  
