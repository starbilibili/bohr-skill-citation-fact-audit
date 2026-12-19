import copy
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
    import csv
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
    findings = [
        f"主张 {c['total_claims']} 条，问题 {c['total_findings']} 项，"
        f"待定 {c['pending_unavailable_count']} 条；数值与引用风险 {risk or '无'}，"
        f"人工复核 {pending or '无'}。"
    ]
    findings += [
        f"[{r['finding_id']}] {r['defect_summary']}（{r['claim_id'] or '全文'}）"
        for r in rec["findings"]
        if r["severity"] in S[:2]
    ][:2]
    return compile_final_reply_brief(
        status=mode,
        deliverables=["/app/output/" + n for n in ART + ["repro_audit.py"]],
        findings=findings,
        warnings_or_gaps=[str(u)[:110].rstrip("。；;") for u in rec["uncertainty"][:2]],
        next_cmd=(
            'python3 -B "$S/scripts/skill_runner.py" run-auto --work "$W" --resume-from execute'
            if mode != "complete"
            else ""
        ),
    )


RESULT_TRIGGER_BYTES = 72000
RESULT_TARGET_BYTES = 67000
INDEX_RESULT_FULL = "_index/result_full.json"

VERDICT_PRIORITY = {
    V[3]: 0,
    V[4]: 1,
    V[2]: 2,
    V[5]: 3,
    V[1]: 4,
    V[0]: 5,
}
SEVERITY_PRIORITY = {
    S[0]: 0,
    S[1]: 1,
    S[2]: 2,
    S[3]: 3,
}
CORE_RESULT_KEYS = frozenset({
    "case_id",
    "status",
    "summary",
    "conservation_summary",
    "audit_scope_summary",
    "uncertainty",
    "change_records",
})


def trim_fields(value, spec, root):
    "Project closed objects without modifying the verified ledgers."
    return prune_closed(value, spec, root)


def _utf8_bytes(obj):
    # write() appends a trailing newline to serialized JSON.
    return len(dump(obj).encode("utf-8")) + 1


def _worst_bytes(obj, schema):
    a = _utf8_bytes(obj)
    b = _utf8_bytes(with_status(obj, schema, True))
    return a if a >= b else b


def _clip_str(val, max_len=80):
    s = as_str(val)
    if len(s) <= max_len:
        return s
    return s[: max(1, max_len - 1)].rstrip() + "…"


def _schema_required_top(schema):
    req = set()
    for group in schema_choices(schema, schema):
        for spec in group:
            req.update(as_list(spec.get("required")))
    return req


def _schema_min_items(schema, prop):
    mins = [0]
    for sp in property_specs(schema, prop):
        d = deref(sp, schema)
        if isinstance(d, dict) and isinstance(d.get("minItems"), int):
            mins.append(d["minItems"])
    return max(mins)


def _item_required_keys(schema, prop):
    req = set()
    for sp in property_specs(schema, prop):
        d = deref(sp, schema)
        if not isinstance(d, dict):
            continue
        items_sp = d.get("items")
        if items_sp is not None:
            for grp in schema_choices(items_sp, schema):
                for sub in grp:
                    req.update(as_list(sub.get("required")))
    return req


def _bib_rank(item):
    if not isinstance(item, dict):
        return 2
    code = as_str(item.get("code")).lower()
    if any(t in code for t in ("ghost", "conflict", "retract", "errat", "mismatch", "withdraw")):
        return 0
    if "uncited" in code:
        return 1
    return 2


def _claim_rank(row):
    if not isinstance(row, dict):
        return (9, 9, 1, 1)
    return (
        VERDICT_PRIORITY.get(row.get("verdict"), 9),
        SEVERITY_PRIORITY.get(row.get("severity"), 9),
        0 if row.get("linked_finding_ids") else 1,
        0 if row.get("pending_human_confirmation") else 1,
    )


def _finding_rank(row):
    if not isinstance(row, dict):
        return (9, 9)
    return (
        SEVERITY_PRIORITY.get(row.get("severity"), 9),
        VERDICT_PRIORITY.get(row.get("verdict"), 9),
    )


def _top_k(items, k, rank_fn):
    if len(items) <= k:
        return list(items)
    ranked = sorted(enumerate(items), key=lambda pair: (rank_fn(pair[1]), pair[0]))
    return [item for _, item in ranked[: max(0, k)]]


