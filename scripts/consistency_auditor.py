from contract_compiler import *
from finding_and_chain_reconciler import snippet
from evidence_grounding_verifier import rollback, scope
from harness_core.skill_runner import StateManager


GATE_HINTS = {
    1: "Restore sealed stage artifacts and rerun evidence_grounding_verifier --rollback-verify.",
    2: "Rerun finding_and_chain_reconciler so grounding and candidate hashes match.",
    3: "Re-project result.json against the case output_contract via contract_compiler.",
    4: "Fix fabricated totals or ungrounded numbers in draft/payload, then recompile.",
    5: "Recompile so the CSV ledgers and repro_audit.py match the sealed candidate.",
    6: "Recompile report.md with --append-missing-claims to restore every evidence line.",
    7: "Keep tool_trace.json complete and export it unchanged.",
    8: "Regenerate final_reply_brief.md via compile_final_reply_brief (<=400 tokens).",
}


def gate_details(gates, errors):
    details = []
    for n in sorted(k for k, v in gates.items() if not v):
        msg = next(
            (e for e in errors if e.startswith(f"Gate {n} ")), f"Gate {n} failed"
        )
        details.append(
            dict(
                code=f"GATE_{n}",
                path="$",
                message=str(msg)[:300],
                fix_hint=GATE_HINTS.get(n, "Fix the reported blocker and rerun the audit."),
            )
        )
    return details


def refresh_state(w, inv, o, ok, notes, errors=None, gates=None):
    try:
        mgr = StateManager(w)
        if not ok and not mgr.exists():
            return
        mgr.init_or_load(
            skill_dir=ROOT,
            input_dir=Path(inv["input"]),
            output_dir=o,
            case_id=inv["case_id"],
        )
        if ok:
            mgr.record_step_ok(
                "audit",
                artifacts={"gate_report": "gate_report.json"},
                status="complete",
                advisory_issues=list(notes)[:20],
                case_id=inv["case_id"],
            )
        else:
            acc = ErrorAccumulator("audit")
            for d in gate_details(gates or {}, errors or []):
                acc.add(d["code"], d["message"], fix_hint=d["fix_hint"])
            mgr.record_step_fail("audit", acc)
    except (OSError, ValueError, KeyError):
        pass


