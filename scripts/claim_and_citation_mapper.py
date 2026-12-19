from common import *
from audit_corpus_inventory import corpus_hash

GHOST, CONFLICT, DANGLING, SECONDARY, VERSION = (
    "ghost_citation_missing_from_bib bib_metadata_conflict dangling_or_uncited_reference secondary_citation_unverified source_version_or_retraction_signal".split()
)
PAT = RULES["patterns"]
YEAR = r"(?:19|20)\d{2}"


TIME_WORDS = set("""
    in since from during after before between by until till through throughout
    to of on for at as and or but with without over around near about across
    early late mid spring summer autumn fall winter year years the before afterwards circa
    a an last next past prior following ending ended starting beyond into
    january february march april may june july august september october november december
    jan feb mar apr jun jul aug sep sept oct nov dec
""".split())


def citations(text):
    pairs = []
    for typ, pat in PAT.items():
        for m in re.finditer(pat, text, 0 if typ == "author" else re.I):
            keys = [m[0].rstrip(".,;。)")]
            if typ == "number":
                keys = []
                for bit in m[1].split(","):
                    nums = list(map(int, re.split("[-–]", bit)))
                    if min(nums) == 0 or nums[-1] - nums[0] > 500:
                        keys = []
                        break
                    keys.extend(str(i) for i in range(nums[0], nums[-1] + 1))
            if typ == "author":
                if m[2].isspace() and m[1].lower() in TIME_WORDS:
                    continue
                keys = [m[1] + m[3]]
            if typ == "latex":
                keys = m[1].split(",")
            if typ == "foot":
                keys = [m[1] or m[2]]
            for k in keys:
                pairs.append((m.start(), dict(style=typ, key=k.strip(), raw=m[0])))
    return [x for n, x in sorted(pairs, key=lambda p: p[0])]


def year(s):
    if isinstance(s, dict):
        parts = as_dict(s.get("issued")).get("date-parts")
        s = s.get("year") or s.get("pubYear") or parts or ""
    return next(iter(re.findall(YEAR, str(s))), "")


def doi(s):
    return next(iter(re.findall(PAT["doi"], s, re.I)), "").rstrip(".,)").lower()


def author(s):
    if isinstance(s, list):
        return author(s[0]) if s else ""
    if isinstance(s, dict):
        return author(s.get("family") or s.get("author") or s.get("authors")
                      or s.get("authorString") or s.get("name") or s.get("literal") or "")
    m = re.search(r"[A-Za-z][A-Za-z'-]{1,}", s)
    return m[0].lower() if m else ""


def unique_best(ranked):
    ranked.sort(reverse=True)
    if ranked and ranked[0][0] and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
        return ranked[0][1]


def given_initial(value, surname):
    if isinstance(value, list):
        return given_initial(value[0], surname) if value else ""
    if isinstance(value, dict):
        return str(value.get("given") or "")[:1].lower()
    family = r"\b" + re.escape(surname) + r"\b"
    m = re.search(family + r",?[ \t]+(?!et\b)([a-z])[a-z]*\b", value, re.I)
    if not m:
        m = re.search(r"\b([a-z])[a-z]*\.?[ \t]+" + family, value, re.I)
    return m[1].lower() if m else ""


def title_words(text):
    return set(re.findall(r"[a-z]{3,}|[一-龥]{2,}", text.lower())) - {
        "the", "and", "for", "with", "from", "title", "doi", "author", "journal"
    }


def bibliography_lookup(records):
    """Index DOI and initial surname words, retaining input order for ties."""
    identifiers = defaultdict(set)
    words = defaultdict(set)
    items = list(records)
    for i, (_, raw) in enumerate(items):
        ident = doi(raw)
        if ident:
            identifiers[ident].add(i)
        for word in re.findall(r"\b[a-z]+", raw, re.I):
            words[word.lower()].add(i)

    def matches(ident, surname):
        by_doi = identifiers.get(ident, set())
        first = re.split("[-']", surname, 1)[0]
        candidates = by_doi | words.get(first, set())
        pattern = re.compile(r"\b" + re.escape(surname) + r"(?![a-z])", re.I)
        for i in sorted(candidates):
            key, raw = items[i]
            if i in by_doi or surname and pattern.search(raw):
                yield key

    return matches


def facets(q):
    return [F[0]] + [
        f
        for f, pat in zip(
            F[1:],
            (
                r"\[|\\cite|doi|(?:19|20)\d\d",
                r"random|control|single.arm|盲|随机|对照",
                r"\d+%|[np]\s*[=<>]|显著|mean",
                r"proves?|clinical|caus|all patients|临床|因果|证明",
                r"ethic|转引|cited in|consent|author|伦理",
            ),
        )
        if re.search(pat, q, re.I)
    ]