def _compact_bib_items(items, k=25, max_str=64):
    selected = _top_k(items, k, _bib_rank)
    out = []
    for e in selected:
        if not isinstance(e, dict):
            out.append(e)
            continue
        row = {}
        for key in ("claim_id", "code", "key", "asset_id", "relpath"):
            if key in e and e[key] not in ("", None):
                row[key] = e[key]
        if e.get("reason"):
            row["reason"] = _clip_str(e["reason"], max_str)
        if e.get("signals"):
            row["signals"] = as_list(e["signals"])[:3]
        if e.get("years"):
            row["years"] = as_list(e["years"])[:3]
        out.append(row or {k2: (_clip_str(v2, max_str) if isinstance(v2, str) else v2) for k2, v2 in e.items()})
    return out


def _compact_facets(sc, *, minimal=False):
    if not isinstance(sc, dict):
        return sc
    out = dict(sc)
    clues = sc.get("norm_and_method_clues")
    if isinstance(clues, dict):
        compact_clues = {}
        for k, v in clues.items():
            if not isinstance(v, dict):
                compact_clues[k] = v
                continue
            if minimal:
                compact_clues[k] = {
                    kk: v[kk]
                    for kk in ("count", "needs_review")
                    if kk in v
                }
            else:
                item = dict(v)
                if isinstance(item.get("scanned_sections_anchor"), list):
                    anchors = item["scanned_sections_anchor"]
                    if len(anchors) > 3:
                        item["scanned_sections_anchor"] = anchors[:3] + [f"…(+{len(anchors) - 3})"]
                for lst_k in ("hits", "identifiers"):
                    if isinstance(item.get(lst_k), list) and len(item[lst_k]) > 4:
                        item[lst_k] = item[lst_k][:4] + [f"…(+{len(item[lst_k]) - 4})"]
                compact_clues[k] = item
        out["norm_and_method_clues"] = compact_clues
    checks = sc.get("checks")
    if isinstance(checks, dict):
        compact_checks = {}
        for k, ids in checks.items():
            if isinstance(ids, list):
                if minimal:
                    compact_checks[k] = [f"count={len(ids)}"] if ids else []
                elif len(ids) > 12:
                    compact_checks[k] = ids[:12] + [f"…(+{len(ids) - 12})"]
                else:
                    compact_checks[k] = ids
            else:
                compact_checks[k] = ids
        out["checks"] = compact_checks
    return out


def _slim_finding_item(row, item_req, *, level=1):
    if not isinstance(row, dict):
        return row
    if level == 1:
        out = dict(row)
        for qk in ("manuscript_quote", "source_quote"):
            if qk in out and isinstance(out[qk], str):
                out[qk] = _clip_str(out[qk], 80)
        for tk in ("rationale", "defect_summary", "recommended_action", "revision_suggestion"):
            if tk in out and isinstance(out[tk], str):
                out[tk] = _clip_str(out[tk], 90)
        if (
            "revision_suggestion" in out
            and "revision_suggestion" not in item_req
            and out.get("revision_suggestion") == out.get("recommended_action")
        ):
            out.pop("revision_suggestion", None)
        if isinstance(out.get("scanned_sections_anchor"), list) and "scanned_sections_anchor" not in item_req:
            anchors = out["scanned_sections_anchor"]
            if len(anchors) > 2:
                out["scanned_sections_anchor"] = anchors[:2] + [f"…(+{len(anchors) - 2})"]
        return out
    if level == 2:
        keep = {
            "finding_id", "issue_category", "severity", "claim_id", "verdict",
            "defect_summary", "manuscript_anchor", "source_anchor",
            "requires_human_confirmation",
        } | item_req
        out = {}
        for k, v in row.items():
            if k not in keep:
                continue
            if k in ("defect_summary", "manuscript_quote", "source_quote", "rationale", "recommended_action", "revision_suggestion") and isinstance(v, str):
                out[k] = _clip_str(v, 72)
            else:
                out[k] = v
        return out
    keep = {"finding_id", "issue_category", "severity", "claim_id", "verdict"} | item_req
    return {
        k: (_clip_str(v, 48) if isinstance(v, str) and k not in ("finding_id", "issue_category", "severity", "claim_id", "verdict") else v)
        for k, v in row.items()
        if k in keep
    }


