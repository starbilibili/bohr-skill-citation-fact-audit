"""Read-only inventory and content-addressed snapshots."""

from common import *


def scan(root, exclude):
    stack = [root]
    while stack:
        p = stack.pop()
        rel = p.relative_to(root).as_posix()
        if rel != "." and rel in exclude:
            continue
        row = dict(relpath=rel, mode=p.lstat().st_mode & 0o7777)
        if p.is_symlink():
            try:
                escape = not p.resolve().is_relative_to(root)
            except Exception:
                escape = True
            row.update(
                status="skipped_symlink",
                symlink_escapes_root=escape,
                target=os.readlink(p),
            )
        elif p.is_dir():
            try:
                require(row["mode"] & 0o444 and row["mode"] & 0o111, "permission")
                with os.scandir(p) as it:
                    stack.extend(sorted([Path(e.path) for e in it], reverse=True))
                row.update(status="directory")
            except (OSError, ValueError):
                row.update(status="directory_unreadable")
        else:
            try:
                row.update(status="ok", sha256=sha(p), size_bytes=p.stat().st_size)
            except (OSError, ValueError):
                row.update(status="file_unreadable")
        yield row


def role(rel):
    p = Path(rel)
    name = p.name.lower()
    ext = p.suffix.lower()
    if name in ("case.json", "task.md") or name.startswith(
        ("source_manifest", "review_rubric")
    ):
        return CTRL
    if ext in (".csv", ".tsv", ".xlsx", ".sqlite", ".db", ".sqlite3"):
        return TABLE
    if ext in (".bib", ".ris", ".nbib", ".enw", ".json"):
        return BIB
    if ext in (".md", ".pdf", ".txt", ".docx", ".tex", ".html", ".htm", ".markdown"):
        return SRC
    return NOISE


def markdown_tables(cs):
    for n, c in enumerate(cs):
        if c["code"] or c["in_references"]:
            continue
        t = c["text"].strip()
        if (
            not re.fullmatch(r"\|?[\s:|-]+\|?", t)
            or "---" not in t
            or "|" not in t
            or not n
        ):
            continue
        rows = []
        for d in cs[n - 1 :]:
            if d == c:
                continue
            if "|" not in d["text"] or d["code"]:
                break
            rows.append([x.strip() for x in d["text"].strip().strip("|").split("|")])
        if rows:
            yield "line" + str(c["line_start"]), rows


def parse(p, a, tables, cs, stdlib):
    ext = p.suffix.lower()
    r = a["role"]
    issues = a["issues"]
    aid = a["asset_id"]

    def table(name, rows):
        if len(rows) < 2:
            issues.append("empty_table")
        tables.append(
            dict(
                asset_id=aid,
                table_id=aid + "_" + name,
                name=name,
                headers=rows[0] if rows else [],
                rows=rows[1:],
            )
        )

    if r == NOISE:
        issues.append("ignored_noise")
        return
    if ext == ".pdf":
        info = extract_pdf(p, stdlib)
        pages = info.pop("pages")
        a.update(info)
        if info["status"] != "ok":
            return
    elif ext == ".docx":
        import xml.etree.ElementTree as ET
        import zipfile

        with zipfile.ZipFile(p) as z:
            xml = ET.fromstring(z.read("word/document.xml"))
            pages = [
                (
                    1,
                    [
                        "".join(t.text or "" for t in para.iterfind(".//{*}t"))
                        for para in xml.iterfind(".//{*}p")
                    ],
                )
            ]
    elif ext in (".xlsx", ".sqlite", ".db", ".sqlite3"):
        for name, rows in (xlsx(p) if ext == ".xlsx" else sqltables(p)):
            table(name, rows)
        return
    else:
        s, a["encoding"] = decode(p.read_bytes())
        if r == CTRL:
            a["control"] = as_dict(json.loads(s)) if ext == ".json" else s
            return
        if r == BIB:
            a["entries"] = list(bibliography(s, ext, issues))
            return
        if r == TABLE:
            import csv
            table(
                "data",
                list(
                    csv.reader(io.StringIO(s), delimiter="\t" if ext == ".tsv" else ",")
                ),
            )
            return
        if ext in (".htm", ".html"):
            import html

            s = re.sub(
                r"<!--.*?-->|<(script|style|noscript|template)\b[^>]*>.*?</\1\s*>",
                " ", s, flags=re.I | re.S,
            )
            s = html.unescape(
                re.sub(
                    "<[^>]+>",
                    "",
                    re.sub(r"</?(?:p|br|div|h\d)\b[^>]*>", "\n\n", s, flags=re.I),
                )
            )
        pages = [(i, page.splitlines()) for i, page in enumerate(s.split("\f"), 1)]
    blocks = list(chunks(a, pages))
    cs.extend(blocks)
    if ext in (".md", ".markdown"):
        for name, rows in markdown_tables(blocks):
            table(name, rows)
    a["header"] = "\n".join(pages[0][1])[:500] if pages else ""
    a["status"] = FULL if blocks else "missing_source_file"
    if re.search(
        r"abstract[_ -]only|仅摘要|(?:^|[/_.-])abstract[.\/]",
        a["relpath"],
        re.I,
    ) or re.match(
        r"^\s*#*\s*(?:abstract[_ -]only|仅摘要)(?:[.。:：\r\n]|$)", a["header"], re.I
    ) or (blocks and all(c["section"].lower() in ("abstract", "摘要") for c in blocks)):
        a["status"] = "abstract_only_insufficient"
    a["sections"] = list(
        dict.fromkeys((a.get("sections") or []) + [c["section"] for c in blocks])
    )


