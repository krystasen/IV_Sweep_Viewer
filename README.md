# IV Sweep Viewer

逐条浏览 I–V TDMS 曲线，在中心电压窗内计算电导、Difference、重合差和可选直线度指标。

**[下载 Windows x64 便携版 ZIP](https://github.com/krystasen/IV_Sweep_Viewer/releases/latest/download/IV_Sweep_Viewer-Windows-x64.zip)** · [所有版本](https://github.com/krystasen/IV_Sweep_Viewer/releases)

完整解压 ZIP 到可写目录，保留 `_internal`，双击 `IV_Sweep_Viewer.exe`。运行环境和 Rust 数值库均已包含，可离线运行。首次公开版在 Windows 11 x64 验证，EXE 尚未签名。

## 使用

打开文件夹后，↑ / ↓ 切换曲线，通过预筛的曲线默认保留。按 U 取消，按 G 恢复。程序在 EXE 旁的 `state` 文件夹保存人工选择。点击“导出已保留”可复制当前视图中的 G 文件。

输入文件需要一组 Bias / Current 通道，数值单位分别为 V 和 nA。预筛默认使用中心 ±0.1 V，要求 Difference ≤3、重合差 ≤10%。直线度可选择启用。
