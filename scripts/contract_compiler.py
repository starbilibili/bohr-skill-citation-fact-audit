from common import *
from finding_and_chain_reconciler import (
    checked,
    brief_line,
    check_text,
    verify_audit_numbers,
)

MATRIX = "claim_verification_matrix.csv"
LEDGER = "audit_findings_ledger.csv"
FIELDS = {
    MATRIX: "claim_id section manuscript_anchor claim_text citation_keys target_source_ids verdict severity evidence_basis source_anchor source_quote numeric_check_status pending_human_confirmation linked_finding_ids uncertainty_note".split(),
    LEDGER: "finding_id issue_category severity claim_id manuscript_anchor manuscript_quote source_or_data_ref source_anchor source_quote verdict defect_summary recommended_action revision_suggestion requires_human_confirmation".split(),
}
ART = [
    "result.json",
    "report.md",
    MATRIX,
    LEDGER,
    "tool_trace.json",
    "final_reply_brief.md",
]


def csvtext(name, rows):
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(FIELDS[name])
    for r in rows:
        writer.writerow(
            [
                compact(r[k]) if isinstance(r.get(k), list) else r.get(k, "")
                for k in FIELDS[name]
            ]
        )
    return buf.getvalue()


def repro(rec):
    return (
        '''"""Recompute counts and check the exported evidence ledgers."""
import json, csv, hashlib
from pathlib import Path
from collections import Counter
root=Path(__file__).resolve().parent
def read(name,expected):
    p=root/name
    if hashlib.sha256(p.read_bytes()).hexdigest()!=expected:raise ValueError(name)
    with p.open(encoding="utf-8",newline="") as stream:return list(csv.DictReader(stream))
'''
        + f"""claims=read("{MATRIX}","{digest(csvtext(MATRIX,rec['claim_verdicts']).encode())}")
issues=read("{LEDGER}","{digest(csvtext(LEDGER,rec['findings']).encode())}")
expected={rec["conservation_summary"]!r}
"""
        + """result=json.loads((root/"result.json").read_text(encoding="utf-8"))
if result.get("conservation_summary",expected)!=expected:raise ValueError("result drift")
for data,field,key in ((claims,"verdict","claims_by_verdict"),(issues,"severity","findings_by_severity"),(issues,"issue_category","findings_by_category")):
    counts=Counter(r[field] for r in data)
    if sum(expected[key].values())!=len(data) or any(counts[k]!=v for k,v in expected[key].items()):raise ValueError(field)
for data,field,key in ((claims,"claim_id","total_claims"),(issues,"finding_id","total_findings")):
    if len(set(r[field] for r in data))!=len(data) or len(data)!=expected[key]:raise ValueError(key)
print("verified",len(claims),len(issues))
"""
    )


def render(rec, inv, draft, append):
    rows = rec["claim_verdicts"]
    fs = rec["findings"]
    counts = rec["conservation_summary"]
    # Generated, already verified evidence lines may be embedded verbatim.
    certified = {brief_line(x) for x in rows + fs}
    check_text(
        "\n".join(line for line in draft.splitlines() if line not in certified),
        counts,
        rows,
    )
    sections = rec["checked_facets_summary"]
    lines = [
        "# 引用与事实核验报告",
        "## 一、审查范围与来源",
        rec["executive_summary"],
        draft,
        "仅核对输入材料。来源编号可在结果文件中回查。",
    ]
    lines.extend(
        a["asset_id"] + " · " + a["role"] + " · " + a["status"] for a in inv["assets"]
    )
    lines.extend(
        [
            "## 二、检查覆盖",
            " / ".join(F),
            " / ".join("[章节 " + x + "]" for x in sections["sections"]),
        ]
    )
    lines.extend(
        k
        + (
            " · 找到相关表述，需确认适用性"
            if x["count"]
            else " · 正文未检出，需核对是否适用"
        )
        for k, x in sections["norm_and_method_clues"].items()
    )
    for name, batch in [("## 三、主张核验", rows), ("## 四、问题与修订建议", fs)]:
        lines.append(name)
        for r in batch:
            s = brief_line(r)
            if s not in draft.splitlines() and (append or not draft):
                lines.append(s)
    lines += ["## 五、书目、版本与数值对账", "差值按稿件减去对照计算，比例换算成小数。"]
    for row in rows:
        for link in row["source_reliability"]:
            lines.append(" · ".join([row["claim_id"], link["level"], link["status"]]))
    for e in rec["bibliography_consistency"]:
        lines.append(
            " ".join(
                [
                    e["claim_id"],
                    e["code"],
                    e.get("reason") or "",
                    *as_list(e.get("signals")),
                    *as_list(e.get("years")),
                ]
            )
        )
    for r in rows:
        for x in r["numeric_checks"]:
            lines.append(
                f"[{r['claim_id']}] {x['metric']} 稿件{x['claim']} 对照{x['evidence']} 差值 {x['delta']} {x['anchor']}"
            )
    lines += [
        "## 六、待人工确认与边界",
        "不润色全文，不替代作者判断。未取得全文的内容保留待定。",
    ]
    for h in rec["pending_human_confirmation"]:
        lines.append(
            " ".join((h["claim_id"] + " " + h["reason_code"] + " · " + h["what_to_confirm"]).split())
        )
    lines += [
        "## 七、复核路径",
        "```mermaid",
        "flowchart LR",
        "  原件 --> 主张 --> 引文 --> 对照 --> 台账 --> 复核",
        "```",
        "运行 repro_audit.py 复算矩阵与台账。原件核对见工具轨迹。",
    ]
    return "\n\n".join(lines[:-6]) + "\n\n" + "\n".join(lines[-6:]) + "\n"


