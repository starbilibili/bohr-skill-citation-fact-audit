"""Reproducible candidate evidence. Semantic overrides must retain both endpoints."""

from common import *
from claim_and_citation_mapper import scope, locks, GHOST, CONFLICT, SECONDARY, VERSION
from audit_corpus_inventory import scan, corpus_hash

NUM = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?"


def quant(s):
    out = defaultdict(list)
    s = normalize(s, True).replace("μ", "u")
    for m in re.finditer(
        r"(?<![a-z])(n|p|mean|average|difference|effect|ratio|proportion|均值|比例|差值|样本量)"
        r"\s*(<=|>=|[=:<>≤≥]?)\s*("
        + NUM
        + r")\s*(%|mg/l|ug/ml|°c|k\b)?|("
        + NUM
        + r")\s*(%|mg/l|ug/ml|°c|k\b)",
        s,
    ):
        name, op, v, u, v2, u2 = m.groups()
        if name and name.isascii() and not op:
            if not u:
                continue
            name = None
        u = u or u2
        d = Decimal(v or v2)
        key = {
            "average": "mean",
            "均值": "mean",
            "样本量": "n",
            "差值": "difference",
            "比例": "ratio",
            "proportion": "ratio",
        }.get(name, name)
        if u == "%":
            key = "ratio"
            d /= 100
        if u in ("mg/l", "ug/ml"):
            key = "concentration"
        if u in ("°c", "k"):
            key = "temperature"
            d += Decimal("273.15") if u == "°c" else 0
        out[key].append(({"<=": "≤", ">=": "≥"}.get(op, op or "="), d))
    for m in re.finditer(
        r"\b(\d+)\s+(?:participants|subjects|patients|samples)\b|(\d+)\s*例", s
    ):
        out["n"].append(("=", Decimal(m[1] or m[2])))
    return out


def compare(left, right, anchor):
    rows = []

    def ok(a, s, b):
        return {"<": a < b, ">": a > b, "≤": a <= b, "≥": a >= b}.get(
            s, abs(a - b) <= Decimal(RULES["tolerance"])
        )

    for k in sorted(left.keys() & right.keys()):
        for (op, x), (other, y) in zip(left[k], right[k]):
            equal = (
                ok(y, op, x)
                if other in ("=", ":")
                else ok(x, other, y) if op in ("=", ":") else (op, x) == (other, y)
            )
            rows.append(
                dict(
                    metric=k,
                    claim=op + str(x),
                    evidence=other + str(y),
                    delta=str(x - y),
                    match=equal,
                    anchor=anchor,
                )
            )
    return rows


def tokens(s):
    s = normalize(s, True)
    return set(re.findall("[a-z]{3,}|[一-龥](?=[一-龥])", s)) - set(
        "the this with for and all from that were was are has have showed results study".split()
    )


