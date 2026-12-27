# BOMShift · 实板脱敏电阻子集 · DEMO_SYNTHETIC 缺证核查

**DEMO_SYNTHETIC  /  DEMO_SYNTHETIC_no_price_v1  /  距评估时钟 0 天**

**DEMO_SYNTHETIC  /  jlc_smt_demo_202612_v1  /  距评估时钟 1 天**

评估时钟 2026-12-23T19:30:00+08:00，时效阈值 30 天。已选择离线模式 B。跳过副本写回与 DRC

包含合成演示数据，仅供算法验算。请勿用于采购或生产。

## 批量决策

可控子集口径（人民币）。净成本 = 元件买断费 − 余料残值 + 换料费 + 附加工艺费 + 改版费。共同工程、钢网和焊点费不计入。待核方案仅供估算。

| 批量 | 同封装决策 | 换料位号数 | 原成本 | 决策成本 | 节省 | L3 人工提案 |
| ---: | --- | ---: | ---: | ---: | ---: | --- |
| 5 | 暂停比较 | 0 | — | — | — | — |

G21 CSV 第 9 行 缺少 Value/Comment

G21 CSV 第 10 行 缺少 Value/Comment

## 5 片 · 暂停比较

注意 · INSUFFICIENT_EVIDENCE · 原始 BOM 或快照不完整，暂停成本比较

注意 · 首次指派：无原件价格，不计算 savings_cny

### 候选审查

