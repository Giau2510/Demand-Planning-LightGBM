"""Holiday effect: write the parallel Excel "ban co he so le" next to (never into) the official daily export.

    python -X utf8 scripts/le/parallel_export.py --official <du_bao_YYYYMMDD.xlsx> --factors <folder>
           --calendar <lich_le_seed.csv> --out <folder> [--today YYYY-MM-DD] [--overwrite] [--allow-missing-abc]

--factors: a folder of app.holiday.store.to_csv_dir, or the output folder of scripts/le/validate.py --mode final (no
SKU ABC class there: refused unless --allow-missing-abc, then every SKU uses the FC-level factor). Reads the official
file read-only; writes <out>/du_bao_le_<YYYYMMDD>_co_he_so_le.xlsx + the statistics as .json; prints a short summary
(counts only). --today defaults to the day in the official file name. Refuses an --out inside data\\runtime, inside an
exports\\du_bao folder, inside ANY official export root (an exports folder holding a du_bao folder, an ancestor du_bao of
the official file and its parent), inside %LOCALAPPDATA%\\DemandForecast or the official file's own folder. Never touches
app.db."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.holiday import parallel_export as pe  # noqa: E402
from app.holiday import store  # noqa: E402

_T0 = time.perf_counter()


def say(msg: str) -> None:
    print(f"[{time.perf_counter() - _T0:7.1f}s] {msg}", file=sys.stderr, flush=True)


def _parts(p: Path) -> list[str]:
    return [x.casefold() for x in p.parts]


def _inside(p: Path, root: Path) -> bool:
    a, b = _parts(p), _parts(root)
    return len(a) >= len(b) and a[:len(b)] == b


def export_roots(out: Path, official: Path) -> list[Path]:
    """The official export roots to keep --out out of: every ancestor du_bao of the official file and its parent
    (exports\\du_bao\\<day>\\du_bao_<day>.xlsx -> exports\\du_bao and exports), and every folder named exports on the
    path of --out that holds a du_bao folder."""
    roots = []
    for a in official.resolve().parents:
        if a.name.casefold() == "du_bao":
            roots += [a, a.parent]
    for a in [out, *out.parents]:
        if a.name.casefold() == "exports" and (a / "du_bao").is_dir():
            roots.append(a)
    return roots


def refused_out(out: Path, official: Path) -> str | None:
    """Why --out may not be used (None = allowed)."""
    o = out.resolve()
    parts = _parts(o)
    for seq in (("data", "runtime"), ("exports", "du_bao")):
        if any(tuple(parts[i:i + 2]) == seq for i in range(len(parts) - 1)):
            return "--out inside " + "\\".join(seq)
    for root in export_roots(o, official):
        if _inside(o, root):
            return "--out inside an official export root (" + root.name + ")"
    if _inside(o, official.resolve().parent):
        return "--out inside the folder of the official file"
    la = os.environ.get("LOCALAPPDATA")
    if la and _inside(o, Path(la) / "DemandForecast"):
        return "--out inside %LOCALAPPDATA%\\DemandForecast"
    return None


def day_of(official: Path) -> date | None:
    m = re.search(r"du_bao_(\d{4})(\d{2})(\d{2})", official.name)
    return date(int(m[1]), int(m[2]), int(m[3])) if m else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--official", required=True, help="official daily Excel (read only)")
    ap.add_argument("--factors", required=True, help="folder of the learned factors (CSV)")
    ap.add_argument("--calendar", required=True, help="calendar CSV (year,holiday_type,date_from,date_to,note)")
    ap.add_argument("--out", required=True, help="output folder (never the official export folder)")
    ap.add_argument("--today", help="forecast day YYYY-MM-DD (default: the day in the official file name)")
    ap.add_argument("--overwrite", action="store_true", help="replace an existing parallel file of the same day")
    ap.add_argument("--allow-missing-abc", action="store_true",
                    help="accept a factors folder without the SKU ABC class (FC-level factors for every SKU)")
    a = ap.parse_args(argv)
    official, out = Path(a.official), Path(a.out)
    if not official.is_file():
        say(f"không thấy tệp chính thức: {official.name}")
        return 2
    why = refused_out(out, official)
    if why:
        say(f"từ chối: {why}")
        return 2
    today = date.fromisoformat(a.today) if a.today else day_of(official)
    if today is None:
        say("không đọc được ngày từ tên tệp: dùng --today YYYY-MM-DD")
        return 2
    cal = store.read_calendar_csv(a.calendar)
    learned = store.from_csv_dir(a.factors, cal)
    if any(lt.diagnostics.get("csv_fallback") for lt in learned) and not a.allow_missing_abc:
        say("thư mục hệ số không có lớp ABC của SKU (đầu ra validate.py): thêm --allow-missing-abc để chạy ở mức kho")
        return 2
    target = out / pe.file_name(today)
    say(f"đọc {official.name}, {len(learned)} loại lễ, ghi {target.name}")
    stats = pe.build_parallel_workbook(official, learned, cal, target, today, progress=say, overwrite=a.overwrite)
    js = target.with_suffix(".json")
    js.write_text(json.dumps(stats, ensure_ascii=False, indent=2, default=str), encoding="utf-8", newline="\n")
    print(f"tep: {target}")
    print(f"dong: {stats['n_rows']}, trong khung: {stats['n_in_window']}, ap he so: {stats['n_applied']}, "
          f"doi: {stats['n_changed']}, trung 2 loai le: {stats['n_overlap']}")
    print(f"tong forecast_used: {stats['sum_forecast_used']}, tong forecast_used_le: {stats['sum_forecast_used_le']}")
    for x in stats["checks"]:
        print(f"  {x['ket_qua']:9} {x['kiem_tra']}")
    print(f"byte: {stats['bytes']}, giay: {stats['seconds']}, thong ke: {js.name}")
    return 0 if stats["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
