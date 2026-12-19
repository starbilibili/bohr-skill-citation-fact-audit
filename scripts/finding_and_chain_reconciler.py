"""Conservation, provenance and review-language checks."""

from common import *
from evidence_grounding_verifier import (
    verified,
    verified_with_scope,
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
    "condition or restriction violation": "与来源所列例外条件冲突",
    "omitted source restriction": "遗漏来源所列适用范围",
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


SCIENCE_UNITS = (
    r"\d+(?:\.\d+)?\s*(?:mg/l|[uμµ]g/l|[uμµ]g/ml|ng/ml|pg/ml|mmol/l|[uμµ]mol/l|"
    r"kg/m[2²]|m[2²]|°c|k\b|个月|-?fold\b|倍稀释|倍)"
)
SCIENCE_STAT_PROSE = re.compile(
    r"(?i)(?<![a-z0-9_])(?:(?:\d{1,2}\s*[%％]\s*)?(?:ci\b|confidence\s+interval|置信区间)"
    r"|auc|roc|hr|(?-i:OR)|or(?=\s*[=<>:])|rr|s?md|sd|se|iqr|p[_-]?adj|adjusted\s+p|fdr"
    r"|power|检验效能|bmi|效应量|风险比|比值比|均值|中位数|样本量?)"
    r"(?:[_\s-]?(?:adj|adjusted|fdr|bonf|corr|value|值))?\s*(?:[=<>:：≤≥≈~为]|\bof\b)?\s*"
    r"(?:[\[(（]\s*" + NUM + r"\s*[,，]\s*" + NUM +
    r"|[\[(（]?\s*" + NUM + r"(?:\s*(?:[-–—~至]|to)\s*" + NUM + r")?)(?:\s*kg/m[2²])?"
    r"|p\s*值(?:均)?\s*为\s*" + NUM +
    r"|(?:未跨(?:越)?(?:\s*无效线)?|无效线)\s*[01](?:\.0+)?(?![.\d])"
    r"|" + SCIENCE_UNITS +
    r"|\d+\s*[名例位组个家所]?\s*(?:受试者|患者|参与者|研究中心|临床中心|中心|样本|队列|试验|研究|分组|组别|机构|医院|实验室)"
    r"|\d+\s*(?:subjects?|participants?|patients?|centers?|centres?|groups?|cohorts?|samples?|studies|trials?|sites?|hospitals?)\b"
)

SCIENCE_GENERAL_PROSE = re.compile(
    r"(?i)"
    r"(?<![a-z0-9_])(?:n|p|mean|median|power|检验效能|bmi|beta|β|alpha|α|i2|r2|r²|f|t|z|q|χ2|chi2|比例|差值)"
    r"(?:[_\s-]?(?:adj|adjusted|fdr|bonf|corr|value|值))?\s*(?:[=<>:：≤≥≈~为]|\bof\b)?\s*" + NUM +
    r"|(?:附录|Appendix|Supplement)\s*[A-Za-z0-9]+(?:\.\d+)*"
    r"|" + SCIENCE_UNITS + r"|\d+(?:\.\d+)?\s*岁"
    r"|\d+(?:\.\d+)?\s*[%％]"
    r"|\d+\.\d+|(?<!\d)\.\d+"
    r"|\d+\s*[/∶:]\s*\d+"
    r"|\d+(?:\.\d+)?\s*[-–~至]\s*\d+(?:\.\d+)"
    r"|\d+\s*[名例位组类种次轮倍]"
    r"|\d+\s*(?:items?|dimensions?|states?|domains?|years?|months?|weeks?|days?|hours?|pages?|sections?)\b"
    r"|\d+\s*(?:mg/l|ug/ml|mmol/l|kg|cm|mm|ml|°c|k)\b"
)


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


def verify_audit_numbers(text, counts, rows, row_index=None):
    if not re.search(r"\d", text):
        return []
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
    # Validate explicit totals before removing prose units.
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

    if row_index is None:
        row_index = {x["claim_id"]: x for x in rows}
    for line in text.splitlines():
        if not re.search(r"\d", line):
            continue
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
                    errors.extend(verify_audit_numbers(part, counts, rows, row_index))
            continue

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
                r"(?<![a-z])(?P<en>n|p|mean|ratio|difference|effect)\s*=\s*(?P<v1>" + NUM + r")"
                r"|(?P<cn>样本量|均值|中位数|p\s*值(?:均)?)\s*(?:为|[=:：])\s*(?P<v2>" + NUM + r")",
                line, re.I,
            ):
                metric = (
                    m["en"]
                    or {"样本量": "n", "均值": "mean", "中位数": "median"}.get(m["cn"], "p")
                ).lower()
                value = m["v1"] or m["v2"]
                values = [
                    c[k][1:]
                    for r in selected
                    for c in r["numeric_checks"]
                    if c["metric"] == metric
                    for k in ("claim", "evidence")
                ]
                if value not in values:
                    errors.append("wrong metric " + m[0])
        line = SCIENCE_STAT_PROSE.sub(" ", line)
        line = re.sub(TAX["whitelist"], " ", line, flags=re.I)
        if not ids:
            line = SCIENCE_GENERAL_PROSE.sub(" ", line)
        allowed = {
            n
            for r in selected
            for c in r["numeric_checks"]
            for k in ("claim", "evidence", "delta")
            for n in re.findall(NUM, c[k])
        }
        percentages = set()
        if "%" in line or "％" in line:
            for r in selected:
                ratios = {Decimal(c[k][1:]) for c in r["numeric_checks"]
                          if c["metric"] == "ratio" for k in ("claim", "evidence")}
                for quote in (r["manuscript_quote"], r["source_quote"]):
                    for pct in re.findall(r"(" + NUM + r")\s*[%％]", quote or ""):
                        if Decimal(pct) / 100 in ratios:
                            percentages.add(pct)
        for match in re.finditer(r"(" + NUM + r")(\s*[%％])?", line):
            n = match[1]
            if n not in (percentages if match[2] else allowed):
                errors.append("unverified number " + n)
    return errors