def brief(rec, mode):
    c = rec["conservation_summary"]
    risk = compact(
        [r["finding_id"] for r in rec["findings"] if r["severity"] in S[:2]], 3
    )
    pending = compact([r["claim_id"] for r in rec["pending_human_confirmation"]], 4)
    return f"""引用与事实核验 · {mode}
主张 {c['total_claims']}，问题 {c['total_findings']}，待定 {c['pending_unavailable_count']}。
数值与引用风险 {risk or '无'}。人工复核 {pending or '无'}。
""" + "".join("/app/output/" + n + "\n" for n in ART)


def trim_fields(value, spec, root):
    """Project closed objects without modifying the verified ledgers."""
    if not isinstance(spec, dict):
        return value
    spec = deref(spec, root)
    if isinstance(value, dict):
        props = as_dict(spec.get("properties"))
        extra = spec.get("additionalProperties", True)
        return {
            k: trim_fields(v, props.get(k, extra), root)
            for k, v in value.items()
            if k in props or extra is not False
        }
    if isinstance(value, list) and "items" in spec:
        return [trim_fields(x, spec["items"], root) for x in value]
    return value


def project(rec, inv, schema, projection):
    sc = rec["checked_facets_summary"]
    c = rec["conservation_summary"]
    summary = f"主张 {c['total_claims']}，问题 {c['total_findings']}，待定 {c['pending_unavailable_count']}"
    data = {
        k: v
        for k, v in rec.items()
        if k not in ("partial", "contract_values", "verification_sha256")
    }
    data.update(
        audit_scope_summary=dict(
            facets=F, sections=sc["sections"], strict_audit_only=True
        ),
        summary=summary,
        claims=[
            dict(
                id=r["claim_id"],
                text=r["verdict"] + " · " + r["evidence_basis"],
                manuscript_anchor=r["manuscript_anchor"],
                source_anchor=r["source_anchor"],
            )
            for r in rec["claim_verdicts"]
        ],
        sources=[
            {
                k: a.get(k)
                for k in ("asset_id", "relpath", "role", "status", "sha256", "issues")
            }
            for a in inv["assets"]
        ],
        change_records=["只读盘点、证据定位和数值核对。原件未改动。"],
    )
    root = deref(schema, schema)
    props = as_dict(root.get("properties"))
    for k, spec in props.items():
        spec = deref(as_dict(spec), schema)
        if k in (
            "summary",
            "uncertainty",
            "change_records",
            "sources",
            "claims",
            "findings",
            "claim_verdicts",
        ):
            original = data[k]
            choices = [
                original,
                c if k == "summary" else {"items": original},
                [summary] if k == "summary" else original,
                dump(original),
            ]

            for v in choices:
                candidate = trim_fields(v, spec, schema)
                if not validate_against_contract(candidate, spec, root=schema):
                    data[k] = candidate
                    break
    for k, v in rec["contract_values"].items():
        if k not in data:
            data[k] = v
    for k, path in projection.items():
        require(
            k
            not in (
                "case_id",
                "status",
                "conservation_summary",
                "claim_verdicts",
                "findings",
            )
            and path.startswith("$."),
            "unsafe projection",
        )
        val = data
        for bit in path[2:].split("."):
            val = val[int(bit)] if isinstance(val, list) else val[bit]
        data[k] = val
    return with_status(trim_fields(data, root, schema), schema, False)


def compile_case(w, rec, draft, append, projection):
    inv = inventory(w)
    schema, notes = contract(inv["case"])
    result = project(rec, inv, schema, projection)
    return dict(
        result=result,
        report=render(rec, inv, draft, append),
        draft=draft,
        append=append,
        projection=projection,
        advisory_issues=notes,
        reconcile_sha256=sha(w / "reconciled_audit.json"),
        verification_sha256=rec["verification_sha256"],
        rules_sha256=rec["rules_sha256"],
        scope_sha256=rec["scope_sha256"],
    )


def exports(rec, cand):
    return {
        "report.md": cand["report"],
        MATRIX: csvtext(MATRIX, rec["claim_verdicts"]),
        LEDGER: csvtext(LEDGER, rec["findings"]),
        "repro_audit.py": repro(rec),
        "final_reply_brief.md": brief(rec, "partial"),
    }


def batch(a):
    w = a.work
    inv = inventory(w)
    o = a.output
    require(o == Path(inv["output"]), "output mismatch")
    if a.case:
        require(
            readable(a.case).is_relative_to(inv["input"])
            and sha(a.case) == inv["case_sha256"],
            "case mismatch",
        )
    return w, o, inv


def main():
    p = parser("case", "output", "draft-report")
    p.add_argument("--append-missing-claims", action="store_true")
    p.add_argument("--projection")
    a = p.parse_args()
    w, o, inv = batch(a)
    proj = a.projection or "{}"
    proj = json.loads(proj) if proj.lstrip().startswith("{") else load(Path(proj))
    draft = readable(a.draft_report).read_text() if a.draft_report else ""
    rec = checked(w)
    cand = compile_case(w, rec, draft, a.append_missing_claims, as_dict(proj))
    seal(
        w,
        "draft_origin",
        (
            dict(path=str(readable(a.draft_report)), sha256=sha(a.draft_report))
            if a.draft_report
            else {}
        ),
    )
    seal(w, "candidate", cand)
    write(o / "result.json", cand["result"])
    for k, v in exports(rec, cand).items():
        write(o / k, v)
    trace(w, "contract_compile", rec, cand, candidate_sha256=sha(w / "candidate.json"))
    write(o / "tool_trace.json", lines(w / "tool_trace.jsonl"))
    print("partial; awaiting consistency audit")


if __name__ == "__main__":
    run(main)
