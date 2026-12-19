"""Reproducible candidate evidence. Semantic overrides must retain both endpoints."""

from bisect import bisect_right
from common import *
from claim_and_citation_mapper import scope, locked_scope, locks, GHOST, CONFLICT, SECONDARY, VERSION
from audit_corpus_inventory import scan, corpus_hash

NUM = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?"


EFFECTS = {"or", "rr", "hr", "md", "smd", "difference"}
TYPED = r"OR|HR|RR|MD|SMD|AUC|SD|SE"
UNIT = (r"%(?!\s*(?:ci\b|confidence\s+interval|置信区间))"
        r"|(?:mg/l|ug/ml|ug/l|ng/ml|mmol/l|umol/l|°c|k)(?![a-z])")
READING = re.compile(
    r"(?<![a-z_])(?P<label>p[_-]?adj|adjusted\s+p|fdr|q[_-]?val(?:ue)?|p(?![a-z_])"
    r"|n|mean|average|difference|effect|ratio|proportion|" + TYPED + r")\s*(?P<op><=|>=|[=:<>≤≥≈])\s*"
    r"|(?<![a-z_])(?P<bare>(?-i:" + TYPED + r")|p[_-]?adj|adjusted\s+p|fdr|q[_-]?val(?:ue)?)\b\s*(?:of\s+)?"
    r"|(?P<cn>均值|比例|差值|样本量)\s*(?P<cnop><=|>=|[=:<>≤≥≈为]?)\s*",
    re.I,
)
VALUE = re.compile(r"(" + NUM + r")(?:\s*(" + UNIT + r"))?", re.I)
STANDALONE = re.compile(
    r"(?<![\d.])(" + NUM + r")\s*(" + UNIT + r")|\b(\d+)\s+(?:participants|subjects|patients|samples)\b|(\d+)\s*例",
    re.I,
)
INTERVAL = re.compile(
    r"(?<![a-z])(?P<kind>ci(?![a-z])|confidence\s+interval(?![a-z])|置信区间|iqr(?![a-z]))"
    r"\s*(?:[=:为]|of\b)?\s*[\[(]?\s*(" + NUM + r")\s*(?:to|至|,|-|~)\s*(" + NUM + r")", re.I
)
ALIASES = {"average": "mean", "均值": "mean", "样本量": "n", "差值": "difference",
           "比例": "ratio", "proportion": "ratio", "padj": "p_adj", "adjustedp": "p_adj",
           "qval": "fdr", "qvalue": "fdr"}


def _measurements(s):
    """Yield labelled and standalone readings in document order, with offsets."""
    end = 0
    for m in READING.finditer(s):
        value = VALUE.match(s, m.end())
        if not value:
            continue
        yield from _standalone(s, end, m.start())
        name = (m["label"] or m["bare"] or m["cn"]).lower()
        name = re.sub(r"[-_\s]", "", name)
        op = m["op"] or m["cnop"] or "="
        yield m.start(), ALIASES.get(name, name), op, value[1], value[2]
        end = value.end()
    yield from _standalone(s, end, len(s))


def _standalone(s, start, end):
    for m in STANDALONE.finditer(s, start, end):
        yield m.start(), "n", "=", m[1] or m[3] or m[4], m[2]


def _intervals(s, readings):
    effects = [(pos, key) for pos, key, *_ in readings if key in EFFECTS]
    for m in INTERVAL.finditer(s):
        kind = "iqr" if m[1].lower() == "iqr" else "ci"
        effect = next((k for pos, k in reversed(effects) if pos < m.start()), None)
        if effect is None and re.search(r"\bdifference\b|差值", s[max(0, m.start()-80):m.start()], re.I):
            effect = "difference"
        yield m.start(), kind, Decimal(m[2]), Decimal(m[3]), effect


def extract_intervals(s):
    s = normalize(s, True, fold=False)
    return [item[1:] for item in _intervals(s, _measurements(s))]