def text_errors(value, counts, rows, row_index=None):
    errors = overclaim_scan(value)
    for s in prose(value):
        if re.search(
            "原(?:文献?|件|论文)(?:中)?(?:未提及|没有|无此|未曾|没写|不含|未报告|未涉及|未发现|未给出)",
            s,
        ) and any(x["verdict"] == V[5] for x in rows):
            errors.append("absence assertion")
        errors += verify_audit_numbers(s, counts, rows, row_index)
    return errors


def check_text(value, counts, rows):
    errors = text_errors(value, counts, rows)
    require(not errors, errors[:6])


def collect_text_errors(acc, value, counts, rows, path, row_index=None):
    for msg in text_errors(value, counts, rows, row_index):
        acc.add(
            "TEXT_VIOLATION",
            str(msg)[:300],
            path=path,
            fix_hint="Fix explicit totals, drop ungrounded numbers/overclaims, or cite verified CLxx metrics.",
        )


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


def reconcile(w, payload, acc=None):
    own = ErrorAccumulator("reconcile")
    if payload.get("contract_values") == []:
        payload["contract_values"] = {}
    inv = inventory(w)
    ev, sc = verified_with_scope(w)
    base = template(ev, sc)
    own.extend_from_schema_errors(
        validate_against_contract(
            payload,
            load(ROOT / "schemas/audit_findings_payload.schema.json"),
            return_details=True,
        ),
        prefix_code="PAYLOAD_SCHEMA_INVALID",
    )
    rows = as_list(payload.get("claim_verdicts"))
    fs = as_list(payload.get("findings"))
    own.check(
        set(as_list(payload.get("checked_facets"))) >= set(F),
        "MISSING_FACET", "missing facet", path="$.checked_facets",
        fix_hint="Cover all six review facets listed in skeleton_hints.json.",
    )
    own.check(
        set(as_list(payload.get("checked_sections"))) >= set(sc["sections"]),
        "MISSING_SECTION", "missing section", path="$.checked_sections",
        fix_hint="Include every manuscript section from audit_scope.json.",
    )
    own.check(
        len(rows) == len(base["claim_verdicts"]) and len(fs) >= len(base["findings"]),
        "LOST_CLAIMS_OR_FINDINGS", "lost claims/findings", path="$.claim_verdicts",
        fix_hint="Keep every prefilled claim and grounded finding from payload_template.json.",
    )
    docs, points = corpus(w)
    byid = {}
    for cl, r, expected in zip(sc["claims_to_verify"], rows, base["claim_verdicts"]):
        own.check(
            all(r.get(k) == v for k, v in expected.items()),
            "CLAIM_DRIFT", "claim drift " + cl["claim_id"],
            path="$.claim_verdicts." + cl["claim_id"],
            fix_hint="Restore the verified evidence fields for this claim.",
        )
        try:
            ground(r, cl, sc, docs, points)
        except (ValueError, KeyError, TypeError) as e:
            own.add(
                "GROUNDING_FAILED", str(e)[:300],
                path="$.claim_verdicts." + cl["claim_id"],
                fix_hint="Re-anchor manuscript/source quotes to the original passages.",
            )
        if r.get("claim_id"):
            byid[r["claim_id"]] = (r, cl)
    counts = None
    try:
        counts = totals(rows, fs)
    except (ValueError, KeyError, TypeError) as e:
        own.add(
            "CONSERVATION_FAILED", str(e)[:300], path="$.conservation_summary",
            fix_hint="claims = sum(6 verdicts); findings = sum(4 severities) = sum(6 categories).",
        )
    pending = as_list(payload.get("pending_human_confirmation"))
    own.check(
        all(x in pending for x in ev["pending_human_confirmation"]),
        "MISSING_PENDING", "missing pending", path="$.pending_human_confirmation",
        fix_hint="Keep every pending_human_confirmation item from the template.",
    )
    seen = set()
    for i, f in enumerate(fs):
        own.check(
            f.get("finding_id") == f"F{i+1:02}"
            and f.get("defect_summary")
            and f.get("recommended_action"),
            "FINDING_SEQUENCE", "finding sequence or content", path=f"$.findings[{i}]",
            fix_hint="Number findings F01.. in order; keep defect_summary and recommended_action.",
        )
        signature = (f.get("claim_id"), f.get("issue_category"), f.get("defect_summary"))
        own.check(
            signature not in seen, "DUPLICATE_FINDING", "duplicate finding",
            path=f"$.findings[{i}]", fix_hint="Remove the duplicated finding entry.",
        )
        seen.add(signature)
        if i < len(base["findings"]):
            expected = base["findings"][i]
            own.check(
                all(
                    f.get(k) == expected.get(k)
                    for k in ("claim_id", "severity", "verdict")
                ),
                "FINDING_DRIFT", "finding drift", path=f"$.findings[{i}]",
                fix_hint="Keep claim_id/severity/verdict of the grounded finding unchanged.",
            )
        if f.get("norm_check"):
            own.check(
                i >= len(base["findings"]), "NORM_REPLACES_GROUNDED",
                "cannot replace grounded finding", path=f"$.findings[{i}]",
                fix_hint="Append norm_check findings after the grounded findings.",
            )
            clue = as_dict(sc["norm_and_method_clues"]).get(f["norm_check"])
            if own.check(
                clue is not None
                and not clue["count"]
                and clue["scanned_sections_anchor"]
                and f.get("scanned_sections_anchor") == clue["scanned_sections_anchor"]
                and f.get("issue_category") == F[5],
                "UNPROVED_ABSENCE", "unproved absence", path=f"$.findings[{i}]",
                fix_hint="Prove absence with norm_check plus the full scanned_sections_anchor list.",
            ):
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
            if f.get("claim_id") not in byid:
                own.add(
                    "UNKNOWN_CLAIM_REF",
                    "finding references unknown claim " + str(f.get("claim_id")),
                    path=f"$.findings[{i}]",
                    fix_hint="Point the finding at an existing CLxx claim_id.",
                )
                continue
            r, cl = byid[f["claim_id"]]
            own.check(
                r["verdict"] not in (V[0], V[5]) and r["verdict"] == f["verdict"],
                "UNSUPPORTED_FINDING", "unsupported finding", path=f"$.findings[{i}]",
                fix_hint="Findings must match a non-supported, non-pending claim verdict.",
            )
            if GHOST in r["chain_flags"]:
                own.check(
                    f.get("bibliography_check_proof") == sc["bibliography_check_proof"],
                    "GHOST_PROOF", "ghost proof", path=f"$.findings[{i}]",
                    fix_hint="Copy bibliography_check_proof from audit_scope.json verbatim.",
                )
            try:
                ground(f, cl, sc, docs, points)
            except (ValueError, KeyError, TypeError) as e:
                own.add(
                    "GROUNDING_FAILED", str(e)[:300], path=f"$.findings[{i}]",
                    fix_hint="Re-anchor finding quotes to the original passages.",
                )
            own.check(
                all(
                    f.get(k) == r.get(k)
                    for k in ("source_or_data_ref", "source_anchor", "source_quote")
                ),
                "SOURCE_DRIFT", "source drift", path=f"$.findings[{i}]",
                fix_hint="Keep the finding source fields identical to its claim verdict.",
            )
    if counts is not None:
        for k, v in flat_counts(counts).items():
            if k in payload:
                own.check(
                    payload[k] == v, "COUNT_DRIFT", "count drift " + k, path="$." + k,
                    fix_hint="Use the recomputed conservation counts, not hand-written totals.",
                )
        if "conservation_summary" in payload:
            own.check(
                payload["conservation_summary"] == counts, "WRONG_TOTALS",
                "wrong totals", path="$.conservation_summary",
                fix_hint="Copy conservation_summary from the recomputed totals.",
            )
        collect_text_errors(
            own,
            {k: v for k, v in payload.items() if k not in base and k not in counts},
            counts, rows, "$.payload",
        )
        row_index = {r["claim_id"]: r for r in rows}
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
            collect_text_errors(
                own,
                "[" + str(r.get("claim_id")) + "] "
                + " ".join(as_str(r.get(k)) for k in keys),
                counts, rows, "$.rows." + str(r.get("claim_id") or r.get("finding_id")),
                row_index,
            )
        contract_values = as_dict(payload.get("contract_values"))
        known = flat_counts(counts)
        for k, val in contract_values.items():
            if k in known:
                own.check(
                    val == known[k], "CONTRACT_COUNT", "contract count " + k,
                    path="$.contract_values." + k,
                    fix_hint="Contract counts must equal the recomputed totals.",
                )
            elif k in ("title", "year", "version", "date", "report_id", "case_id"):
                own.check(
                    not overclaim_scan(val), "OVERCLAIM", "overclaim",
                    path="$.contract_values." + k,
                    fix_hint="Remove absolute or causal overclaims from contract values.",
                )
            else:
                if isinstance(val, (int, float, str)):
                    collect_text_errors(
                        own, f"{k}: {val}", counts, rows, "$.contract_values." + k
                    )
                else:
                    collect_text_errors(
                        own, {k: val}, counts, rows, "$.contract_values." + k
                    )
        for msg in overclaim_scan([r.get("rationale") for r in rows + fs]):
            own.add(
                "OVERCLAIM", str(msg)[:300], path="$.rationale",
                fix_hint="Rewrite the rationale without absolute or causal overclaims.",
            )
        for item in pending:
            if item not in ev["pending_human_confirmation"]:
                if own.check(
                    item.get("claim_id") in byid
                    and item.get("reason_code")
                    and item.get("what_to_confirm"),
                    "INVALID_CONFIRMATION", "invalid confirmation item",
                    path="$.pending_human_confirmation",
                    fix_hint="Each pending item needs claim_id, reason_code and what_to_confirm.",
                ):
                    for value in prose(item):
                        for line in value.splitlines():
                            collect_text_errors(
                                own, item["claim_id"] + " " + line, counts, rows,
                                "$.pending_human_confirmation." + item["claim_id"],
                            )
    if acc is not None:
        acc.merge(own)
    own.raise_if_errors()
    linked = defaultdict(list)
    for f in fs:
        linked[f["claim_id"]].append(f["finding_id"])
    outrows = [dict(r, linked_finding_ids=linked[r["claim_id"]]) for r in rows]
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