def main():
    a = parser("case", "output").parse_args()
    w = a.work
    o = a.output
    require(o and w != o, "work/output")
    inv = inventory(w)
    require(o == Path(inv["output"]), "output mismatch")
    errors = []
    notes = []
    gates = {}
    schema = {}
    cand = {}
    rec = {}
    exported = []

    def gate(n, fn):
        try:
            fn()
            gates[n] = True
        except Exception as e:
            errors.append(f"Gate {n} " + str(e)[:250])
            gates[n] = False

    def g1():
        batch(a)
        draft = check_stage(w, "draft_origin")
        if draft:
            require(sha(Path(draft["path"])) == draft["sha256"], "draft changed")
        for key in (
            "corpus_inventory",
            "rules_lock",
            "evidence_verification",
            "reconciled_audit",
            "candidate",
        ):
            check_stage(w, key)
        require(
            rollback(w) == load(w / "rollback_verification.json"), "rollback mismatch"
        )
        require(
            cand["reconcile_sha256"] == sha(w / "reconciled_audit.json"),
            "reconcile hash",
        )
        require(
            rec["verification_sha256"] == sha(w / "evidence_verification.json"),
            "verification hash",
        )

    def g2():
        require(scope(w)["non_overreach_locks"]["strict_audit_only"], "scope")
        require(checked(w) == rec, "grounding")
        require(
            cand
            == compile_case(w, rec, cand["draft"], cand["append"], cand["projection"]),
            "candidate drift",
        )

    def g3():
        nonlocal schema
        schema, advisory = contract(inv["case"])
        notes.extend(advisory)
        result = load(o / "result.json")
        final = with_status(cand["result"], schema, not rec["partial"])
        issues = validate_against_contract(final, schema, notes)
        require(not issues, issues[:5])
        require(result.get("case_id", inv["case_id"]) == inv["case_id"], "case_id")
        require(result in (cand["result"], final), "result mismatch")

    def g4():
        x = checked(w)
        require(x == rec, "recalc")
        for s in (snippet(x), cand["report"]):
            bad = verify_audit_numbers(
                s, x["conservation_summary"], x["claim_verdicts"]
            )
            require(not bad, bad[:4])

    def g5():
        expected = exports(rec, cand)
        for k in (MATRIX, LEDGER, "repro_audit.py"):
            require(readable(o / k).read_bytes() == expected[k].encode(), k)
        subprocess.run(
            [sys.executable, "-I", "-B", str(o / "repro_audit.py")],
            capture_output=True,
            check=True,
            timeout=30,
        )

    def g6():
        report = readable(o / "report.md").read_text()
        require(report == cand["report"], "report drift")
        actual = set(report.splitlines())
        for r in rec["claim_verdicts"] + rec["findings"]:
            require(brief_line(r) in actual, "missing line " + r["claim_id"])

    def g7():
        nonlocal exported
        logged = lines(w / "tool_trace.json")
        exported = load(o / "tool_trace.json")
        require(exported and logged[: len(exported)] == exported, "trace drift")
        require(
            all(x["replay_cmd"] and x["output_sha256"] for x in logged), "trace fields"
        )
        events = {x["tool"]: x for x in logged}
        for key, name in zip(
            (
                "audit_corpus_inventory",
                "claim_citation_map",
                "evidence_grounding_verify",
                "finding_chain_reconcile",
                "contract_compile",
            ),
            (
                "corpus_inventory",
                "audit_scope",
                "evidence_verification",
                "reconciled_audit",
                "candidate",
            ),
        ):
            require(
                events[key]["output_sha256"] == digest(load(w / (name + ".json"))), key
            )
        require(events["contract_compile"] in exported, "incomplete export")
        ev = events["audit_rollback_verify"]
        require(
            ev["verified"]
            and ev["hash_match_rate"] == 1
            and ev["output_sha256"] == digest(load(w / "rollback_verification.json")),
            "unverified rollback",
        )

    def g8():
        require(rec["uncertainty"], "no uncertainty")
        b = readable(o / "final_reply_brief.md").read_text()
        require(
            0 < len(b) <= BRIEF_MAX_CHARS
            and estimate_tokens(b) <= BRIEF_MAX_TOKENS
            and b in (brief(rec, "partial"), brief(rec, "complete")),
            "brief mismatch",
        )
        if rec["partial"]:
            require(
                b == brief(rec, "partial")
                and load(o / "result.json").get("status") == status_of(schema, False),
                "false complete",
            )

    try:
        cand = load(w / "candidate.json")
        rec = load(w / "reconciled_audit.json")
    except Exception:
        pass
    for n, fn in enumerate((g1, g2, g3, g4, g5, g6, g7, g8), 1):
        gate(n, fn)
    ok = not errors
    success = ok and not rec["partial"]
    mode = "complete" if success else "partial"
    result = as_dict(as_dict(cand).get("result"))
    if not result:
        try:
            result = load(o / "result.json")
        except Exception:
            result = dict(case_id=inv["case_id"], uncertainty=errors)
    try:
        out = (
            with_status(result, schema, success)
            if ok
            else downgrade(result, schema, errors)
        )
    except Exception:
        out = dict(result, status="partial", uncertainty=errors)
    report = dict(
        gates=gates,
        blocking_issues=errors,
        advisory_issues=notes,
        status=mode,
        audit_passed=ok,
        gates_passed=sum(gates.values()),
        error_details=gate_details(gates, errors),
        fix_hints=[
            d["fix_hint"] for d in gate_details(gates, errors) if d["fix_hint"]
        ],
    )
    out = sync_full_result_index(
        o,
        inv,
        rec if gates.get(1) and gates.get(2) else {},
        schema,
        cand,
        success,
        ok,
        errors,
        out,
    )
    write(w / "gate_report.json", report)
    write(o / "result.json", out)
    if ok:
        write(o / "final_reply_brief.md", brief(rec, mode))
        write(
            w / "partial_diagnostics.json",
            dict(
                stage="audit",
                case_id=inv["case_id"],
                status=mode,
                audit_passed=True,
                gates_passed=sum(gates.values()),
                blocking_issues=[],
                advisory_issues=notes[:20],
                uncomputed_required_fields=[],
                pending_human_confirmation=[
                    x["claim_id"] for x in rec["pending_human_confirmation"]
                ],
                result_fallback=False,
                next_cmd=(
                    ""
                    if success
                    else 'python3 -B "$S/scripts/skill_runner.py" status --work "$W"'
                ),
                timestamp=now(),
            ),
        )
        refresh_state(w, inv, o, ok=True, notes=notes)
    elif gates[2] and gates[4]:
        # Only restore outputs from a fully revalidated ledger.
        for name, value in exports(rec, cand).items():
            write(o / name, value)
    if not ok:
        refresh_state(w, inv, o, ok=False, notes=notes, errors=errors, gates=gates)
    trace(w, "consistency_audit", cand, report)
    if gates[7]:
        write(o / "tool_trace.json", lines(w / "tool_trace.json"))
    print(dump(report)[:490])
    sys.exit(0 if ok else 2)


if __name__ == "__main__":
    run(main)
