"""勘误对装配服务：与其他业务模块一样以 ``evaluate(frame, rows)`` 进入查询路径。

``rows`` 是当前发布版本的 ``map_cards`` 原始记录（全量，含被其他规则淘汰的记录），
这样待核候选与原版馆藏记录不会因为流水线淘汰而丢失。
"""

from ..map_cards.contracts import FolioCard
from .linkage import assemble

STAGE = 'errata_pair'


def evaluate(frame, rows):
    cards = [FolioCard.parse(row) for row in rows]
    return assemble(frame, cards)


def assemble_pairs(frame, rows):
    """供测试与外部入口直接调用的别名。"""
    return evaluate(frame, rows)


def build_pair_reports(frame, rows):
    """与 ``evaluate`` 同义的显式命名，便于配对规则测试直接引用。"""
    return evaluate(frame, rows)
