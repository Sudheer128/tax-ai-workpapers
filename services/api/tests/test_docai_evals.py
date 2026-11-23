"""F-057 eval harness: gold format, metrics, blocking thresholds, regression vs last stored run, CLI, API.
Also the F-016 per-language / per-doc-type benchmark."""
import json

import pytest

from helpers import invite, new_firm
from taxai.ai import gateway
from taxai.evals import gold, harness
from taxai.evals.__main__ import main as cli
from test_docai_support import offline_handler


@pytest.fixture
def db(test_database):
    from taxai.db import tenant_session
    with tenant_session(None) as s:
        yield s


def _blank_extractor(system, messages, schema, documents):
    keys = schema["properties"]["fields"]["items"]["properties"]["field_key"]["enum"]
    return gateway.AIResult(data={"fields": [{"field_key": k, "value": None, "quote": None, "page_no": None} for k in keys]})


def test_F057_gold_format_round_trip(tmp_path):
    docs = gold.builtin("builtin")[:3]
    root = gold.write_dir(docs, tmp_path / "pack", "mini")
    truth = json.loads((root / "truth.json").read_text(encoding="utf-8"))
    assert truth["pack"] == "mini" and truth["documents"][0]["file"] == docs[0].filename
    loaded = gold.load(str(root))
    assert [(d.filename, d.doc_type, d.fields) for d in loaded] == [(d.filename, d.doc_type, d.fields) for d in docs]
    with pytest.raises(KeyError):
        gold.load("no-such-pack")


def test_F057_metrics_on_builtin_pack(db):
    out = harness.run_pack("builtin", db=db, store=True, triggered_by="test")
    m = out["metrics"]
    assert m["documents"] == 10 and out["passed"], out["failures"]
    for k in ("classification_macro_f1", "field_precision", "field_recall", "critical_field_accuracy",
              "citation_validity"):
        assert m[k] == 1.0, (k, m)
    assert m["hallucination_rate"] == 0.0 and set(m["classification_per_type"]) == {d[1] for d in gold.BUILTIN}
    assert out["breakdown"]["by_doc_type"]["bank_statement"]["documents"] == 1 and out["id"]


def test_F057_blocking_thresholds_are_configurable(db):
    out = harness.run_pack("builtin", {"critical_field_accuracy": 1.01}, db=None, store=False)
    assert not out["passed"] and any("critical_field_accuracy" in f for f in out["failures"])
    out = harness.run_pack("builtin", {"hallucination_rate": ["<=", 0.0]}, db=None, store=False)
    assert out["passed"]


def test_F057_regression_against_last_stored_run_blocks(db):
    docs = gold.builtin("builtin")[:4]
    base = harness.run_pack("regr-pack", db=db, docs=docs)
    assert base["passed"] and base["baseline_run_id"] is None
    with offline_handler("extract_fields", _blank_extractor):  # a model route that stopped extracting
        worse = harness.run_pack("regr-pack", {"critical_field_accuracy": 0.0}, db=db, docs=docs)
    assert worse["baseline_run_id"] == base["id"]
    assert any("critical_field_accuracy regressed" in r for r in worse["regressions"]) and not worse["passed"]
    assert not any("critical_field_accuracy =" in f for f in worse["failures"])  # threshold relaxed; regression still blocks


def test_F057_hallucination_and_citation_metrics_count_unsupported_values():
    page = {"page_no": 1, "words": [[72, 60, 120, 72, "Closing"], [122, 60, 170, 72, "Balance:"],
                                    [172, 60, 230, 72, "1,23,456.00"]]}
    text = "Closing Balance: 1,23,456.00"
    assert harness.in_source("money", 12345600, text) and not harness.in_source("money", 99999900, text)
    from taxai.docai.extract import citation_valid
    assert citation_valid("money", None, 12345600, None, page, [170, 58, 232, 74])
    assert not citation_valid("money", None, 12345600, None, page, [70, 58, 121, 74])
    results = [{"doc_type": "bank_statement", "predicted_type": "bank_statement", "language": "en",
                "detected_language": "en", "predicted_in_gold": 2, "citations": [True, False],
                "hallucinated": [False, True],
                "fields": [{"field_key": "a", "critical": True, "correct": True},
                           {"field_key": "b", "critical": True, "correct": False}]}]
    m = harness.aggregate(results)
    assert m["hallucination_rate"] == 0.5 and m["citation_validity"] == 0.5 and m["critical_field_accuracy"] == 0.5
    fails, _ = harness.check(m, harness.parse_thresholds(None), None)
    assert any("hallucination_rate" in f for f in fails) and any("citation_validity" in f for f in fails)


@pytest.mark.skipif(gold.indic_font() is None, reason="no font for Indian scripts on this machine")
def test_F016_benchmark_by_language_and_doc_type():
    out = harness.run_pack("multilingual", db=None, store=False)
    by_lang = out["breakdown"]["by_language"]
    assert {"hi", "mr", "ta", "gu"} <= set(by_lang)
    for lang, v in by_lang.items():
        assert v["documents"] >= 1 and v["language_accuracy"] == 1.0, (lang, v)
        assert v["critical_field_accuracy"] is not None
    assert "bank_statement" in out["breakdown"]["by_doc_type"]


def test_F057_cli_exit_codes(tmp_path, test_database):
    root = gold.write_dir(gold.builtin("builtin")[:2], tmp_path / "p", "cli")
    assert cli(["run", "--pack", str(root), "--offline", "--no-store", "--json", str(tmp_path / "o.json")]) == 0
    assert json.loads((tmp_path / "o.json").read_text(encoding="utf-8"))["passed"] is True
    assert cli(["run", "--pack", str(root), "--offline", "--no-store", "--threshold", "field_recall=1.5"]) == 1
    assert cli(["run", "--pack", "nope", "--offline", "--no-store"]) == 2
    assert cli(["run", "--pack", str(root), "--offline"]) == 0  # stored in the test database


def test_F057_eval_api_admin_only(app):
    a = new_firm(app)
    prep = invite(app, a, "preparer")
    assert prep.post("/v1/evals/run", json={"pack": "builtin"}).status_code == 403
    assert a.post("/v1/evals/run", json={"pack": "../etc"}).status_code == 422
    r = a.post("/v1/evals/run", json={"pack": "builtin"})
    assert r.status_code == 200 and r.json()["passed"] is True and "per_document" not in r.json()["breakdown"]
    latest = prep.get("/v1/evals/latest?pack=builtin").json()
    assert latest["id"] == r.json()["id"] and latest["metrics"]["critical_field_accuracy"] == 1.0


def test_F057_synthetic_eval_pack_scored_with_canonical_parser_keys(test_database):
    """The `eval` pack from taxai.synthetic (PDF, CSV, XLSX, JSON, TXT) runs through the same parser registry
    and docai code as stages 60/62. Truth uses the canonical parser keys; structured files are cited by
    row/cell, computed/derived values are not scored as citations."""
    out = harness.run_pack("eval", db=None, store=False)
    m = out["metrics"]
    assert m["documents"] >= 20 and out["passed"], out["failures"]
    assert m["critical_field_accuracy"] == 1.0 and m["citation_validity"] == 1.0 and m["hallucination_rate"] == 0.0
    kinds = {d["file"].rsplit(".", 1)[-1] for d in out["breakdown"]["per_document"]}
    assert {"pdf", "csv", "xlsx", "json", "txt"} <= kinds
