ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY

本文件为合成示意节选，仅展示 report.md 的七节结构与行文风格。
数值与结论均来自随包 minimal_case 演练，不代表任何真实论文。

# 引用与事实核验报告

## 一、审查范围与来源

审查对象为合成膜实验稿件，对照一份已发表来源与一份书目条目。
仅核对输入材料。来源编号可在结果文件中回查。

- manuscript.md · manuscript · readable
- cited_source_smith2023_vor.md · cited_source · readable
- refs.bib · bibliography · readable
- cited_source_jones2024_missing.md · cited_source · missing

## 二、检查覆盖

事实 / 引用 / 方法 / 统计 / 论证 / 规范

[章节 Abstract] [章节 Methods] [章节 Results] [章节 References]

## 三、主张核验

CL01 · supported_by_cited_source · 引句与对照段落双端定位一致。
CL02 · contradicted_by_cited_source · 数值差按 Decimal 精确复算。
CL08 · pending_source_unavailable · 对照全文缺失，诚实待定。

## 四、问题与修订建议

F01 · blocking_factual_error · 泄漏率方向与对照冲突，建议复核原始记录。
F03 · major_grounding_gap · 体外观察被外推到全部患者，建议限定范围。
F06 · advisory_suggestion · 书目年份与来源版本不一致，建议核对条目。

## 五、书目、版本与数值对账

差值按稿件减去对照计算，比例换算成小数。

[CL02] n 稿件120 对照96 差值 24 [来源:p1:para2:l3]
[CL02] p 稿件0.008 对照0.084 差值 -0.076 [来源:p2:para1:l1]

## 六、待人工确认与边界

不润色全文，不替代作者判断。未取得全文的内容保留待定。

CL08 source_unavailable · 请求 Jones 2024 全文后复核随访结论。

## 七、复核路径

原件 → 主张 → 引文 → 对照 → 台账 → 复核。
运行 repro_audit.py 复算矩阵与台账。原件核对见工具轨迹。