def quant(s, positions=None):
    out = defaultdict(list)
    s = normalize(s, True, fold=False).replace("μ", "u").replace("Μ", "U")

    def add(pos, key, op, d):
        out[key].append(({"<=": "≤", ">=": "≥", "为": "="}.get(op, op), d))
        if positions is not None:
            positions[key].append(pos)

    readings = list(_measurements(s))
    for pos, key, op, value, unit in readings:
        u = (unit or "").lower()
        d = Decimal(value)
        if u == "%":
            key, d = "ratio", d / 100
        elif u in ("°c", "k"):
            key = "temperature"
            if u == "°c":
                d += Decimal("273.15")
        elif u:
            key = "molar_concentration" if "mol" in u else "concentration"
            if u in ("ug/l", "ng/ml", "umol/l"):
                d *= Decimal("0.001")
        add(pos, key, op, d)
    for pos, kind, lo, hi, _ in _intervals(s, readings):
        add(pos, kind + "_low", "=", lo)
        add(pos, kind + "_high", "=", hi)
    return out


CLAUSE = re.compile(
    r"[;。!?]|\.(?=\s)|,(?!\s*(?:[np]|mean|s?md|[ohr]r|sd|se|auc|p[_-]?adj|fdr)\s*[=<>:])"
    r"|\b(?:and|but|while|whereas|versus|vs)\b|而|以及", re.I
)


def contexts(text):
    positions = defaultdict(list)
    quant(text, positions)
    s = normalize(text, True, fold=False)
    boundaries = [0] + [m.end() for m in CLAUSE.finditer(s)] + [len(s)]
    out = defaultdict(list)
    for key, offsets in positions.items():
        for pos in offsets:
            i = bisect_right(boundaries, pos)
            # Ignore measured values so they cannot make a swapped endpoint match.
            clause = s[max(boundaries[i-1], pos - 90):min(boundaries[i], pos + 90)].lower()
            labels = set(re.findall(r"\b[a-z]+\d*\b|[一-龥]", clause))
            labels.update(re.findall(r"\b(?:day|week|month|group|arm|endpoint)\s+\d+", clause))
            out[key].append(labels - {"the", "of", "was", "for", "p", "n"})
    return out


def pairings(left, right, lc, rc):
    if len(lc) != len(left) or len(rc) != len(right):
        return zip(left, right)

    def cost(i, j):
        return -len(lc[i] & rc[j]), abs(i - j)

    if len(left) < len(right):
        # A claim may report a subset of a larger series.
        return ((x, right[min(range(len(rc)), key=lambda j: cost(i, j))])
                for i, x in enumerate(left))

    # Maximize total overlap for short series, preferring original order on
    # ties. Keep memory bounded for long, repetitive passages.
    if len(left) == len(right) <= 10:
        states = {0: (0, 0, ())}
        for i in range(len(left)):
            following = {}
            for mask, (score, distance, order) in states.items():
                for j in range(len(right)):
                    bit = 1 << j
                    if mask & bit:
                        continue
                    a, b = cost(i, j)
                    choice = score + a, distance + b, order + (j,)
                    new = mask | bit
                    if new not in following or choice < following[new]:
                        following[new] = choice
            states = following
        order = next(iter(states.values()))[2]
        return zip(left, (right[j] for j in order))

    remaining = set(range(len(rc)))
    pairs = []
    for i, x in enumerate(left):
        if not remaining:
            break
        j = min(remaining, key=lambda j: (cost(i, j), j))
        remaining.remove(j)
        pairs.append((x, right[j]))
    return pairs


def compare(left, right, anchor, left_text="", right_text=""):
    lc = rc = None
    rows = []

    def ok(a, s, b):
        return {"<": a < b, ">": a > b, "≤": a <= b, "≥": a >= b}.get(
            s, abs(a - b) <= Decimal(RULES["tolerance"])
        )

    for k in sorted(left.keys() & right.keys()):
        pairs = zip(left[k], right[k])
        if left_text and right_text and max(len(left[k]), len(right[k])) > 1:
            if lc is None:
                lc, rc = contexts(left_text), contexts(right_text)
            pairs = pairings(left[k], right[k], lc[k], rc[k])
        for (op, x), (other, y) in pairs:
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
                    vals["n"] = ("=", Decimal(len(ns)))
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
    for c in lines(w / "chunks.json"):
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
    up = bool(re.search(
        r"\b(?:increas\w*|elevat\w*|ris(?:e|en|ing)|higher|greater|harm(?:ful)?|worsen\w*|aggravat\w*)\b"
        r"|升高|上升|增加|增高|加重|恶化|有害", s, re.I))
    down = bool(re.search(
        r"\b(?:decreas\w*|reduc\w*|declin\w*|lower\w*|drop\w*|diminish\w*|protective|protect\w*|alleviat\w*|mitigat\w*)\b"
        r"|降低|下降|减少|减轻|保护", s, re.I))
    return int(up) - int(down)


