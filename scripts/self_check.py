"""Package and offline regression probes. All dynamic fixtures are temporary."""

from common import *
import base64, shutil, tempfile, zlib
import py_compile
import sqlite3
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(ROOT / "examples"))
from run_minimal_demo import run_demo


def package(root, strict=False):
    link = root / "GITHUB_URL.txt"
    if strict or link.is_file():
        require(link.is_file(), "missing GITHUB_URL.txt")
        url = readable(link).read_text().strip()
        require(
            re.fullmatch(r"https://github\.com/[a-zA-Z0-9-]+/[\w.-]+/?", url)
            and not re.search("example|placeholder|your[-_]|/repo/?$", url, re.I),
            "invalid GitHub URL",
        )
        raw = link.read_bytes()
        require(
            raw.endswith(b"\n") and raw.count(b"\n") == 1,
            "GITHUB_URL must be one line",
        )
    allpaths = list(root.rglob("*"))
    require(
        not any(
            p.is_symlink() or p.name in ("__pycache__", ".DS_Store", ".git")
            for p in allpaths
        ),
        "unexpected path",
    )
    files = [p for p in allpaths if p.is_file()]
    require(1 <= len(files) <= 50, "package count")
    total = 0
    with tempfile.TemporaryDirectory() as tmp:
        for i, p in enumerate(files):
            require(
                p.suffix not in (".tsv", ".ris", ".xml", ".jsonl", ".log"),
                "forbidden extension " + p.name,
            )
            require(
                p.name == "LICENSE"
                or p == link
                or p.suffix
                in (".md", ".py", ".json", ".yaml", ".yml", ".csv", ".bib", ".txt", ".tex"),
                "extension " + p.name,
            )
            data = p.read_bytes()
            s = data.decode("utf8")
            total += len(data)
            require(
                len(data) <= 500000
                and not any(
                    x in s
                    for x in ("\0", "/Us" + "ers/", "/ho" + "me/", "C:" + chr(92))
                ),
                "sensitive path or binary",
            )
            require(
                not re.search(
                    r'(?:sk-[\w-]{20,}|gh[pousr]_[\w]{20,}|AKIA[A-Z0-9]{16}|BEGIN [A-Z ]*PRIVATE KEY|[\w.-]+@[\w-]+\.\w+|(?:api[_-]?key|token|password)\s*[:=]\s*["\x27]?[\w-]{12,})',
                    s,
                    re.I,
                ),
                p.name + " sensitive",
            )
            if p.suffix == ".py":
                py_compile.compile(str(p), cfile=str(Path(tmp) / str(i)), doraise=True)
            if p.suffix in (".json", ".yaml"):
                json.loads(s)
    require(total <= 2000000, "size")
    skill = (root / "SKILL.md").read_text()
    sub = (root / "SUBMISSION.md").read_text()
    estimate = sum(2 if ord(x) > 127 else 0 for x in skill) + len(
        re.findall(r"[a-zA-Z]{1,4}|\d+|[^a-zA-Z0-9\s\u0080-\U0010ffff]|\n", skill)
    )
    require(
        170 <= len(skill.splitlines()) <= 200
        and len(skill.encode()) <= 6500
        and estimate < 3000
        and "16384" not in skill
        and not re.search(r"(?m)^\s*cat\s", skill),
        "skill lines/tokens " + str(estimate),
    )
    require(
        50 <= len(sub.splitlines()) <= 70
        and re.findall("^#+ .*", sub, re.M) == ["## 好任务", "## 好作品", "## 好效果"],
        "submission structure",
    )
    require(
        load(root / "examples/sample_outputs/expected_result_example.json")[
            "_example_notice"
        ]
        == "ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY",
        "notice",
    )
    excerpt = (
        root / "examples/sample_outputs/expected_report_excerpt.md"
    ).read_text()
    require(
        excerpt.splitlines()[0].strip() == "ILLUSTRATIVE_SYNTHETIC_EXAMPLE_ONLY"
        and len(excerpt.splitlines()) >= 30,
        "report excerpt",
    )
    return dict(files=len(files), bytes=total, token_estimate=estimate)


