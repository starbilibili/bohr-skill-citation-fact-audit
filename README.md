# 引用与事实核验

在包根目录用 Python 3.9+ 运行。所有主流程仅需标准库，无需联网。默认尝试已安装的 PDF 后端，纯标准库模式可禁用它们。

```sh
python3 -B examples/run_minimal_demo.py
python3 -B scripts/self_check.py --stdlib-only
```

## 从输入到签发

工作区和输出区必须互相独立，并位于输入树外。推荐使用单入口状态机 `scripts/skill_runner.py`，一条命令端到端跑到签发与独立复算。正式审查按 SKILL.md 在核验后复核语义并补写工单专用判断。

```sh
I=/input
W=/app/work
O=/app/output
python3 -B scripts/skill_runner.py run-auto --input "$I" --work "$W" --output "$O" --case "$I/case.json" --task "$I/task.md" --stdlib-only
python3 -B scripts/skill_runner.py status --work "$W"
```

单入口提供 10 个子命令：`bootstrap`、`inventory`、`inspect`、`plan`、`execute`、`reconcile`、`compile`、`audit`、`status`、`run-auto`。`status` 给出下一步 `next_cmd`；`run-auto --resume-from execute` 从指定步骤续跑；`execute --rollback-to plan` 清理下游产物后重跑。`execute` 自动做还原校验并预填 `$W/payload_template.json`（别名 `payload_skeleton.json`），无需手写 plan.json。

原有分脚本 CLI 全部向后兼容，例如：

```sh
python3 -B scripts/audit_corpus_inventory.py --input "$I" --case "$I/case.json" --work "$W" --output "$O" --stdlib-only
python3 -B scripts/claim_and_citation_mapper.py --work "$W"
python3 -B scripts/evidence_grounding_verifier.py --work "$W" --rollback-verify
python3 -B scripts/finding_and_chain_reconciler.py --work "$W" --payload "$W/payload_template.json"
python3 -B scripts/contract_compiler.py --work "$W" --case "$I/case.json" --output "$O" --append-missing-claims
python3 -B scripts/consistency_auditor.py --work "$W" --case "$I/case.json" --output "$O"
```

## 三步替换自己数据

1. 换输入：把自己的稿件、被引来源全文、`refs.bib` 与工单 `case.json`/`task.md` 放进一个独立输入目录（结构参照 `examples/minimal_case/`），工单里写清 `case_id`、`output_contract` 与专门检查项。
2. 跑单入口：`python3 -B scripts/skill_runner.py run-auto --input <输入目录> --work <新工作区> --output <新输出区> --case <输入目录>/case.json`。工作区与输出区必须是输入树外的新目录。
3. 复核签发：按 `status` 提示用 `inspect` 分页核对两端引句，编辑 `audit_payload.json` 副本补语义判断后 `reconcile`→`compile`→`audit`；退 2 时读 `reconcile_errors.json`/`gate_report.json` 一次修完再重跑。

## 交付与维护

result.json 按工单投影。report.md 给出七节报告。claim_verification_matrix.csv 保存主张，audit_findings_ledger.csv 保存问题。tool_trace.json 保留复跑命令，final_reply_brief.md 提供短答。附带的 repro_audit.py 校验两个 CSV 的字节和分类守恒。原件复查另需工作目录和输入树，轨迹可能包含路径，外发前审查隐私。

退出 2 时查看 gate_report.json 或 reconcile_errors.json。修正上游后重跑下游。退出 0 也可能为 partial，须阅读人工确认清单。
规则配置采用 JSON 兼容 YAML。更改规则后重新建锁并跑自检。Schema 实现覆盖常用本地引用与组合类型，不解析远端引用。
分句、版本匹配、跨段语义和显著性推断均需人查。无 OCR，不破译非空密码，不访问外部文献库。未命中仅表示指定范围内未检出。