def _slim_verdict_item(row, item_req, *, level=1):
    if not isinstance(row, dict):
        return row
    if level == 1:
        out = dict(row)
        if "claim_text" not in item_req:
            out.pop("claim_text", None)
        for qk in ("manuscript_quote", "source_quote"):
            if qk in out and isinstance(out[qk], str):
                out[qk] = _clip_str(out[qk], 80)
        for tk in ("evidence_basis", "uncertainty_note"):
            if tk in out and isinstance(out[tk], str):
                out[tk] = _clip_str(out[tk], 64)
        if isinstance(out.get("numeric_checks"), list) and "numeric_checks" not in item_req:
            mismatches = [nc for nc in out["numeric_checks"] if isinstance(nc, dict) and not nc.get("match")]
            if mismatches:
                out["numeric_checks"] = mismatches[:2]
            else:
                out.pop("numeric_checks", None)
        if isinstance(out.get("source_reliability"), list) and "source_reliability" not in item_req:
            out["source_reliability"] = [
                {kk: x.get(kk) for kk in ("key", "level") if x.get(kk) is not None}
                for x in out["source_reliability"][:2]
                if isinstance(x, dict)
            ]
        for ek in ("chain_flags", "uncertainty_note", "linked_finding_ids", "source_reliability"):
            if ek not in item_req and out.get(ek) in ([], ""):
                out.pop(ek, None)
        return out
    if level == 2:
        keep = {
            "claim_id", "verdict", "severity", "evidence_basis",
            "linked_finding_ids", "numeric_check_status", "pending_human_confirmation",
        } | item_req
        out = {}
        for k, v in row.items():
            if k not in keep:
                continue
            if k in ("evidence_basis", "manuscript_quote", "source_quote", "claim_text", "uncertainty_note") and isinstance(v, str):
                out[k] = _clip_str(v, 60)
            elif k in ("linked_finding_ids", "uncertainty_note") and k not in item_req and v in ([], ""):
                continue
            else:
                out[k] = v
        return out
    keep = {"claim_id", "verdict", "severity"} | item_req
    return {
        k: (_clip_str(v, 48) if isinstance(v, str) and k not in ("claim_id", "verdict", "severity") else v)
        for k, v in row.items()
        if k in keep
    }


def _compact_claims_list(items, verdict_rank_map, k=25, max_text=64):
    def rank_claim(item):
        cid = item.get("id") if isinstance(item, dict) else ""
        return verdict_rank_map.get(cid, (9, 9, 1, 1))

    selected = _top_k(items, k, rank_claim)
    out = []
    for c in selected:
        if not isinstance(c, dict):
            out.append(c)
            continue
        row = dict(c)
        if isinstance(row.get("text"), str):
            row["text"] = _clip_str(row["text"], max_text)
        out.append(row)
    return out