_CHECKED_CACHE = {}


def checked(w):
    rec = check_stage(w, "reconciled_audit")
    saved = check_stage(w, "review_origin")
    review_hash = sha(Path(saved["path"]))
    require(review_hash == saved["sha256"], "review payload changed")
    key = (
        str(w.resolve()), sha(w / "reconciled_audit.json"), sha(w / "accepted_payload.json"),
        sha(w / "evidence_verification.json"), sha(w / "audit_scope.json"), review_hash,
    )
    if key in _CHECKED_CACHE:
        # Recheck dependencies outside the cache key, including stage seals.
        verified(w)
    else:
        require(rec == reconcile(w, load(w / "accepted_payload.json")), "reconcile drift")
    require(
        readable(w / "verified_audit_snippet.md").read_text() == snippet(rec),
        "snippet drift",
    )
    # Keep only successful validation markers, never mutable audit records.
    _CHECKED_CACHE[key] = True
    return rec


def main():
    a = parser("payload").parse_args()
    w = a.work
    inventory(w)
    acc = ErrorAccumulator("reconcile")
    try:
        p = load(a.payload or w / "audit_payload.json")
        rec = reconcile(w, p, acc)
        origin = readable(a.payload or w / "audit_payload.json")
        seal(w, "review_origin", dict(path=str(origin), sha256=sha(origin)))
        write(w / "accepted_payload.json", p)
        seal(w, "reconciled_audit", rec)
        write(w / "verified_audit_snippet.md", snippet(rec))
        trace(w, "finding_chain_reconcile", p, rec)
        print("claims", len(rec["claim_verdicts"]), "findings", len(rec["findings"]))
    except AccumulatedValidationError as e:
        write(w / "reconcile_errors.json", e.accumulator.to_dict())
        print(e.accumulator.to_bounded_text(), file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        acc.add(
            "RECONCILE_RUNTIME_ERROR", str(e)[:500], path="$",
            fix_hint="Inspect the $W stage artifacts, fix the reported blocker, and rerun.",
        )
        write(w / "reconcile_errors.json", acc.to_dict())
        raise


if __name__ == "__main__":
    run(main)