def data_points(tables):
    for t in tables:
        h = t["headers"]
        rows = t["rows"]
        tid = t["table_id"]
        for n, r in enumerate(rows, 1):
            pairs = [(k, v) for k, v in zip(h, r) if v.strip() not in MISSING]
            text = "; ".join(k + "=" + v for k, v in pairs)
            vals = quant(text)
            if vals:
                yield dict(
                    asset_id=t["asset_id"],
                    anchor=f"[{tid}:row{n}:col1-{len(h)}]",
                    text=text,
                    section="Table",
                    values=vals,
                )
        if rows and any(
            re.fullmatch("(?:sample|subject|patient|record)_?id|id|样本编号", k, re.I)
            for k in h
        ):
            ix = next(
                i
                for i, k in enumerate(h)
                if re.fullmatch(
                    "(?:sample|subject|patient|record)_?id|id|样本编号", k, re.I
                )
            )
            valid = [r for r in rows if len(r) > ix and r[ix].strip() not in MISSING]
            vals = {"n": ("=", Decimal(len(valid)))}
            for j, k in enumerate(h):
                if k.lower() not in (
                    "value",
                    "outcome",
                    "measurement",
                    "response",
                    "测量值",
                ):
                    continue
                ns = [
                    Decimal(r[j])
                    for r in valid
                    if len(r) > j and re.fullmatch(NUM, r[j])
                ]
                if ns:
                    vals["mean"] = ("=", sum(ns) / len(ns))
                    if set(ns) <= {Decimal(0), Decimal(1)}:
                        vals["ratio"] = vals["mean"]
            for a, b in [("before", "after"), ("baseline", "followup")]:
                if a in h and b in h:
                    ia, ib = h.index(a), h.index(b)
                    diffs = [
                        Decimal(r[ib]) - Decimal(r[ia])
                        for r in valid
                        if len(r) > max(ia, ib)
                        and all(re.fullmatch(NUM, r[ix]) for ix in [ia, ib])
                    ]
                    if diffs:
                        vals["difference"] = ("=", sum(diffs) / len(diffs))
            yield dict(
                asset_id=t["asset_id"],
                anchor=f"[{tid}:row1-{len(rows)}:col1-{len(h)}]",
                section="Table",
                text="; ".join(k + "=" + str(v[1]) for k, v in vals.items()),
                values={k: [v] for k, v in vals.items()},
            )


def corpus(w):
    docs = {}
    previous = None
    for c in lines(w / "chunks.jsonl"):
        if c["in_references"] or c["code"]:
            previous = None
            continue
        docs[c["anchor"]] = c
        if previous and previous["asset_id"] == c["asset_id"] and (
            previous["section"] == c["section"]
            and c["page"] in (previous["page"], previous["page"] + 1)
            and previous["para"] + 1 == c["para"]
        ):
            previous["next_anchor"] = c["anchor"]
        previous = c
    return docs, list(data_points(load(w / "tables_index.json")))


def passage(src, docs):
    following = docs.get(src.get("next_anchor"))
    if following:
        return dict(src, text=src["text"] + "\n" + following["text"])
    return src


def ground(row, cl, sc, docs, points):
    m = docs.get(row.get("manuscript_anchor"))
    require(
        m
        and m["asset_id"] == sc["manuscript_ref"]
        and m["anchor"] == cl["manuscript_anchor"]
        and quote_in_text(row.get("manuscript_quote"), m["text"])
        and quote_in_text(row.get("manuscript_quote"), cl["claim_quote"]),
        "manuscript quote",
    )
    if (
        row["verdict"] in (V[4], V[5])
        and not row.get("source_anchor")
        and not row.get("source_quote")
    ):
        return
    anchor = row.get("source_anchor")
    src = docs.get(anchor) or next((p for p in points if p["anchor"] == anchor), None)
    if src and not quote_in_text(row.get("source_quote"), src["text"]):
        window = passage(src, docs)
        following = docs.get(src.get("next_anchor"))
        require(following and not quote_in_text(row.get("source_quote"), following["text"]),
                "quote must begin at selected anchor")
        src = window
    require(
        src and quote_in_text(row.get("source_quote"), src["text"]),
        "source quote " + cl["claim_id"],
    )
    if cl["citations"]:
        require(
            src["asset_id"]
            in [a["source_asset_id"] for a in cl["citations"] if a["status"] == FULL],
            "external source mismatch",
        )
    else:
        require(
            "values" in src
            or src["asset_id"] == m["asset_id"]
            and src["section"] != m["section"],
            "circular proof",
        )
    return src


NEG_SIG = re.compile(
    r"\b(?:non[-\s]?|in|(?:not|no)(?:\s+statistically)?\s+)significant(?:ly)?\b"
    r"|(?:无|不|未见|未达(?:到)?|没有)(?:统计学)?显著", re.I
)


def significant(s):
    return bool(re.search(r"\bsignificant(?:ly)?\b|显著", NEG_SIG.sub("", normalize(s)), re.I))


def negative(s):
    return bool(re.search(r"\b(?:not|no|never|failed to)\b|未能|不能",
                          NEG_SIG.sub("", normalize(s)), re.I))