def build(w, inv, extra):
    cs = lines(w / "chunks.json")
    ma = next((x for x in inv["assets"] if x["role"] == MAN), {})
    mid = ma.get("asset_id")
    body = [c for c in cs if c["asset_id"] == mid and not c["in_references"]]
    refs = {}
    entries = {}
    sources = {}
    events = []
    used = set()
    for c in cs:
        if c["asset_id"] == mid and c["in_references"]:
            m = re.match(r"^\s*(?:\[\^?(\d+)\]|(\d+)[.)])[: ]*\s*(.*)", c["text"], re.S)
            if m:
                refs[m[1] or m[2]] = m[3]
            else:
                refs[author(c["text"]) + year(c["text"]) or c["anchor"]] = c["text"]
    for c in body:
        foot = re.match(r"^\[\^([^\]]+)\]:\s*(.+)", c["text"], re.S)
        if foot:
            refs[foot[1]] = foot[2]
    for a in inv["assets"]:
        for e in a.get("entries") or []:
            key = str(
                e.get("key") or (author(e) or author(e["raw"])) + year(e) or a["asset_id"]
            )
            entries[key] = e
        if a["role"] == SRC:
            sources[a["asset_id"]] = a
    proof = dict(
        references=refs,
        bibliography=list(entries),
        searched_indexes=[x["relpath"] for x in inv["assets"] if x["role"] == BIB],
    )
    mapping = as_dict(inv["manifest"].get("sources") or inv["case"].get("sources"))
    entry_keys = {}
    matching_refs = bibliography_lookup(refs.items())
    matching_entries = bibliography_lookup((k, e["raw"]) for k, e in entries.items())
    for key in entries:
        entry_keys.setdefault(key.lower(), key)
    paths = {a["relpath"]: aid for aid, a in sources.items()}
    headers = {}
    for aid, a in sources.items():
        raw = a["relpath"] + " " + (a.get("header") or "")
        title = re.search(r"^Title[:：]\s*(.+)", a.get("header") or "", re.I | re.M)
        heading = title[1] if title else (a.get("header") or "").strip().split("\n")[0]
        headers[aid] = (raw.lower(), doi(raw), title_words(heading))
    claims = []
    anchors = []

    def record(code, key, cid="", **data):
        events.append(dict(code=code, key=key, claim_id=cid, **data))

    def link(anchor, cid):
        key = anchor["key"]
        low = key.lower()
        ref = refs.get(key, "")
        surname = author(ref or key)
        y = year(key) if anchor["style"] == "author" else year(ref)
        ident = doi(ref or key)

        if not ref and not key.isdigit():
            refkey = unique_best([
                (50 if ident and doi(refs[k]) == ident else 1, k)
                for k in matching_refs(ident, surname) if not y or year(refs[k]) == y
            ])
            if refkey:
                ref = refs[refkey]
                used.add(refkey)
        ek = entry_keys.get(low)
        if not ek and (ref or not key.isdigit()):
            ek = unique_best([
                (1 + 50 * bool(ident and doi(entries[k]["raw"]) == ident)
                 + 10 * bool(y and year(entries[k]) == y), k)
                for k in matching_entries(ident, surname)
            ])
        e = entries.get(ek, {})
        if ek:
            used.add(ek)
        used.add(key)
        if e:
            surname = author(e) or surname
            ident = ident or doi(str(e.get("doi") or e["raw"]))
        if e and not ref:
            found = unique_best([(50 if ident and doi(refs[k]) == ident else 1, k)
                                 for k in matching_refs(ident, surname)])
            if found:
                ref = refs[found]
                used.add(found)
        if (
            not ref
            and not e
            and anchor["style"] in ("number", "author", "latex", "foot")
        ):
            record(GHOST, key, cid, bibliography_check_proof=proof)
        target = mapping.get(key) or mapping.get("[" + key + "]") or mapping.get(ek)
        path = (
            as_dict(target).get("path") or as_dict(target).get("file") or as_str(target)
        )
        sid = paths.get(path)
        if not path:
            ranked = []
            ident = ident or doi(ref)
            y = y or year(e) or year(ref)
            initial = given_initial(e.get("author") or e.get("authors") or ref, surname)
            title = title_words(str(e.get("title") or e.get("articleTitle") or ref)) - {surname}
            for aid, (raw, source_doi, source_title) in headers.items():
                score = (
                    50 * bool(ident and ident == source_doi)
                    + 10 * bool(surname and surname in raw)
                    + 10 * bool(low and not key.isdigit() and low in raw)
                )
                if score:
                    score += bool(y and y in raw)
                    header = sources[aid].get("header") or ""
                    score += 15 * bool(initial and initial == given_initial(header, surname))
                    score += 15 * bool(title & source_title)
                    ranked.append((score, aid))
            sid = unique_best(ranked)
        src = sources.get(sid, {})
        head = (src.get("header") or "").split("\n")[0]
        years = sorted(
            set(
                filter(None, [y, year(ref), year(e), year(head)])
            )
        )
        dois = sorted(
            set(
                filter(
                    None, [doi(ref), doi(key), doi(str(e.get("doi") or e.get("DOI") or "")), doi(head)]
                )
            )
        )
        why = []
        if len(years) > 1:
            why.append("year")
        if len(dois) > 1:
            why.append("doi")
        if ref and surname and author(ref) and surname != author(ref):
            why.append("author")
        if (
            head
            and surname
            and re.search(r"author[:：]", head, re.I)
            and surname not in head.lower()
        ):
            why.append("source author")
        if (
            e.get("title")
            and head
            and re.search("title[:：]", head, re.I)
            and normalize(str(e["title"])) not in normalize(head)
        ):
            why.append("title")
        if why:
            record(CONFLICT, key, cid, fields=why, years=years, dois=dois, header=head)
        raw = e.get("raw") or ""
        flags = set()
        if raw.lstrip().startswith("{"):
            # Inspect values, never serialized property names.
            fields = []
            for name, value in e.items():
                tag = name.lower().replace("_", "").removeprefix("is")
                if tag in ("retracted", "withdrawn", "retraction", "withdrawal"):
                    if str(value).strip().lower() in ("true", "1", "yes", "y", "retracted", "withdrawn"):
                        flags.add("withdrawn" if tag.startswith("with") else "retracted")
                elif name not in ("raw", "key") and isinstance(value, str):
                    fields.append(value)
            raw = " ".join(fields)
        signals = sorted(flags.union(re.findall(
            r"retracted|withdrawn|erratum|corrigendum|preprint(?:_v\d+)?|预印本|撤稿",
            " ".join([ref, raw, src.get("relpath") or "", head]).lower(),
        )))
        if signals:
            record(VERSION, key, cid, signals=signals)
        state = (
            as_dict(target).get("status") or src.get("status") or "missing_source_file"
        )
        if not sid and (ref or e or path):
            record(DANGLING, key, cid, reason="missing or ambiguous full text", status=state)
        elif sid and (state != FULL or src["status"] != FULL):
            record(DANGLING, key, cid, reason=state if state != FULL else src["status"])
        if set(signals) & {"withdrawn", "retracted", "撤稿"}:
            rank = 5
        elif any("erratum" in tag or "corrigendum" in tag for tag in signals):
            rank = 1
        elif any("preprint" in tag or "预印本" in tag for tag in signals):
            rank = 2
        elif state != FULL:
            rank = 6
        elif re.search(
            r"version of record|(?:^|[_\s])vor\b|正式版",
            head + " " + src.get("relpath", ""),
            re.I,
        ):
            rank = 0
        else:
            rank = 4
        return dict(
            reliability=RULES["reliability"][rank],
            **anchor,
            claim_id=cid,
            bib_key=ek,
            source_asset_id=sid,
            status=state,
            signals=signals,
        )

    focus = [
        str(x)
        for k in ("claims", "claims_to_verify", "check_items", "review_facets")
        for x in as_list(inv["case"].get(k))
    ]
    focus += re.findall(r"(?m)^(?:[-*]|\d+[.)])\s+(.+)", inv["task"])
    for c in body:
        if c["code"]:
            continue
        for q in re.split(
            r"(?<=[。！？!?])\s*|(?<!et al\.)(?<!\b[A-Z]\.)(?<=\.)\s+(?=[A-Z\u4e00-\u9fff])",
            c["text"],
        ):
            q = q.strip()
            if len(q) < 4 or re.fullmatch(r"[\s|:-]+", q):
                continue
            if re.match(r"\[\^\w+\]:", q):
                continue
            cite = citations(q)
            if not cite and not re.search(
                r"\d|[。.!？]|[^\W\d_]{4,}\s+[^\W\d_]{3,}|[一-龥]{5}", q
            ):
                continue
            cid = f"CL{len(claims)+1:02}"
            links = [link(k, cid) for k in cite]
            anchors.extend(links)
            if re.search("as cited in|cited by|quoted in|转引自|据.*转述", q, re.I):
                record(SECONDARY, ",".join(k["key"] for k in links), cid)
            claims.append(
                dict(
                    claim_id=cid,
                    section=c["section"],
                    manuscript_anchor=c["anchor"],
                    claim_quote=q,
                    review_facets=facets(q),
                    extracted_quant_tokens=re.findall(r"[-+]?\d+(?:\.\d+)?%?", q),
                    citations=links,
                )
            )
    for k in sorted((set(refs) | set(entries)) - used):
        record(DANGLING, k, reason="uncited")
    clues = {}
    for k, pat in TAX["checks"].items():
        hits = [
            c
            for c in body
            if not c["code"]
            and re.search(pat, c["text"], re.I)
            and not (
                k.startswith("control_group")
                and re.search("without|no control|无对照|未设", c["text"], re.I)
            )
        ]
        clues[k] = dict(
            count=len(hits),
            hits=[c["anchor"] for c in hits],
            identifiers=[
                v
                for c in hits
                for v in re.findall(r"https?://\S+|\b[A-Z]*[-#]?\d{3,}\b", c["text"])
            ],
            scanned_sections_anchor=[c["anchor"] for c in body],
            needs_review=not hits,
        )
    seen_claims = {cl["claim_quote"] for cl in claims}
    by_anchor = {c["anchor"]: c for c in body}
    for x in as_list(extra.get("claims_to_verify")):
        q = x["claim_quote"]
        if q in seen_claims:
            continue
        c = by_anchor.get(x["manuscript_anchor"])
        require(c and quote_in_text(q, c["text"]), "invalid manuscript anchor or quote")
        seen_claims.add(q)
        cid = f"CL{len(claims)+1:02}"
        links = [link(k, cid) for k in citations(q)]
        anchors.extend(links)
        claims.append(
            dict(
                claim_id=cid,
                section=c["section"],
                manuscript_anchor=c["anchor"],
                claim_quote=q,
                citations=links,
                review_facets=facets(q),
                extracted_quant_tokens=re.findall(r"\d+(?:\.\d+)?", q),
            )
        )
    return dict(
        manuscript_ref=mid,
        claims_to_verify=claims,
        citation_anchors=anchors,
        bibliography_consistency=events,
        bibliography_check_proof=proof,
        norm_and_method_clues=clues,
        audit_facets=F,
        sections=ma.get("sections") or list(dict.fromkeys(c["section"] for c in body)),
        requested_checks=[
            dict(
                check=k,
                matched=[
                    x["claim_id"]
                    for x in claims
                    if k in x["claim_quote"]
                    or k in x["review_facets"]
                    or k.lower() in x["section"].lower()
                ],
            )
            for k in focus
        ],
        non_overreach_locks=dict(
            strict_audit_only=True,
            no_rewriting=True,
            no_author_judgment=True,
            no_modeling=True,
            no_review_writing=True,
        ),
    )


