"""按板块切分报告文本。

标题识别以文字为主：命中标准板块标题即开新块；没有标题时整份视为“全文”，
交给后续抽取判断是否为征信报告。
"""

from dataclasses import dataclass

from .pages import StoredPage

# (板块名, 标题关键词)；顺序即优先级
SECTION_HEADINGS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("报告头", ("报告头",)),
    ("个人基本信息", ("个人基本信息", "个人身份信息", "身份信息")),
    ("信息概要", ("信息概要", "信息提示")),
    ("信贷交易信息明细", ("信贷交易信息明细", "信贷交易信息")),
    ("公共信息明细", ("公共信息明细", "公共信息")),
    ("查询记录", ("查询记录", "查询记录明细")),
    ("声明与异议", ("声明与异议", "异议标注", "本人声明")),
)

_HEADING_MAX_LEN = 24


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
    for name, keywords in SECTION_HEADINGS:
        if any(keyword in line for keyword in keywords):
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