def compact_result(full_result, schema, *, trigger_bytes=RESULT_TRIGGER_BYTES, target_bytes=RESULT_TARGET_BYTES):
    "Deterministically enforce <= trigger_bytes while preserving schema validity and core summaries."
    worst_full = _worst_bytes(full_result, schema)
    if worst_full <= trigger_bytes:
        return full_result, False

    cur = copy.deepcopy(full_result)
    required_top = _schema_required_top(schema)
    protected_values = {
        k: full_result[k]
        for k in ("case_id", "conservation_summary")
        if k in full_result
    }
    base_partial_errs = len(validate_against_contract(full_result, schema))
    check_complete = not validate_against_contract(with_status(full_result, schema, True), schema)

    def _safe_apply(base, nxt):
        for k, val in protected_values.items():
            if k in base and nxt.get(k) != val:
                return base, False
        if len(validate_against_contract(nxt, schema)) > base_partial_errs:
            return base, False
        if check_complete and validate_against_contract(with_status(nxt, schema, True), schema):
            return base, False
        return nxt, True

    def _apply_key(base, key, mutator):
        if key not in base:
            return base, False
        nxt = dict(base)
        nxt[key] = mutator(copy.deepcopy(base[key]))
        return _safe_apply(base, nxt)

    pointer = dict(
        full_result=INDEX_RESULT_FULL,
        claim_matrix=MATRIX,
        findings_ledger=LEDGER,
        compacted=True,
        full_result_utf8_bytes=worst_full,
    )
    for key in ("detail_index", "_index_ref"):
        if key in cur:
            continue
        nxt = dict(cur)
        nxt[key] = pointer
        pruned = prune_closed(nxt, schema, schema)
        if key in pruned:
            cur, applied = _safe_apply(cur, pruned)
            if applied:
                break
    note = f"完整未删减结果已分流至 {INDEX_RESULT_FULL}，明细矩阵见 {MATRIX} 与 {LEDGER}。"
    if isinstance(cur.get("change_records"), list) and note not in cur["change_records"]:
        nxt = dict(cur)
        nxt["change_records"] = list(cur["change_records"]) + [note]
        cur, _ = _safe_apply(cur, nxt)

    verdict_rank_map = {}
    if isinstance(full_result.get("claim_verdicts"), list):
        for r in full_result["claim_verdicts"]:
            if isinstance(r, dict) and r.get("claim_id"):
                verdict_rank_map[r["claim_id"]] = _claim_rank(r)

    def under_budget():
        return _worst_bytes(cur, schema) <= target_bytes

    if under_budget():
        return cur, True

    # Stage 1: bibliography_consistency
    if isinstance(cur.get("bibliography_consistency"), list):
        min_bib = _schema_min_items(schema, "bibliography_consistency")
        cur, _ = _apply_key(
            cur,
            "bibliography_consistency",
            lambda xs: _compact_bib_items(xs, max(min_bib, 25), 64),
        )
    if under_budget():
        return cur, True

    # Stage 2: checked_facets_summary
    if isinstance(cur.get("checked_facets_summary"), dict):
        cur, _ = _apply_key(
            cur,
            "checked_facets_summary",
            lambda sc: _compact_facets(sc, minimal=False),
        )
    if under_budget():
        return cur, True

    # Stage 3a: findings gentle quote/span trim
    f_req = _item_required_keys(schema, "findings")
    if isinstance(cur.get("findings"), list):
        cur, _ = _apply_key(
            cur,
            "findings",
            lambda xs: [_slim_finding_item(x, f_req, level=1) for x in xs],
        )
    if under_budget():
        return cur, True

    # Stage 4a: claim_verdicts gentle quote/redundancy trim
    cv_req = _item_required_keys(schema, "claim_verdicts")
    if isinstance(cur.get("claim_verdicts"), list):
        cur, _ = _apply_key(
            cur,
            "claim_verdicts",
            lambda xs: [_slim_verdict_item(x, cv_req, level=1) for x in xs],
        )
    if under_budget():
        return cur, True

    # Stage 5a: claims compact Top-25
    if isinstance(cur.get("claims"), list):
        min_cl = _schema_min_items(schema, "claims")
        cur, _ = _apply_key(
            cur,
            "claims",
            lambda xs: _compact_claims_list(xs, verdict_rank_map, max(min_cl, 25), 64),
        )
    if under_budget():
        return cur, True

    # Stage 1b/2b/5b: further shrink bib, facets, claims
    if isinstance(cur.get("bibliography_consistency"), list):
        min_bib = _schema_min_items(schema, "bibliography_consistency")
        cur, _ = _apply_key(
            cur,
            "bibliography_consistency",
            lambda xs: _compact_bib_items(xs, max(min_bib, 10), 48),
        )
    if isinstance(cur.get("checked_facets_summary"), dict):
        cur, _ = _apply_key(
            cur,
            "checked_facets_summary",
            lambda sc: _compact_facets(sc, minimal=True),
        )
    if isinstance(cur.get("claims"), list):
        min_cl = _schema_min_items(schema, "claims")
        cur, _ = _apply_key(
            cur,
            "claims",
            lambda xs: _compact_claims_list(xs, verdict_rank_map, max(min_cl, 10), 48),
        )
    if under_budget():
        return cur, True

    # Stage 3b & 4b: stronger item slimming (preserving all rows)
    if isinstance(cur.get("findings"), list):
        cur, _ = _apply_key(
            cur,
            "findings",
            lambda xs: [_slim_finding_item(x, f_req, level=2) for x in xs],
        )
    if under_budget():
        return cur, True

    if isinstance(cur.get("claim_verdicts"), list):
        cur, _ = _apply_key(
            cur,
            "claim_verdicts",
            lambda xs: [_slim_verdict_item(x, cv_req, level=2) for x in xs],
        )
    if under_budget():
        return cur, True

    # Stage 6a: pending_human_confirmation & sources compaction
    if isinstance(cur.get("pending_human_confirmation"), list):
        min_ph = _schema_min_items(schema, "pending_human_confirmation")
        cur, _ = _apply_key(
            cur,
            "pending_human_confirmation",
            lambda xs: [
                dict(x, what_to_confirm=_clip_str(x.get("what_to_confirm"), 64))
                if isinstance(x, dict)
                else x
                for x in _top_k(
                    xs,
                    max(min_ph, 15),
                    lambda r: verdict_rank_map.get(r.get("claim_id") if isinstance(r, dict) else "", (9, 9, 1, 1)),
                )
            ],
        )
    if isinstance(cur.get("sources"), list):
        min_src = _schema_min_items(schema, "sources")
        cur, _ = _apply_key(
            cur,
            "sources",
            lambda xs: [
                {
                    kk: vv
                    for kk, vv in s.items()
                    if kk != "sha256" or s.get("status") != "ok"
                }
                if isinstance(s, dict)
                else s
                for s in _top_k(
                    xs,
                    max(min_src, 20),
                    lambda s: (
                        0 if isinstance(s, dict) and s.get("role") == MAN
                        else (1 if isinstance(s, dict) and (s.get("status") != "ok" or s.get("issues")) else 2)
                    ),
                )
            ],
        )
    if under_budget():
        return cur, True

    # Stage 6b: drop non-required auxiliary keys (preserving checked_facets_summary until last)
    for opt_k in (
        "bibliography_consistency",
        "claims",
        "pending_human_confirmation",
        "sources",
        "executive_summary",
        "rules_sha256",
        "scope_sha256",
    ):
        if opt_k in cur and opt_k not in required_top and opt_k not in CORE_RESULT_KEYS:
            nxt = dict(cur)
            nxt.pop(opt_k, None)
            cur, _ = _safe_apply(cur, nxt)
            if under_budget():
                return cur, True

    # Stage 6c: anomaly-first Top-K on findings then claim_verdicts (respecting minItems)
    min_f = _schema_min_items(schema, "findings")
    min_cv = _schema_min_items(schema, "claim_verdicts")
    for k in (50, 30, 20, 15, 10, 5):
        if isinstance(cur.get("findings"), list) and len(cur["findings"]) > max(min_f, k):
            cur, _ = _apply_key(
                cur,
                "findings",
                lambda xs, limit=max(min_f, k): _top_k(xs, limit, _finding_rank),
            )
            if under_budget():
                return cur, True
        if isinstance(cur.get("claim_verdicts"), list) and len(cur["claim_verdicts"]) > max(min_cv, k):
            cur, _ = _apply_key(
                cur,
                "claim_verdicts",
                lambda xs, limit=max(min_cv, k): _top_k(xs, limit, _claim_rank),
            )
            if under_budget():
                return cur, True

    # Stage 6d: minimal schema-required fields + extreme Top-K down to minItems
    if "checked_facets_summary" in cur and "checked_facets_summary" not in required_top and "checked_facets_summary" not in CORE_RESULT_KEYS:
        nxt = dict(cur)
        nxt.pop("checked_facets_summary", None)
        cur, _ = _safe_apply(cur, nxt)
        if under_budget():
            return cur, True

    if isinstance(cur.get("findings"), list):
        cur, _ = _apply_key(
            cur,
            "findings",
            lambda xs: [_slim_finding_item(x, f_req, level=3) for x in xs],
        )
    if isinstance(cur.get("claim_verdicts"), list):
        cur, _ = _apply_key(
            cur,
            "claim_verdicts",
            lambda xs: [_slim_verdict_item(x, cv_req, level=3) for x in xs],
        )
    if under_budget():
        return cur, True

    for k in (3, 1, 0):
        if isinstance(cur.get("findings"), list) and len(cur["findings"]) > max(min_f, k):
            cur, _ = _apply_key(
                cur,
                "findings",
                lambda xs, limit=max(min_f, k): _top_k(xs, limit, _finding_rank),
            )
            if under_budget():
                return cur, True
        if isinstance(cur.get("claim_verdicts"), list) and len(cur["claim_verdicts"]) > max(min_cv, k):
            cur, _ = _apply_key(
                cur,
                "claim_verdicts",
                lambda xs, limit=max(min_cv, k): _top_k(xs, limit, _claim_rank),
            )
            if under_budget():
                return cur, True

    # Stage 6e: cap huge uncertainty / audit_scope_summary.sections if still over target
    if isinstance(cur.get("uncertainty"), list) and len(cur["uncertainty"]) > max(1, _schema_min_items(schema, "uncertainty"), 5):
        min_u = max(1, _schema_min_items(schema, "uncertainty"))
        keep_n = max(min_u, 5)
        cur, _ = _apply_key(
            cur,
            "uncertainty",
            lambda xs: xs[:keep_n] if len(xs) <= keep_n else xs[: keep_n - 1] + [f"其余 {len(xs) - keep_n + 1} 项见 {INDEX_RESULT_FULL}"],
        )
    if isinstance(cur.get("audit_scope_summary"), dict) and isinstance(cur["audit_scope_summary"].get("sections"), list):
        secs = cur["audit_scope_summary"]["sections"]
        if len(secs) > 12:
            cur, _ = _apply_key(
                cur,
                "audit_scope_summary",
                lambda s: dict(s, sections=s["sections"][:10] + ["…(+" + str(len(s["sections"]) - 10) + ")"]), 
            )
    return cur, True


