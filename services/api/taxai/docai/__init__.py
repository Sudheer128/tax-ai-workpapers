"""Document AI (DOCAI-B): text/OCR, quality, classification, near-duplicates, LLM fallback extraction,
confidence routing, anomaly hints, renaming, review queue and evidence APIs.

Pipeline stages live in `stages.py`; pure, DB-free logic lives in the other modules so the eval harness
(`taxai.evals`) can score exactly the code that runs in production.
"""
ENGINE_VERSION = "docai-1.0.0"
