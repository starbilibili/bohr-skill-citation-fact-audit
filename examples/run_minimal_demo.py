"""Replay a synthetic review in a fresh directory."""

import sys, tempfile, subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
S = HERE.parent / "scripts"
sys.path.insert(0, str(S))
from common import BatchParser, load, write, digest, sha, require


def run_demo(root, stdlib=False, source=None):
    i = source or HERE / "minimal_case"
    w = root / "work"
    o = root / "output"
    case = i / "case.json"

    def step(name, *args):
        p = subprocess.run(
            [
                sys.executable,
                "-B",
                S / (name + ".py"),
                "--work",
                w,
                *args,
                *(["--stdlib-only"] if stdlib else []),
            ],
            capture_output=True,
            text=True,
            timeout=90,
        )
        require(not p.returncode, name + " " + (p.stderr or p.stdout)[:380])

    step("audit_corpus_inventory", "--input", i, "--output", o, "--case", case)
    step("claim_and_citation_mapper")
    step("evidence_grounding_verifier")
    step("evidence_grounding_verifier", "--rollback-verify")
    payload = load(w / "payload_template.json")
    replay = load(HERE / "minimal_case_replay.json")
    if source is None:
        payload.update(replay["audit_payload"])
    write(w / "audit_payload.json", payload)
    write(w / "draft.md", replay["draft"] if source is None else "仅核对给定材料。")
    step("finding_and_chain_reconciler", "--payload", w / "audit_payload.json")
    step(
        "contract_compiler",
        "--case",
        case,
        "--output",
        o,
        "--append-missing-claims",
        "--draft-report",
        w / "draft.md",
    )
    step("consistency_auditor", "--case", case, "--output", o)
    subprocess.run(
        [sys.executable, "-B", o / "repro_audit.py"], capture_output=True, check=True
    )
    obj = load(w / "reconciled_audit.json")
    gate = load(w / "gate_report.json")
    return dict(
        status=gate["status"],
        gates=sum(gate["gates"].values()),
        claims=len(obj["claim_verdicts"]),
        findings=len(obj["findings"]),
        rollback=load(w / "rollback_verification.json")["hash_match_rate"],
        fingerprint=digest(
            [
                sha(o / p)
                for p in (
                    "result.json",
                    "claim_verification_matrix.csv",
                    "audit_findings_ledger.csv",
                    "report.md",
                    "repro_audit.py",
                    "final_reply_brief.md",
                )
            ]
        ),
    )


if __name__ == "__main__":
    p = BatchParser()
    p.add_argument("--stdlib-only", action="store_true")
    p.add_argument("--dest", type=Path)
    p.add_argument("--keep-out", action="store_true")
    a = p.parse_args()
    if a.keep_out:
        require(not a.dest, "use either --dest or --keep-out")
        root = Path(tempfile.mkdtemp(prefix="s16_demo_"))
        print(run_demo(root, a.stdlib_only))
        print("kept work:", root / "work")
        print("kept output:", root / "output")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            if a.dest:
                require(
                    not a.dest.exists() and not a.dest.is_relative_to(HERE.parent),
                    "use fresh destination outside package",
                )
            print(run_demo(a.dest or Path(tmp), a.stdlib_only))