| 方案 | 位号 | 原料 | 候选 | 判定 | 规则 | 证据与行动 |
| --- | --- | --- | --- | --- | --- | --- |
| 缺证测试 | R101 | — | C9907001 | 首次指派 · 缺证 | G02, G03, G04, G08, G14, G15, G16, G21, G07, G12 | G02 功率与电流降额，缺少 candidate.power_rating_w / G03 标称值与容差，缺少 candidate.tolerance_pct / G03 标称值与容差，缺少 candidate.tempco_ppm / G04 介质与温度等级，缺少 candidate.temp_min_c / G04 介质与温度等级，缺少 candidate.temp_max_c / G07 封装名称与焊盘几何，缺焊盘几何数据，仅能核对名称，需核实数据手册 / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_count / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_map / G11 高度与净空，未声明净空，高度增量未知 / G12 极性、Pin1 与卷带方向，候选卷带角度未知，核对 CPL 旋转角 / G14 库存覆盖需求与损耗，缺少 candidate.stock / G15 生命周期，缺少 candidate.eol_status / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.tape_length_mm / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.library_tier、candidate.price_tiers、candidate.moq、candidate.mpq / G21 必查字段缺失，首次指派：原 BOM 无 LCSC，仅按 BOM 已声明需求与候选完整规格核验 / G21 必查字段缺失，需补齐或核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct / 首次指派：无原件 LCSC/价格，不计算单价差或伪造 savings / 请依据原始 BOM、数据手册及有效快照核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct |
| 缺证测试 | R102 | — | C9907001 | 首次指派 · 缺证 | G02, G03, G04, G08, G14, G15, G16, G21, G07, G12 | G02 功率与电流降额，缺少 candidate.power_rating_w / G03 标称值与容差，缺少 candidate.tolerance_pct / G03 标称值与容差，缺少 candidate.tempco_ppm / G04 介质与温度等级，缺少 candidate.temp_min_c / G04 介质与温度等级，缺少 candidate.temp_max_c / G07 封装名称与焊盘几何，缺焊盘几何数据，仅能核对名称，需核实数据手册 / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_count / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_map / G11 高度与净空，未声明净空，高度增量未知 / G12 极性、Pin1 与卷带方向，候选卷带角度未知，核对 CPL 旋转角 / G14 库存覆盖需求与损耗，缺少 candidate.stock / G15 生命周期，缺少 candidate.eol_status / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.tape_length_mm / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.library_tier、candidate.price_tiers、candidate.moq、candidate.mpq / G21 必查字段缺失，首次指派：原 BOM 无 LCSC，仅按 BOM 已声明需求与候选完整规格核验 / G21 必查字段缺失，需补齐或核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct / 首次指派：无原件 LCSC/价格，不计算单价差或伪造 savings / 请依据原始 BOM、数据手册及有效快照核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct |
| 缺证测试 | R103 | — | C9907001 | 首次指派 · 缺证 | G02, G03, G04, G08, G14, G15, G16, G21, G07, G12 | G02 功率与电流降额，缺少 candidate.power_rating_w / G03 标称值与容差，缺少 candidate.tolerance_pct / G03 标称值与容差，缺少 candidate.tempco_ppm / G04 介质与温度等级，缺少 candidate.temp_min_c / G04 介质与温度等级，缺少 candidate.temp_max_c / G07 封装名称与焊盘几何，缺焊盘几何数据，仅能核对名称，需核实数据手册 / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_count / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_map / G11 高度与净空，未声明净空，高度增量未知 / G12 极性、Pin1 与卷带方向，候选卷带角度未知，核对 CPL 旋转角 / G14 库存覆盖需求与损耗，缺少 candidate.stock / G15 生命周期，缺少 candidate.eol_status / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.tape_length_mm / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.library_tier、candidate.price_tiers、candidate.moq、candidate.mpq / G21 必查字段缺失，首次指派：原 BOM 无 LCSC，仅按 BOM 已声明需求与候选完整规格核验 / G21 必查字段缺失，需补齐或核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct / 首次指派：无原件 LCSC/价格，不计算单价差或伪造 savings / 请依据原始 BOM、数据手册及有效快照核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct |
| 缺证测试 | R104 | — | C9907001 | 首次指派 · 缺证 | G02, G03, G04, G08, G14, G15, G16, G21, G07, G12 | G02 功率与电流降额，缺少 candidate.power_rating_w / G03 标称值与容差，缺少 candidate.tolerance_pct / G03 标称值与容差，缺少 candidate.tempco_ppm / G04 介质与温度等级，缺少 candidate.temp_min_c / G04 介质与温度等级，缺少 candidate.temp_max_c / G07 封装名称与焊盘几何，缺焊盘几何数据，仅能核对名称，需核实数据手册 / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_count / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_map / G11 高度与净空，未声明净空，高度增量未知 / G12 极性、Pin1 与卷带方向，候选卷带角度未知，核对 CPL 旋转角 / G14 库存覆盖需求与损耗，缺少 candidate.stock / G15 生命周期，缺少 candidate.eol_status / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.tape_length_mm / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.library_tier、candidate.price_tiers、candidate.moq、candidate.mpq / G21 必查字段缺失，首次指派：原 BOM 无 LCSC，仅按 BOM 已声明需求与候选完整规格核验 / G21 必查字段缺失，需补齐或核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct / 首次指派：无原件 LCSC/价格，不计算单价差或伪造 savings / 请依据原始 BOM、数据手册及有效快照核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct |
| 缺证测试 | R105 | — | C9907001 | 首次指派 · 缺证 | G02, G03, G04, G08, G14, G15, G16, G21, G07, G12 | G02 功率与电流降额，缺少 candidate.power_rating_w / G03 标称值与容差，缺少 candidate.tolerance_pct / G03 标称值与容差，缺少 candidate.tempco_ppm / G04 介质与温度等级，缺少 candidate.temp_min_c / G04 介质与温度等级，缺少 candidate.temp_max_c / G07 封装名称与焊盘几何，缺焊盘几何数据，仅能核对名称，需核实数据手册 / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_count / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_map / G11 高度与净空，未声明净空，高度增量未知 / G12 极性、Pin1 与卷带方向，候选卷带角度未知，核对 CPL 旋转角 / G14 库存覆盖需求与损耗，缺少 candidate.stock / G15 生命周期，缺少 candidate.eol_status / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.tape_length_mm / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.library_tier、candidate.price_tiers、candidate.moq、candidate.mpq / G21 必查字段缺失，首次指派：原 BOM 无 LCSC，仅按 BOM 已声明需求与候选完整规格核验 / G21 必查字段缺失，需补齐或核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct / 首次指派：无原件 LCSC/价格，不计算单价差或伪造 savings / 请依据原始 BOM、数据手册及有效快照核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct |
| 缺证测试 | R106 | — | C9907002 | 首次指派 · 缺证 | G02, G03, G04, G08, G14, G15, G16, G21, G07, G12 | G02 功率与电流降额，缺少 candidate.power_rating_w / G03 标称值与容差，缺少 candidate.tolerance_pct / G03 标称值与容差，缺少 candidate.tempco_ppm / G04 介质与温度等级，缺少 candidate.temp_min_c / G04 介质与温度等级，缺少 candidate.temp_max_c / G07 封装名称与焊盘几何，缺焊盘几何数据，仅能核对名称，需核实数据手册 / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_count / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_map / G11 高度与净空，未声明净空，高度增量未知 / G12 极性、Pin1 与卷带方向，候选卷带角度未知，核对 CPL 旋转角 / G14 库存覆盖需求与损耗，缺少 candidate.stock / G15 生命周期，缺少 candidate.eol_status / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.tape_length_mm / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.library_tier、candidate.price_tiers、candidate.moq、candidate.mpq / G21 必查字段缺失，首次指派：原 BOM 无 LCSC，仅按 BOM 已声明需求与候选完整规格核验 / G21 必查字段缺失，需补齐或核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct / 首次指派：无原件 LCSC/价格，不计算单价差或伪造 savings / 请依据原始 BOM、数据手册及有效快照核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct |
| 缺证测试 | R107 | — | C9907002 | 首次指派 · 缺证 | G02, G03, G04, G08, G14, G15, G16, G21, G07, G12 | G02 功率与电流降额，缺少 candidate.power_rating_w / G03 标称值与容差，缺少 candidate.tolerance_pct / G03 标称值与容差，缺少 candidate.tempco_ppm / G04 介质与温度等级，缺少 candidate.temp_min_c / G04 介质与温度等级，缺少 candidate.temp_max_c / G07 封装名称与焊盘几何，缺焊盘几何数据，仅能核对名称，需核实数据手册 / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_count / G08 引脚编号与功能逐脚匹配，缺少 candidate.pin_map / G11 高度与净空，未声明净空，高度增量未知 / G12 极性、Pin1 与卷带方向，候选卷带角度未知，核对 CPL 旋转角 / G14 库存覆盖需求与损耗，缺少 candidate.stock / G15 生命周期，缺少 candidate.eol_status / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.tape_length_mm / G16 MOQ、MPQ 与最小上机长度，缺少 candidate.library_tier、candidate.price_tiers、candidate.moq、candidate.mpq / G21 必查字段缺失，首次指派：原 BOM 无 LCSC，仅按 BOM 已声明需求与候选完整规格核验 / G21 必查字段缺失，需补齐或核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct / 首次指派：无原件 LCSC/价格，不计算单价差或伪造 savings / 请依据原始 BOM、数据手册及有效快照核对 candidate.eol_status、candidate.library_tier、candidate.moq、candidate.mpq、candidate.pin_count、candidate.pin_map、candidate.power_rating_w、candidate.price_tiers、candidate.stock、candidate.tape_length_mm、candidate.temp_max_c、candidate.temp_min_c、candidate.tempco_ppm、candidate.tolerance_pct |
| 缺证测试 | R108 | — | — | 缺证 | G21 | G21 CSV 第 9 行 缺少 Value/Comment / 请核对 CSV 原行与位号，补齐字段并消除冲突后重新导入。 |
| 缺证测试 | R109 | — | — | 缺证 | G21 | G21 CSV 第 10 行 缺少 Value/Comment / 请核对 CSV 原行与位号，补齐字段并消除冲突后重新导入。 |

## 来源与 SHA-256

bom · 0de3223cbdd118561579762def7b9a3e1b940eac79db143829d0840e0300dce4

catalog · 57518b3bdfd056e10177ec7c0c7614d452e0c89b45c8eefd624a353c965249b6

constraints · 5deda1dd1b3f62d99c0456e2ec4ddfcf72524ef20036f53724ef85a81ed7f39e

plans · 4b6ebde91723aa68f64b6e764eca21a98ec58237b498ebf53893a48e3d58c8dc

gate_policies_20261222_v1 · 4ab7c06cf27c2a72e761efa5d1d195892be2d3dfa3642c6e4a245e208c80f0b4

DEMO_SYNTHETIC_no_price_v1 · 222449f95037176c9e765b2a010a6712b7620465adca4e38d4a4bd9be41115ca

jlc_smt_demo_202612_v1 · 314c73047dbe4afbb061b3c05b5ff2d81ec1293ed7b6dbfb26d72f54662966ab
