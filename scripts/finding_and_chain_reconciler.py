"""Conservation, provenance and review-language checks."""

from common import *
from evidence_grounding_verifier import (
    verified,
    scope,
    ground,
    corpus,
    GHOST,
    CONFLICT,
    SECONDARY,
    WITHDRAWAL,
    NUM,
)

SHORT = "supported partially_supported unsupported_or_overstated contradicted wrong_source pending_unavailable".split()
ACTIONS = [
    "核对记录并保留可追溯原始值",
    "补充版本、对象与适用范围",
    "限定推断范围，明确研究设计的局限",
    "核对分母、方向和原始记录后更正冲突",
    "补齐一手出处并核对书目信息",
    "取得可读全文后复核",
]
LABEL = {
    "numeric mismatch": "报告值与对照读数冲突",
    "population extrapolation": "体外或小样本证据不足以外推总体",
    "uncontrolled causal claim": "缺少对照，因果解释不足",
    GHOST: "正文引文未在书目中找到",
    SECONDARY: "转引缺少可复核的一手证据",
    CONFLICT: "引文元信息冲突",
    WITHDRAWAL: "书目有撤稿标记，未取得全文，需核对撤稿公告",
    "direction or polarity mismatch": "方向或否定关系冲突",
    "withdrawal signal": "来源有撤回标记",
    "limited overlap or version caveat": "范围或版本仍有限定条件",
    "no matching concept in best passage": "最接近的段落未对应核心概念",
}


def totals(rows, fs):
    def group(items, key, labels):
        counts = Counter(x[key] for x in items)
        require(not set(counts) - set(labels), "unknown " + key)
        return {k: counts[k] for k in labels}

    vs = group(rows, "verdict", V)
    ss = group(fs, "severity", S)
    cats = group(fs, "issue_category", F)
    require(
        sum(vs.values()) == len(rows)
        and sum(ss.values()) == sum(cats.values()) == len(fs),
        "conservation",
    )
    return dict(
        total_claims=len(rows),
        total_findings=len(fs),
        claims_by_verdict=vs,
        findings_by_severity=ss,
        findings_by_category=cats,
        **{
            k + "_count": n
            for k, n in zip(SHORT + S, list(vs.values()) + list(ss.values()))
        },
    )


def template(ev, sc):
    fs = []
    for r in ev["claim_verdicts"]:
        v = r["verdict"]
        b = r["evidence_basis"]
        if v in (V[0], V[5]):
            continue
        cat = (
            F[2]
            if b == "uncontrolled causal claim"
            else (
                F[4]
                if b == "population extrapolation"
                else (
                    F[5]
                    if b in (SECONDARY, CONFLICT, WITHDRAWAL)
                    else (
                        F[1]
                        if v != V[3]
                        else (
                            F[3]
                            if any(x["metric"] == "p" for x in r["numeric_checks"])
                            else F[0]
                        )
                    )
                )
            )
        )
        f = {
            k: r[k]
            for k in "claim_id manuscript_anchor manuscript_quote source_anchor source_quote source_or_data_ref verdict severity bibliography_check_proof".split()
            if k in r
        }
        action = ACTIONS[V.index(v)]
        fs.append(
            dict(
                **f,
                finding_id=f"F{len(fs)+1:02}",
                issue_category=cat,
                defect_summary=LABEL.get(b, b),
                rationale=b,
                recommended_action=action,
                revision_suggestion=action,
                requires_human_confirmation=r["pending_human_confirmation"],
            )
        )
    for f in as_list(ev["overlay"].get("findings")):
        fs.append(dict(f, finding_id=f"F{len(fs)+1:02}"))
    return dict(
        claim_verdicts=ev["claim_verdicts"],
        findings=fs,
        pending_human_confirmation=ev["pending_human_confirmation"],
        checked_facets=F,
        checked_sections=sc["sections"],
        uncertainty=["仅核对给定材料，语义与统计假设仍需专业复核"],
        contract_values={},
    )


def flat_counts(counts):
    return {
        **counts,
        **counts["claims_by_verdict"],
        **counts["findings_by_severity"],
        **counts["findings_by_category"],
    }