HEADER = re.compile(r"^(?:Author|Year|DOI|Title|Journal|Published|Volume|Issue|Pages|Affiliation)[:：]", re.I)
RESTRICTION = re.compile(
    r"\b(?:unless|except\s+(?:at|in|for|when|under)|(?:restricted|limited)\s+to"
    r"|only\s+(?:in|at|when|under|for)|(?:fail(?:ed|s)?|collaps(?:e|ed|es))\s+(?:at|in|when))\b"
    r"|除非|仅限于|除外|不适用于", re.I)
OVERRIDE = re.compile(
    r"\b(?:universally|without\s+(?:toxicity|restrictions?|limitations?|exceptions?)|even\s+(?:at|in|when|under)"
    r"|regardless\s+of|all\s+patients|across\s+all)\b|无限制|均适用|普遍", re.I)
QUALIFIER = re.compile(r"[a-z]+|\d+(?:\.\d+)?|[<>]=?|[一-龥]")
FILLER = set("an the of at in when with for to is was were it where which".split())


def restriction_issue(q, text):
    if q == text or not RESTRICTION.search(text):
        return None
    q, text = normalize(q), normalize(text)
    override = OVERRIDE.search(q) and not OVERRIDE.search(text)
    qualified = RESTRICTION.search(q)
    claim_tokens = set(QUALIFIER.findall(q))
    omitted = False
    for m in RESTRICTION.finditer(text):
        clause = re.split(r"[,;。!?]|\.(?!\d)|\b(?:where|which|and|but)\b", text[m.end():], 1)[0]
        if m[0] == "除外":
            clause = re.split(r"[,;。]", text[:m.start()])[-1]
        terms = [t for t in QUALIFIER.findall(clause) if t not in FILLER][:5]
        required = set(terms[:1])
        if terms and terms[0] in ("subgroup", "group", "arm", "stage", "type"):
            required.update(terms[1:2])
        required.update(t for t in terms if t[0].isdigit() or t[0] in "<>")
        matched = bool(required and required <= claim_tokens)
        exclusion = m[0].startswith(("except", "unless", "fail", "collaps", "不适用", "除外", "除非"))
        if exclusion and not negative(q) and not qualified:
            explicit = re.search(r"\beven (?:at|in|when|under)\b", q)
            safety = re.search(r"\bwithout (?:toxicity|restrictions?)\b", q)
            if (safety and re.search(r"mortality|toxic|死亡|毒性", text)
                    or matched and (explicit or re.search(r"\b(?:stable|safe|effective|benefit\w*)\b|稳定|安全|有效", q))):
                return V[3], "condition or restriction violation"
        if override or not matched or (exclusion and not qualified):
            omitted = True
    if omitted:
        return V[2], "omitted source restriction"


def interval_conflict(s, sig):
    for kind, lo, hi, effect in extract_intervals(s):
        if kind == "ci":
            additive = effect in ("md", "smd", "difference") or (effect is None and lo <= 0)
            null = 0 if additive else 1
            if lo > hi or (sig and lo <= null <= hi):
                return True
    return False


def effect_conflict(q, nums, values):
    if not any(k in nums or k in values for k in ("or", "hr", "rr")):
        return False
    for clause in CLAUSE.split(normalize(q)):
        if negative(clause):
            continue
        risk = re.search(r"\b(?:risks?|odds|hazards?)\b|风险|危害", clause)
        lower = re.search(r"\bprotective\b|保护", clause) or risk and re.search(
            r"\b(?:lower\w*|reduc\w*|decreas\w*)\b|降低|下降", clause)
        higher = risk and re.search(r"\b(?:elevat\w*|increas\w*|higher)\b|增加|升高", clause)
        if lower or higher:
            for side in (nums, values):
                for key in ("or", "hr", "rr"):
                    for op, d in side.get(key, ()):
                        if (lower and d > 1 and op not in ("<", "≤")
                                or higher and d < 1 and op not in (">", "≥")):
                            return True
    return False


