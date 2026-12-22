"""打分引擎 facade：现行 r4；r1 保留于 r1.py（历史分数留存不消费，消费必须过滤 rule_version）。"""
from .r1 import TraceabilityError
from .r4 import RULE_VERSION, WEIGHTS, score_snapshot

__all__ = ["TraceabilityError", "RULE_VERSION", "WEIGHTS", "score_snapshot"]