def verify_audit_numbers(text, counts, rows):
    errors = []
    tot = flat_counts(counts)
    aliases = {
        "总主张数|主张总数|主张数|主张|claim|claims": "total_claims",
        "总问题数|问题总数|问题数|问题|错误|缺陷|finding|findings": "total_findings",
        "完全支持|支持": "supported_count",
        "部分支持": "partially_supported_count",
        "不支持|过度外推": "unsupported_or_overstated_count",
        "矛盾|反驳": "contradicted_count",
        "错引": "wrong_source_count",
        "待定|不可用": "pending_unavailable_count",
        "阻断级|阻断": "blocking_factual_error_count",
        "重大": "major_grounding_gap_count",
        "规范问题": "academic_norm_defect_count",
        "建议性": "advisory_suggestion_count",
    }
    names = {n: k for group, k in aliases.items() for n in group.split("|")}
    names.update({k: k for k, v in tot.items() if isinstance(v, int)})
    labels = "|".join(sorted(names, key=len, reverse=True))

    total = r"(?:总计|合计|共计|共|总共)(?:发现|有|计入|检查|核验|覆盖)?"
    field = r"(?:总主张数|主张总数|主张数|总问题数|问题总数|问题数|" + "|".join(
        k for k in names if k in tot
    ) + ")"
    # Preserve the numeric slots of explicit totals when removing prose units.
    count_pattern = re.compile(
        rf"(?:(?P<label>{labels})\s*(?:{total}\s*(?:为|[:：=])?|[:：=]|数为|为|有|is\b)\s*"
        rf"|(?P<field>{field})\s*"
        rf"|{total}\s*(?P<prefix>{labels})\s*[:：=]?\s*"
        rf"|(?P<severity>阻断级?|重大|建议性|部分支持|完全支持)\s*(?=\d+\s*[条项个]))"
        r"(?P<n>\d+)(?!\d|\.\d)(?!\s*[年月日天类页节章%])",
        re.I,
    )
    before = re.compile(
        rf"{total}\s*(\d+)\s*(?:个|条|项|处)?\s*({labels})", re.I
    )

    def check(label, n):
        if int(n) != tot[names[label.lower()]]:
            errors.append("invalid count " + label + " " + n)

    row_index = {x["claim_id"]: x for x in rows}
    for line in text.splitlines():
        ids = re.findall(r"CL\d+", line)
        selected = [row_index[r] for r in ids if r in row_index]
        for r in selected:
            for k in ("manuscript_quote", "source_quote"):
                if r[k]:
                    line = line.replace(" ".join(r[k].split()), " ")
        line = re.sub(
            r"\[D(?:[0-9a-f]{10}|embedded)[^\]\n]*:(?:l\d+-l\d+|col\d+(?:-\d+)?)\]|D[0-9a-f]{10}\b|…\(\+\d+\)|\[(?:section|章节) [^\]\n]+\]",
            " ", line,
        )
        if len(ids) > 1:
            # Each metric must follow its own claim, even within a single sentence.
            for part in re.split(r"(?=CL\d+)", line):
                if part:
                    errors.extend(verify_audit_numbers(part, counts, rows))
            continue
        slots = {m.start("n") for m in count_pattern.finditer(line)}
        slots.update(m.start(1) for m in before.finditer(line))

        def strip_prose(m):
            # A year or a classifier can also be the literal value of a total.
            if any(i in slots for i in range(*m.span())):
                return m[0]
            if m[0][0].isdigit() and re.search(
                r"(?:(?<![a-z])(?:n|p|mean|ratio|difference|effect)\s*[=<>:≤≥]+|"
                r"样本量|均值|差值|人数|比例)\s*(?:为|[=:：])?\s*$",
                line[:m.start()], re.I,
            ):
                return m[0]
            return "·"

        line = re.sub(TAX["whitelist"], strip_prose, line, flags=re.I)

        def reverse_count(m):
            check(m[2], m[1])
            return " "

        def forward_count(m):
            check(next(x for x in m.groups()[:-1] if x), m["n"])
            return " "

        line = before.sub(reverse_count, line)
        line = count_pattern.sub(forward_count, line)
        if selected:
            for m in re.finditer(
                r"(?<![a-z])(n|p|mean|ratio|difference|effect)\s*=\s*(" + NUM + r")", line, re.I
            ):
                values = [
                    c[k][1:]
                    for r in selected
                    for c in r["numeric_checks"]
                    if c["metric"] == m[1].lower()
                    for k in ("claim", "evidence")
                ]
                if m[2] not in values:
                    errors.append("wrong metric " + m[0])
        allowed = {
            n
            for r in selected
            for c in r["numeric_checks"]
            for k in ("claim", "evidence", "delta")
            for n in re.findall(NUM, c[k])
        }
        for n in re.findall(NUM, line):
            if n not in allowed:
                errors.append("unverified number " + n)
    return errors


