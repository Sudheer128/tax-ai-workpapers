# DOCAI-B open items (document AI pipeline, review queue, evidence, evals, multilingual, hints)

## Needs user input / decisions
- **Labelled real-format samples** per doc type and per language (F-009, F-016 benchmarks). The built-in gold packs
  are synthetic and the offline "LLM" reads the same labels the packs are written with, so their 100% scores prove
  the harness and the safety rules, not real-world accuracy. Real KPIs need anonymised samples.
- **Blocking thresholds** (`taxai/evals/harness.py: DEFAULT_THRESHOLDS`): macro-F1 >= 0.90, critical-field accuracy
  >= 0.95, citation validity >= 0.98, hallucination rate <= 0. Confirm targets with the SME / product owner.
- **Critical-field auto-approve threshold**: default 0.9, per firm via `firm.settings.docai_critical_threshold`.
  LLM-fallback values are capped at 0.85 (native text) / 0.6 (OCR), so they always go to a person by default.
- **Vision OCR privacy**: scanned page images cannot be redacted. They go to the gateway task `ocr_page` only when
  `firm.settings.docai_vision_ocr` is not false (default true) and AI is enabled. Decide the default together with the data-retention / residency decision.
- Who may confirm/correct **critical** fields: currently `review` permission (reviewer, firm_admin); non-critical:
  `write` (preparer too).

## Environment
- **Tesseract not installed.** `pytesseract` is used only if importable and the binary works (`TAXAI_OCR_LANGS`,
  default `eng+hin`; install language packs hin/mar/tam/tel/kan/mal/ben/guj/pan/ori/urd). Otherwise vision OCR via the
  gateway; otherwise the page is flagged "OCR unavailable" and held for review. `pytesseract` is not in
  requirements.txt because it does nothing without the binary.
- Indian-script fixtures need a Unicode Indic font (Windows: Nirmala.ttc; elsewhere set `TAXAI_INDIC_FONT`, e.g.
  Noto Sans Devanagari). Tests that need it are skipped when none is found.

## Integration notes (for the integrator / DOCAI-A)
- Stage 62 asks the LLM only for critical keys in `taxai/docai/fields.py: FIELD_SPECS` that stage 60 did not fill.
  **Parsers should use the same `field_key` names** (e.g. `closing_balance`, `tds_deducted`) or publish
  `taxai.parsers.registry.critical_fields(doc_type) -> list[str]`; otherwise fallback may duplicate keys.
- Stage 40 uses `taxai.parsers.registry.detect(...)` when importable (noisy-OR with rule scores).
- `state["pages"]` (set by stage 20): `[{page_no, width, height, text, words[[x0,y0,x1,y1,w]], ocr}]`;
  `state["text"]`: full text (also for CSV/XLSX/TXT, which have no pages); `state["analysis"]`: raw sandbox output.
- F-013 near-duplicates / versions: stage 50 sets `duplicate_of` (never `version_of`) and holds the document for
  review; stage 75 sets `transactions.superseded = true` for a document with unresolved `duplicate_of`, and for the
  older document once a newer one has `version_of` pointing to it (supersede). Recon must ignore `superseded` rows.
  keep_both clears `duplicate_of` and re-processing releases the rows; the core audit event
  `document.duplicate_resolved` stops re-flagging. Documents with disjoint identifiers (account no./PAN/GSTIN/TAN,
  stored as salted hashes) are never linked, so two accounts' statements for the same month stay separate.
- Rename (F-014) keeps any name a person set (detected from the core `document.updated` audit event).

## Known gaps (honest)
- Quality metrics are simple heuristics calibrated on synthetic renders: blur = edge sharpness percentile,
  rotation = smeared projection transitions (90/270° only; **180° is not detected**), low resolution = pixel size /
  embedded scan dpi. Detection precision/latency (AI-09 KPI) is not measured on real scans yet.
- Classification is rules + parsers + LLM fallback, not a trained classifier; "unseen scans" benchmark needs data.
- Language detection is script-based (+ Hindi/Marathi word markers, Assamese letters); it does not separate
  languages sharing a script beyond those (e.g. Konkani/Nepali -> Devanagari defaults to Hindi).
- Anomaly statistics need >= 3 other periods (median/MAD); running-balance and date-order checks need stage 60
  transactions. All hints are informational; wording is guarded against accusatory terms.
- Eval harness scores the docai path (classification + extraction + citations). Transaction-level metrics belong
  with the parsers module.
- Page images for vision OCR are rendered at 200 dpi without size capping beyond the sandbox's 500-page limit.
