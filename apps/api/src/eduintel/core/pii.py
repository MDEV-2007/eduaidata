"""Direct-identifier detectors (docs/SECURITY.md section 2). Rust-regex compatible, so the
same patterns run in Polars (bulk) and Python ``re`` (single values)."""

PII_PATTERNS: dict[str, str] = {
    "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    "phone": r"(\+\d[\d\s()-]{7,}\d)|(\b\d{2,3}[\s-]\d{3}[\s-]\d{2}[\s-]\d{2}\b)",
    "telegram": r"((^|\s)@[A-Za-z][A-Za-z0-9_]{4,31}\b)|(t\.me/)",
}
