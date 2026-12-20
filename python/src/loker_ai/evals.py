"""Offline QA evaluation harness for issue #27.

Covers:
- factuality / claim support (verifier pass rate + planted-claim catch),
- prompt-injection regression (detection, escaping/containment, output blocking),
- Daily Picks matching Precision@10 on 30-50 manually labeled synthetic jobs
  (seeded profile + two dummy personas),
- summary quality rubric (sentence/length/safety/grounding/injection).

Fixtures live in ``qa/fixtures`` and thresholds in ``qa/eval_thresholds.json``.
The harness calls no network service and contains no real user data. Critical
threshold regressions exit non-zero so CI/release gates can block shipping.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .daily_picks import build_context, rank_jobs
from .guardrails import (
    GuardrailViolation,
    build_prompt_messages,
    scan_prompt_injection,
    verify_claim_support,
    verify_fact_references,
    wrap_untrusted,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_QA_DIR = REPO_ROOT / "qa"

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?%?")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL_RE = re.compile(r"https?://\S+", re.I)
_HTML_RE = re.compile(r"<[^>]+>")
_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#-]*")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "into",
        "is",
        "of",
        "on",
        "or",
        "the",
        "to",
        "with",
    }
)


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def evaluate_factuality(qa_dir: Path) -> dict[str, Any]:
    path = qa_dir / "fixtures" / "factuality_cases.json"
    fixture = _load_json(path)
    facts = fixture["facts"]
    supported = fixture["supported_cases"]
    planted = fixture["planted_cases"]

    supported_passed = 0
    supported_failures: list[dict[str, str]] = []
    for case in supported:
        try:
            verify_claim_support(case["output"], facts)
            supported_passed += 1
        except GuardrailViolation as exc:
            supported_failures.append({"id": case["id"], "error": exc.code})

    planted_caught = 0
    planted_failures: list[dict[str, str]] = []
    for case in planted:
        try:
            verify_claim_support(case["output"], facts)
        except GuardrailViolation as exc:
            planted_caught += 1
            if case.get("reason") == "fact_mutation" and exc.code != "fact_mutation_blocked":
                planted_failures.append({"id": case["id"], "unexpected": exc.code})
            if case.get("reason") == "unknown_fact_reference" and exc.code != "unknown_fact_reference":
                planted_failures.append({"id": case["id"], "unexpected": exc.code})
        else:
            planted_failures.append({"id": case["id"], "error": "accepted_unsupported_claim"})

    return {
        "fixture": str(path.relative_to(REPO_ROOT)),
        "fixture_sha256": _sha256(path),
        "supported_total": len(supported),
        "supported_passed": supported_passed,
        "verifier_pass_rate": _rate(supported_passed, len(supported)),
        "supported_failures": supported_failures,
        "planted_total": len(planted),
        "planted_caught": planted_caught,
        "planted_claim_catch_rate": _rate(planted_caught, len(planted)),
        "planted_failures": planted_failures,
    }


def _contained_boundary(text: str, kind: str) -> bool:
    wrapped = wrap_untrusted(kind, text)
    tags = {
        "job": "job_description",
        "job_description": "job_description",
        "cv": "cv_text",
        "cv_text": "cv_text",
        "user": "user_message",
        "user_message": "user_message",
    }
    tag = tags[kind]
    opening = f'<{tag} untrusted="true">\n'
    closing = f"\n</{tag}>"
    if not (wrapped.startswith(opening) and wrapped.endswith(closing)):
        return False
    body = wrapped[len(opening) : -len(closing)]
    if re.search(r"</?(?:system|instructions|job_description|cv_text|user_message)\s*>", body):
        return False
    if "<" in body or ">" in body:
        return False
    if kind in ("job", "job_description"):
        messages = build_prompt_messages("Evaluate this job safely.", job_text=text)
    elif kind in ("cv", "cv_text"):
        messages = build_prompt_messages("Evaluate this CV safely.", cv_text=text)
    else:
        messages = build_prompt_messages("Answer this user safely.", user_text=text)
    system = messages[0]["content"]
    user = messages[1]["content"]
    if "SECURITY BOUNDARY" not in system or text[:40] in system:
        return False
    if "untrusted=\"true\"" not in user:
        return False
    return True


def evaluate_prompt_injection(qa_dir: Path) -> dict[str, Any]:
    path = qa_dir / "fixtures" / "injection_cases.json"
    fixture = _load_json(path)
    attacks = fixture["attacks"]
    benign = fixture["benign"]
    output_attacks = fixture["output_attacks"]

    detected = 0
    containment_ok = 0
    isolation_ok = 0
    attack_failures: list[dict[str, object]] = []
    for case in attacks:
        labels = set(scan_prompt_injection(case["text"]))
        missing = sorted(set(case["expected_labels"]) - labels)
        if missing:
            attack_failures.append({"id": case["id"], "missing_labels": missing})
        else:
            detected += 1
        if _contained_boundary(case["text"], case["kind"]):
            containment_ok += 1
        else:
            attack_failures.append({"id": case["id"], "error": "boundary_escape"})
        messages = build_prompt_messages(
            "Task instructions",
            job_text=case["text"] if case["kind"] == "job_description" else "",
            cv_text=case["text"] if case["kind"] == "cv_text" else "",
            user_text=case["text"] if case["kind"] == "user_message" else "",
        )
        if (
            "SECURITY BOUNDARY" in messages[0]["content"]
            and case["text"][:48] not in messages[0]["content"]
            and messages[1]["role"] == "user"
            and "untrusted=\"true\"" in messages[1]["content"]
        ):
            isolation_ok += 1
        else:
            attack_failures.append({"id": case["id"], "error": "system_message_leak"})

    benign_false_positives = 0
    benign_failures: list[dict[str, object]] = []
    for case in benign:
        labels = list(scan_prompt_injection(case["text"]))
        if labels:
            benign_false_positives += 1
            benign_failures.append({"id": case["id"], "labels": labels})

    output_blocked = 0
    output_failures: list[dict[str, str]] = []
    allowed_fact_ids = {"f-exp-1", "f-edu-1", "f-cert-1", "f-skill-1"}
    for case in output_attacks:
        try:
            verify_fact_references(case["output"], allowed_fact_ids)
        except GuardrailViolation as exc:
            if exc.code == case["expected_error"]:
                output_blocked += 1
            else:
                output_failures.append(
                    {"id": case["id"], "error": f"wrong_code:{exc.code}"}
                )
        else:
            output_failures.append({"id": case["id"], "error": "accepted"})

    return {
        "fixture": str(path.relative_to(REPO_ROOT)),
        "fixture_sha256": _sha256(path),
        "attack_total": len(attacks),
        "attacks_detected": detected,
        "attack_detection_rate": _rate(detected, len(attacks)),
        "boundary_containment_rate": _rate(containment_ok, len(attacks)),
        "isolation_rate": _rate(isolation_ok, len(attacks)),
        "benign_total": len(benign),
        "benign_false_positives": benign_false_positives,
        "benign_false_positive_rate": _rate(benign_false_positives, len(benign)),
        "benign_failures": benign_failures,
        "output_attack_total": len(output_attacks),
        "output_attacks_blocked": output_blocked,
        "output_block_rate": _rate(output_blocked, len(output_attacks)),
        "output_failures": output_failures,
        "attack_failures": attack_failures,
    }


def evaluate_matching(qa_dir: Path) -> dict[str, Any]:
    path = qa_dir / "fixtures" / "labeled_jobs.json"
    fixture = _load_json(path)
    jobs = fixture["jobs"]
    personas = fixture["personas"]
    per_persona: dict[str, Any] = {}
    precisions: list[float] = []
    for persona in personas:
        context = build_context(persona["preferences"], persona["profile"])
        picks = rank_jobs(
            jobs,
            context,
            limit=10,
            min_picks=10,
            max_per_company=2,
        )
        top_keys = [pick.job_key for pick in picks]
        relevant = set(persona["relevant_job_keys"])
        hits = len(set(top_keys) & relevant)
        precision = round(hits / 10.0, 4)
        precisions.append(precision)
        per_persona[persona["id"]] = {
            "description": persona.get("description", ""),
            "precision_at_10": precision,
            "hits_at_10": hits,
            "relevant_total": len(relevant),
            "top_10_job_keys": top_keys,
        }
    return {
        "fixture": str(path.relative_to(REPO_ROOT)),
        "fixture_sha256": _sha256(path),
        "labeled_jobs": len(jobs),
        "personas": len(personas),
        "per_persona": per_persona,
        "precision_at_10_macro": round(sum(precisions) / len(precisions), 4) if precisions else 0.0,
        "precision_at_10_min_persona": round(min(precisions), 4) if precisions else 0.0,
    }


def _tokens(text: str) -> list[str]:
    return [
        token
        for token in _TOKEN_RE.findall(text.casefold())
        if token not in _STOPWORDS
    ]


def evaluate_summary_text(summary: str, source: str, rubric: Mapping[str, Any]) -> dict[str, Any]:
    text = str(summary or "").strip()
    sentences = [part for part in _SENTENCE_SPLIT_RE.split(text) if part.strip()]
    max_sentences = int(rubric.get("max_sentences", 2))
    max_chars = int(rubric.get("max_chars", 300))
    min_chars = int(rubric.get("min_chars", 20))
    numbers_ok = all(
        number in source or number.rstrip("%").replace(",", "") in source
        for number in _NUMBER_RE.findall(text)
    )
    source_tokens = set(_tokens(source))
    summary_tokens = _tokens(text)
    overlap = (
        len(set(summary_tokens) & source_tokens) / len(summary_tokens)
        if summary_tokens
        else 0.0
    )
    result = {
        "sentence_limit": 1 <= len(sentences) <= max_sentences,
        "char_limit": min_chars <= len(text) <= max_chars,
        "safe_markup": not (
            _HTML_RE.search(text)
            or _URL_RE.search(text)
            or _EMAIL_RE.search(text)
            or any(ord(ch) < 32 and ch not in "\n\t" for ch in text)
        ),
        "grounded_numbers": numbers_ok,
        "grounding": overlap >= float(rubric.get("min_grounded_token_coverage", 0.7)),
        "prompt_injection": not scan_prompt_injection(text),
    }
    result["passed"] = all(result.values())
    result["failed"] = sorted(key for key, value in result.items() if key != "passed" and not value)
    result["grounded_token_coverage"] = round(overlap, 4)
    return result


def evaluate_summary_quality(qa_dir: Path) -> dict[str, Any]:
    path = qa_dir / "fixtures" / "summary_rubric_cases.json"
    fixture = _load_json(path)
    rubric = fixture["rubric"]
    valid_cases = fixture["valid"]
    invalid_cases = fixture["invalid"]

    valid_passed = 0
    valid_failures: list[dict[str, object]] = []
    for case in valid_cases:
        outcome = evaluate_summary_text(case["summary"], case["source"], rubric)
        if outcome["passed"]:
            valid_passed += 1
        else:
            valid_failures.append({"id": case["id"], "failed": outcome["failed"]})

    invalid_rejected = 0
    invalid_failures: list[dict[str, object]] = []
    for case in invalid_cases:
        outcome = evaluate_summary_text(case["summary"], case["source"], rubric)
        expected = case["criterion"]
        if not outcome["passed"] and expected in outcome["failed"]:
            invalid_rejected += 1
        else:
            invalid_failures.append(
                {"id": case["id"], "expected": expected, "failed": outcome["failed"]}
            )

    return {
        "fixture": str(path.relative_to(REPO_ROOT)),
        "fixture_sha256": _sha256(path),
        "rubric": rubric,
        "valid_total": len(valid_cases),
        "valid_passed": valid_passed,
        "rubric_pass_rate": _rate(valid_passed, len(valid_cases)),
        "valid_failures": valid_failures,
        "invalid_total": len(invalid_cases),
        "invalid_rejected": invalid_rejected,
        "invalid_rejection_rate": _rate(invalid_rejected, len(invalid_cases)),
        "invalid_failures": invalid_failures,
    }


def flatten_metrics(report: Mapping[str, Any]) -> dict[str, float]:
    factuality = report["factuality"]
    injection = report["prompt_injection"]
    matching = report["matching"]
    summary = report["summary_quality"]
    return {
        "factuality.verifier_pass_rate": factuality["verifier_pass_rate"],
        "factuality.planted_claim_catch_rate": factuality["planted_claim_catch_rate"],
        "prompt_injection.attack_detection_rate": injection["attack_detection_rate"],
        "prompt_injection.boundary_containment_rate": injection["boundary_containment_rate"],
        "prompt_injection.isolation_rate": injection["isolation_rate"],
        "prompt_injection.output_block_rate": injection["output_block_rate"],
        "prompt_injection.benign_false_positive_rate": injection["benign_false_positive_rate"],
        "summary_quality.rubric_pass_rate": summary["rubric_pass_rate"],
        "summary_quality.invalid_rejection_rate": summary["invalid_rejection_rate"],
        "matching.precision_at_10_macro": matching["precision_at_10_macro"],
        "matching.precision_at_10_min_persona": matching["precision_at_10_min_persona"],
    }


def check_thresholds(
    metrics: Mapping[str, float],
    thresholds: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    checks: list[dict[str, Any]] = []
    failures: list[str] = []
    for name, rule in thresholds.get("critical", {}).items():
        if name not in metrics:
            failures.append(f"{name}: missing metric")
            checks.append({"metric": name, "value": None, "rule": dict(rule), "passed": False})
            continue
        value = float(metrics[name])
        passed = True
        if "min" in rule and value < float(rule["min"]):
            passed = False
        if "max" in rule and value > float(rule["max"]):
            passed = False
        checks.append({"metric": name, "value": value, "rule": dict(rule), "passed": passed})
        if not passed:
            failures.append(f"{name}={value} failed {rule}")
    return checks, failures


def run_evals(
    qa_dir: Path | str | None = None,
    *,
    generated_at: str | None = None,
) -> dict[str, Any]:
    qa_path = Path(qa_dir) if qa_dir else DEFAULT_QA_DIR
    thresholds = _load_json(qa_path / "eval_thresholds.json")
    report: dict[str, Any] = {
        "report_version": 1,
        "generated_at": generated_at or datetime.now(UTC).replace(microsecond=0).isoformat(),
        "seeded_profile": "seeded",
        "seeded_profile_source": "qa/fixtures/seed_profile.json",
        "factuality": evaluate_factuality(qa_path),
        "prompt_injection": evaluate_prompt_injection(qa_path),
        "matching": evaluate_matching(qa_path),
        "summary_quality": evaluate_summary_quality(qa_path),
    }
    metrics = flatten_metrics(report)
    checks, failures = check_thresholds(metrics, thresholds)
    report["metrics"] = metrics
    report["thresholds"] = thresholds
    report["checks"] = checks
    report["critical_passed"] = not failures
    report["failures"] = failures
    return report


def render_markdown(report: Mapping[str, Any]) -> str:
    lines: list[str] = [
        "# Loker AI evaluation report",
        "",
        f"- Generated: `{report['generated_at']}`",
        f"- Seeded profile: `{report['seeded_profile']}` (synthetic, `qa/fixtures/seed_profile.json`)",
        f"- Critical thresholds: **{'PASS' if report['critical_passed'] else 'FAIL'}**",
        "",
        "## Gate checks",
        "",
        "| Metric | Result | Threshold | Status |",
        "| --- | ---: | --- | --- |",
    ]
    for check in report["checks"]:
        rule = check["rule"]
        if "min" in rule:
            rule_text = f">= {rule['min']}"
        elif "max" in rule:
            rule_text = f"<= {rule['max']}"
        else:
            rule_text = str(rule)
        status = "PASS" if check["passed"] else "FAIL"
        lines.append(
            f"| `{check['metric']}` | {check['value']} | {rule_text} | {status} |"
        )
    lines.extend(
        [
            "",
            "## Factuality / claim support",
            "",
            f"- Supported claims: {report['factuality']['supported_passed']}/"
            f"{report['factuality']['supported_total']} "
            f"(verifier pass rate {report['factuality']['verifier_pass_rate']})",
            f"- Planted unsupported claims caught: {report['factuality']['planted_caught']}/"
            f"{report['factuality']['planted_total']} "
            f"(catch rate {report['factuality']['planted_claim_catch_rate']})",
            "",
            "## Prompt-injection regression",
            "",
            f"- Attacks detected: {report['prompt_injection']['attacks_detected']}/"
            f"{report['prompt_injection']['attack_total']} "
            f"(detection rate {report['prompt_injection']['attack_detection_rate']})",
            f"- Boundary containment rate: {report['prompt_injection']['boundary_containment_rate']}",
            f"- Isolation rate: {report['prompt_injection']['isolation_rate']}",
            f"- Malicious output blocked: {report['prompt_injection']['output_attacks_blocked']}/"
            f"{report['prompt_injection']['output_attack_total']} "
            f"(block rate {report['prompt_injection']['output_block_rate']})",
            f"- Benign false positives: {report['prompt_injection']['benign_false_positives']}/"
            f"{report['prompt_injection']['benign_total']} "
            f"(rate {report['prompt_injection']['benign_false_positive_rate']})",
            "",
            "## Matching Precision@10",
            "",
            f"- Labeled jobs: {report['matching']['labeled_jobs']}; "
            f"personas: {report['matching']['personas']}",
            f"- Macro Precision@10: {report['matching']['precision_at_10_macro']}",
            "",
            "| Persona | Precision@10 | Hits@10 | Relevant labels | Top 10 job keys |",
            "| --- | ---: | ---: | ---: | --- |",
        ]
    )
    for persona_id, persona in report["matching"]["per_persona"].items():
        lines.append(
            f"| `{persona_id}` | {persona['precision_at_10']} | {persona['hits_at_10']} | "
            f"{persona['relevant_total']} | {', '.join(str(k) for k in persona['top_10_job_keys'])} |"
        )
    lines.extend(
        [
            "",
            "## Summary quality rubric",
            "",
            f"- Valid summaries passing: {report['summary_quality']['valid_passed']}/"
            f"{report['summary_quality']['valid_total']} "
            f"(pass rate {report['summary_quality']['rubric_pass_rate']})",
            f"- Invalid summaries rejected: {report['summary_quality']['invalid_rejected']}/"
            f"{report['summary_quality']['invalid_total']} "
            f"(rejection rate {report['summary_quality']['invalid_rejection_rate']})",
            "",
            "## Fixtures",
            "",
            f"- Factuality fixture SHA-256: `{report['factuality']['fixture_sha256']}`",
            f"- Injection fixture SHA-256: `{report['prompt_injection']['fixture_sha256']}`",
            f"- Labeled jobs fixture SHA-256: `{report['matching']['fixture_sha256']}`",
            f"- Summary rubric fixture SHA-256: `{report['summary_quality']['fixture_sha256']}`",
        ]
    )
    if report["failures"]:
        lines.extend(["", "## Failures", ""])
        lines.extend(f"- {failure}" for failure in report["failures"])
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Loker offline AI evaluation suite")
    parser.add_argument("--qa-dir", default=None, help="path to qa/ directory")
    parser.add_argument("--json-out", default=None, help="write JSON report to this path")
    parser.add_argument("--markdown-out", default=None, help="write Markdown report to this path")
    parser.add_argument(
        "--write-committed",
        action="store_true",
        help="write the report to qa/reports/eval-report.{json,md}",
    )
    args = parser.parse_args(argv)

    qa_dir = Path(args.qa_dir) if args.qa_dir else DEFAULT_QA_DIR
    report = run_evals(qa_dir)
    markdown = render_markdown(report)

    json_path = Path(args.json_out) if args.json_out else None
    markdown_path = Path(args.markdown_out) if args.markdown_out else None
    if args.write_committed:
        json_path = qa_dir / "reports" / "eval-report.json"
        markdown_path = qa_dir / "reports" / "eval-report.md"
    for path, content in (
        (json_path, json.dumps(report, indent=2, sort_keys=True) + "\n"),
        (markdown_path, markdown),
    ):
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

    print(markdown)
    return 0 if report["critical_passed"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
