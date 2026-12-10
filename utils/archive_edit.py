"""Apply a form edit to one archive record, preserving its import snapshot."""
from uuid import uuid4
from decimal import Decimal, InvalidOperation

from db_utils.record_constants import CONSTANT_COLUMNS, effective_constant
from utils.DataUtils import compute_regional_rating


def recalculate_record_rating(record, game):
    value = effective_constant(record, record["chart_data"].get("difficulty"))
    field = "dx_rating" if game == "maimai" else "chuni_rating"
    record[field] = compute_regional_rating(game, value, record.get("achievement", 0),
                                            record.get("fc_status"), record.get("constant_version"))


def edit_record_constants(record, previous, *, auto_rating=True):
    chart = record["chart_data"]
    old = (previous or {}).get("chart_data", {})
    game = chart["game_type"]
    shared = bool(old) and all(chart.get(k) == old.get(k) for k in
                               ("game_type", "song_name", "artist", "chart_type", "level_index"))
    if game == "maimai" and int(chart.get("max_dx_score") or 0) != int(old.get("max_dx_score") or 0):
        shared = False
    if shared:
        # Editing a constant must retain the existing media, custom jacket and configuration.
        chart["song_id"] = old["song_id"]
        if previous.get("raw_data") is not None:
            record["raw_data"] = previous["raw_data"]
        for key in CONSTANT_COLUMNS:
            if key in previous:
                record[key] = previous[key]
        if not record.get("constant_source") and not record.get("constant_region"):
            if record.get("imported_constant") is None:
                record["imported_constant"] = old.get("difficulty")
            record["constant_source"] = "存档原值"
        baseline = record.get("imported_constant")
        edited = chart.get("difficulty")
        unchanged = str(edited) == str(baseline) or (edited == "?" and baseline is None)
        if edited is not None and baseline is not None and not unchanged:
            try:
                unchanged = Decimal(str(edited)) == Decimal(str(baseline))
            except InvalidOperation:
                pass  # Existing custom archives also support text such as “暂无”.
        record["manual_constant"] = None if unchanged else edited
    else:
        chart["song_id"] = "custom_manual_" + uuid4().hex
        record.update(imported_constant=chart["difficulty"], manual_constant=None,
                      constant_source="手动建谱", constant_region="manual")
    if auto_rating:
        recalculate_record_rating(record, game)


def restore_imported_constant(record, game):
    record["manual_constant"] = None
    record["chart_data"]["difficulty"] = record.get("imported_constant")
    recalculate_record_rating(record, game)
