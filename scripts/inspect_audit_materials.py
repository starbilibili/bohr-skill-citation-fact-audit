from common import *


def main():
    p = parser("facets-out")
    for (
        k
    ) in "list manuscript cited-sources bib references anomalies include-references".split():
        p.add_argument("--" + k, action="store_true")
    for k in "asset table rows search regex".split():
        p.add_argument("--" + k)
    for k, v in dict(limit=20, offset=0, max_chars=6000).items():
        p.add_argument("--" + k.replace("_", "-"), type=int, default=v)
    a = p.parse_args()
    w = a.work
    inv = inventory(w)
    roles = [
        r
        for r, use in [(SRC, a.cited_sources), (MAN, a.manuscript), (BIB, a.bib)]
        if use
    ]
    assets = {
        x["asset_id"]: x
        for x in inv["assets"]
        if (not roles or x["role"] in roles)
        and (not a.asset or a.asset in (x["asset_id"], x["relpath"]))
    }
    skipped = [k for k, x in assets.items() if x["status"] not in (FULL, "ok")]
    out = []
    excluded = 0
    if a.list:
        out = [
            {k: x[k] for k in ("asset_id", "relpath", "role", "status", "issues")}
            for x in assets.values()
        ]
    elif a.anomalies:
        out = inv["advisory"]
    elif a.bib:
        out = [e for x in assets.values() for e in x.get("entries") or []]
    elif a.table:
        start, end = (a.rows or "0:20").split(":")
        for t in load(w / "tables_index.json"):
            if a.table in (t["asset_id"], t["table_id"]):
                out.extend(
                    dict(
                        table_id=t["table_id"],
                        row=n + 1,
                        values=dict(zip(t["headers"], r)),
                    )
                    for n, r in enumerate(t["rows"])
                    if int(start or 0) <= n < int(end or len(t["rows"]))
                )
    else:
        for c in lines(w / "chunks.jsonl"):
            if c["asset_id"] not in assets:
                continue
            if c["in_references"] and not (a.references or a.include_references):
                excluded += 1
                continue
            if a.references and not c["in_references"]:
                continue
            out.append(dict(anchor=c["anchor"], text=c["text"]))
    if a.search:
        out = [x for x in out if a.search.casefold() in dump(x).casefold()]
    if a.regex:
        out = [x for x in out if re.search(a.regex, dump(x), re.I)]
    if a.facets_out:
        require(a.facets_out.is_relative_to(w), "outside work")
        write(
            a.facets_out,
            dict(facets=inv["case"].get("review_facets") or F, task=inv["task"]),
        )
    meta = dict(
        retrieval_scope=dict(
            searched_assets=len(assets),
            skipped_unreadable=skipped[:5],
            excluded_references_chunks=excluded,
        ),
        matches=len(out),
    )
    if not out:
        meta.update(
            retrieval_diagnostics="zero matches",
            suggested_relaxations=["--list", "remove filters", "--include-references"],
        )
    start = max(0, a.offset)
    cap = min(6000, max(320, a.max_chars))
    page = [dump(meta)]
    for x in out[start : start + min(50, max(1, a.limit))]:
        size = cap - len("\n".join(page)) - 42
        if size < 80:
            break
        row = dump(x)
        page.append(row if len(row) <= size else row[: size - 1] + "…")
    nxt = start + len(page) - 1
    if nxt < len(out):
        page.append("--offset " + str(nxt))
    trace(w, "audit_material_inspect", vars(a).__str__(), page)
    print("\n".join(page)[: cap - 1])


if __name__ == "__main__":
    run(main)
