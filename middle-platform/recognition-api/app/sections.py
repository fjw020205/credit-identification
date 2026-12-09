"""按板块切分报告文本。

标题识别以文字为主：命中标准板块标题即开新块；没有标题时整份视为“全文”，
交给后续抽取判断是否为征信报告。
"""

import re
from dataclasses import dataclass

from .pages import StoredPage

# (板块名, 标题关键词)；顺序即优先级
SECTION_HEADINGS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("报告头", ("报告头",)),
    ("个人基本信息", ("个人基本信息", "个人身份信息", "身份信息")),
    ("信息概要", ("信息概要", "信息提示")),
    ("信贷交易信息明细", ("信贷交易信息明细", "信贷交易信息")),
    ("公共信息明细", ("公共信息明细", "公共信息")),
    ("查询记录", ("查询记录", "查询记录明细", "机构查询记录明细")),
    # “本人声明”“异议标注”常作为表格单元格出现，不能作为板块标题，否则会把后续明细误标
    ("声明与异议", ("声明与异议",)),
    # 报告末尾的“说 明/报告说明”是术语页，不能并进查询记录
    ("术语与说明", ("说明", "报告说明", "术语说明")),
)

_HEADING_MAX_LEN = 24
_LEADING_ORDINAL = re.compile(r"^[一二三四五六七八九十]+[、.．]?")


@dataclass(frozen=True)
class SectionBlock:
    section: str
    page: int
    text: str


def _match_heading(line: str) -> str | None:
    # 带冒号或数字的是数据行（如“查询记录条数：2”“报告编号：...”），不是标题
    if "：" in line or ":" in line or any(char.isdigit() for char in line):
        return None
    if len(line) > _HEADING_MAX_LEN:
        return None
    normalized = "".join(line.split())
    # 报告里的标题常带中文序号：二信息概要、三信贷交易信息明细
    normalized = _LEADING_ORDINAL.sub("", normalized)
    for name, keywords in SECTION_HEADINGS:
        for keyword in keywords:
            if normalized == keyword:
                return name
            # 允许标题后带简短括号说明，但不能是数据行
            if normalized.startswith(keyword) and len(normalized) - len(keyword) <= 4:
                return name
    return None


def split_sections(pages: list[StoredPage]) -> list[SectionBlock]:
    blocks: list[SectionBlock] = []
    current_name = "报告头"
    current_page = pages[0].page if pages else 1
    buffer: list[str] = []
    matched_any = False

    def flush() -> None:
        if buffer:
            blocks.append(
                SectionBlock(
                    section=current_name, page=current_page, text="\n".join(buffer)
                )
            )
            buffer.clear()

    for page in pages:
        for raw_line in page.text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            heading = _match_heading(line)
            if heading is not None:
                matched_any = True
                # 标题变化才落块；首个标题前的前言并入首个板块
                if heading != current_name:
                    flush()
                current_name = heading
                if not buffer:
                    current_page = page.page
                buffer.append(line)
                continue
            if not buffer:
                current_page = page.page
            buffer.append(line)
        # 每页落块：块不跨页，页码才准确；超大板块也能按页切小
        flush()

    flush()
    if not blocks:
        return [SectionBlock(section="全文", page=1, text="")]

    # 一个标题都没有命中：整份当“全文”，不硬编板块
    if not matched_any:
        return [
            SectionBlock(
                section="全文", page=1, text="\n".join(b.text for b in blocks)
            )
        ]
    return blocks


def looks_like_credit_report(pages: list[StoredPage]) -> bool:
    """快速判断是否像二代征信报告，避免把明显无关的文件送给模型。"""
    keywords = (
        "征信",
        "信贷",
        "贷记卡",
        "查询记录",
        "报告编号",
        "个人信息",
        "担保",
        "逾期",
    )
    text = "\n".join(page.text for page in pages)
    return any(keyword in text for keyword in keywords)


# 子块粒度：约 300 字一块，块间保留 50 字重叠，父块仍是整页文本
CHUNK_MAX_CHARS = 300
CHUNK_OVERLAP_CHARS = 50


def _iter_pieces(line: str):
    """把超长行硬切成不超过 CHUNK_MAX_CHARS 的片段，避免单块过大。"""
    for start in range(0, len(line), CHUNK_MAX_CHARS):
        yield line[start : start + CHUNK_MAX_CHARS]


def split_chunks(pages: list[StoredPage]) -> list[SectionBlock]:
    """生成检索用的子块：页码落在子块所在页，板块带页内最近标题。

    父块不落库——检索命中子块后直接取 pages.text 整页返回。
    """
    blocks: list[SectionBlock] = []
    current_name = "报告头"
    buffer: list[str] = []
    buffer_page = pages[0].page if pages else 1
    matched_any = False

    def buffer_len() -> int:
        return sum(len(item) for item in buffer) + max(0, len(buffer) - 1)

    def flush(carry_overlap: bool) -> None:
        nonlocal buffer
        text = "\n".join(buffer).strip()
        if text:
            blocks.append(
                SectionBlock(section=current_name, page=buffer_page, text=text)
            )
        buffer = []
        if not carry_overlap or not text:
            return
        tail: list[str] = []
        size = 0
        for item in reversed(text.splitlines()):
            if size + len(item) > CHUNK_OVERLAP_CHARS:
                break
            tail.insert(0, item)
            size += len(item) + 1
        buffer = tail

    for page in pages:
        for raw_line in page.text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            heading = _match_heading(line)
            if heading is not None and heading != current_name:
                flush(False)
                current_name = heading
                matched_any = True
            for piece in _iter_pieces(line):
                if buffer and buffer_len() + 1 + len(piece) > CHUNK_MAX_CHARS:
                    flush(True)
                if not buffer:
                    buffer_page = page.page
                buffer.append(piece)
        # 子块不跨页：父块就是整页文本
        flush(False)

    if not blocks:
        return [SectionBlock(section="全文", page=1, text="")]
    if not matched_any:
        return [
            SectionBlock(section="全文", page=block.page, text=block.text)
            for block in blocks
        ]
    return blocks
