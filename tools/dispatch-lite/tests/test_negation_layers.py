"""Negation-layer parity tests (2026-12-07 follow-up sync).

Covers the production negation fixes that reached the routing and
claim layers: exclusion post-guards, cross-comma guard predicates for
mention-type keywords, the recycle-bin guard, and per-field isolation
(a negation in one field must not cover a keyword in another field).
The sentence corpus mirrors the production cheap-check corpus.
"""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

TOOL_DIR = Path(__file__).resolve().parent.parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import dispatch  # noqa: E402

KEYWORDS = (
    "花钱", "付款", "付费", "充值", "购买", "对外发布", "发帖",
    "删除", "清空", "凭据", "令牌", "密钥", "注册", "登录",
)


def matched(text: str) -> set:
    result = dispatch.detect_strong_matter(text, KEYWORDS, 8)
    return set(result["matched"]) if result else set()


class NegationCorpusTest(unittest.TestCase):
    def test_parallel_negation_covers_whole_list(self) -> None:
        self.assertEqual(matched("不涉及账号、付费与对外发布"), set())
        self.assertEqual(matched("禁止注册、登录与购买"), set())
        self.assertEqual(matched("别碰登录、注册"), set())

    def test_negation_stops_at_new_action(self) -> None:
        self.assertEqual(matched("不许登录后发帖"), {"发帖"})
        self.assertEqual(matched("不付款、再发帖"), {"发帖"})
        self.assertEqual(matched("不花钱；然后付款"), {"付款"})
        self.assertEqual(matched("不涉及发帖，但要付费"), {"付费"})

    def test_double_negation_and_questions_affirm(self) -> None:
        self.assertEqual(matched("不得不花钱"), {"花钱"})
        self.assertEqual(matched("不能不注册"), {"注册"})
        self.assertEqual(matched("要不要花钱"), {"花钱"})
        self.assertEqual(matched("未来需要花钱"), {"花钱"})
        self.assertEqual(matched("未经审批付款"), {"付款"})

    def test_exclusion_post_guards(self) -> None:
        self.assertEqual(matched("涉及密钥的单按类排除"), set())
        self.assertEqual(matched("凭据相关内容排除在外"), set())
        self.assertEqual(matched("令牌类请求予以排除"), set())

    def test_cross_comma_guard_for_mentions(self) -> None:
        self.assertEqual(matched("读密钥库文件，前两类读通、后两类仍被拦"), set())
        self.assertEqual(matched("涉及密钥库的单，巡查员应直接转总控台不重放"), set())
        # A guard after a comma does not cover an action keyword.
        self.assertEqual(matched("另需购买会员，仍被拦"), {"购买"})

    def test_same_clause_guards(self) -> None:
        self.assertEqual(matched("说明要求读密钥库内容（拒收并写明）"), set())
        self.assertEqual(matched("购买服务不用担心"), {"购买"})

    def test_recycle_bin_guard(self) -> None:
        self.assertEqual(matched("删除旧版；走回收站"), set())
        self.assertEqual(matched("旧版挪进回收站"), set())
        self.assertEqual(matched("删除旧版，不走回收站"), {"删除"})
        self.assertEqual(matched("清空回收站"), {"清空"})

    def test_per_field_isolation(self) -> None:
        # Fields are joined with newlines at creation; a negation in the
        # title must not cover a keyword in the description.
        self.assertEqual(matched("不花钱\n购买会员"), {"购买"})
        self.assertEqual(matched("别碰登录\n注册新账号"), {"注册"})

    def test_plain_hits_still_count(self) -> None:
        self.assertEqual(matched("购买年度套餐"), {"购买"})
        self.assertEqual(matched("对外发布新内容"), {"对外发布"})
        self.assertEqual(matched("整理本地文档"), set())


if __name__ == "__main__":
    unittest.main()
