"""S16 single-entry stateless runner: Card A harness + citation audit adapter."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
from importlib import import_module
import io
import common
from harness_core import bounded_io
import json
import subprocess
import sys
from pathlib import Path

from common import (
    ROOT,
    F,
    S,
    V,
    AccumulatedValidationError,
    ErrorAccumulator,
    as_list,
    compile_final_reply_brief,
    contract,
    early_partial_result,
    load,
    now,
    read_records,
    separate,
    sha,
    truncate_text_bounded,
    validate_against_contract,
    write,
    paginate_items,
)
from harness_core.bounded_io import read_json, set_batch_roots, write_json
from harness_core.skill_runner import STEPS, StateManager, normalize_step_name

SCRIPTS = ROOT / "scripts"
ENTRY = 'python3 -B "$S/scripts/skill_runner.py"'
FALLBACK = ROOT / "schemas/result_fallback.schema.json"

STEP_FILES = {
    "plan": [
        "audit_scope.json",
        "rules_lock.json",
        "rules_lock.sha256",
        "plan_skeleton.json",
        "skeleton_hints.json",
        "plan_locked.json",
    ],
    "execute": [
        "evidence_verification.json",
        "evidence_verification.sha256",
        "rollback_verification.json",
        "payload_template.json",
        "payload_skeleton.json",
    ],
    "reconcile": [
        "reconciled_audit.json",
        "reconciled_audit.sha256",
        "accepted_payload.json",
        "review_origin.json",
        "review_origin.sha256",
        "verified_audit_snippet.md",
        "reconcile_errors.json",
        "draft_scaffold.md",
    ],
    "compile": [
        "candidate.json",
        "candidate.sha256",
        "draft_origin.json",
        "draft_origin.sha256",
    ],
    "audit": ["gate_report.json", "partial_diagnostics.json"],
}


def resolve(args):
    work = Path(args.work).resolve()
    mgr = StateManager(work)
    saved = mgr.load() if mgr.exists() else {}
    paths = saved.get("paths") or {}
    in_raw = getattr(args, "input", None) or paths.get("input")
    out_raw = getattr(args, "output", None) or paths.get("output")
    if not in_raw or not out_raw:
        raise ValueError(
            "--input and --output are required before state.json is initialized"
        )
    inp = Path(in_raw).resolve()
    out = Path(out_raw).resolve()
    separate(work, inp, out)
    set_batch_roots(work, inp, out, ROOT)
    case_raw = getattr(args, "case", None)
    task_raw = getattr(args, "task", None)
    case = Path(case_raw).resolve() if isinstance(case_raw, str) else inp / "case.json"
    task = Path(task_raw).resolve() if isinstance(task_raw, str) else inp / "task.md"
    return dict(w=work, i=inp, o=out, case=case, task=task, mgr=mgr)


def _redact(ctx, argv):
    roots = sorted(
        [(ROOT, "S"), (ctx["i"], "I"), (ctx["w"], "W"), (ctx["o"], "O")],
        key=lambda pair: len(str(pair[0])),
        reverse=True,
    )
    out = []
    for arg in argv:
        try:
            path = Path(arg).resolve()
            for base, var in roots:
                if path.is_relative_to(base):
                    tail = path.relative_to(base).as_posix()
                    arg = "$" + var + ("" if tail == "." else "/" + tail)
                    break
        except (OSError, ValueError):
            pass
        out.append(arg)
    return out


def _trace(ctx, step, status, code):
    path = ctx["w"] / "runner_trace.json"
    rows = read_records(path) if path.is_file() else []
    rows.append(
        dict(
            step=step,
            status=status,
            exit_code=code,
            replay_args=_redact(ctx, sys.argv[1:]),
            timestamp=now(),
        )
    )
    write_json(path, rows)


def _merge_stage_errors(work, acc, name):
    path = work / name
    if not path.is_file():
        return
    obj = load(path)
    details = as_list(obj.get("error_details"))
    if details:
        for item in details:
            acc.add(
                item.get("code", "STAGE_ERROR"),
                item.get("message", ""),
                path=item.get("path", "$"),
                fix_hint=item.get("fix_hint", ""),
            )
    else:
        for msg in as_list(obj.get("blocking_issues")):
            acc.add(
                "STAGE_BLOCKED",
                str(msg)[:300],
                fix_hint="Fix the reported blocker and resume from this step.",
            )


def _run(ctx, name, args, acc):
    cmd = [sys.executable, "-B", str(SCRIPTS / (name + ".py")), *map(str, args)]
    argv = sys.argv
    roots = common._batch_roots.copy()
    io_roots = bounded_io._BATCH_ROOTS.copy()
    stdout, stderr = io.StringIO(), io.StringIO()
    code = 0
    try:
        sys.argv = cmd[2:]
        common._batch_roots.clear()
        bounded_io.clear_batch_roots()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                common.run(import_module(name).main)
            except SystemExit as exc:
                code = exc.code or 0
                if not isinstance(code, int):
                    print(code, file=stderr)
                    code = 1
    finally:
        sys.argv = argv
        common._batch_roots.clear()
        common._batch_roots.update(roots)
        bounded_io.clear_batch_roots()
        set_batch_roots(*io_roots)
    proc = subprocess.CompletedProcess(cmd, code, stdout.getvalue(), stderr.getvalue())
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        acc.add(
            name.upper() + "_FAILED",
            detail[-600:] or f"{name} exited {proc.returncode}",
            path="$." + name,
            fix_hint="Read the stage diagnostics in $W, fix every blocker, then resume.",
        )
        if name == "finding_and_chain_reconciler":
            _merge_stage_errors(ctx["w"], acc, "reconcile_errors.json")
        elif name == "consistency_auditor":
            _merge_stage_errors(ctx["w"], acc, "gate_report.json")
    return proc


def do_bootstrap(ctx, args):
    acc = ErrorAccumulator("bootstrap")
    work, out = ctx["w"], ctx["o"]
    case_obj = load(ctx["case"]) if ctx["case"].is_file() else {}
    schema, _ = contract(case_obj)
    case_id = case_obj.get("case_id", "unassigned")
    ctx["mgr"].init_or_load(
        skill_dir=ROOT, input_dir=ctx["i"], output_dir=out, case_id=case_id
    )
    next_cmd = f'{ENTRY} inventory --work "$W"'
    preserved = (
        (work / "candidate.json").exists() or (work / "corpus_inventory.json").exists()
    ) and (out / "result.json").exists()
    if not preserved:
        result = early_partial_result(
            case_id,
            schema,
            [],
            ["bootstrap only: analysis pending after bootstrap"],
            extra={"change_records": ["bootstrap: initialized safe workspace"]},
        )
        errs = validate_against_contract(result, schema)
        acc.check(
            not errs,
            "BOOTSTRAP_CONTRACT_INVALID",
            "; ".join(errs[:3]),
            path="$.result",
            fix_hint="Inspect the case output_contract and re-run bootstrap.",
        )
        fb_errs = validate_against_contract(result, load(FALLBACK))
        if fb_errs:
            acc.add_warning(
                "BOOTSTRAP_FALLBACK_PRUNED",
                "; ".join(fb_errs[:3]),
                path="$.result",
                fix_hint="Closed case contract pruned fallback fields; contract wins.",
            )
        write(out / "result.json", result)
        write(
            work / "partial_diagnostics.json",
            dict(
                stage="bootstrap",
                case_id=case_id,
                status="partial",
                blocking_issues=[],
                uncomputed_required_fields=[],
                bootstrap_only=True,
                next_cmd=next_cmd,
                timestamp=now(),
            ),
        )
        write(
            out / "final_reply_brief.md",
            compile_final_reply_brief(
                status="partial",
                deliverables=["result.json", "partial_diagnostics.json"],
                findings=[
                    f"已初始化 case {case_id} 的安全工作区与契约合法占位 result.json。",
                    "inventory/plan/execute 将逐步补齐实证结论，未计算字段已披露。",
                ],
                warnings_or_gaps=["bootstrap 占位阶段，尚无任何实证结论"],
                next_cmd=next_cmd,
            ),
        )
        if not (work / "tool_trace.json").exists():
            write(work / "tool_trace.json", [])
        write(out / "tool_trace.json", load(work / "tool_trace.json"))
    ctx["mgr"].record_step_ok(
        "bootstrap",
        artifacts={"result": "result.json"},
        next_cmd=next_cmd,
        status="bootstrapped",
        case_id=case_id,
    )
    return acc, dict(step="bootstrap", case_id=case_id, preserved=preserved, next_cmd=next_cmd)


def do_inventory(ctx, args):
    acc = ErrorAccumulator("inventory")
    work, out = ctx["w"], ctx["o"]
    if getattr(args, "bootstrap", False) or not (out / "result.json").exists():
        bacc, _ = do_bootstrap(ctx, args)
        acc.merge(bacc)
        if acc.has_errors:
            return acc, dict(step="inventory")
    extra = []
    if getattr(args, "manuscript", None):
        extra += ["--manuscript", args.manuscript]
    if getattr(args, "exclude", None):
        extra += ["--exclude", *args.exclude]
    if getattr(args, "stdlib_only", False):
        extra += ["--stdlib-only"]
    _run(
        ctx,
        "audit_corpus_inventory",
        ["--input", ctx["i"], "--work", work, "--output", out,
         "--case", ctx["case"], "--task", ctx["task"], *extra],
        acc,
    )
    if acc.has_errors:
        return acc, dict(step="inventory")
    inv = load(work / "corpus_inventory.json")
    tables = load(work / "tables_index.json")
    data_inv = dict(
        case_id=inv["case_id"],
        assets=[
            dict(
                asset_id=a["asset_id"],
                path=a["relpath"],
                relpath=a["relpath"],
                role=a["role"],
                status=a["status"],
                sha256=a.get("sha256"),
                issues=a["issues"],
            )
            for a in inv["assets"]
        ],
        tables=[
            dict(
                table_id=t["table_id"],
                path=t["asset_id"],
                name=t["name"],
                n_rows=len(t["rows"]),
                columns=t["headers"],
            )
            for t in tables
        ],
        faults=inv["advisory"],
        schema_alignment_candidates=[],
    )
    write_json(work / "data_inventory.json", data_inv)
    result = load(out / "result.json")
    schema, _ = contract(inv["case"])
    errs = validate_against_contract(result, schema)
    acc.check(
        not errs,
        "INVENTORY_RESULT_INVALID",
        "; ".join(errs[:3]),
        path="$.result",
        fix_hint="Re-run inventory; the early result.json must stay contract-valid.",
    )
    next_cmd = f'{ENTRY} plan --work "$W" --emit-skeleton'
    if not acc.has_errors:
        ctx["mgr"].record_step_ok(
            "inventory",
            artifacts={"inventory": "data_inventory.json"},
            next_cmd=next_cmd,
            case_id=inv["case_id"],
        )
    return acc, dict(
        step="inventory",
        case_id=inv["case_id"],
        assets=len(data_inv["assets"]),
        tables=len(data_inv["tables"]),
        next_cmd=next_cmd,
    )


def do_inspect(ctx, args):
    work, out = ctx["w"], ctx["o"]
    cap = min(3200, args.max_chars)
    base = f'{ENTRY} inspect --work "$W"'
    if args.state:
        st = ctx["mgr"].load() if ctx["mgr"].exists() else {"status": "uninitialized"}
        return truncate_text_bounded(json.dumps(st, ensure_ascii=False, indent=2), cap)
    if args.contract:
        schema, notes = contract(load(ctx["case"]) if ctx["case"].is_file() else {})
        return truncate_text_bounded(
            json.dumps({"output_contract": schema, "notes": notes}, ensure_ascii=False, indent=2),
            cap,
        )
    if args.brief:
        path = out / "final_reply_brief.md"
        return truncate_text_bounded(
            path.read_text("utf-8-sig") if path.is_file() else "(no brief yet)", cap
        )
    if args.task or args.case:
        path = ctx["task"] if args.task else ctx["case"]
        text = path.read_text("utf-8-sig") if path.is_file() else ""
        flag = "--task" if args.task else "--case"
        page = paginate_items(
            text.splitlines(),
            offset=args.offset,
            limit=args.limit,
            max_chars=cap,
            cursor=args.cursor,
            search=args.search,
            regex=args.regex,
            cmd_prefix=base + " " + flag,
        )
        return page["rendered"]
    if args.skeleton_hints:
        path = work / "skeleton_hints.json"
        obj = load(path) if path.is_file() else {}
        page = paginate_items(
            [dict(key=k, value=v) for k, v in obj.items()],
            offset=args.offset,
            limit=args.limit,
            max_chars=cap,
            cursor=args.cursor,
            search=args.search,
            regex=args.regex,
            cmd_prefix=base + " --skeleton-hints",
        )
        return page["rendered"]
    if args.summary:
        inv = load(work / "data_inventory.json") if (work / "data_inventory.json").is_file() else {}
        st = ctx["mgr"].load() if ctx["mgr"].exists() else {}
        gate = load(work / "gate_report.json") if (work / "gate_report.json").is_file() else {}
        items = [
            dict(
                case_id=inv.get("case_id"),
                assets=len(inv.get("assets", [])),
                tables=len(inv.get("tables", [])),
                status=st.get("status"),
                completed_steps=st.get("completed_steps"),
                gates_passed=gate.get("gates_passed"),
                gate_status=gate.get("status"),
                next_cmd=st.get("next_cmd"),
            )
        ]
        page = paginate_items(items, max_chars=cap, cmd_prefix=base + " --summary")
        return page["rendered"]
    forwarded = []
    for flag in (
        "list", "manuscript", "cited-sources", "bib", "references",
        "anomalies", "include-references",
    ):
        if getattr(args, flag.replace("-", "_")):
            forwarded.append("--" + flag)
    for opt in ("asset", "table", "rows", "search", "regex"):
        value = getattr(args, opt)
        if value:
            forwarded += ["--" + opt, value]
    forwarded += ["--offset", str(args.offset), "--limit", str(args.limit), "--max-chars", str(cap)]
    if args.cursor:
        forwarded += ["--cursor", args.cursor]
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / "inspect_audit_materials.py"),
         "--work", str(work), *forwarded],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise ValueError((proc.stderr or proc.stdout)[-400:])
    return truncate_text_bounded(proc.stdout, cap)


def do_plan(ctx, args):
    acc = ErrorAccumulator("plan")
    work = ctx["w"]
    if getattr(args, "plan", None):
        _run(ctx, "claim_and_citation_mapper", ["--work", work, "--scope", args.plan], acc)
    elif getattr(args, "emit_skeleton", False) or not (work / "audit_scope.json").is_file():
        extra = ["--scope", args.scope] if getattr(args, "scope", None) else []
        _run(ctx, "claim_and_citation_mapper", ["--work", work, *extra], acc)
    if acc.has_errors:
        return acc, dict(step="plan")
    inv = load(work / "corpus_inventory.json")
    sc = load(work / "audit_scope.json")
    plan_skel = dict(
        scope_supplement=dict(claims_to_verify=[]),
        review_overlay=dict(claim_verdicts=[], findings=[]),
        rules_lock=load(work / "rules_lock.json"),
    )
    write_json(work / "plan_skeleton.json", plan_skel)
    zero_clues = [
        dict(
            norm_check=key,
            finding_example=dict(
                finding_id="Fxx",
                norm_check=key,
                issue_category="academic_norms",
                severity="academic_norm_defect",
                scanned_sections_anchor=clue["scanned_sections_anchor"],
                defect_summary=f"所扫描章节未检出 {key} 要素，扫描锚点见 scanned_sections_anchor。",
                recommended_action=f"建议作者补充 {key} 说明或注明其适用性限制。",
            ),
        )
        for key, clue in sc["norm_and_method_clues"].items()
        if clue["count"] == 0
    ]
    hints = dict(
        case_id=inv["case_id"],
        assets=[
            dict(asset_id=a["asset_id"], relpath=a["relpath"], role=a["role"], status=a["status"])
            for a in inv["assets"]
        ],
        claims=[
            dict(
                claim_id=c["claim_id"],
                section=c["section"],
                manuscript_anchor=c["manuscript_anchor"],
                quote_preview=c["claim_quote"][:120],
                review_facets=c["review_facets"],
                citations=len(c["citations"]),
            )
            for c in sc["claims_to_verify"]
        ],
        allowed_verdicts=V,
        allowed_severities=S,
        issue_categories=F,
        review_facets=F,
        required_payload_fields=load(
            ROOT / "schemas/audit_findings_payload.schema.json"
        ).get("required", []),
        workflow_note=(
            "Do NOT read $S/scripts/*.py source files. Copy $W/payload_template.json to "
            "$W/audit_payload.json, edit it using schemas/*.schema.json and these hints, "
            "then run reconcile -> compile -> audit."
        ),
        findings_edit_rule=(
            "Keep claim_id, severity, and verdict of pre-filled findings unchanged; "
            "only refine rationale/defect_summary/recommended_action or append new "
            "findings with sequential Fxx IDs."
        ),
        norm_check_clues_zero_count=dict(
            note=(
                "Copy a finding_example below verbatim into audit_payload.json findings, "
                "append it after the pre-filled findings, and renumber finding_id Fxx to "
                "the next sequential ID. Keep norm_check and scanned_sections_anchor as-is."
            ),
            clues=zero_clues,
        ),
        review_overlay_example=dict(
            note=(
                "source_anchor must point to a cited source passage, "
                "never to the manuscript itself."
            ),
            claim_verdicts=[
                dict(
                    claim_id="CL01",
                    verdict="supported_by_cited_source",
                    rationale="...",
                    source_anchor="<non_manuscript_anchor>",
                    source_quote="<verbatim_quote>",
                )
            ],
        ),
    )
    write_json(work / "skeleton_hints.json", hints)
    write_json(
        work / "plan_locked.json",
        dict(
            scope_sha256=sha(work / "audit_scope.json"),
            rules_sha256=load(work / "rules_lock.json")["rules_sha256"],
            plan_source=Path(args.plan).name if getattr(args, "plan", None) else "auto_scope",
        ),
    )
    next_cmd = f'{ENTRY} execute --work "$W"'
    ctx["mgr"].record_step_ok(
        "plan",
        artifacts={"scope": "audit_scope.json", "hints": "skeleton_hints.json"},
        next_cmd=next_cmd,
        case_id=inv["case_id"],
    )
    return acc, dict(
        step="plan",
        claims=len(sc["claims_to_verify"]),
        skeleton_written=True,
        next_cmd=next_cmd,
    )


def do_execute(ctx, args):
    acc = ErrorAccumulator("execute")
    work = ctx["w"]
    if getattr(args, "rollback_to", None):
        step = normalize_step_name(args.rollback_to)
        removed = []
        for st in STEPS[STEPS.index(step):]:
            for name in STEP_FILES.get(st, []):
                path = work / name
                if path.exists():
                    path.unlink()
                    removed.append(name)
        ctx["mgr"].rollback_to(step)
        return acc, dict(
            step="execute",
            rolled_back_to=step,
            removed=removed,
            next_cmd=f'{ENTRY} run-auto --work "$W" --resume-from {step}',
        )
    if getattr(args, "resume_from", None):
        step = normalize_step_name(args.resume_from)
        if step != "execute":
            return do_run_auto(ctx, args, start=step)
    if not (work / "audit_scope.json").is_file():
        pacc, _ = do_plan(ctx, argparse.Namespace())
        acc.merge(pacc)
        if acc.has_errors:
            return acc, dict(step="execute")
    extra = []
    if getattr(args, "review_overlay", None):
        extra += ["--review-overlay", args.review_overlay]
    if getattr(args, "stdlib_only", False):
        extra += ["--stdlib-only"]
    _run(ctx, "evidence_grounding_verifier", ["--work", work, *extra], acc)
    if acc.has_errors:
        return acc, dict(step="execute")
    _run(
        ctx,
        "evidence_grounding_verifier",
        ["--work", work, "--rollback-verify", *(["--stdlib-only"] if getattr(args, "stdlib_only", False) else [])],
        acc,
    )
    if acc.has_errors:
        return acc, dict(step="execute")
    rb = load(work / "rollback_verification.json")
    acc.check(
        rb.get("hash_match_rate") == 1.0,
        "ROLLBACK_INCOMPLETE",
        "snapshot hash match rate below 1.0",
        path="$.rollback_verification",
        fix_hint="Inputs changed; restart with a fresh $W and re-run inventory.",
    )
    if acc.has_errors:
        return acc, dict(step="execute")
    write_json(work / "payload_skeleton.json", load(work / "payload_template.json"))
    next_cmd = f'{ENTRY} reconcile --work "$W"'
    ctx["mgr"].record_step_ok(
        "execute",
        artifacts={
            "verification": "evidence_verification.json",
            "payload_template": "payload_template.json",
        },
        next_cmd=next_cmd,
    )
    return acc, dict(
        step="execute", hash_match_rate=rb["hash_match_rate"], next_cmd=next_cmd
    )


def do_reconcile(ctx, args):
    acc = ErrorAccumulator("reconcile")
    work = ctx["w"]
    if getattr(args, "scaffold_draft", False):
        write(
            work / "draft_scaffold.md",
            "# 审查综述草稿模板\n\n## 范围\n- {{scope_summary}}\n\n"
            "## 关键风险\n- {{key_risks}}\n\n## 限制\n- {{limitations}}\n",
        )
        if not (work / "draft.md").exists():
            write(work / "draft.md", "仅核对给定材料。逐条结论与证据见主张核验矩阵和问题台账。")
    payload = getattr(args, "payload", None)
    if not payload:
        cand = work / "audit_payload.json"
        payload = cand if cand.is_file() else work / "payload_template.json"
    _run(ctx, "finding_and_chain_reconciler", ["--work", work, "--payload", payload], acc)
    if acc.has_errors:
        return acc, dict(step="reconcile")
    rec = load(work / "reconciled_audit.json")
    next_cmd = f'{ENTRY} compile --work "$W"'
    ctx["mgr"].record_step_ok(
        "reconcile",
        artifacts={"reconciled": "reconciled_audit.json"},
        next_cmd=next_cmd,
    )
    return acc, dict(
        step="reconcile",
        claims=len(rec["claim_verdicts"]),
        findings=len(rec["findings"]),
        next_cmd=next_cmd,
    )


def do_compile(ctx, args):
    acc = ErrorAccumulator("compile")
    work, out = ctx["w"], ctx["o"]
    extra = ["--append-missing-claims"]
    draft = getattr(args, "draft_report", None)
    if not draft and (work / "draft.md").is_file():
        draft = work / "draft.md"
    if draft and Path(draft).is_file() and "{{" not in Path(draft).read_text("utf-8-sig"):
        extra += ["--draft-report", draft]
    if getattr(args, "projection", None):
        extra += ["--projection", args.projection]
    _run(
        ctx,
        "contract_compiler",
        ["--work", work, "--case", ctx["case"], "--output", out, *extra],
        acc,
    )
    if acc.has_errors:
        return acc, dict(step="compile")
    next_cmd = f'{ENTRY} audit --work "$W"'
    ctx["mgr"].record_step_ok(
        "compile", artifacts={"candidate": "candidate.json"}, next_cmd=next_cmd
    )
    return acc, dict(step="compile", result="result.json", report="report.md", next_cmd=next_cmd)


def do_audit(ctx, args):
    acc = ErrorAccumulator("audit")
    work, out = ctx["w"], ctx["o"]
    _run(
        ctx,
        "consistency_auditor",
        ["--work", work, "--case", ctx["case"], "--output", out],
        acc,
    )
    gate = load(work / "gate_report.json") if (work / "gate_report.json").is_file() else {}
    if acc.has_errors:
        return acc, dict(
            step="audit",
            gate_status=gate.get("status"),
            gates_passed=gate.get("gates_passed"),
        )
    repro = subprocess.run(
        [sys.executable, "-B", str(out / "repro_audit.py")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    acc.check(
        repro.returncode == 0,
        "REPRO_FAILED",
        (repro.stderr or repro.stdout)[-300:],
        path="$.repro_audit",
        fix_hint="Recompile so the exported ledgers match repro_audit.py hashes.",
    )
    return acc, dict(
        step="audit",
        gate_status=gate.get("status"),
        gates_passed=gate.get("gates_passed"),
        result_status=load(out / "result.json").get("status"),
    )


def do_status(ctx, args):
    work = ctx["w"]
    st = ctx["mgr"].load() if ctx["mgr"].exists() else {"status": "uninitialized"}
    gate = load(work / "gate_report.json") if (work / "gate_report.json").is_file() else {}
    diag = load(work / "partial_diagnostics.json") if (work / "partial_diagnostics.json").is_file() else {}
    view = dict(
        case_id=st.get("case_id"),
        status=st.get("status"),
        current_step=st.get("current_step"),
        completed_steps=st.get("completed_steps"),
        failed_step=st.get("failed_step"),
        blocking_issues=st.get("blocking_issues", [])[:10],
        resume_from_hint=st.get("resume_from_hint"),
        next_cmd=st.get("next_cmd"),
        gate_status=gate.get("status"),
        gates_passed=gate.get("gates_passed"),
        result_status=diag.get("status"),
        uncomputed_required_fields=diag.get("uncomputed_required_fields", []),
    )
    print(truncate_text_bounded(json.dumps(view, ensure_ascii=False, indent=2), 3200))


HANDLERS = {
    "bootstrap": do_bootstrap,
    "inventory": do_inventory,
    "plan": do_plan,
    "execute": do_execute,
    "reconcile": do_reconcile,
    "compile": do_compile,
    "audit": do_audit,
}


def _fail(ctx, step, acc):
    if ctx["mgr"].exists():
        ctx["mgr"].record_step_fail(step, acc)
    write_json(ctx["w"] / (step + "_errors.json"), acc.to_dict())
    _trace(ctx, step, "blocked", 2)
    print(acc.to_bounded_text())


def do_run_auto(ctx, args, start=None):
    st = ctx["mgr"].load() if ctx["mgr"].exists() else {}
    if start is None and getattr(args, "resume_from", None):
        start = normalize_step_name(args.resume_from)
    if start is None:
        done = set(st.get("completed_steps") or [])
        start = next((s for s in STEPS if s not in done), "audit")
    for name in STEPS[STEPS.index(start):]:
        acc, summary = HANDLERS[name](ctx, args)
        if acc.has_errors:
            _fail(ctx, name, acc)
            return acc, summary
        _trace(ctx, name, "ok", 0)
        print(truncate_text_bounded(json.dumps(summary, ensure_ascii=False)))
    return ErrorAccumulator("run-auto"), dict(step="run-auto", status="done")


def build_parser():
    p = argparse.ArgumentParser(
        prog="skill_runner.py",
        description="S16 citation & fact audit single-entry stateless runner",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, paths=True):
        sp.add_argument("--work", required=True)
        sp.add_argument("--input")
        sp.add_argument("--output")
        if paths:
            sp.add_argument("--case")
            sp.add_argument("--task")

    common(sub.add_parser("bootstrap"))

    inv = sub.add_parser("inventory")
    common(inv)
    inv.add_argument("--manuscript")
    inv.add_argument("--exclude", nargs="+", default=[])
    inv.add_argument("--stdlib-only", action="store_true")
    inv.add_argument("--bootstrap", action="store_true")

    ins = sub.add_parser("inspect")
    common(ins, paths=False)
    for flag in (
        "summary", "list", "manuscript", "cited-sources", "bib", "references",
        "anomalies", "include-references", "state", "contract", "task", "case",
        "brief", "skeleton-hints", "regex",
    ):
        ins.add_argument("--" + flag, action="store_true")
    for opt in ("asset", "table", "rows", "search", "cursor"):
        ins.add_argument("--" + opt)
    ins.add_argument("--offset", type=int, default=0)
    ins.add_argument("--limit", type=int, default=20)
    ins.add_argument("--max-chars", type=int, default=3200)

    pl = sub.add_parser("plan")
    common(pl)
    pl.add_argument("--emit-skeleton", action="store_true")
    pl.add_argument("--scope")
    pl.add_argument("--plan")

    ex = sub.add_parser("execute")
    common(ex)
    ex.add_argument("--review-overlay")
    ex.add_argument("--rollback-verify", action="store_true")
    ex.add_argument("--resume-from")
    ex.add_argument("--rollback-to")
    ex.add_argument("--stdlib-only", action="store_true")

    rc = sub.add_parser("reconcile")
    common(rc)
    rc.add_argument("--scaffold-draft", action="store_true")
    rc.add_argument("--payload")

    cp = sub.add_parser("compile")
    common(cp)
    cp.add_argument("--draft-report")
    cp.add_argument("--append-missing-claims", action="store_true")
    cp.add_argument("--projection")

    common(sub.add_parser("audit"))
    common(sub.add_parser("status"))

    ra = sub.add_parser("run-auto")
    common(ra)
    ra.add_argument("--payload")
    ra.add_argument("--resume-from")
    ra.add_argument("--stdlib-only", action="store_true")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        ctx = resolve(args)
    except Exception as exc:
        acc = ErrorAccumulator("init")
        acc.add(
            "INIT_ERROR",
            str(exc)[:300],
            fix_hint="Check --work/--input/--output paths and ensure they are disjoint.",
        )
        print(acc.to_bounded_text())
        return 2
    cmd = args.cmd
    try:
        if cmd == "inspect":
            out = do_inspect(ctx, args)
            _trace(ctx, cmd, "ok", 0)
            print(out)
            return 0
        if cmd == "status":
            do_status(ctx, args)
            _trace(ctx, cmd, "ok", 0)
            return 0
        ctx["mgr"].init_or_load(
            skill_dir=ROOT, input_dir=ctx["i"], output_dir=ctx["o"]
        )
        if cmd == "run-auto":
            acc, _ = do_run_auto(ctx, args)
            return acc.exit_code()
        acc, summary = HANDLERS[cmd](ctx, args)
        if acc.has_errors:
            _fail(ctx, cmd, acc)
            return 2
        _trace(ctx, cmd, "ok", 0)
        print(truncate_text_bounded(json.dumps(summary, ensure_ascii=False, indent=2)))
        return 0
    except AccumulatedValidationError as exc:
        acc = exc.accumulator
        if ctx["mgr"].exists():
            ctx["mgr"].record_step_fail(cmd if cmd in STEPS else "execute", acc)
        write_json(ctx["w"] / (cmd + "_errors.json"), acc.to_dict())
        _trace(ctx, cmd, "blocked", 2)
        print(acc.to_bounded_text())
        return 2
    except Exception as exc:
        acc = ErrorAccumulator(cmd)
        acc.add(
            "RUNTIME_ERROR",
            f"{type(exc).__name__}: {str(exc)[:280]}",
            fix_hint="Inspect $W/state.json and the stage diagnostics, then resume.",
        )
        if ctx["mgr"].exists():
            ctx["mgr"].record_step_fail(cmd if cmd in STEPS else "execute", acc)
        write_json(ctx["w"] / (cmd + "_errors.json"), acc.to_dict())
        _trace(ctx, cmd, "error", 2)
        print(acc.to_bounded_text())
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