WITHDRAWAL = "bibliographic withdrawal notice"


WITHDRAWN = {"withdrawn", "retracted", "撤稿"}


def uncovered(nums, checks):
    # Repeated measurements must be covered together at one anchor.
    counts = Counter((x["anchor"], x["metric"]) for x in checks)
    return {k for k, readings in nums.items() if not any(
        metric == k and n >= len(readings) for (_, metric), n in counts.items()
    )}


def assess(q, qt, nums, method, src, text, words, values, tables, signals):
    checks = compare(nums, values, src["anchor"], q, text)
    for point in tables:
        if point["anchor"] != src["anchor"]:
            checks.extend(compare(nums, point["values"], point["anchor"], q, point["text"]))
    incomplete = uncovered(nums, checks)
    conflict = any(not x["match"] for x in checks)
    sig = significant(q)
    restriction = restriction_issue(q, text)
    for side, readings in ((q, nums), (text, values)):
        if "ci_low" in readings:
            conflict |= interval_conflict(side, sig)
    conflict |= effect_conflict(q, nums, values)
    if sig:
        conflict |= any(
            x["metric"] in ("p", "p_adj", "fdr")
            and x["evidence"].startswith(("=", ":", ">", "≥"))
            and Decimal(x["evidence"][1:]) >= Decimal("0.05")
            for x in checks
        )

    overlap = len(qt & words) / max(1, len(qt))
    opposite = direction(q) * direction(text) == -1
    stretch = bool(
        re.search(r"clinical|all patients|universal|临床|所有患者|causes?|证明因果", q, re.I)
        and re.search("in vitro|animal|pilot|observational|associat|体外|动物|相关性", text, re.I)
    )
    # A limit on what the study establishes is not a negated outcome.
    outcome = text
    if stretch:
        outcome = re.sub(r"\b(?:does|do|did) not (?:establish|prove)\b", "", text, flags=re.I)
    sig_reversal = (sig and NEG_SIG.search(normalize(text))
                    or significant(text) and NEG_SIG.search(normalize(q)))
    polarity = negative(q) != negative(outcome)
    if restriction and restriction[0] == V[3]:
        v, why = restriction
    elif conflict:
        v, why = V[3], "numeric mismatch"
    elif WITHDRAWN.intersection(signals):
        v, why = V[3], "withdrawal signal"
    elif opposite or (sig_reversal and (checks or overlap >= 0.45)):
        v, why = V[3], "direction or polarity mismatch"
    elif restriction:
        v, why = restriction
    elif polarity and overlap >= 0.45:
        v, why = V[3], "direction or polarity mismatch"
    elif method or stretch:
        v, why = V[2], "uncontrolled causal claim" if method else "population extrapolation"
    elif src.get("values") and checks and not incomplete:
        v, why = V[0], "aligned data measurements"
    elif overlap < 0.2 and not checks:
        v, why = V[2], "no matching concept in best passage"
    elif overlap < 0.62 or signals or incomplete:
        v, why = V[1], "limited overlap or version caveat"
    else:
        v, why = V[0], "aligned scope and measurements"
    return dict(src=src, text=text, checks=checks, conflict=conflict, stretch=stretch,
                incomplete=incomplete, verdict=v, why=why)


