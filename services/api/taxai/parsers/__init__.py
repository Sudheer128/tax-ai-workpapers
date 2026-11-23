"""Deterministic document parsers (DOCAI-A): bank statements, books, Form 16, Form 26AS / 168, AIS, TIS,
GSTR-2B, purchase/sales registers, invoices, salary slips, rent receipts, capital-gains statements.

Public interface: `taxai.parsers.registry.detect / parse`; outputs `taxai.parsers.base.ParseResult`.
Pipeline stages 60 (parse) and 65 (normalize) live in `taxai.parsers.stages`."""