def main():
    import shutil
    p = parser("input", "case", "task", "output")
    p.add_argument("--exclude", nargs="+", default=[])
    p.add_argument("--manuscript")
    opt = p.parse_args()
    i, w, o = opt.input, opt.work, opt.output
    require(i and o and i.is_dir(), "input/output")
    separate(i, w, o)
    require(not w.is_relative_to("/input") and not o.is_relative_to("/input"), "input")
    for path in (opt.case, opt.task):
        if path:
            require(path.is_relative_to(i), "external control")
    exclude = [safe(x) for x in opt.exclude if x != "."]
    rows = list(scan(i, exclude))
    assets = []
    cs = []
    tables = []
    case = {}
    task = ""
    manifest = {}
    notes = []
    for row in rows:
        rel = row["relpath"]
        p = i / rel
        if row["status"] == "directory":
            continue
        aid = "D" + digest(rel)[:10]
        r = role(rel)
        if p in (opt.case, opt.task):
            r = CTRL
        a = dict(row, role=r, asset_id=aid, issues=[])
        assets.append(a)
        if row["status"] != "ok":
            notes.append(rel + " " + row["status"])
            continue
        snap = "snapshots/raw/" + aid + "__" + re.sub("[^\\w.-]", "_", p.name)[-70:]
        dst = w / snap
        with atomic(dst) as t:
            shutil.copyfile(readable(p), t)
        require(sha(dst) == a["sha256"], "snapshot mismatch")
        row["snapshot"] = snap
        try:
            parse(dst, a, tables, cs, opt.stdlib_only)
        except Exception as e:
            a.update(status="corrupt_or_encrypted")
            a["issues"].append("parse_error " + type(e).__name__)
        control = a.pop("control", None)
        if p == (opt.case or i / "case.json"):
            case = as_dict(control)
        elif p == (opt.task or i / "task.md"):
            task = as_str(control)
        elif p.name.startswith("source_manifest"):
            manifest.update(as_dict(control))
        notes.extend(rel + " " + x for x in a["issues"])
        if a["status"] not in ("ok", FULL):
            notes.append(rel + " " + a["status"])
    names = Counter(Path(a["relpath"]).name for a in assets)
    notes.extend("duplicate basename " + n for n, count in names.items() if count > 1)
    target = opt.manuscript or next(
        (
            x[k]
            for x in (manifest, case)
            for k in (
                "manuscript",
                "manuscript_path",
                "manuscript_ref",
                "manuscript_file",
            )
            if x.get(k)
        ),
        None,
    )
    if isinstance(target, dict):
        target = target.get("path") or target.get("relpath")
    pool = [a for a in assets if a["role"] == SRC]
    if not pool and not any(a["role"] == BIB for a in assets):
        s = next(
            (
                as_str(case[k])
                for k in ("manuscript_text", "paper_text", "article_text", "full_text")
                if case.get(k)
            ),
            "",
        )
        if s:
            a = dict(
                asset_id="Dembedded",
                relpath="case:manuscript_text",
                status=FULL,
                role=SRC,
                issues=[],
                sha256=digest(s),
            )
            cs.extend(chunks(a["asset_id"], [(1, s.splitlines())]))
            pool.append(a)
            assets.append(a)

    def score(a):
        n = a["relpath"].lower()
        return (
            10 * bool(re.search("manuscript|under.review|稿件|待审|^paper", n))
            - 12 * bool(re.search("cited|source|reference", n))
            + len(a.get("sections") or [])
        )

    chosen = (
        next(
            (a for a in pool if a["relpath"] == str(target).removeprefix("/input/")),
            None,
        )
        if target
        else max(pool, key=score, default=None)
    )
    if chosen:
        chosen.update(role=MAN)
    else:
        notes.append("missing manuscript")
    if (
        chosen
        and chosen["status"] == "abstract_only_insufficient"
        and "abstract" not in chosen["relpath"].lower()
    ):
        chosen["status"] = FULL
    inv = dict(
        input=str(i),
        output=str(o),
        case=case,
        task=task,
        manifest=manifest,
        case_id=(
            case.get("case_id") if case.get("case_id") is not None else "unassigned"
        ),
        assets=assets,
        advisory=notes,
        exclude=exclude,
        stdlib_only=opt.stdlib_only,
    )
    for k, path in [
        ("case", opt.case or i / "case.json"),
        ("task", opt.task or i / "task.md"),
    ]:
        inv[k + "_sha256"] = next(
            (a.get("sha256") for a in assets if i / a["relpath"] == path), None
        )
    write(w / "snapshot_manifest.json", rows)
    write_lines(w / "chunks.json", cs)
    write(w / "tables_index.json", tables)
    inv["corpus_sha256"] = corpus_hash(w)
    seal(w, "corpus_inventory", inv)
    write(
        w / "audit_digest.md",
        (
            "\n".join(
                [inv["case_id"].__str__()]
                + [
                    f"{a['asset_id']} {a['role']} {a['relpath']} {a['status']}"
                    for a in assets
                ]
                + notes
            )
        )[:1600],
    )
    schema, _ = contract(case)
    write(
        o / "result.json",
        early_partial_result(
            inv["case_id"],
            schema,
            [a["relpath"] for a in assets],
            notes + ["inventory only"],
        ),
    )
    write(w / "tool_trace.json", [])
    trace(w, "audit_corpus_inventory", rows, inv)
    print("assets", len(assets), "chunks", len(cs), "tables", len(tables))


def corpus_hash(w):
    return digest(
        [
            sha(w / x)
            for x in ("chunks.json", "tables_index.json", "snapshot_manifest.json")
        ]
    )


if __name__ == "__main__":
    run(main)
