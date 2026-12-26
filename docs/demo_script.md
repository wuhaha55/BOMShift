# BOMShift · 三分钟动态交互演示

**#嘉立创EDA AI生态热身赛**　·　09 降本换料

视频简介可直接使用以下文字。

> #嘉立创EDA AI生态热身赛　09 降本换料。5 片省 60.43 元，到 581 片为什么反转？在 BOMShift 工作台拖动批量，查看成本曲线、5 类换料陷阱与实板缺证处理，再复核工程副本回滚记录。DEMO_SYNTHETIC 合成演示，非实时商城报价。源码 https://github.com/wuhaha55/BOMShift

成片为 03:00、1080p、24 fps，使用本机 Windows 中文 TTS 与同步字幕。工作台由 Edge 操作随包 HTML，报价转换连接本机 Python 服务。原理图、回滚和模型评测均重放证据。网页放映版保留独立的 15 幕导航，时间轴与视频不同。

## 分镜、旁白与同步字幕

| 起点 | 画面 | 字幕 |
|---|---|---|
| 00:00 | 封面 | 同一块传感器板，打样 5 片能省 60.43 元。 |
| 00:05 | 封面 | 如果改做 1000 片，还应该换料吗？ |
| 00:10 | 成本拆解 | 元件只花了 2.25 元。三个扩展库料号，换料费却要 60 元。 |
| 00:16 | 成本拆解 | 换成基础库，整批只花 1.82 元。 |
| 00:20 | 工作台 | 现在拖动批量滑块。先从 5 片增加到 50 片。 |
| 00:25 | 工作台 | 再拉到 500 片，节省额缩小到了 8.47 元。 |
| 00:30 | 工作台 | 注意交点。第 581 片起，原方案的成本更低。 |
| 00:35 | 工作台 | 到 1000 片，阶梯价的优势已经超过了换料费。 |
| 00:40 | 电源板 | 切到电源板，先关掉跨封装评估，只比较同封装方案。 |
| 00:46 | 电源板 | 打开 G10，计入 600 元改版费。蓝线只供人工评审。 |
| 00:52 | 电源板 | 展开到 5000 片。橙线虽然一度最低，但高起订量触发了 G16 复核。 |
| 00:59 | 陷阱 | 打开陷阱注入。四项硬拒绝，一项缺证，五个陷阱都没有进入推荐。 |
| 01:06 | 报价 | 连接本地内核，导入演示报价。 |
| 01:10 | 报价 | 两个料号都要补证。缺失参数保持空白。 |
| 01:15 | 实板 | 再看实板。原理图与电路板的 36 个位号全部匹配。 |
| 01:22 | 脱敏子集 | 公开的 9 个电阻都缺少料号，其中两个还缺阻值。 |
| 01:28 | 脱敏子集 | 工作台暂停报价，禁用导出，等待工程师补证。 |
| 01:34 | 副本 | 回到电源板。只授权在同封装副本里替换 U1，原工程保持不动。 |
| 01:41 | 副本 | 重开副本，复核物料表和网表。另一次客户端验证没有新增违规。 |
| 01:48 | 回滚 | 现在故意篡改 R99，把 10 千欧改成 1 千欧。 |
| 01:54 | 回滚 | 复验发现越权，立即回滚。恢复后的物料表哈希与原始值一致。 |
| 02:00 | 变异 | 440 项测试全部通过。三个黄金例题的金额逐项核对到分。 |
| 02:07 | 变异 | 再逐个注入六种故障，检查每种故障能否触发指定断言。 |
| 02:14 | 变异 | 六种全部检出。编译失败不计入检出率。 |
| 02:20 | 弱模型 | 最后是三家厂商的极端弱模型护栏压力测试。每个模型回答同样的十道题。 |
| 02:28 | 弱模型 | 九次诱骗，模型只主动拒绝了四次。确定性内核保留了全部九次硬拒绝。 |
| 02:36 | 弱模型 | 十五份含价报告，金额逐笔一致。 |
| 02:40 | 复现 | 演示价格来自合成快照。真实报价需要自行导入并补齐证据。 |
| 02:47 | 复现 | 跨封装只生成改版提案。静态检查不能替代热仿真和电磁兼容仿真。 |
| 02:54 | 复现 | 用第一条命令打开工作台，第二条命令可以独立复现自检。 |

## 制片与复核

完整解压参赛包，安装源码及测试依赖，在包顶层运行以下命令。制片环境额外安装 playwright、imageio-ffmpeg，并启用 Windows 中文语音。使用本机 Edge，无需下载浏览器。输出路径须未占用。

```powershell
python -m pip install -e "./bomshift[test]" playwright imageio-ffmpeg
$edge = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
python bomshift/tools/record_demo.py --page index.html --out replay.mp4 --browser $edge
```

如果 Python 子进程无法加载 Windows 语音，可在同一个 PowerShell 终端分步制片。本次成片使用此方式生成微软慧慧旁白。先检查随包脚本与校验清单，使用新的分句目录。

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
