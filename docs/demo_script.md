# BOMShift · 三分钟动态交互演示

**#嘉立创EDA AI生态热身赛**　·　09 降本换料

视频简介可直接使用以下文字。

> #嘉立创EDA AI生态热身赛　09 降本换料。打样省钱的方案到量产还划算吗？拖动滑块看成本反转，再上传一份板级清单，核对贴装费用、换料门禁和报价接力。金额均来自合成演示。

全片 180 秒，1920 × 1080，24 fps。片头 10 秒、片尾 15 秒使用放映页，共约 14%。中间 155 秒为 Edge 操作本地工作台。字幕和旁白共用下表，每句持续到下一时间点，最后一句止于 03:00。

复现整单时使用 Case 1 的 BOM、器件快照、约束与候选。脚本在内存中生成合成报价，将 C95001 单价设为 1.00 元，MOQ 和 MPQ 均为 10，库存为 50000。该数据仅供演示，不写入真实料号模板。

## 分镜、旁白与同步字幕

| 起点 | 画面 | 字幕 |
|---|---|---|
| 00:00 | 话题封面 | 打样 5 片能省 60.43 元，量产时还值得换吗？ |
| 00:05 | 传感器板 | 先看一块传感器板，比较两套用料。 |
| 00:10 | 三步上手 | 选板、调批量、查门禁，三步走完一次分析。 |
| 00:13 | 聚焦批量 | 从 5 片开始，先看换料费。 |
| 00:19 | 拖到 50 | 增加到 50 片，基础库方案仍然占优。 |
| 00:25 | 拖到 500 | 做到 500 片，节省额缩小到 8.47 元。 |
| 00:31 | 拖到交点 | 第 581 片起，原方案靠阶梯价反超。 |
| 00:38 | 拖到 1000 | 到 1000 片，维持原料更省钱。 |
| 00:44 | 电源板 | 再看电源板，换封装可能需要改板。 |
| 00:48 | 关闭 G10 | 关掉 G10，先排除跨封装方案。 |
| 00:52 | 展开曲线 | 只比同封装时，切换点在 1626 片。 |
| 00:57 | 打开 G10 | 再打开 G10，计入 600 元改版费。 |
| 01:02 | 对比曲线 | 蓝线只供人工评审，不能直接写回。 |
| 01:06 | 回到小批 | 回到 5 片。 |
| 01:09 | 打开我的 BOM | 点击第一步，分析自己的清单。 |
| 01:13 | 上传 BOM | 上传物料表，保留位号和装配状态。 |
| 01:17 | 上传报价 | 这份演示报价只更新一种电阻。 |
| 01:21 | 展开证据 | 有了价格，还要核实能不能换。 |
| 01:24 | 器件快照 | 先选器件规格快照。 |
| 01:27 | 工程约束 | 再加上工程约束。 |
| 01:30 | 候选方案 | 指定同组器件的替代方案。 |
| 01:34 | 本机分析 | 先核算买料和换料支出。 |
| 01:39 | 整单开关 | 打开整单估算，缺少焊点数就暂停。 |
| 01:43 | 填写焊点数 | 每板填入二十四个焊点，重新计算。 |
| 01:48 | 对比金额 | 原方案 143.80 元，入选方案 63.82 元。 |
| 01:53 | 成本构成 | 工程费和焊点费都能在成本条里核对。 |
| 01:58 | 点击第三步 | 点第三步看门禁。 |
| 02:01 | 位号审查 | 逐行核对入选料号。 |
| 02:04 | 回到条件栏 | 再试一组陷阱。 |
| 02:07 | 关闭整单 | 切回换料成本。 |
| 02:10 | 陷阱拦截 | 更便宜的候选，也要先过硬门禁。 |
| 02:14 | 滚动门禁表 | 四项被拒绝。 |
| 02:17 | 缺证行 | 另有一项缺耐压证据，暂停推荐。 |
| 02:21 | 返回顶部 | 最后看报价接力。 |
| 02:24 | 报价导入 | 可以先把报价单独转换成快照。 |
| 02:28 | 选择文件 | 选取刚才使用的演示报价文件。 |
| 02:32 | 转换成功 | 查看待核状态，按清单补证。 |
| 02:36 | 用于我的 BOM 分析 | 点击这个按钮，报价直接带入分析页。 |
| 02:40 | 文件回填 | 不用重选文件，下一步就能复算。 |
| 02:45 | 话题与复现 | 片中金额均为合成示例，请用实际导出的报价复核。 |
| 02:52 | 自检命令 | 打开本地工作台试一块板，也可以运行自检，复核门禁和金额。 |

## 制片与复核

完整解压参赛包，安装源码及测试依赖，在包顶层运行以下命令。制片环境额外安装 playwright、imageio-ffmpeg，并启用 Windows 中文语音。使用本机 Edge，无需下载浏览器。输出路径须未占用。

```powershell
python -m pip install -e "./bomshift[test]" playwright imageio-ffmpeg
$edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
python bomshift/tools/record_demo.py --page index.html --browser $edge --dry-run
python bomshift/tools/record_demo.py --page index.html --out replay.mp4 --browser $edge
```

如果 Python 子进程无法加载 Windows 语音，可在同一个 PowerShell 终端分步制片。先检查随包脚本与校验清单，使用新的分句目录。

```powershell
python bomshift/tools/record_demo.py --prepare-voice voice
$voiceScript = Get-Content bomshift/tools/speak_demo.ps1 -Raw -Encoding UTF8
Push-Location voice
try { powershell.exe -NoProfile -NonInteractive -Command $voiceScript } finally { Pop-Location }
python bomshift/tools/record_demo.py --page index.html --out narrated.mp4 --browser $edge --clips voice
```

单独复算离线版可在源码目录执行以下命令。第二条指令在 Edge 中逐批计算成本分项、决策与门禁，对照 Python 生成的摘要。

```powershell
python tools/build_workbench.py --out out/check/workbench.html --proofs out/check/proofs.json
python tools/verify_workbench.py --page out/check/workbench.html --proofs out/check/proofs.json --browser $edge
```

可从网页的证据清单打开各案例报告和 M6 回滚记录。客户端记录见 `evidence/client-run.json`，三厂商评测原答见 `bomshift/evals/llm_bench/records`。视频不向原工程写入，也不发起外部模型请求。
