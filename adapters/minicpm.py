"""Validated context and visual facts for the single-frame phone decision."""
from dataclasses import dataclass, field
import re


@dataclass(frozen=True)
class PhoneContext:
    """Only the task category and fixed agreement may accompany a frame."""
    task: str = field(repr=False)
    agreement: str = field(repr=False)

    def __post_init__(self):
        if any(
                type(v) is not str or not v.strip() or len(v) > 120 or not v.isprintable()
                for v in (self.task, self.agreement)):
            raise ValueError("复核摘要或约定无效")


def paper_facts(facts):
    """Validate the same three observations in the D5 experiment and live reviews."""
    if type(facts) is not dict or set(facts) != {"phone_in_hand", "paper_visible", "paper_detail"}:
        raise ValueError("invalid fact fields")
    hand, paper, detail = (facts[k] for k in ("phone_in_hand", "paper_visible", "paper_detail"))
    if (any(v is not None and type(v) is not bool for v in (hand, paper))
            or type(detail) is not str or not 1 <= len(detail) <= 96 or not detail.isprintable()
            or not re.search(r"[\u4e00-\u9fff]", detail)
            or (paper is False) != (detail.strip() == "无")
            or (paper is None) != (detail.strip() == "不确定")):
        raise ValueError("invalid fact values")
    return hand, paper
