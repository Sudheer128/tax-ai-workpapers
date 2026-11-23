"""Workpapers (WP): template DSL, XLSX/PDF exports, review gates, schedules, consolidation,
NL template builder and template marketplace.

Pipeline for every export:
    snapshot (inputs.py)  ->  model (engine.py / consolidation.py)  ->  xlsx (xlsx.py)
    ->  formula checker (verify.py, must pass)  ->  binder (binder.py)  ->  encrypted storage
"""

ENGINE_VERSION = "wp-1.0.0"