def check_text(value, counts, rows):
    errors = overclaim_scan(value)
    for s in prose(value):
        if re.search(
            "原(?:文献?|件|论文)(?:中)?(?:未提及|没有|无此|未曾|没写|不含|未报告|未涉及|未发现|未给出)",
            s,
        ) and any(x["verdict"] == V[5] for x in rows):
            errors.append("absence assertion")
        errors += verify_audit_numbers(s, counts, rows)
    require(not errors, errors[:6])


def brief_line(r):
    single = lambda s: " ".join(s.split())
    a = r["manuscript_anchor"]
    b = r["source_anchor"] or "书目检索或待复核"
    key = r.get("finding_id") or r["claim_id"]
    detail = r.get("defect_summary") or r.get("evidence_basis")
    prefix = (
        f"[{key}]"
        if key == r["claim_id"] or not r["claim_id"]
        else f"[{key}] [{r['claim_id']}]"
    )
    return (
        f"{prefix} {r['verdict']} {r['severity']} · {single(detail)} | {a}「{single(r['manuscript_quote'])}」 ↔ {b}「{single(r['source_quote'])}」 "
        + single(r.get("recommended_action") or "")
    )


def reconcile(w, payload):
    if payload.get("contract_values") == []:
        payload["contract_values"] = {}
    inv = inventory(w)
    sc = scope(w)
    ev = verified(w)
    base = template(ev, sc)
    errors = validate_against_contract(
        payload, load(ROOT / "schemas/audit_findings_payload.schema.json")
    )
    require(not errors, errors)
    rows = payload["claim_verdicts"]
    fs = payload["findings"]
    require(set(payload["checked_facets"]) >= set(F), "missing facet")
    require(
        set(payload.get("checked_sections") or []) >= set(sc["sections"]),
        "missing section",
    )
    require(
        len(rows) == len(base["claim_verdicts"]) and len(fs) >= len(base["findings"]),
        "lost claims/findings",
    )
    docs, points = corpus(w)
    byid = {}
    for cl, r, expected in zip(sc["claims_to_verify"], rows, base["claim_verdicts"]):
        require(
            all(r.get(k) == v for k, v in expected.items()),
            "claim drift " + cl["claim_id"],
        )
        ground(r, cl, sc, docs, points)
        byid[r["claim_id"]] = (r, cl)
    counts = totals(rows, fs)
    pending = as_list(payload.get("pending_human_confirmation"))
    require(
        all(x in pending for x in ev["pending_human_confirmation"]), "missing pending"
    )
    seen = set()
    for i, f in enumerate(fs):
        require(
            f["finding_id"] == f"F{i+1:02}"
            and f.get("defect_summary")
            and f.get("recommended_action"),
            "finding sequence or content",
        )
        signature = (f.get("claim_id"), f["issue_category"], f["defect_summary"])
        require(signature not in seen, "duplicate finding")
        seen.add(signature)
        if i < len(base["findings"]):
            expected = base["findings"][i]
            require(
                all(
                    f.get(k) == expected.get(k)
                    for k in ("claim_id", "severity", "verdict")
                ),
                "finding drift",
            )
        if f.get("norm_check"):
            require(i >= len(base["findings"]), "cannot replace grounded finding")
            clue = sc["norm_and_method_clues"][f["norm_check"]]
            require(
                not clue["count"]
                and clue["scanned_sections_anchor"]
                and f.get("scanned_sections_anchor") == clue["scanned_sections_anchor"]
                and f["issue_category"] == F[5],
                "unproved absence",
            )
            f.update(
                claim_id="",
                manuscript_anchor=compact(
                    ", ".join(clue["scanned_sections_anchor"]), 11
                ),
                manuscript_quote="",
                source_anchor="",
                source_quote="",
                verdict="not_detected",
            )
        else:
            r, cl = byid[f["claim_id"]]
            require(
                r["verdict"] not in (V[0], V[5]) and r["verdict"] == f["verdict"],
                "unsupported finding",
            )
            if GHOST in r["chain_flags"]:
                require(
                    f.get("bibliography_check_proof") == sc["bibliography_check_proof"],
                    "ghost proof",
                )
            ground(f, cl, sc, docs, points)
            require(
                all(
                    f.get(k) == r.get(k)
                    for k in ("source_or_data_ref", "source_anchor", "source_quote")
                ),
                "source drift",
            )
    for k, v in flat_counts(counts).items():
        if k in payload:
            require(payload[k] == v, "count drift " + k)
    if "conservation_summary" in payload:
        require(payload["conservation_summary"] == counts, "wrong totals")
    check_text(
        {k: v for k, v in payload.items() if k not in base and k not in counts},
        counts,
        rows,
    )
    for r in rows + fs:
        keys = [
            "rationale",
            "text",
            "summary",
            "recommendation",
            "recommended_action",
            "revision_suggestion",
            "defect_summary",
            "conclusion",
        ]
        check_text(
            "[" + r["claim_id"] + "] " + " ".join(as_str(r.get(k)) for k in keys),
            counts,
            rows,
        )
    contract = as_dict(payload.get("contract_values"))
    known = flat_counts(counts)
    for k, val in contract.items():
        if k in known:
            require(val == known[k], "contract count " + k)
        elif k in ("title", "year", "version", "date", "report_id", "case_id"):
            require(not overclaim_scan(val), "overclaim")
        else:
            check_text({k: val}, counts, rows)
    require(not overclaim_scan([r.get("rationale") for r in rows + fs]), "overclaim")
    for item in pending:
        if item not in ev["pending_human_confirmation"]:
            require(
                item.get("claim_id") in byid
                and item.get("reason_code")
                and item.get("what_to_confirm"),
                "invalid confirmation item",
            )
            for value in prose(item):
                for line in value.splitlines():
                    check_text(item["claim_id"] + " " + line, counts, rows)
    outrows = [
        dict(
            r,
            linked_finding_ids=[
                f["finding_id"] for f in fs if f["claim_id"] == r["claim_id"]
            ],
        )
        for r in rows
    ]
    warnings = (
        inv["advisory"] + list(prose(payload.get("uncertainty")) or [])
        or base["uncertainty"]
    )
    coverage = dict(
        facets=F,
        sections=sc["sections"],
        requested_checks=sc["requested_checks"],
        norm_and_method_clues=sc["norm_and_method_clues"],
        checks={
            k: [
                x["claim_id"] for x in sc["claims_to_verify"] if k in x["review_facets"]
            ]
            for k in F
        },
    )
    partial = (
        not rows
        or any(r["verdict"] == V[5] or r["evidence_basis"] == WITHDRAWAL for r in rows)
        or any(
            a["status"] not in ("ok", FULL)
            and a["role"] != NOISE
            or a["status"] == "directory_unreadable"
            for a in inv["assets"]
        )
    )
    return dict(
        case_id=inv["case_id"],
        verification_sha256=sha(w / "evidence_verification.json"),
        rules_sha256=ev["rules_sha256"],
        scope_sha256=ev["scope_sha256"],
        conservation_summary=counts,
        claim_verdicts=outrows,
        findings=fs,
        checked_facets_summary=coverage,
        bibliography_consistency=sc["bibliography_consistency"],
        pending_human_confirmation=pending,
        uncertainty=warnings,
        executive_summary=as_str(payload.get("executive_summary")),
        contract_values=as_dict(payload.get("contract_values")),
        partial=partial,
    )