def direction(s):
    up = bool(re.search(r"\bincreas|升高|上升", s, re.I))
    down = bool(re.search(r"\bdecreas|降低|下降", s, re.I))
    return int(up) - int(down)


WITHDRAWAL = "bibliographic withdrawal notice"


def verify(w, overlay):
    inv = inventory(w)
    sc = scope(w)
    docs, points = corpus(w)
    assets = {a["asset_id"]: a for a in inv["assets"]}
    byid = defaultdict(list)
    for c in docs.values():
        following = docs.get(c.get("next_anchor"))
        if following and following["page"] != c["page"] and not re.search(
            r"[.!?。！？]\s*$", c["text"]
        ):
            c = passage(c, docs)
        byid[c["asset_id"]].append(c)
    # Tokenize each candidate passage once even when many claims cite the same source.
    passages = [c for group in byid.values() for c in group] + points
    token_index = {c["anchor"]: tokens(c["text"]) for c in passages}
    number_index = {c["anchor"]: quant(c["text"]) for c in passages}
    rows = []
    pending = []
    bad = []
    changes = {
        r["claim_id"]: r
        for r in as_list(overlay.get("claim_verdicts") or overlay.get("reviews"))
    }
    for cl in sc["claims_to_verify"]:
        cid = cl["claim_id"]
        q = cl["claim_quote"]
        qt = tokens(q)
        nums = quant(q)
        cit = cl["citations"]
        events = [e for e in sc["bibliography_consistency"] if e["claim_id"] == cid]
        codes = [e["code"] for e in events]
        targets = list(
            dict.fromkeys(k["source_asset_id"] for k in cit if k["source_asset_id"])
        )
        missing = [
            k["status"]
            for k in cit
            if k["status"] != FULL
            or not k["source_asset_id"]
            or assets[k["source_asset_id"]]["status"] != FULL
        ]
        if (
            any(
                "partial_glyph_loss" in assets[k]["issues"]
                for k in targets + [sc["manuscript_ref"]]
            )
            and nums
        ):
            missing.append("partial_glyph_loss")
        method = bool(
            re.search("single.arm|uncontrolled|without a control|单臂|无对照", q, re.I)
            and re.search("caus|proves|因果|证明", q, re.I)
        )
        candidates = (
            [c for k in targets for c in byid[k]]
            if cit
            else [
                c for c in byid[sc["manuscript_ref"]] if c["section"] != cl["section"]
            ]
            + points
        )

        def score(c):
            both = token_index[c["anchor"]] & qt
            method_match = method and re.search("control|对照", c["text"], re.I)
            return (
                len(both) * 3
                + len(number_index[c["anchor"]].keys() & nums.keys())
                + 10 * bool(method_match)
            )

        src = max(candidates, key=score, default=None)
        if (
            src
            and not cit
            and (
                not score(src)
                or (
                    not method
                    and "values" not in src
                    and not (qt & token_index[src["anchor"]])
                )
            )
        ):
            src = None
        if GHOST in codes or SECONDARY in codes or missing:
            src = None
        text = src["text"] if src else ""
        edit = changes.pop(cid, None)
        if edit is not None:
            try:
                require(
                    not missing and GHOST not in codes and SECONDARY not in codes
                    and edit.get("source_quote") and edit.get("source_anchor")
                    and edit.get("verdict") in V and not overclaim_scan(edit),
                    "invalid overlay",
                )
                replacement = ground(
                    dict(edit, manuscript_quote=q, manuscript_anchor=cl["manuscript_anchor"]),
                    cl, sc, docs, points,
                )
                require(not src or replacement["asset_id"] == src["asset_id"],
                        "overlay asset mismatch")
                src = replacement
                text = edit["source_quote"]
            except ValueError as ex:
                bad.append([cid, str(ex)])
                edit = None
        checks = compare(nums, quant(text), src["anchor"]) if src else []
        for point in points:
            if (src and point["anchor"] == src["anchor"]) or not (
                qt & token_index[point["anchor"]] or ":row1-" in point["anchor"]
            ):
                continue
            checks.extend(compare(nums, point["values"], point["anchor"]))
        # Multiple sources may repeat one reading. Check coverage per anchor.
        coverage = Counter((x["anchor"], x["metric"]) for x in checks)
        incomplete = any(
            not any(metric == k and n >= len(readings) for (_, metric), n in coverage.items())
            for k, readings in nums.items()
        )
        conflict = any(not x["match"] for x in checks)
        if significant(q):
            conflict |= any(
                x["metric"] == "p"
                and x["evidence"].startswith(("=", ">", "≥"))
                and Decimal(x["evidence"][1:]) >= Decimal("0.05")
                for x in checks
            )

        opposite = direction(q) * direction(text) == -1
        polarity = negative(q) != negative(text) or (
            significant(q) and NEG_SIG.search(normalize(text))
            or significant(text) and NEG_SIG.search(normalize(q))
        )
        stretch = bool(
            re.search(
                r"clinical|all patients|universal|临床|所有患者|causes?|证明因果",
                q,
                re.I,
            )
            and re.search(
                "in vitro|animal|pilot|observational|associat|体外|动物|相关性",
                text,
                re.I,
            )
        )
        signals = [s for k in cit for s in k["signals"]]
        overlap = len(qt & tokens(text)) / max(1, len(qt))
        if GHOST in codes or SECONDARY in codes:
            v, why = V[4], GHOST if GHOST in codes else SECONDARY
        elif not src and set(signals) & {"withdrawn", "retracted", "撤稿"}:
            v, why = V[4], WITHDRAWAL
        elif not src:
            v, why = V[5], ",".join(missing) or "no independent comparison"
        elif conflict:
            v, why = V[3], "numeric mismatch"
        elif set(signals) & {"withdrawn", "retracted", "撤稿"}:
            v, why = V[3], "withdrawal signal"
        elif method or stretch:
            v, why = V[2], (
                "uncontrolled causal claim" if method else "population extrapolation"
            )
        elif opposite or polarity and overlap >= 0.45:
            v, why = V[3], "direction or polarity mismatch"
        elif CONFLICT in codes:
            v, why = V[4], CONFLICT
        elif (
            src.get("values")
            and checks
            and not incomplete
        ):
            v, why = V[0], "aligned data measurements"
        elif overlap < 0.2 and not checks:
            v, why = V[2], "no matching concept in best passage"
        elif (
            len(targets) > 1
            or overlap < 0.62
            or signals
            or incomplete
        ):
            v, why = V[1], "limited overlap or version caveat"
        else:
            v, why = V[0], "aligned scope and measurements"
        if edit is not None:
            if incomplete and edit["verdict"] == V[0]:
                bad.append([cid, "missing quantitative evidence"])
            elif (conflict or why == "withdrawal signal") and edit["verdict"] != V[3]:
                bad.append([cid, "numeric or withdrawal override"])
            else:
                why = as_str(edit.get("rationale")) or (
                    why if v == edit["verdict"] else "reviewed evidence"
                )
                v = edit["verdict"]
        row = dict(
            claim_id=cid,
            section=cl["section"],
            manuscript_anchor=cl["manuscript_anchor"],
            manuscript_quote=q,
            claim_text=q,
            citation_keys=[x["key"] for x in cit],
            target_source_ids=targets,
            source_reliability=[
                dict(
                    key=x["key"],
                    level=x["reliability"],
                    status=x["status"],
                    signals=x["signals"],
                )
                for x in cit
            ],
            citation_chain_type=(
                RULES["reliability"][3]
                if SECONDARY in codes
                else "direct" if cit else "internal"
            ),
            verdict=v,
            evidence_basis=why,
            source_anchor=src["anchor"] if src else "",
            source_quote=text,
            source_or_data_ref=src["asset_id"] if src else "",
            numeric_checks=checks,
            numeric_check_status=(
                "mismatch" if conflict else "matched" if checks else "not_comparable"
            ),
            chain_flags=codes,
            uncertainty_note=why if v in (V[1], V[5]) else "",
        )
        if GHOST in codes:
            row["bibliography_check_proof"] = sc["bibliography_check_proof"]
        ground(row, cl, sc, docs, points)
        row["severity"] = (
            S[2] if v == V[4] and why in (CONFLICT, WITHDRAWAL) else RULES["defaults"][v]
        )
        row["pending_human_confirmation"] = (
            v in (V[1], V[5]) or bool(events) or bool(missing)
        )
        if row["pending_human_confirmation"]:
            pending.append(
                dict(
                    claim_id=cid,
                    reason_code=why,
                    missing_or_blocked_material=missing
                    or codes
                    or ["study assumptions"],
                    what_to_confirm="核对一手全文、版本、研究对象和统计前提",
                )
            )
        rows.append(row)
    bad.extend(changes)
    for finding in as_list(overlay.get("findings")):
        try:
            cl = next(
                c
                for c in sc["claims_to_verify"]
                if c["claim_id"] == finding["claim_id"]
            )
            ground(finding, cl, sc, docs, points)
            require(
                finding.get("source_quote") and not overclaim_scan(finding),
                "missing evidence",
            )
        except (ValueError, KeyError, StopIteration, TypeError):
            bad.append("ungrounded overlay finding")
    return dict(
        **locks(w),
        claim_verdicts=rows,
        pending_human_confirmation=pending,
        ungrounded_rejected=bad,
        overlay=overlay,
    )


