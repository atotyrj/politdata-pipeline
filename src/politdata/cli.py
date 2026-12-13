"""Command line entry point: ``politdata <command>``.

    restore-raw   download the raw store from the ``raw-store`` release
    ingest        refresh the raw store from the PolitData API (resumable)
    save-raw      upload the raw store back to the ``raw-store`` release
    build         full rebuild raw -> 17 workbooks + build_summary.json
    audit         re-download a random sample from the API and compare with the workbooks
    gate          QA gate against the previously published build
    publish       publish a gated build as the new "latest" release
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sys

log = logging.getLogger("politdata")


def _github(args):
    from .github import GitHub

    return GitHub(args.repository)


def _write_output(name: str, value) -> None:
    """Expose a value to later GitHub Actions steps (no-op locally)."""

    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(f"{name}={value}\n")


def cmd_restore_raw(args):
    _github(args).restore_raw(Path(args.store))


def cmd_save_raw(args):
    _github(args).save_raw(Path(args.store))


def cmd_ingest(args):
    from .ingest import run_ingest
    from .rawstore import RawStore

    store = RawStore.open(args.store)
    result = run_ingest(
        store,
        budget_minutes=args.budget_minutes,
        workers=args.workers,
        checkpoint_minutes=args.checkpoint_minutes,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    _write_output("complete", "true" if result["complete"] else "false")


def cmd_build(args):
    from .build import build
    from .rawstore import RawStore

    store = RawStore.open(args.store)
    result = build(store, Path(args.workdir), require_complete_cycle=not args.allow_incomplete)
    print(json.dumps({k: v for k, v in result.summary.items() if k != "workbooks"}, ensure_ascii=False, indent=2, default=str))
    print(f"Workbooks written to {result.outputs_dir}")


def cmd_gate(args):
    from .github import write_json
    from .qa_gate import evaluate

    outputs = Path(args.workdir) / "build" / "outputs"
    summary = json.loads((outputs / "build_summary.json").read_text(encoding="utf-8"))
    previous = None
    if args.previous:
        previous = json.loads(Path(args.previous).read_text(encoding="utf-8"))
    elif args.repository:
        previous = _github(args).previous_summary()
    audit_path = outputs / "audit_report.json"
    audit = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path.exists() else None
    report = evaluate(summary, previous, max_drop=args.max_drop, audit=False if args.no_audit else audit)
    if args.allow_drop and not report["consistency_errors"]:
        report["regression_override"] = args.allow_drop
        report["passed"] = True
    write_json(outputs / "qa_report.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["passed"]:
        sys.exit(1)


def cmd_audit(args):
    from .audit import run_audit
    from .github import write_json

    outputs = Path(args.workdir) / "build" / "outputs"
    try:
        report = run_audit(outputs, sample=args.sample, seed=args.seed)
    except Exception as error:  # the audit must never block a release on its own
        report = {"error": f"{type(error).__name__}: {error}"}
    write_json(outputs / "audit_report.json", report)
    print(json.dumps({k: v for k, v in report.items() if k != "mismatch_examples"}, ensure_ascii=False, indent=2))


def cmd_publish(args):
    outputs = Path(args.workdir) / "build" / "outputs"
    report = json.loads((outputs / "qa_report.json").read_text(encoding="utf-8"))
    if not report.get("passed"):
        sys.exit("Refusing to publish: the QA gate did not pass.")
    summary = json.loads((outputs / "build_summary.json").read_text(encoding="utf-8"))
    tag = args.tag or "data-" + datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M")
    lines = [
        f"Аналізованих звітів: {summary['analysed_reports']}; організацій: {summary['organizations']}.",
        "",
        "| Файл | Рядків |",
        "|---|---:|",
        *(f"| {name} | {item['rows']} |" for name, item in sorted(summary["workbooks"].items())),
    ]
    if report.get("regression_override"):
        lines += ["", f"Зменшення даних підтверджено вручну: {report['regression_override']}"]
    github = _github(args)
    release = github.publish_data(tag, outputs, body="\n".join(lines))
    print(f"Published {release['html_url']}")
    if args.keep >= 0:
        removed = github.prune_data_releases(args.keep)
        if removed:
            print(f"Removed old data releases: {', '.join(removed)}")


def main(argv=None):
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(prog="politdata", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, function, *, store=False, workdir=False, repository=False):
        sub = commands.add_parser(name)
        sub.set_defaults(function=function)
        if store:
            sub.add_argument("--store", default="data/raw-store")
        if workdir:
            sub.add_argument("--workdir", default="data/work")
        if repository:
            sub.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY"),
                             required=os.environ.get("GITHUB_REPOSITORY") is None)
        return sub

    add("restore-raw", cmd_restore_raw, store=True, repository=True)
    add("save-raw", cmd_save_raw, store=True, repository=True)

    ingest = add("ingest", cmd_ingest, store=True)
    ingest.add_argument("--budget-minutes", type=float, default=320)
    ingest.add_argument("--workers", type=int, default=6)
    ingest.add_argument("--checkpoint-minutes", type=float, default=10)

    build = add("build", cmd_build, store=True, workdir=True)
    build.add_argument("--allow-incomplete", action="store_true",
                       help="build from a store whose ingest cycle never completed (testing only)")

    gate = commands.add_parser("gate")
    gate.set_defaults(function=cmd_gate)
    gate.add_argument("--workdir", default="data/work")
    gate.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY"))
    gate.add_argument("--previous", help="local build_summary.json to compare with instead of GitHub")
    gate.add_argument("--max-drop", type=float, default=0.02)
    gate.add_argument("--no-audit", action="store_true", help="do not expect audit_report.json")
    gate.add_argument("--allow-drop", metavar="REASON",
                      help="publish despite a regression; the reason is recorded in the release")

    audit = add("audit", cmd_audit, workdir=True)
    audit.add_argument("--sample", type=int, default=200, help="organizations to re-download and compare")
    audit.add_argument("--seed", help="sample seed (default: today's date)")

    publish = add("publish", cmd_publish, workdir=True, repository=True)
    publish.add_argument("--tag")
    publish.add_argument("--keep", type=int, default=8,
                         help="data releases of this pipeline to keep, the new one included; "
                              "legacy politdata-data-* releases are always removed (-1 = prune nothing)")

    args = parser.parse_args(argv)
    args.function(args)


if __name__ == "__main__":
    main()
