"""CLI: python -m taxai.evals run --pack <name|dir> [--threshold metric=value ...] [--offline] [--no-store] [--json FILE]

Exit code 0 = passed, 1 = blocked by a threshold or regression, 2 = usage error.
Packs: a directory with truth.json, the built-in `builtin` / `multilingual` packs, or any taxai.synthetic pack.
"""
import argparse
import json
import os
import sys


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m taxai.evals")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run an eval pack")
    r.add_argument("--pack", required=True)
    r.add_argument("--threshold", action="append", default=[], metavar="METRIC=VALUE")
    r.add_argument("--offline", action="store_true", help="use deterministic offline AI handlers")
    r.add_argument("--no-store", action="store_true", help="do not store the run (no regression baseline)")
    r.add_argument("--no-regression-block", action="store_true")
    r.add_argument("--json", metavar="FILE", help="write the full result as JSON")
    a = ap.parse_args(argv)
    if a.offline:
        os.environ["TAXAI_AI_PROVIDER"] = "offline"
    from taxai.config import get_settings
    get_settings.cache_clear()
    th = {}
    for t in a.threshold:
        k, _, v = t.partition("=")
        try:
            th[k.strip()] = float(v)
        except ValueError:
            print(f"bad threshold {t!r}", file=sys.stderr)
            return 2
    from taxai.evals.harness import run_pack
    out = None
    if not a.no_store:
        try:
            from taxai.db import tenant_session
            with tenant_session(None) as db:
                out = run_pack(a.pack, th, db=db, store=True, block_on_regression=not a.no_regression_block)
        except KeyError as e:
            print(str(e), file=sys.stderr)
            return 2
        except Exception as e:  # database unreachable: still evaluate, without a baseline
            print(f"warning: results not stored ({type(e).__name__}: {e})", file=sys.stderr)
    if out is None:
        try:
            out = run_pack(a.pack, th, db=None, store=False, block_on_regression=not a.no_regression_block)
        except KeyError as e:
            print(str(e), file=sys.stderr)
            return 2
    m = out["metrics"]
    print(f"pack {out['pack']}  docs={m['documents']}  engine={out['engine_version']}  ai={out['ai_route']}")
    for k in ("classification_macro_f1", "field_precision", "field_recall", "critical_field_accuracy",
              "citation_validity", "hallucination_rate", "language_accuracy"):
        print(f"  {k:26s} {m.get(k)}")
    for lang, v in out["breakdown"]["by_language"].items():
        print(f"  [{lang}] docs={v['documents']} cls_acc={v['classification_accuracy']} "
              f"crit_acc={v['critical_field_accuracy']} recall={v['field_recall']}")
    for f in out["failures"]:
        print(f"  BLOCKING: {f}")
    for f in out["regressions"]:
        print(f"  REGRESSION: {f}")
    print("PASSED" if out["passed"] else "BLOCKED")
    if a.json:
        from taxai.evals.harness import _jsonable
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(_jsonable(out), fh, ensure_ascii=False, indent=1)
    return 0 if out["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
