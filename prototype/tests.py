"""教学反例测试。在 prototype 目录运行：python -B -m unittest tests.py -v

测试是规范的可执行示例：故意输入坏边、冲突别名和超基数的迁移，断言拒绝或回滚。
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from demo import Catalog, DomainError, seed


class WordlistTests(unittest.TestCase):
    def setUp(self):
        self.c, self.roles = seed()
        self.work = self.c.add_object("work", "城市夜跑海报")
        self.c.assign(self.work, "theme", self.roles["run"])

    def tearDown(self):
        self.c.close()

    def test_01_suggestion_is_not_file_search(self):
        self.assertTrue(any(r["text"] == "城市夜跑活动" for r in self.c.suggest("夜跑")))
        self.assertEqual(self.c.search_objects("theme", "夜跑"), ["城市夜跑海报"])
        self.assertEqual(self.c.search_objects("theme", "夜跑活动"), [])
        self.assertEqual(self.c.search_objects("channel", "夜跑"), [])

    def test_02_alias_conflict_and_normalization(self):
        with self.assertRaises(DomainError):
            self.c.add_alias(self.roles["nature"], "　夜跑　")
        with self.assertRaises(DomainError):
            self.c.add_concept("theme-again", "theme", "城市夜跑活动")
        self.assertEqual(
            self.c.db.execute("SELECT count(*) FROM labels WHERE concept_id=?", (self.roles["nature"],)).fetchone()[0], 1
        )

    def test_03_direct_and_multihop_cycles_are_atomic(self):
        city = self.c.add_concept("theme-city-life", "theme", "城市生活")
        self.c.set_broader(self.roles["event"], city)
        with self.assertRaises(DomainError):
            self.c.set_broader(self.roles["event"], self.roles["run"])
        with self.assertRaises(DomainError):
            self.c.set_broader(city, self.roles["event"])
        with self.assertRaises(DomainError):
            self.c.set_broader(city, city)
        self.assertEqual(self.c.ancestors(self.roles["run"]), {self.roles["event"], city})
        self.assertEqual(self.c.search_objects("theme", "城市生活"), ["城市夜跑海报"])
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM relations WHERE kind='broader'").fetchone()[0], 2)

    def test_04_related_not_inherited_or_broader(self):
        self.c.set_related(self.roles["run"], self.roles["nature"])
        self.assertEqual(self.c.search_objects("theme", "自然风光"), [])
        with self.assertRaises(DomainError):
            self.c.set_broader(self.roles["nature"], self.roles["run"])
        with self.assertRaises(DomainError):
            self.c.set_related(self.roles["event"], self.roles["run"])
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM relations WHERE kind='related'").fetchone()[0], 2)

    def test_05_facet_admission_and_cardinality(self):
        with self.assertRaises(DomainError):
            self.c.assign(self.work, "channel", self.roles["run"])
        self.assertTrue(self.c.assign(self.work, "channel", self.roles["channel"]))
        self.assertFalse(self.c.assign(self.work, "channel", self.roles["channel"]))
        c2 = self.c.add_concept("theme-city", "theme", "城市生活")
        c3 = self.c.add_concept("theme-sports", "theme", "体育运动")
        c4 = self.c.add_concept("theme-running", "theme", "跑步")
        self.c.assign(self.work, "theme", c2)
        self.c.assign(self.work, "theme", c3)
        with self.assertRaises(DomainError):
            self.c.assign(self.work, "theme", c4)
        self.c.disable_facet_member(self.roles["nature"], "theme")
        with self.assertRaises(DomainError):
            self.c.assign(self.work, "theme", self.roles["nature"])
        count = self.c.db.execute(
            "SELECT count(*) FROM object_concepts WHERE object_id=? AND facet_id=(SELECT id FROM facets WHERE slug='theme')", (self.work,)
        ).fetchone()[0]
        self.assertEqual(count, 3)

    def test_06_draft_not_usable_and_can_claim_unique_name(self):
        draft = self.c.add_concept("theme-draft", "theme", "夜间骑行", status="draft")
        with self.assertRaises(DomainError):
            self.c.assign(self.work, "theme", draft)
        self.assertEqual(self.c.search_objects("theme", "夜间骑行"), [])
        with self.assertRaises(DomainError):
            self.c.add_concept("theme-other-draft", "theme", "夜间骑行")

    def test_07_rights_and_approval_do_not_flow_to_other_layers(self):
        expression = self.c.add_object("expression", "中文竖版", parent=self.work)
        version = self.c.add_object("version", "中文竖版 v1", parent=expression)
        newer = self.c.add_object("version", "中文竖版 v2", parent=expression)
        file = self.c.add_object("file", "微信 PNG", parent=version)
        self.c.attach_approval(version, "version", "approved", "esign:1001")
        with self.assertRaises(DomainError):
            self.c.attach_approval(version, "file", "approved", "wrong layer")
        self.assertNotIn(newer, [r["target_id"] for r in self.c.db.execute("SELECT target_id FROM approvals")])
        rid = self.c.attach_rights(version, "版权方", "social", "cn", "2027-04-30", "contract:42")
        self.assertEqual(self.c.rights_decision(version, "social", "cn", "2027-04-30"), "allowed_by_record")
        self.assertEqual(self.c.rights_decision(version, "social", "cn", "2027-05-01"), "expired_or_revoked")
        self.assertEqual(self.c.rights_decision(file, "social", "cn", "2027-01-01"), "no_record")
        self.assertEqual(self.c.rights_decision(version, "social", "global", "2027-01-01"), "no_record")
        self.c.revoke_right(rid, "2027-01-01")
        self.assertEqual(self.c.rights_decision(version, "social", "cn", "2027-01-01"), "expired_or_revoked")

    def test_08_merge_deduplicates_and_redirects_old_names(self):
        synonym = self.c.add_concept("theme-jog", "theme", "夜跑滨江", status="active")
        other = self.c.add_object("work", "另一张海报")
        self.c.assign(self.work, "theme", synonym)
        self.c.assign(other, "theme", synonym)
        self.c.request_merge(1, synonym, self.roles["run"], reason="同一概念的两种叫法")
        with self.assertRaises(DomainError):
            self.c.merge(1)
        self.c.approve_request(1)
        self.assertTrue(self.c.merge(1))
        self.assertFalse(self.c.merge(1))
        self.assertEqual(self.c.search_objects("theme", "夜跑滨江"), ["另一张海报", "城市夜跑海报"])
        self.assertEqual(self.c.search_objects("theme", "城市夜跑活动"), ["另一张海报", "城市夜跑海报"])
        self.assertEqual(self.c.search_objects("theme", "夜跑"), ["另一张海报", "城市夜跑海报"])
        self.assertEqual(
            self.c.db.execute("SELECT count(*) FROM object_concepts WHERE object_id=? AND concept_id=?", (self.work, self.roles["run"])).fetchone()[0],
            1,
        )
        self.assertEqual(self.c.db.execute("SELECT status FROM concepts WHERE id=?", (synonym,)).fetchone()[0], "deprecated")
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM object_concepts WHERE concept_id=?", (synonym,)).fetchone()[0], 0)

    def test_09_merge_relation_cycle_conflict_rolls_back_and_can_retry(self):
        synonym = self.c.add_concept("theme-trip", "theme", "夜跑旅行", status="active")
        self.c.assign(self.work, "theme", synonym)
        # 形成会阻止迁移的环：run 的父级是 nature，而 nature 的父级是待合并的 synonym。
        # 若把 nature 从 synonym 下改挂到 run，便成为 nature→run→nature 的环。
        self.c.set_broader(self.roles["nature"], synonym)
        self.c.set_broader(self.roles["run"], self.roles["nature"])
        self.c.request_merge(2, synonym, self.roles["run"], reason="迁移父边会成环，需人工处理")
        self.c.approve_request(2)
        with self.assertRaises(DomainError):
            self.c.merge(2)
        self.assertEqual(self.c.db.execute("SELECT status FROM concepts WHERE id=?", (synonym,)).fetchone()[0], "active")
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM object_concepts WHERE concept_id=?", (synonym,)).fetchone()[0], 1)
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM migrations WHERE request_id=2").fetchone()[0], 0)
        # 失败原因是关系迁移成环，并非名称冲突；源数据必须完整回滚。
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM relations WHERE source_id=? AND target_id=?", (self.roles["nature"], synonym)).fetchone()[0], 1)
        # 解除制造环的子边后，同一已批准请求可重试；核心对象与审计不会重复。
        self.c.db.execute("DELETE FROM relations WHERE source_id=? AND target_id=? AND kind='broader'", (self.roles["nature"], synonym))
        self.c.db.commit()
        self.assertTrue(self.c.merge(2))
        self.assertEqual(self.c.search_objects("theme", "夜跑旅行"), ["城市夜跑海报"])

    def test_10_merge_is_rejected_until_approved_and_dedups_objects(self):
        synonym = self.c.add_concept("theme-jog", "theme", "夜跑滨江", status="active")
        self.c.assign(self.work, "theme", synonym)
        self.c.request_merge(10, synonym, self.roles["run"], reason="同义")
        with self.assertRaises(DomainError):
            self.c.merge(10)
        self.c.approve_request(10)
        self.assertTrue(self.c.merge(10))
        self.assertFalse(self.c.merge(10))
        self.assertEqual(
            self.c.db.execute(
                "SELECT count(*) FROM object_concepts WHERE object_id=? AND facet_id=(SELECT id FROM facets WHERE slug='theme')",
                (self.work,),
            ).fetchone()[0],
            1,
        )
        self.assertEqual(
            self.c.db.execute("SELECT count(*) FROM relations WHERE kind='replaced_by' AND source_id=? AND target_id=?", (synonym, self.roles["run"])).fetchone()[0],
            1,
        )
        old_label = self.c.db.execute(
            "SELECT active_claim FROM labels WHERE concept_id=? AND kind='preferred'", (synonym,)
        ).fetchone()
        self.assertEqual(old_label[0], 0)
        self.assertEqual(self.c.search_objects("theme", "夜跑滨江"), ["城市夜跑海报"])

    def test_11_merge_request_requires_reason(self):
        with self.assertRaises(DomainError):
            self.c.request_merge(99, self.roles["run"], self.roles["nature"], reason="")
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM change_requests WHERE id=99").fetchone()[0], 0)

    def test_12_real_two_connection_name_claim(self):
        with tempfile.TemporaryDirectory() as d:
            db = str(Path(d) / "catalog.sqlite")
            first = Catalog(db)
            first.add_facet("tagset", "临时", max_values=2)
            a = first.add_concept("a", "tagset", "甲")
            b = first.add_concept("b", "tagset", "乙")
            first.close()
            barrier = threading.Barrier(2)
            outcomes = []

            def worker(concept, actor):
                c = Catalog(db)
                try:
                    barrier.wait(timeout=3)
                    c.add_alias(concept, "共享词", actor=actor)
                    outcomes.append(("won", actor))
                except DomainError:
                    outcomes.append(("rejected", actor))
                finally:
                    c.close()

            threads = [threading.Thread(target=worker, args=(a, "A")), threading.Thread(target=worker, args=(b, "B"))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=8)
            self.assertFalse(any(t.is_alive() for t in threads))
            self.assertEqual(sorted(kind for kind, _ in outcomes), ["rejected", "won"], outcomes)
            check = Catalog(db)
            self.assertEqual(check.db.execute("SELECT count(*) FROM labels WHERE normalized='共享词' AND active_claim=1").fetchone()[0], 1)
            self.assertEqual(check.db.execute("SELECT count(*) FROM audit_events WHERE action='label.add_alias'").fetchone()[0], 1)
            check.close()

    def test_13_deprecated_concept_cannot_reclaim_names(self):
        synonym = self.c.add_concept("theme-jog", "theme", "夜跑滨江", status="active")
        self.c.assign(self.work, "theme", synonym)
        self.c.request_merge(13, synonym, self.roles["run"], reason="同义归并")
        self.c.approve_request(13)
        self.assertTrue(self.c.merge(13))
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM labels WHERE concept_id=? AND active_claim=1", (synonym,)).fetchone()[0], 0)
        with self.assertRaises(DomainError):
            self.c.add_alias(synonym, "过期新名")
        # 绕过 API 直接插入也不给已停用概念新名称；触发器兜底。
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.db.execute(
                "INSERT INTO labels(concept_id, text, normalized, language, kind, scope) VALUES (?, '绕过别名', '绕过别名', 'zh', 'alias', 'global')",
                (synonym,),
            )
        self.c.db.rollback()
        # 被拒绝的名称没有任何残留认领，新的 active 概念可以正常拥有它。
        fresh = self.c.add_concept("theme-fresh", "theme", "过期新名", status="active")
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM labels WHERE normalized='过期新名' AND active_claim=1").fetchone()[0], 1)
        self.assertIn(fresh, {row["id"] for row in self.c.suggest("过期新名")})

    def test_14_deprecating_a_concept_releases_its_names(self):
        retired = self.c.add_concept("theme-retired", "theme", "夜市旧名", aliases=["老夜市"], status="active")
        with self.c.tx("owner"):
            self.c.db.execute("UPDATE concepts SET status='deprecated' WHERE id=?", (retired,))
            self.c.db.execute("UPDATE concept_facets SET enabled=0 WHERE concept_id=?", (retired,))
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM labels WHERE concept_id=? AND active_claim=1", (retired,)).fetchone()[0], 0)
        # 历史名称文字与概念 ID 保留，其他 active 概念可重新认领“老夜市”。
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM labels WHERE concept_id=? AND normalized='老夜市'", (retired,)).fetchone()[0], 1)
        fresh = self.c.add_concept("theme-new-retired-name", "theme", "老夜市", status="active")
        self.assertIn(fresh, {row["id"] for row in self.c.suggest("老夜市")})

    def test_15_tail_cycle_reachable_from_ancestors_is_reported(self):
        root = self.c.add_concept("theme-root", "theme", "根部")
        self.c.set_broader(root, self.roles["event"])
        # 直接破坏持久化数据：在祖先链尾部制造 event→nature→run→event，不包含起点 root。
        self.c.db.execute("INSERT INTO relations(source_id, target_id, kind) VALUES (?, ?, 'broader')", (self.roles["event"], self.roles["nature"]))
        self.c.db.execute("INSERT INTO relations(source_id, target_id, kind) VALUES (?, ?, 'broader')", (self.roles["nature"], self.roles["run"]))
        self.c.db.commit()
        with self.assertRaises(DomainError):
            self.c.ancestors(root)

    def test_16_object_parent_types_are_enforced(self):
        with self.assertRaises(DomainError):
            self.c.add_object("expression", "无父表达")
        with self.assertRaises(DomainError):
            self.c.add_object("file", "把文件挂到作品", parent=self.work)
        with self.assertRaises(DomainError):
            self.c.add_object("version", "把版本直接挂到作品", parent=self.work)
        expression = self.c.add_object("expression", "中文竖版", parent=self.work)
        with self.assertRaises(DomainError):
            self.c.add_object("file", "把文件挂到表达", parent=expression)
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.db.execute("INSERT INTO objects(kind, title, parent_id, parent_kind) VALUES ('file', '绕过 API 的错挂', ?, 'work')", (self.work,))
        self.c.db.rollback()
        version = self.c.add_object("version", "中文竖版 v1", parent=expression)
        file = self.c.add_object("file", "微信 PNG", parent=version)
        self.assertEqual(self.c.db.execute("SELECT parent_kind FROM objects WHERE id=?", (file,)).fetchone()[0], "version")
        self.assertTrue(self.c.attach_approval(version, "version", "approved", "proof"))
        with self.assertRaises(DomainError):
            self.c.attach_approval(expression, "version", "approved", "wrong scope")

    def test_17_invalid_rights_dates_are_rejected(self):
        version = self.c.add_object("version", "中文竖版 v1", parent=self.c.add_object("expression", "中文竖版", parent=self.work))
        for bad in ("2027-99-99", "202X-01-01", "2027-02-30", "2027-2-3", " 2027-01-01 "):
            with self.assertRaises(DomainError):
                self.c.attach_rights(version, "版权方", "social", "cn", bad, "contract:bad")
        self.assertEqual(self.c.db.execute("SELECT count(*) FROM rights").fetchone()[0], 0)
        rid = self.c.attach_rights(version, "版权方", "social", "cn", "2027-04-30", "contract:42")
        with self.assertRaises(DomainError):
            self.c.revoke_right(rid, "202X-01-01")
        with self.assertRaises(DomainError):
            self.c.rights_decision(version, "social", "cn", "not-a-date")
        self.c.revoke_right(rid, "2027-04-30")
        self.assertEqual(self.c.rights_decision(version, "social", "cn", "2027-04-30"), "expired_or_revoked")
        # 绕过 API 写入非法日期，也不能被当作有效许可。
        corrupted = self.c.db.execute(
            "INSERT INTO rights(target_id, holder, usage, region, valid_until, revoked_at, evidence) VALUES (?, '版权方', 'social', 'cn', '2027-99-99', '202X-01-01', 'corrupt')",
            (version,),
        ).lastrowid
        self.c.db.commit()
        with self.assertRaises(DomainError):
            self.c.rights_decision(version, "social", "cn", "2027-01-01")



if __name__ == "__main__":
    unittest.main(verbosity=2)