def locks(w):
    inv = check_stage(w, "corpus_inventory")
    require(inv["corpus_sha256"] == corpus_hash(w), "corpus drift")
    return dict(
        rules_sha256=digest([RULES, TAX]),
        scope_sha256=sha(w / "audit_scope.json"),
        corpus_sha256=inv["corpus_sha256"],
        inventory_sha256=sha(w / "corpus_inventory.json"),
        case_sha256=inv["case_sha256"],
        task_sha256=inv["task_sha256"],
        case_id=inv["case_id"],
    )


def locked_scope(w):
    current = locks(w)
    require(check_stage(w, "rules_lock") == current, "scope or rules drift")
    return load(w / "audit_scope.json"), current


def scope(w):
    return locked_scope(w)[0]


def main():
    a = parser("scope").parse_args()
    w = a.work
    inv = inventory(w)
    sc = build(w, inv, as_dict(load(a.scope)) if a.scope else {})
    errors = validate_against_contract(
        sc, load(ROOT / "schemas/audit_scope.schema.json")
    )
    require(not errors, errors)
    write(w / "audit_scope.json", sc)
    seal(w, "rules_lock", locks(w))
    trace(w, "claim_citation_map", inv, sc)
    print(
        "claims",
        len(sc["claims_to_verify"]),
        "events",
        len(sc["bibliography_consistency"]),
    )


if __name__ == "__main__":
    run(main)