def snippet(rec):
    return (
        "\n".join(brief_line(r) for r in rec["claim_verdicts"] + rec["findings"]) + "\n"
    )


def checked(w):
    rec = check_stage(w, "reconciled_audit")
    p = load(w / "accepted_payload.json")
    saved = check_stage(w, "review_origin")
    require(sha(Path(saved["path"])) == saved["sha256"], "review payload changed")
    require(rec == reconcile(w, p), "reconcile drift")
    require(
        readable(w / "verified_audit_snippet.md").read_text() == snippet(rec),
        "snippet drift",
    )
    return rec


def main():
    a = parser("payload").parse_args()
    w = a.work
    inventory(w)
    try:
        p = load(a.payload or w / "audit_payload.json")
        rec = reconcile(w, p)
        origin = readable(a.payload or w / "audit_payload.json")
        seal(w, "review_origin", dict(path=str(origin), sha256=sha(origin)))
        write(w / "accepted_payload.json", p)
        seal(w, "reconciled_audit", rec)
        write(w / "verified_audit_snippet.md", snippet(rec))
        trace(w, "finding_chain_reconcile", p, rec)
        print("claims", len(rec["claim_verdicts"]), "findings", len(rec["findings"]))
    except Exception as e:
        write(w / "reconcile_errors.json", dict(blocking_issues=[str(e)[:500]]))
        raise


if __name__ == "__main__":
    run(main)
