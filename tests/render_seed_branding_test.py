#!/usr/bin/env python3
"""Helm#316: seeded tenants carry no branding images, so a fresh install shows no foreign logo."""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SEEDS = (
    "files/tenant-bootstrap.sql",
    "charts/mariadb/sql-schemas/tenantservice-schema.sql",
)


def test_seeds_carry_no_inline_images() -> None:
    for seed in SEEDS:
        sql = (ROOT / seed).read_text(encoding="utf-8")
        assert "INTO `tenant`" in sql, f"{seed}: tenant seed not found"
        assert not re.search(r"'data:", sql), (
            f"{seed}: seed branding columns (theming_logo, theming_favicon, "
            "theming_association_logo) as NULL; an image in seed data reappears on every fresh install"
        )


if __name__ == "__main__":
    test_seeds_carry_no_inline_images()
    print("PASS: seeded tenants carry no branding images")
