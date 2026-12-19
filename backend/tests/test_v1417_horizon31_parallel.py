"""1.4.17 (Cach A): the parallel workbook "ban co he so le" has no day-count assumption - an official file with 31 days
per SKU x FC (sel2_pipeline.horizon_days = 31) gives a parallel file with the same 31 rows per SKU x FC. Synthetic
official file written with xlsx_stream (the fixtures of test_holiday_parallel_export); temporary folders only."""
from datetime import timedelta

import pytest

import test_holiday_parallel_export as T
from app.holiday import parallel_export as pe
from app.ml.sel2 import export as ex
from test_holiday_parallel_export import learned  # noqa: F401  (fixture)

N31 = 14                                         # SKU per warehouse (two of each row kind of "OASPMMM")


def test_parallel_workbook_with_31_days(tmp_path, learned, monkeypatch):
    monkeypatch.setattr(T, "DAYS", [T.TODAY + timedelta(days=i) for i in range(31)])
    monkeypatch.setattr(T, "N_SKU", N31)
    off, out, st = T._build(tmp_path, [learned])
    src, got = T._read(off), T._read(out)
    assert st["official_columns_match"] and st["all_ok"], [c for c in st["checks"] if c["ket_qua"] != pe.DAT]
    w = len(ex.COLUMNS20)
    col = {c: i for i, c in enumerate(list(ex.COLUMNS20) + list(pe.EXTRA_COLUMNS))}
    n_in = 0
    for fc in ("F0", "F1"):
        nm = f"DU_BAO_{fc}"
        assert len(got[nm]) == len(src[nm]) == N31 * 31 + 1
        per_sku: dict = {}
        for a, b in zip(src[nm][1:], got[nm][1:]):
            assert b[:w] == a                                          # every official value unchanged
            r = dict(zip(col, b))
            per_sku.setdefault(r["sku_code"], []).append(r["horizon"])
            n_in += r["trong_khung"]
            if not r["trong_khung"]:
                assert r["forecast_used_le"] == r["forecast_used"] and r["he_so_le"] == 1
        assert all(h == list(range(1, 32)) for h in per_sku.values()) and len(per_sku) == N31
    assert st["n_rows"] == 2 * N31 * 31 and st["n_in_window"] == n_in > 0     # window k=-2..6: 9 target days
    day = got[pe.SHEET_DAY]
    assert {r[0].date() for r in day[1:]} == {T.TODAY + timedelta(days=i) for i in range(31)}