def verify(w, overlay):
    inv = inventory(w)
    sc = scope(w)
    docs, points = corpus(w)
    assets = {a["asset_id"]: a for a in inv["assets"]}
    needed = {k.get("source_asset_id") for cl in sc["claims_to_verify"] for k in cl["citations"]}
    if any(not cl["citations"] for cl in sc["claims_to_verify"]):
        needed.add(sc["manuscript_ref"])
    byid = defaultdict(list)
    for c in docs.values():
        if c["asset_id"] not in needed:
            continue
        following = docs.get(c.get("next_anchor"))
        if following and following["page"] != c["page"] and not re.search(
            r"[.!?。！？]\s*$", c["text"]
        ):
            c = passage(c, docs)
        byid[c["asset_id"]].append(c)
    # Tokenize each candidate passage once even when many claims cite the same source.
    passages = [c for group in byid.values() for c in group] + points
    token_index = {c["anchor"]: tokens(c["text"]) for c in passages}
    number_index = {c["anchor"]: c.get("values") or quant(c["text"]) for c in passages}
    bonuses = {}
    for c in passages:
        content = [line.strip() for line in c["text"].splitlines() if line.strip()]
        body = c["section"].lower() in ("body", "results", "abstract", "table", "tables")
        bonuses[c["anchor"]] = int(body) - (8 if content and all(map(HEADER.match, content)) else 0)
    owners = defaultdict(set)
    for owner, files in as_dict(inv["manifest"].get("companion_tables")).items():
        for path in files if isinstance(files, list) else [files]:
            if isinstance(path, str):
                owners[path].add(owner)
    best_passages = {}
    events_by_claim = defaultdict(list)
    for event in sc["bibliography_consistency"]:
        events_by_claim[event["claim_id"]].append(event)
    points_by_asset = defaultdict(list)
    companion_tokens = defaultdict(set)
    aggregate_rows = set()
    for i, point in enumerate(points):
        target = point["asset_id"]
        if assets[target]["role"] == TABLE:
            if ":row1-" in point["anchor"]:
                aggregate_rows.add(i)
            for word in token_index[point["anchor"]]:
                companion_tokens[word].add(i)
        else:
            points_by_asset[target].append(point)
    rows = []
    pending = []
    bad = []
    reviewable = {}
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
        events = events_by_claim[cid]
        codes = [e["code"] for e in events]
        targets = list(dict.fromkeys(k["source_asset_id"] for k in cit if k.get("source_asset_id")))
        readable_targets = {}
        missing = []
        for k in cit:
            target = k.get("source_asset_id")
            asset = assets.get(target, {})
            if k["status"] != FULL:
                missing.append(k["status"])
            elif not target or asset.get("status") != FULL:
                missing.append(asset.get("status") or "missing_source_file")
            elif nums and "partial_glyph_loss" in asset["issues"]:
                missing.append("partial_glyph_loss")
            else:
                readable_targets.setdefault(target, set()).update(k["signals"])
        if nums and "partial_glyph_loss" in assets[sc["manuscript_ref"]]["issues"]:
            missing.append("partial_glyph_loss")
        method = bool(
            re.search("single.arm|uncontrolled|without a control|单臂|无对照", q, re.I)
            and re.search("caus|proves|因果|证明", q, re.I)
        )

        def score(c):
            anchor = c["anchor"]
            return (
                len(token_index[anchor] & qt) * 3
                + (3 * len(number_index[anchor].keys() & nums.keys()) if nums else 0)
                + bonuses[anchor]
                + 10 * bool(method and re.search("control|对照", c["text"], re.I))
            )

        chain_error = GHOST if GHOST in codes else SECONDARY if SECONDARY in codes else None
        if readable_targets and not chain_error:
            reviewable[cid] = (cl, readable_targets)
        edit = changes.pop(cid, None)
        replacement = None
        if edit is not None:
            try:
                require(
                    readable_targets and not chain_error
                    and edit.get("source_quote") and edit.get("source_anchor")
                    and edit.get("verdict") in V and not overclaim_scan(edit),
                    "invalid overlay",
                )
                replacement = ground(
                    dict(edit, manuscript_quote=q, manuscript_anchor=cl["manuscript_anchor"]),
                    cl, sc, docs, points,
                )
                require(replacement["asset_id"] in readable_targets, "overlay asset mismatch")
            except ValueError as ex:
                bad.append([cid, str(ex)])
                edit = replacement = None

        def matching(points_for_asset):
            return [p for p in points_for_asset
                    if qt & token_index[p["anchor"]] or ":row1-" in p["anchor"]]

        results = []
        # Standalone data may corroborate several citations. Embedded tables
        # belong only to their own document.
        shared = []
        if nums and readable_targets:
            matched = aggregate_rows.union(*(companion_tokens.get(word, ()) for word in qt))
            shared = [points[i] for i in sorted(matched)]
        # Only the score inputs are shared. Values, signs and chains are
        # compared afresh even when two claims select the same passage.
        score_inputs = (frozenset(qt), frozenset(nums), method)
        for target, signals in readable_targets.items():
            tables = matching(points_by_asset[target]) if nums else []
            for point in shared:
                assigned = owners.get(assets[point["asset_id"]]["relpath"])
                if not assigned or assets[target]["relpath"] in assigned:
                    tables.append(point)
            if replacement and replacement["asset_id"] == target:
                src = replacement
                text = edit["source_quote"]
                words, values = tokens(text), quant(text)
            else:
                cache_key = (target, score_inputs)
                if cache_key not in best_passages:
                    best_passages[cache_key] = max(byid[target], key=score, default=None)
                src = best_passages[cache_key]
                if src is None:
                    continue
                text = src["text"]
                words, values = token_index[src["anchor"]], number_index[src["anchor"]]
            results.append(assess(q, qt, nums, method, src, text, words, values, tables, signals))

        if not cit and not missing and not chain_error:
            candidates = [c for c in byid[sc["manuscript_ref"]] if c["section"] != cl["section"]] + points
            src = max(candidates, key=score, default=None)
            if src and score(src) > 0 and (method or "values" in src or qt & token_index[src["anchor"]]):
                anchor = src["anchor"]
                results.append(assess(q, qt, nums, method, src, src["text"],
                                      token_index[anchor], number_index[anchor], matching(points), ()))

        checks_by_key = {}
        uncovered_metrics = set(nums)
        for result in results:
            uncovered_metrics.intersection_update(result["incomplete"])
            for x in result["checks"]:
                key = (x["anchor"], x["metric"], x["claim"], x["evidence"])
                checks_by_key.setdefault(key, x)
        checks = list(checks_by_key.values())
        incomplete = bool(uncovered_metrics)
        conflict = any(r["conflict"] for r in results)
        src, text = None, ""
        if results:
            primary = max(results, key=lambda r: (
                r["verdict"] == V[3], r["stretch"], r["src"] is replacement,
                score(r["src"]), len(r["checks"]),
            ))
            src, text = primary["src"], primary["text"]
            v, why = primary["verdict"], primary["why"]
            if v != V[3] and chain_error:
                v, why = V[4], chain_error
            elif v != V[3] and not (method or primary["stretch"]):
                if missing:
                    v, why = V[1], "partial missing source: " + ",".join(missing)
                elif CONFLICT in codes:
                    v, why = V[4], CONFLICT
                elif len(targets) > 1 and v == V[0]:
                    v, why = V[1], "limited overlap or version caveat"
        elif chain_error:
            v, why = V[4], chain_error
        elif any(WITHDRAWN.intersection(k["signals"]) for k in cit):
            v, why = V[4], WITHDRAWAL
        else:
            v, why = V[5], ",".join(missing) or "no independent comparison"
        if edit is not None:
            if edit["verdict"] == V[5] or missing and edit["verdict"] == V[0]:
                bad.append([cid, "source availability override"])
            elif incomplete and edit["verdict"] == V[0]:
                bad.append([cid, "missing quantitative evidence"])
            elif v == V[3] and edit["verdict"] != V[3]:
                bad.append([cid, "contradiction override"])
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
            cl, allowed = reviewable[finding["claim_id"]]
            source = ground(finding, cl, sc, docs, points)
            require(
                source and source["asset_id"] in allowed
                and finding.get("source_quote") and not overclaim_scan(finding),
                "missing evidence",
            )
        except (ValueError, KeyError, TypeError):
            bad.append("ungrounded overlay finding")
    return dict(
        **locks(w),
        claim_verdicts=rows,
        pending_human_confirmation=pending,
        ungrounded_rejected=bad,
        overlay=overlay,
    )


def verified_with_scope(w):
    ev = check_stage(w, "evidence_verification")
    sc, cur_locks = locked_scope(w)
    rows = ev.get("claim_verdicts")
    require(
        all(ev.get(k) == value for k, value in cur_locks.items())
        and not ev.get("ungrounded_rejected")
        and isinstance(rows, list)
        and all(isinstance(r, dict) for r in rows)
        and [r.get("claim_id") for r in rows] == [c["claim_id"] for c in sc["claims_to_verify"]],
        "verification drift",
    )
    return ev, sc


def verified(w):
    return verified_with_scope(w)[0]


def rollback(w):
    import shutil, tempfile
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
            "chunks.json",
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