def project_full(rec, inv, schema, projection):
    sc = rec["checked_facets_summary"]
    c = rec["conservation_summary"]
    summary = "主张 " + str(c["total_claims"]) + "，问题 " + str(c["total_findings"]) + "，待定 " + str(c["pending_unavailable_count"])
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


def project(rec, inv, schema, projection):
    full_result = project_full(rec, inv, schema, projection)
    compacted, _ = compact_result(full_result, schema)
    return compacted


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


def write_full_index_if_needed(o, full_result, schema):
    full_path = o / INDEX_RESULT_FULL
    if _worst_bytes(full_result, schema) > RESULT_TRIGGER_BYTES:
        write(full_path, full_result)
        return True
    if full_path.is_file():
        full_path.unlink(missing_ok=True)
        idx_dir = full_path.parent
        if idx_dir.is_dir() and not any(idx_dir.iterdir()):
            idx_dir.rmdir()
    return False


def sync_full_result_index(o, inv, rec, schema, cand, success, ok, errors, out):
    full_path = o / INDEX_RESULT_FULL
    wrote_full = False
    if rec and inv and schema and cand:
        full_raw = project_full(rec, inv, schema, as_dict(cand.get("projection")))
        if _worst_bytes(full_raw, schema) > RESULT_TRIGGER_BYTES:
            try:
                full_out = (
                    with_status(full_raw, schema, success)
                    if ok
                    else downgrade(full_raw, schema, errors)
                )
            except Exception:
                full_out = dict(full_raw, status="partial", uncertainty=errors)
            write(full_path, full_out)
            wrote_full = True
    if _utf8_bytes(out) > RESULT_TRIGGER_BYTES:
        if not wrote_full:
            write(full_path, out)
            wrote_full = True
        if schema:
            out, _ = compact_result(
                out,
                schema,
                trigger_bytes=RESULT_TRIGGER_BYTES,
                target_bytes=RESULT_TRIGGER_BYTES,
            )
    if not wrote_full and full_path.is_file():
        full_path.unlink(missing_ok=True)
        idx_dir = full_path.parent
        if idx_dir.is_dir() and not any(idx_dir.iterdir()):
            idx_dir.rmdir()
    return out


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
    proj_dict = as_dict(proj)
    cand = compile_case(w, rec, draft, a.append_missing_claims, proj_dict)
    schema, _ = contract(inv["case"])
    full_result = project_full(rec, inv, schema, proj_dict)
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
    write_full_index_if_needed(o, full_result, schema)
    for k, v in exports(rec, cand).items():
        write(o / k, v)
    trace(w, "contract_compile", rec, cand, candidate_sha256=sha(w / "candidate.json"))
    write(o / "tool_trace.json", lines(w / "tool_trace.json"))
    print("partial; awaiting consistency audit")


if __name__ == "__main__":
    run(main)
