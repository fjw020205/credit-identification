"""OCR 文本版面还原：表格行不能被拆成一行一个单元格。"""

from app.ocr import _layout_text


def block(text: str, left: float, top: float, width: float = 20, height: float = 12) -> dict:
    return {"words": text, "location": {"left": left, "top": top, "width": width, "height": height}}


def test_same_row_cells_join_with_separator():
    text = _layout_text(
        [block("账户1", 10, 100), block("某银行", 200, 100), block("1000.00", 400, 100)]
    )
    assert text == "账户1 | 某银行 | 1000.00"


def test_close_fragments_join_with_space():
    text = _layout_text([block("信贷", 10, 100), block("账户", 34, 100)])
    assert text == "信贷 账户"


def test_rows_sorted_by_top():
    text = _layout_text([block("第二行", 10, 130), block("第一行", 10, 100)])
    assert text == "第一行\n第二行"


def test_empty_blocks():
    assert _layout_text([]) == ""
