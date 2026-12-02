"""地方志地图勘误前后两版的对勘配对（图签检索入口的配对读模型）。"""

from .contracts import (
    PAIR_MISSING,
    PAIR_PENDING,
    PAIR_READY,
    ROLE_ATTACHED,
    ROLE_PRE,
    ROLE_POST,
)
from .linkage import assemble
from .service import assemble_pairs, evaluate

__all__ = (
    'evaluate',
    'assemble_pairs',
    'assemble',
    'PAIR_READY',
    'PAIR_PENDING',
    'PAIR_MISSING',
    'ROLE_PRE',
    'ROLE_POST',
    'ROLE_ATTACHED',
)