def make_pdf(filters="", lock=False, scan=False):
    raw = b"BT /F1 12 Tf 40 400 Td (Evidence from readable membrane measurements) Tj ET"
    if "Flate" in filters:
        raw = zlib.compress(raw)
    if "ASCII85" in filters:
        raw = base64.a85encode(raw, adobe=True)[2:]
    extra = b""
    if lock:
        owner = b"Z" * 32
        fid = b"ABCD"
        key = md5(PAD + owner + (-4).to_bytes(4, "little", signed=True) + fid)[:5]
        raw = decrypt_stream(key, 4, 0, raw, len(raw))
        extra = f"5 0 obj << /Filter /Standard /R 2 /V 1 /O <{owner.hex()}> /P -4 /U <{rc4(key,PAD).hex()}> >> endobj\ntrailer << /Encrypt 5 0 R /ID [<{fid.hex()}> <{fid.hex()}>] >>".encode()
    return (
        b"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >> endobj
4 0 obj << """
        + (b"/Subtype /Image " if scan else b"")
        + (("/Filter " + filters + " ") if filters else "").encode()
        + b"/Length "
        + str(len(raw)).encode()
        + b" >>\nstream\n"
        + raw
        + b"\nendstream\nendobj\n"
        + extra
        + b"\n%%EOF"
        + b" " * 1500
    )


def probes(tmp):
    checks = []

    def test(name, ok):
        require(ok, name)
        checks.append(name)

    issues = []
    entries = list(
        bibtex(
            (ROOT / "examples/minimal_case/refs.bib").read_text()
            + "\n@article{bad,title={oops",
            issues,
        )
    )
    test(
        "bib",
        entries[0]["journal"] == "Membrane Letters"
        and all(
            k in entries[0]
            for k in ("date-added", "primary-class", "bdsk-url-1", "eprint-type")
        )
        and issues,
    )
    p = tmp / "probe.xlsx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(
            "xl/styles.xml",
            '<styleSheet><numFmts><numFmt numFmtId="170" formatCode="[Red]0.00"/></numFmts><cellXfs><xf numFmtId="170"/><xf numFmtId="14"/></cellXfs></styleSheet>',
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            '<worksheet><row><c><v>42</v></c><c s="1" t="str"><v>43</v></c><c s="1" t="e"><v>44</v></c><c t="s"><v/></c><c s="1"><v>45000</v></c></row></worksheet>',
        )
    test("xlsx", list(xlsx(p))[0][1][0] == ["42", "43", "44", "", "2023-03-15"])
    db = tmp / "probe.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE data(ion TEXT)")
    con.execute("INSERT INTO data VALUES ('Na')")
    con.commit()
    con.close()
    h = sha(db)
    test("sqlite", list(sqltables(db))[0][1] == [["ion"], ["Na"]] and h == sha(db))
    test("sodium", "Na" not in MISSING and "NA" in MISSING)
    p = tmp / "probe.pdf"
    for f in ("/ASCII85Decode", "[/ASCII85Decode /FlateDecode]", ""):
        write(p, make_pdf(f, lock=not f))
        pdf = extract_pdf(p, True)
        test("pdf " + f, "Evidence" in str(pdf["pages"]))
    write(p, p.read_bytes().replace(b"/R 2", b"/R 4"))
    bad = b"This is a sufficiently readable encrypted passage (cid:12)"
    with patch(
        "common.subprocess.run", return_value=subprocess.CompletedProcess([], 0, bad)
    ):
        pdf = extract_pdf(p)
        test(
            "glyph",
            pdf["encrypted"]
            and pdf["attempts"][:5] == list(PDF_BACKENDS)
            and "partial_glyph_loss" in pdf["issues"],
        )
    write(p, make_pdf(scan=True))
    test("scan", extract_pdf(p, True)["status"] == "unextractable_scan_layer")
    c = list(
        chunks(
            "D",
            [
                (
                    1,
                    [
                        "References",
                        "Methods in Oxford Press, 2021.",
                        "Appendix A",
                        "data",
                    ],
                )
            ],
        )
    )
    test("references", c[0]["in_references"] and not c[-1]["in_references"])
    test(
        "quote",
        quote_in_text('thermodynamic ... "ion"', "thermo-\ndynamic buffer “ion”")
        and not quote_in_text("14", "114"),
    )
    link = tmp / "alias"
    link.symlink_to(tmp, target_is_directory=True)
    i = tmp / "input"
    shutil.copytree(ROOT / "examples/minimal_case", i)
    f = i / "hidden.txt"
    d = i / "hidden"
    d.mkdir()
    write(f, "data")
    try:
        os.chmod(d, 0)
        os.chmod(f, 0)
        res = run_demo(link / "probe", True, link / "input")
        w = tmp / "probe/work"
        inv = load(w / "corpus_inventory.json")
        test("rollback", res["rollback"] == 1 and res["gates"] == 8)
        test(
            "chmod",
            {"directory_unreadable", "file_unreadable"}
            <= {a["status"] for a in inv["assets"]},
        )
        test(
            "controls",
            len(
                [
                    a
                    for a in inv["assets"]
                    if a["role"] == CTRL and "empty_table" not in a["issues"]
                ]
            )
            == 3
            and len(load(w / "tables_index.json")) == 1,
        )
        test(
            "mode",
            all(
                stat.S_IMODE(p.stat().st_mode) == (0o755 if p.is_dir() else 0o644)
                for p in (tmp / "probe").rglob("*")
            ),
        )
    finally:
        os.chmod(d, 0o755)
        os.chmod(f, 0o644)
        link.unlink(missing_ok=True)
    return checks


def main():
    p = BatchParser()
    p.add_argument("--stdlib-only", action="store_true")
    p.add_argument("--strict-github", action="store_true")
    a = p.parse_args()
    summary = package(ROOT, a.strict_github)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        tests = probes(root)
        r = run_demo(root / "a", a.stdlib_only)
        s = run_demo(root / "b", not a.stdlib_only)
        require(r == s and r["gates"] == 8 and r["rollback"] == 1, "demo drift")
        print(dump(dict(**summary, probes=len(tests), modes=2, **r)))


if __name__ == "__main__":
    run(main)
