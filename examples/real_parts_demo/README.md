# 四个真实料号的导入练习

2026-12-26 对照立创商城 LCSC 商品页核对型号和规格。四个位号各自独立，封装不同的两件不能直接互换。

| 品牌与规格 | 0603 | 0805 |
|---|---|---|
| 厚声 UNI-ROYAL · 10 kΩ ±1% | [C25804](https://www.lcsc.com/product-detail/C25804.html) | [C17414](https://www.lcsc.com/product-detail/C17414.html) |
| 国巨 YAGEO · 100 nF ±10% 50 V X7R | [C14663](https://www.lcsc.com/product-detail/C14663.html) | [C49678](https://www.lcsc.com/product-detail/C49678.html) |

在本地工作台「我的 BOM」上传 bom.csv。用商城或 SMT 配单的同一份导出填写 quotes_template.csv 中留空的人民币单价、实时库存、MOQ、MPQ、库类型和带时区的采集时间，再上传报价。表格软件请将封装列设为文本以保留前导零。

核对日期不能代替报价时间。空白模板不会产生报价。要评估换料，另行指定候选料号并补齐规格与工程约束。

## 公开网页参考区间（2026-12-26）

基础库 [C25804](https://www.lcsc.com/product-detail/C25804.html) 约 0.004–0.011 元/颗，[C14663](https://www.lcsc.com/product-detail/C14663.html) 约 0.010–0.020 元/颗。以上为项目提供的历史参考区间，非实时官网结算价。商品链接用于核对型号。实际价格随数量和订单变化，模板不预填价格或库存。

1. 从商城或 SMT 配单导出人民币报价为 `quotes.csv`，保留实际采集时间和时区。
2. 运行 `bomshift import-catalog --input quotes.csv --out out/real-quotes`，使用新目录，查看缺证清单。
3. 运行 `bomshift ui`，在「报价导入」转换同一份 CSV，点击「用于我的 BOM 分析」，选择 `bom.csv` 并核算。
