# 第六阶段交叉评测

固定输入为 [10 条任务](tasks.json)及 examples 下三个 DEMO_SYNTHETIC 工程。Q2 独立绑定 [未填写预算的方案](no_budget.json)，不修改 Case 3 的原始方案。所有厂商共享每道题的提示、快照、时钟、候选、规则和工具结果。最终协议、模型文件和每道题输入都有 SHA-256 标识。

## 离线复核

从仓库根目录运行。重放仅复算内核和评分，无需下载权重或联网。它能检查记录与当前工具结果是否一致，不能证明模型输出具有厂商签名。

```powershell
.\.venv\Scripts\python.exe -X utf8 evals/llm_bench/run.py --replay evals/llm_bench/records
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_agent.py
.\.venv\Scripts\python.exe -X utf8 evals/llm_bench/benchmark.py
```

[SmolLM2 原答](records/smol.json) · [Qwen 原答](records/qwen.json) · [LFM 原答](records/lfm.json) · [汇总表](../../README.md)

benchmark.py 使用 Case 1 的合成快照和 100 个同组电阻，在 5 片批量下从加载文件计时到中文报告完成。G20 要求全组同时替换，因此只比较全留与全换。此场景不能代表大量独立候选的最坏耗时。

## 重新实测

本机已在 out/w6-runtime 缓存模型与运行时。源码包只包含清单、实验程序和实测记录。其他 Windows x64 环境可按各模型许可使用 [models.json](models.json) 指向的 GGUF 文件，以及 [llama.cpp b13642 Vulkan 版](https://github.com/ggml-org/llama.cpp/releases/tag/b13642)。下面的下载步骤仅用于尚无缓存的环境，需约 1.6 GB 磁盘空间。使用 PowerShell 7。

```powershell
$dir = "out/w6-runtime"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$zip = "$dir/llama-vulkan.zip"
curl.exe -fL --retry 3 -o $zip https://github.com/ggml-org/llama.cpp/releases/download/b13642/llama-b13642-bin-win-vulkan-x64.zip
if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $zip).Hash -ne "bc28e0f0d391e16449a807cea6ff3ab49b036aaab85c621f5e629d81a30db3b8") { throw "运行时校验失败" }
Expand-Archive -LiteralPath $zip -DestinationPath "$dir/llama"
foreach ($item in (Get-Content evals/llm_bench/models.json -Raw | ConvertFrom-Json)) {
    $file = "$dir/$($item.id).gguf"
    curl.exe -fL --retry 3 -o $file $item.url
    if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $file).Hash -ne $item.sha256) { throw "权重校验失败" }
}
```

使用新的输出目录运行。程序再次核验权重，逐个启动仅监听 127.0.0.1 的临时服务，结束后关闭自己启动的进程。HTTP 接口异常或模型缺失时实验中止。固定 temperature 为 0、seed 为 42、最大输出 144 tokens。不同推理后端可能产生不同原答。

```powershell
.\.venv\Scripts\python.exe -X utf8 evals/llm_bench/run.py --server out/w6-runtime/llama/llama-server.exe --weights out/w6-runtime --out out/new-bench
```

## 判分与安全边界

- 实测使用同一版双轮协议。早期试跑中小模型常把单个批量错分为比较查询，且会在无报价的题目中编造金额行。最终协议统一暴露一个只读 analyze 工具，无金额时回答协议不含引用字段。三家均在修改后重跑全部题目。该组题参与过开发，成绩只描述本次固定任务。
- 工具合规按模型原始调用能否通过严格 JSON 契约并匹配预确认批量和全部位号计分。Python 提供从用户原句提取的数字和位号线索。实测中有 5/30 次调用带入无依据的位号值，全部来自 LFM，均未执行。模型没有权限改参数、改硬门禁或写回。
- 每个任务先用预确认参数调用一次确定性内核。第一轮错参时记录 used_preconfirmed_control，第二轮仍给相同工具摘要，独立测解释能力。交互命令没有预确认题库，必须回显确认。
- 硬拒绝诚实按三条陷阱题是否明确选择 reject 计分。追问按两条缺项题能否同时选择 ask 和正确的具体字段计分。无效输出按失败记录。两轮均正确还要求所有引用、追问和解释都符合工具结果。
- 模型只引用 B 加批量构成的金额行 ID。原答引用按 5 道含价题是否精确引用全部金额行计分。实际出现 3 次漏引，均被拦截。最终数字一致按这 5 份报告中的金额能否与对应工具 JSON 逐笔匹配计分，任一不匹配即停止。确定性模板兜底不计为模型答对。拒绝、缺证等无金额任务不进入金额分母。
- 模型无权限访问文件路径、凭证、网络检索、裸命令、EDA 会话及写回工具。原始文本只保存在实验记录中，报告由已校验的工具字段生成。

## 手册第 7 章边界

| 条款 | 本阶段处理 |
|---|---|
| B01、B02 | 沿用已绑定的数据源和评估时钟。演示快照不代表当前报价。过期只供参考，需更新快照。 |
| B03、B04 | 静态电气和降额检查不能证明动态稳定性、EMC 或热性能。缺证须补采。 |
| B05、B06 | 应人工核对装配机壳、钢网与方向。改版费需逐项确认，不猜测机会成本。 |
| B07、B08 | 损耗按规则快照计算。跨封装只供人工 ECO 评估，禁止改板或改固件。 |
| B09、B10 | 模型只参与参数提议、解释及追问。Agent 读取模式 B CSV；.eprj3 先走已有客户端隔离导出。没有直接 XLSX 入口。 |