def verified(w):
    ev = check_stage(w, "evidence_verification")
    require(
        not ev["ungrounded_rejected"] and ev == verify(w, ev["overlay"]),
        "verification drift",
    )
    return ev


def rollback(w):
    inv = inventory(w)
    i = Path(inv["input"])
    rows = load(w / "snapshot_manifest.json")
    actual = list(scan(i, inv["exclude"]))
    require(
        actual == [{k: v for k, v in r.items() if k != "snapshot"} for r in rows],
        "input changes",
    )
    hashes = []
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        for r in rows:
            if "snapshot" not in r:
                continue
            dest = base / "input" / safe(r["relpath"])
            with atomic(dest) as t:
                shutil.copyfile(readable(w / safe(r["snapshot"])), t)
            hashes.append(sha(dest) == r["sha256"])
        require(all(hashes), "snapshot drift")
        work = base / "work"
        for name in (
            "corpus_inventory.json",
            "corpus_inventory.sha256",
            "chunks.jsonl",
            "tables_index.json",
            "snapshot_manifest.json",
            "audit_scope.json",
            "rules_lock.json",
            "rules_lock.sha256",
            "evidence_verification.json",
            "evidence_verification.sha256",
        ):
            write(work / name, readable(w / name).read_bytes())
        ev = verified(work)
    return dict(
        verified=True,
        hash_match_rate=1.0,
        restored=len(hashes),
        verification_sha256=sha(w / "evidence_verification.json"),
        recomputed=digest(ev),
    )


def main():
    p = parser("review-overlay")
    p.add_argument("--rollback-verify", action="store_true")
    a = p.parse_args()
    w = a.work
    inventory(w)
    if a.rollback_verify:
        out = rollback(w)
        write(w / "rollback_verification.json", out)
        trace(w, "audit_rollback_verify", locks(w), out, **out)
        print(dump(out)[:490])
        return
    ov = load(a.review_overlay) if a.review_overlay else {}
    ev = verify(w, dict(claim_verdicts=ov) if isinstance(ov, list) else as_dict(ov))
    seal(w, "evidence_verification", ev)
    trace(w, "evidence_grounding_verify", locks(w), ev)
    require(not ev["ungrounded_rejected"], ev["ungrounded_rejected"])
    from finding_and_chain_reconciler import template

    write(w / "payload_template.json", template(ev, scope(w)))
    print(Counter(r["verdict"] for r in ev["claim_verdicts"]))


if __name__ == "__main__":
    run(main)
