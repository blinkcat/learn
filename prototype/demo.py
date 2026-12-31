"""教学用受控分面词表原型，只依赖 Python 标准库与 SQLite。

运行：python -B demo.py；测试：python -B -m unittest tests.py -v
这不是生产 DAM：没有身份认证、并发服务、完整历史快照与法律判断。
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import date
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")


class DomainError(Exception):
    """输入违反受控词表、分面或变更规则。"""


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


class Catalog:
    def __init__(self, db: str | Path = ":memory:"):
        self.db = sqlite3.connect(db, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        if self.db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0] == 0:
            self._apply_schema()

    def _apply_schema(self):
        self.db.executescript(SCHEMA.read_text(encoding="utf-8"))

    def close(self):
        self.db.close()

    @contextmanager
    def tx(self, actor):
        # BEGIN IMMEDIATE 让写入者排队，防止检查后插入期间被其他写者插入冲突事实。
        # 演示使用短事务。生产需要锁超时、重试、连接池和隔离级别评估。
        try:
            self.db.execute("BEGIN IMMEDIATE")
            yield
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def _audit(self, actor, action, kind, ident, *, before=None, after=None, request=None):
        self.db.execute(
            "INSERT INTO audit_events(actor, action, object_type, object_id, before_json, after_json, request_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                actor,
                action,
                kind,
                ident,
                json.dumps(before, ensure_ascii=False) if before is not None else None,
                json.dumps(after, ensure_ascii=False) if after is not None else None,
                request,
            ),
        )

    def add_facet(self, slug, name, *, max_values=1, search_inherit=False):
        if max_values < 1:
            raise DomainError("每个分面的上限至少为 1")
        try:
            cur = self.db.execute(
                "INSERT INTO facets(slug, name, max_values, search_inherit) VALUES (?, ?, ?, ?)",
                (slug, name, max_values, int(search_inherit)),
            )
            self.db.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError as exc:
            self.db.rollback()
            raise DomainError(f"分面标识重复: {slug}") from exc

    def _key(self, cid):
        row = self.db.execute("SELECT global_key FROM concepts WHERE id = ?", (cid,)).fetchone()
        if not row:
            raise DomainError(f"未知概念: {cid}")
        return row["global_key"]

    def _add_label(self, cid, text, language, kind, scope="global"):
        norm = normalize(text)
        if not norm:
            raise DomainError("标签不能为空")
        concept = self.db.execute("SELECT status FROM concepts WHERE id = ?", (cid,)).fetchone()
        if not concept:
            raise DomainError("未知概念")
        if concept["status"] not in {"draft", "active"}:
            raise DomainError("已停用概念只能保留历史名称，不能再添加新名称或别名")
        try:
            self.db.execute(
                "INSERT INTO labels(concept_id, text, normalized, language, kind, scope) VALUES (?, ?, ?, ?, ?, ?)",
                (cid, text.strip(), norm, language, kind, scope),
            )
        except sqlite3.IntegrityError as exc:
            raise DomainError(f"名称或别名不可用（{kind} / {scope}）: {text}") from exc

    def add_concept(
        self, key, facet, preferred, *, aliases=(), language="zh", status="active",
        owner="课程示例", actor="editor", scope="global"
    ):
        if status not in {"draft", "active"}:
            raise DomainError("新概念只能从 draft 或 active 开始")
        with self.tx(actor):
            facet_row = self.db.execute("SELECT id FROM facets WHERE slug = ?", (facet,)).fetchone()
            if not facet_row:
                raise DomainError(f"未定义的分面: {facet}")
            try:
                cur = self.db.execute(
                    "INSERT INTO concepts(global_key, status, owner) VALUES (?, ?, ?)",
                    (key, status, owner),
                )
            except sqlite3.IntegrityError as exc:
                raise DomainError(f"概念标识重复: {key}") from exc
            cid = cur.lastrowid
            self.db.execute(
                "INSERT INTO concept_facets(concept_id, facet_id) VALUES (?, ?)", (cid, facet_row[0])
            )
            self._add_label(cid, preferred, language, "preferred", scope)
            for alias in aliases:
                self._add_label(cid, alias, language, "alias", scope)
            self._audit(actor, "concept.create", "concept", cid, after={"key": key, "facet": facet})
            return cid

    def add_alias(self, cid, text, *, language="zh", actor="editor", scope="global"):
        with self.tx(actor):
            self._key(cid)
            self._add_label(cid, text, language, "alias", scope)
            self._audit(actor, "label.add_alias", "concept", cid, after={"alias": text})

    def disable_facet_member(self, cid, facet, *, actor="owner"):
        with self.tx(actor):
            facet_id = self.db.execute("SELECT id FROM facets WHERE slug = ?", (facet,)).fetchone()
            if not facet_id:
                raise DomainError("未知分面")
            cur = self.db.execute(
                "UPDATE concept_facets SET enabled = 0 WHERE concept_id = ? AND facet_id = ?",
                (cid, facet_id[0]),
            )
            if not cur.rowcount:
                raise DomainError("概念不属于该分面")
            self._audit(actor, "facet_member.disable", "concept", cid, after={"facet": facet})

    def ancestors(self, cid):
        """返回全部可达祖先；检测任何可达环（包括不包含起点的尾部环）。"""
        state = {}
        found = set()

        def visit(node):
            state[node] = 1  # 1 表示在当前递归路径上；2 表示已完整访问
            rows = self.db.execute(
                "SELECT target_id FROM relations WHERE source_id = ? AND kind = 'broader' ORDER BY target_id",
                (node,),
            ).fetchall()
            for row in rows:
                parent = row["target_id"]
                if state.get(parent) == 1:
                    raise DomainError("持久化数据中存在父关系环，需修复")
                if state.get(parent, 0) == 0:
                    visit(parent)
                found.add(parent)
            state[node] = 2

        visit(cid)
        return found

    def set_broader(self, child, parent, *, actor="editor", inherit=False):
        if inherit is not False:
            raise DomainError("继承由分面配置决定；请调用 allow_search_inheritance 显式开启")
        if child == parent:
            raise DomainError("概念不能以自身为上位")
        self._key(child)
        self._key(parent)
        with self.tx(actor):
            if parent in self.ancestors(child) or child in self.ancestors(parent):
                raise DomainError("会形成父关系环（含多跳）")
            shared = self.db.execute(
                "SELECT 1 FROM concept_facets a JOIN concept_facets b ON a.facet_id = b.facet_id "
                "JOIN concepts AS cc ON cc.id = a.concept_id AND cc.status = 'active' "
                "JOIN concepts AS pp ON pp.id = b.concept_id AND pp.status = 'active' "
                "WHERE a.concept_id = ? AND b.concept_id = ? AND a.enabled = 1 AND b.enabled = 1", (child, parent)
            ).fetchone()
            if not shared:
                raise DomainError("父子两端应为 active，且位于同一个启用分面")
            related_conflict = self.db.execute(
                "SELECT 1 FROM relations WHERE (source_id = ? AND target_id = ? OR source_id = ? AND target_id = ?) AND kind = 'related'",
                (child, parent, parent, child),
            ).fetchone()
            if related_conflict:
                raise DomainError("同一对概念不能同时声明为 related 与 broader")
            try:
                self.db.execute(
                    "INSERT INTO relations(source_id, target_id, kind) VALUES (?, ?, 'broader')", (child, parent)
                )
            except sqlite3.IntegrityError as exc:
                raise DomainError("父关系重复或无效") from exc
            self._audit(actor, "relation.broader.add", "concept", child, after={"parent": parent})

    def set_related(self, a, b, *, actor="editor"):
        if a == b:
            raise DomainError("概念不能与自己相关")
        self._key(a)
        self._key(b)
        with self.tx(actor):
            if b in self.ancestors(a) or a in self.ancestors(b):
                raise DomainError("相关关系不可与上下位链重叠")
            rows = [(a, b), (b, a)]
            for x, y in rows:
                exists = self.db.execute(
                    "SELECT 1 FROM relations WHERE source_id = ? AND target_id = ? AND kind = 'related'", (x, y)
                ).fetchone()
                if not exists:
                    self.db.execute("INSERT INTO relations(source_id, target_id, kind) VALUES (?, ?, 'related')", (x, y))
            self._audit(actor, "relation.related.set", "concept", a, after={"other": b})

    def allow_search_inheritance(self, facet, *, actor="owner"):
        with self.tx(actor):
            cur = self.db.execute("UPDATE facets SET search_inherit = 1 WHERE slug = ?", (facet,))
            if not cur.rowcount:
                raise DomainError("未知分面")
            self._audit(actor, "facet.inheritance.on", "facet", facet)

    def add_object(self, kind, title, parent=None):
        expected_parent = {"work": None, "expression": "work", "version": "expression", "file": "version"}
        if kind not in expected_parent:
            raise DomainError("未知对象类型")
        required = expected_parent[kind]
        if required is None and parent is not None:
            raise DomainError("work 是根作品，不能挂在一个父对象下")
        if required is not None and parent is None:
            raise DomainError(f"{kind} 必须有 {required} 父对象")
        parent_kind = None
        if parent is not None:
            parent_row = self.db.execute("SELECT kind FROM objects WHERE id = ?", (parent,)).fetchone()
            if not parent_row:
                raise DomainError("未知父对象")
            parent_kind = parent_row["kind"]
            if parent_kind != required:
                raise DomainError(f"{kind} 的父对象必须是 {required}，而不是 {parent_kind}")
        try:
            cur = self.db.execute(
                "INSERT INTO objects(kind, title, parent_id, parent_kind) VALUES (?, ?, ?, ?)",
                (kind, title, parent, parent_kind),
            )
            self.db.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError as exc:
            self.db.rollback()
            raise DomainError("对象父子类型不符合 work → expression → version → file 约束") from exc

    def assign(self, obj, facet, cid, *, actor="editor"):
        """给对象一个分面的概念标签。原型允许对四层对象赋可继承描述；真实业务按对象类型规定可赋分面。"""
        with self.tx(actor):
            obj_row = self.db.execute("SELECT kind FROM objects WHERE id = ?", (obj,)).fetchone()
            if not obj_row:
                raise DomainError("未知对象")
            facet_row = self.db.execute("SELECT id, max_values FROM facets WHERE slug = ?", (facet,)).fetchone()
            if not facet_row:
                raise DomainError("未知分面")
            ready = self.db.execute(
                "SELECT 1 FROM concept_facets cf JOIN concepts c ON c.id = cf.concept_id "
                "WHERE cf.concept_id = ? AND cf.facet_id = ? AND cf.enabled = 1 AND c.status = 'active'",
                (cid, facet_row[0]),
            ).fetchone()
            if not ready:
                raise DomainError("概念不在该分面、已禁用或不是 active")
            if self.db.execute(
                "SELECT 1 FROM object_concepts WHERE object_id = ? AND facet_id = ? AND concept_id = ?",
                (obj, facet_row[0], cid),
            ).fetchone():
                return False
            count = self.db.execute(
                "SELECT count(*) FROM object_concepts WHERE object_id = ? AND facet_id = ?",
                (obj, facet_row[0]),
            ).fetchone()[0]
            if count >= facet_row["max_values"]:
                raise DomainError("超过该分面的最大选择数")
            self.db.execute(
                "INSERT INTO object_concepts(object_id, facet_id, concept_id) VALUES (?, ?, ?)",
                (obj, facet_row[0], cid),
            )
            self._audit(actor, "object.assign", obj_row["kind"], obj, after={"facet": facet, "concept": cid})
            return True

    def suggest(self, query):
        """界面标签建议，模拟 TagStudio 的包含匹配。返回候选所属分面，非文件列表。"""
        q = normalize(query)
        return self.db.execute(
            "SELECT DISTINCT c.id, c.global_key, l.text, l.kind, f.name AS facet FROM labels l "
            "JOIN concepts c ON c.id = l.concept_id JOIN concept_facets cf ON cf.concept_id = c.id "
            "JOIN facets f ON f.id = cf.facet_id "
            "WHERE c.status = 'active' AND cf.enabled = 1 AND l.kind IN ('preferred', 'alias') "
            "AND instr(l.normalized, ?) > 0 ORDER BY c.global_key, l.kind DESC, l.text",
            (q,),
        ).fetchall()

    def _broader_closure(self, root, facet_id):
        found, pending = set(), [root]
        inherit = self.db.execute("SELECT search_inherit FROM facets WHERE id = ?", (facet_id,)).fetchone()[0]
        while pending:
            cid = pending.pop()
            if cid in found:
                continue
            found.add(cid)
            if not inherit:
                continue
            rows = self.db.execute(
                "SELECT r.source_id FROM relations r "
                "JOIN concept_facets a ON a.concept_id = r.source_id AND a.enabled = 1 "
                "JOIN concept_facets b ON b.concept_id = r.target_id AND b.facet_id = a.facet_id AND b.enabled = 1 "
                "JOIN concepts c ON c.id = r.source_id AND c.status = 'active' "
                "WHERE r.target_id = ? AND r.kind = 'broader' AND a.facet_id = ?",
                (cid, facet_id),
            ).fetchall()
            pending.extend(row[0] for row in rows)
        return found

    def search_objects(self, facet, query):
        """文件素材检索：整词名称或别名、按分面选择，只有 broader 且在开启继承与作用域内才展开。"""
        q = normalize(query)
        facet_row = self.db.execute("SELECT id FROM facets WHERE slug = ?", (facet,)).fetchone()
        if not facet_row:
            raise DomainError("未知分面")
        fid = facet_row[0]
        # 可直接匹配历史优选词/别名，再将已合并的源指向有效目标。
        seed_rows = self.db.execute(
            "SELECT DISTINCT l.concept_id, c.status FROM labels l JOIN concepts c ON c.id = l.concept_id "
            "WHERE c.status IN ('active', 'deprecated') AND l.kind IN ('preferred', 'alias') AND l.normalized = ?",
            (q,),
        ).fetchall()
        matched = set()
        for row in seed_rows:
            cid = row["concept_id"]
            if row["status"] == "active":
                # 活跃概念只能在所属分面和启用状态内发起检索。
                if not self.db.execute(
                    "SELECT 1 FROM concept_facets WHERE concept_id = ? AND facet_id = ? AND enabled = 1", (cid, fid)
                ).fetchone():
                    continue
            else:
                # 停用名称的重定向仅限旧概念曾有该分面归属且该分面开启继承。
                # 这是教学取舍：不继承的分面仍按显式名称匹配；目标不可用时会跳过。
                if not self.db.execute(
                    "SELECT 1 FROM concept_facets cf JOIN facets f ON f.id = cf.facet_id "
                    "WHERE cf.concept_id = ? AND cf.facet_id = ? AND f.search_inherit = 1", (cid, fid)
                ).fetchone():
                    continue
            replacement = self.db.execute(
                "SELECT target_id FROM relations WHERE source_id = ? AND kind = 'replaced_by'", (cid,)
            ).fetchone()
            if replacement:
                # 仅当旧概念在发起检索分面中可见且目标在同分面可用时重定向，避免跨面泄漏。
                cid = replacement[0]
                usable = self.db.execute(
                    "SELECT 1 FROM concepts c JOIN concept_facets cf ON cf.concept_id = c.id "
                    "AND cf.facet_id = ? AND cf.enabled = 1 WHERE c.id = ? AND c.status = 'active'", (fid, cid)
                ).fetchone()
                if not usable:
                    continue
            matched.update(self._broader_closure(cid, fid))
        if not matched:
            return []
        marks = ",".join("?" for _ in matched)
        rows = self.db.execute(
            f"SELECT DISTINCT o.title FROM object_concepts oc JOIN objects o ON o.id = oc.object_id "
            f"JOIN concepts c ON c.id = oc.concept_id AND c.status = 'active' "
            f"WHERE oc.facet_id = ? AND oc.concept_id IN ({marks}) ORDER BY o.title",
            (fid, *matched),
        ).fetchall()
        return [row["title"] for row in rows]

    def request_merge(self, request_id, source, target, *, reason, requester="editor"):
        if source == target:
            raise DomainError("不能合并到自身")
        self._key(source)
        self._key(target)
        if not reason.strip():
            raise DomainError("合并必须写明原因")
        with self.tx(requester):
            self.db.execute(
                "INSERT INTO change_requests(id, kind, source_id, target_id, reason, requester) VALUES (?, 'merge', ?, ?, ?, ?)",
                (request_id, source, target, reason, requester),
            )
            self._audit(requester, "change.request", "change_request", request_id, after={"source": source, "target": target})

    def approve_request(self, request_id, *, approver="owner"):
        with self.tx(approver):
            cur = self.db.execute(
                "UPDATE change_requests SET status = 'approved', approver = ? WHERE id = ? AND status = 'open'",
                (approver, request_id),
            )
            if cur.rowcount != 1:
                raise DomainError("请求不存在或已处理")
            self._audit(approver, "change.approve", "change_request", request_id)

    def merge(self, request_id, *, approver="owner"):
        """目标概念的合并：单事务迁移，重复调用是空操作。

        阶段字段是便于课后练习改为跨事务恢复的骨架；本函数中途失败会整体回滚。
        """
        row = self.db.execute("SELECT * FROM change_requests WHERE id = ?", (request_id,)).fetchone()
        if not row or row["kind"] != "merge" or row["status"] != "approved":
            raise DomainError("缺少已批准合并请求")
        source, target = row["source_id"], row["target_id"]
        with self.tx(approver):
            mr = self.db.execute("SELECT * FROM migrations WHERE request_id = ?", (request_id,)).fetchone()
            if mr is None:
                if self.db.execute("SELECT status FROM concepts WHERE id = ?", (target,)).fetchone()["status"] != "active":
                    raise DomainError("目标概念不是 active")
                if source in self.ancestors(target):
                    raise DomainError("合并会破坏继承顺序，先处理父边或另立目标")
                facets = self.db.execute(
                    "SELECT facet_id FROM concept_facets WHERE concept_id = ?", (source,)
                ).fetchall()
                for facet in facets:
                    ok = self.db.execute(
                        "SELECT 1 FROM concept_facets cf JOIN concepts c ON c.id = cf.concept_id "
                        "WHERE cf.concept_id = ? AND cf.facet_id = ? AND c.status = 'active'", (target, facet[0])
                    ).fetchone()
                    if not ok:
                        raise DomainError("合并目标不支持源概念的全部生效分面")
                originals = self.db.execute(
                    "SELECT text, normalized, language, kind, scope FROM labels "
                    "WHERE concept_id IN (?, ?) AND kind IN ('preferred', 'alias', 'hidden')",
                    (source, target),
                ).fetchall()
                self.db.execute(
                    "INSERT INTO migrations(request_id, source_id, target_id, stage, original_labels) VALUES (?, ?, ?, 'prepared', ?)",
                    (request_id, source, target, json.dumps([dict(r) for r in originals], ensure_ascii=False)),
                )
                mr = self.db.execute("SELECT * FROM migrations WHERE request_id = ?", (request_id,)).fetchone()
            if mr["stage"] == "completed":
                return False  # 已完成的请求是空操作，不重复增加迁移或审计。
            if mr["stage"] == "prepared":
                self._merge_names(source, target)
                self._merge_concept_facets(source, target)
                self.db.execute("UPDATE migrations SET stage = 'assigned' WHERE request_id = ?", (request_id,))
                self._audit(approver, "merge.assigned", "concept", source, after={"target": target}, request=request_id)
                mr = self.db.execute("SELECT * FROM migrations WHERE request_id = ?", (request_id,)).fetchone()
            if mr["stage"] == "assigned":
                self._merge_objects(source, target)
                self._merge_relations(source, target)
                self.db.execute("UPDATE migrations SET stage = 'moved' WHERE request_id = ?", (request_id,))
                self._audit(approver, "merge.moved", "concept", source, after={"target": target}, request=request_id)
                mr = self.db.execute("SELECT * FROM migrations WHERE request_id = ?", (request_id,)).fetchone()
            if mr["stage"] == "moved":
                self._verify_merge(source, target)
                self.db.execute("UPDATE migrations SET stage = 'verified' WHERE request_id = ?", (request_id,))
                mr = self.db.execute("SELECT * FROM migrations WHERE request_id = ?", (request_id,)).fetchone()
            if mr["stage"] == "verified":
                self.db.execute("UPDATE concepts SET status = 'deprecated' WHERE id = ?", (source,))
                self.db.execute(
                    "DELETE FROM relations WHERE kind = 'replaced_by' AND (source_id = ? OR source_id = ? OR target_id = ? OR target_id = ?)",
                    (source, target, source, target),
                )
                self.db.execute(
                    "INSERT INTO relations(source_id, target_id, kind) VALUES (?, ?, 'replaced_by')", (source, target)
                )
                self.db.execute("UPDATE migrations SET stage = 'completed' WHERE request_id = ?", (request_id,))
                self._audit(approver, "merge.completed", "concept", source, after={"target": target}, request=request_id)
            return True

    def _merge_names(self, source, target):
        # 别名若与其他现有概念冲突，不能自动抢占：中止迁移，待人工解决。
        target_names = {
            (row["scope"], row["normalized"]) for row in self.db.execute(
                "SELECT scope, normalized FROM labels WHERE concept_id = ? AND kind IN ('preferred', 'alias', 'hidden')", (target,)
            )
        }
        pending = []
        for row in self.db.execute(
            "SELECT * FROM labels WHERE concept_id = ? AND active_claim = 1", (source,)
        ).fetchall():
            key = (row["scope"], row["normalized"])
            if key in target_names:
                # 相同名称已在目标，可视为冗余；保留为目标现有名称并删源的一份。
                continue
            conflict = self.db.execute(
                "SELECT c.id FROM labels l JOIN concepts c ON c.id = l.concept_id "
                "WHERE l.scope = ? AND l.normalized = ? AND l.concept_id NOT IN (?, ?) "
                "AND l.kind IN ('preferred', 'alias', 'hidden') AND c.status IN ('draft', 'active')",
                (row["scope"], row["normalized"], source, target),
            ).fetchone()
            if conflict:
                raise DomainError(f"目标吸收别名与概念 {conflict['id']} 冲突，需人工处理: {row['text']}")
            pending.append(row)
            target_names.add(key)
        # 所有冲突预检通过后，先释放源名称认领，再写入目标；单事务回滚保护失败场景。
        self.db.execute(
            "UPDATE labels SET active_claim = 0 WHERE concept_id = ? AND kind IN ('preferred', 'alias', 'hidden')", (source,)
        )
        for row in pending:
            # 源的多语优选词不能直接令目标出现第二个同语优选词，先落为别名。
            kind = row["kind"]
            if kind == "preferred":
                kind = "alias"
            self.db.execute(
                "INSERT INTO labels(concept_id, text, normalized, language, kind, scope, active_claim) VALUES (?, ?, ?, ?, ?, ?, 1)",
                (target, row["text"], row["normalized"], row["language"], kind, row["scope"]),
            )

    def _merge_concept_facets(self, source, target):
        for row in self.db.execute("SELECT facet_id, enabled FROM concept_facets WHERE concept_id = ?", (source,)).fetchall():
            existing = self.db.execute(
                "SELECT enabled FROM concept_facets WHERE concept_id = ? AND facet_id = ?", (target, row["facet_id"])
            ).fetchone()
            if existing:
                if row["enabled"] and not existing["enabled"]:
                    self.db.execute("UPDATE concept_facets SET enabled = 1 WHERE concept_id = ? AND facet_id = ?", (target, row["facet_id"]))
            else:
                self.db.execute("INSERT INTO concept_facets(concept_id, facet_id, enabled) VALUES (?, ?, ?)", (target, row["facet_id"], row["enabled"]))
        # 保留停用概念的历史分面归属但禁用选择；用于解释旧名原属哪个分面。
        self.db.execute("UPDATE concept_facets SET enabled = 0 WHERE concept_id = ?", (source,))

    def _merge_objects(self, source, target):
        rows = self.db.execute("SELECT object_id, facet_id FROM object_concepts WHERE concept_id = ?", (source,)).fetchall()
        for row in rows:
            oid, fid = row["object_id"], row["facet_id"]
            # 目标可以有多个分面，但只能使用源分面中有效的目标范围。
            valid = self.db.execute(
                "SELECT 1 FROM concept_facets cf JOIN concepts c ON c.id = cf.concept_id "
                "WHERE cf.concept_id = ? AND cf.facet_id = ? AND cf.enabled = 1 AND c.status = 'active'", (target, fid)
            ).fetchone()
            if not valid:
                # 保留原关联，不丢数据；让整个事务回滚，提示人工先处理。
                raise DomainError(f"合并目标在分面 {fid} 不可用；保留原关联，迁移中止")
            self.db.execute("INSERT OR IGNORE INTO object_concepts(object_id, facet_id, concept_id) VALUES (?, ?, ?)", (oid, fid, target))
        # 在检查全部目标合法后，删除源关联。重复运行源无关联时为空操作。
        self.db.execute("DELETE FROM object_concepts WHERE concept_id = ?", (source,))
        self._check_object_cardinality(target)

    def _check_object_cardinality(self, target):
        rows = self.db.execute(
            "SELECT oc.object_id, oc.facet_id, f.max_values FROM object_concepts oc JOIN facets f ON f.id = oc.facet_id "
            "WHERE oc.concept_id = ?", (target,)
        ).fetchall()
        for row in rows:
            count = self.db.execute(
                "SELECT count(*) FROM object_concepts WHERE object_id = ? AND facet_id = ?", (row["object_id"], row["facet_id"])
            ).fetchone()[0]
            if count > row["max_values"]:
                raise DomainError("合并后同一分面超过最大选择数；请先人工选择要保留的值")

    def _merge_relations(self, source, target):
        # 只迁移可继承边；related 边不自动迁移，保留源作为历史解释。
        incoming = self.db.execute(
            "SELECT source_id FROM relations WHERE target_id = ? AND kind = 'broader' AND source_id NOT IN (?, ?)",
            (source, target, target),
        ).fetchall()
        outgoing = self.db.execute(
            "SELECT target_id FROM relations WHERE source_id = ? AND kind = 'broader' AND target_id NOT IN (?, ?)",
            (source, target, target),
        ).fetchall()
        for row in incoming:
            child = row["source_id"]
            if target == child or target in self.ancestors(child) or child in self.ancestors(target):
                raise DomainError("迁移子关系会形成环；保留源边，先人工解除冲突")
            if not self.db.execute(
                "SELECT 1 FROM concept_facets a JOIN concept_facets b ON a.facet_id = b.facet_id "
                "JOIN concepts c ON c.id = a.concept_id AND c.status = 'active' "
                "JOIN concepts t ON t.id = b.concept_id AND t.status = 'active' "
                "WHERE a.concept_id = ? AND b.concept_id = ? AND a.enabled = 1 AND b.enabled = 1", (child, target)
            ).fetchone():
                raise DomainError("迁移子关系会跨分面或对象非 active；保留源边，需人工决定")
        for row in outgoing:
            parent = row["target_id"]
            if parent == target or parent in self.ancestors(target) or target in self.ancestors(parent):
                raise DomainError("迁移父关系会形成环；保留源边，先人工解除冲突")
            if not self.db.execute(
                "SELECT 1 FROM concept_facets a JOIN concept_facets b ON a.facet_id = b.facet_id "
                "JOIN concepts c ON c.id = a.concept_id AND c.status = 'active' "
                "JOIN concepts p ON p.id = b.concept_id AND p.status = 'active' "
                "WHERE a.concept_id = ? AND b.concept_id = ? AND a.enabled = 1 AND b.enabled = 1", (target, parent)
            ).fetchone():
                raise DomainError("迁移父关系会跨分面或对象非 active；保留源边，需人工决定")
        for row in incoming:
            self.db.execute("INSERT OR IGNORE INTO relations(source_id, target_id, kind) VALUES (?, ?, 'broader')", (row["source_id"], target))
            self.db.execute("DELETE FROM relations WHERE source_id = ? AND target_id = ? AND kind = 'broader'", (row["source_id"], source))
        for row in outgoing:
            self.db.execute("INSERT OR IGNORE INTO relations(source_id, target_id, kind) VALUES (?, ?, 'broader')", (target, row["target_id"]))
            self.db.execute("DELETE FROM relations WHERE source_id = ? AND target_id = ? AND kind = 'broader'", (source, row["target_id"]))

    def _verify_merge(self, source, target):
        if self.db.execute("SELECT status FROM concepts WHERE id = ?", (target,)).fetchone()[0] != "active":
            raise DomainError("合并目标必须仍是 active")
        if self.db.execute("SELECT count(*) FROM object_concepts WHERE concept_id = ?", (source,)).fetchone()[0]:
            raise DomainError("源概念仍有对象关联，不能完成")
        if self.db.execute("SELECT count(*) FROM concept_facets WHERE concept_id = ? AND enabled = 1", (source,)).fetchone()[0]:
            raise DomainError("源概念仍有启用的分面成员关联")
        if self.db.execute("SELECT count(*) FROM relations WHERE (source_id = ? OR target_id = ?) AND kind = 'broader'", (source, source)).fetchone()[0]:
            raise DomainError("源概念仍有未处理的上下位边")
        self._check_object_cardinality(target)

    def publish(self, version, diff, *, actor="owner"):
        with self.tx(actor):
            cur = self.db.execute("INSERT INTO publications(version, diff, published_by) VALUES (?, ?, ?)", (version, diff, actor))
            pid = cur.lastrowid
            self._audit(actor, "publication.create", "publication", pid, after={"version": version})
            return pid

    def attach_approval(self, obj, target_kind, status, evidence, *, actor="reviewer"):
        if target_kind not in {"expression", "version", "file"} or status not in {"pending", "approved", "rejected"}:
            raise DomainError("审批对象或状态无效")
        if not evidence.strip():
            raise DomainError("审批必须有证据")
        with self.tx(actor):
            row = self.db.execute("SELECT kind FROM objects WHERE id = ?", (obj,)).fetchone()
            if not row or row["kind"] != target_kind:
                raise DomainError("审批作用对象类型不匹配")
            cur = self.db.execute(
                "INSERT INTO approvals(target_id, scope, status, evidence) VALUES (?, ?, ?, ?)",
                (obj, target_kind, status, evidence),
            )
            self._audit(actor, "approval.record", target_kind, obj, after={"status": status})
            return cur.lastrowid

    @staticmethod
    def _iso_date(value, field):
        if not isinstance(value, str):
            raise DomainError(f"{field} 须为 YYYY-MM-DD 字符串")
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise DomainError(f"{field} 不是有效的 ISO 日历日期: {value}") from exc
        if parsed.isoformat() != value:
            raise DomainError(f"{field} 须写作 YYYY-MM-DD: {value}")
        return parsed

    def attach_rights(self, obj, holder, usage, region, valid_until, evidence, *, actor="rights"):
        if not holder.strip() or not evidence.strip() or not usage.strip() or not region.strip():
            raise DomainError("权利记录需主体、用途、地域与证据")
        # 校验真实日历日期并规范为 YYYY-MM-DD，而不是只比较连字符位置。
        valid_until = self._iso_date(valid_until, "valid_until").isoformat()
        with self.tx(actor):
            if not self.db.execute("SELECT 1 FROM objects WHERE id = ?", (obj,)).fetchone():
                raise DomainError("未知对象")
            cur = self.db.execute(
                "INSERT INTO rights(target_id, holder, usage, region, valid_until, evidence) VALUES (?, ?, ?, ?, ?, ?)",
                (obj, holder, usage, region, valid_until, evidence),
            )
            self._audit(actor, "rights.attach", "rights", cur.lastrowid, after={"target": obj, "usage": usage})
            return cur.lastrowid

    def revoke_right(self, right_id, revoked_at, *, actor="rights"):
        revoked_day = self._iso_date(revoked_at, "revoked_at").isoformat()
        with self.tx(actor):
            row = self.db.execute("SELECT revoked_at FROM rights WHERE id = ?", (right_id,)).fetchone()
            if not row:
                raise DomainError("未知权利记录")
            if row["revoked_at"] is not None:
                raise DomainError("权利记录已经撤销")
            self.db.execute("UPDATE rights SET revoked_at = ? WHERE id = ?", (revoked_day, right_id))
            self._audit(actor, "rights.revoke", "rights", right_id, after={"revoked_at": revoked_day})

    def rights_decision(self, obj, usage, region, on_date):
        """仅评估作用到此具体对象的、有证据记录；未知或过期不等于允许。非法律意见。"""
        today = self._iso_date(on_date, "on_date").isoformat()
        rows = self.db.execute(
            "SELECT valid_until, revoked_at FROM rights WHERE target_id = ? AND usage = ? AND region = ?",
            (obj, usage, region),
        ).fetchall()
        if not rows:
            return "no_record"
        current = []
        for row in rows:
            # 即使绕过 API 写入损坏数据，也拒绝把无法解析的日期当有效许可。
            expires = self._iso_date(row["valid_until"], "valid_until 记录").isoformat()
            revoked = (
                self._iso_date(row["revoked_at"], "revoked_at 记录").isoformat()
                if row["revoked_at"] is not None
                else None
            )
            if revoked is None and expires >= today:
                current.append(row)
        return "allowed_by_record" if current else "expired_or_revoked"


def seed():
    c = Catalog()
    c.add_facet("theme", "内容主题", max_values=3, search_inherit=True)
    c.add_facet("channel", "使用渠道", max_values=2, search_inherit=False)
    channel = c.add_concept("ch-redbook", "channel", "小红书", aliases=["RED"], status="active")
    event = c.add_concept("theme-event", "theme", "城市活动", aliases=["城市事件"], status="active")
    run = c.add_concept("theme-night-run", "theme", "城市夜跑活动", aliases=["夜跑"], status="active")
    nature = c.add_concept("theme-nature", "theme", "自然风光", status="active")
    c.set_broader(run, event)
    return c, {"run": run, "event": event, "nature": nature, "channel": channel}


if __name__ == "__main__":
    catalog, roles = seed()
    work = catalog.add_object("work", "城市夜跑海报")
    catalog.assign(work, "theme", roles["run"])
    print("workspace facade ready", catalog.search_objects("theme", "城市活动"))
    catalog.close()
