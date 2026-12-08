"""Synthetic Indian tax documents with ground truth (DOCAI-A).

    generate(pack, seed=1, fy="2025-26") -> list[SyntheticFile(filename, data, doc_type, truth)]

Every file is clearly watermarked "SYNTHETIC SAMPLE"; names, PAN/TAN/GSTIN and banks are fictitious (valid format
only). Output is deterministic for a given (pack, seed, fy). `truth` holds the expected parser output
(`fields`, `transactions`) plus planted labels (`discrepancies`, `labels`, `planted`, `recon_labels`, `duplicate_of`,
`version_of`, `wrong_year`) used by recon / eval / tamper tests.
"""
from taxai.synthetic.types import WATERMARK, SyntheticFile

PACKS = ("demo", "bank_vs_books", "ais_26as", "gst", "eval", "multilingual", "tampered", "income")

__all__ = ["generate", "PACKS", "SyntheticFile", "WATERMARK", "write_pack"]


def generate(pack: str, seed: int = 1, fy: str = "2025-26") -> list[SyntheticFile]:
    from taxai.synthetic import packs
    if pack not in PACKS:
        raise ValueError(f"unknown pack '{pack}'; choose one of {', '.join(PACKS)}")
    files = getattr(packs, f"pack_{pack}")(seed, fy)
    for f in files:
        f.truth.setdefault("doc_type", f.doc_type)
        f.truth["synthetic"] = True
        f.truth["pack"], f.truth["seed"], f.truth["fy"] = pack, seed, fy
    return files


def write_pack(pack: str, out_dir, seed: int = 1, fy: str = "2025-26") -> list:
    """Write files plus `truth.json` (filename -> truth) into out_dir. Returns written paths."""
    import json
    from pathlib import Path
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths, manifest = [], {}
    for f in generate(pack, seed, fy):
        p = out / f.filename
        p.write_bytes(f.data)
        paths.append(p)
        manifest[f.filename] = f.truth
    (out / "truth.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return paths
