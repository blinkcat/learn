-- 非生产教学原型，SQLite 3。演示核心护栏，不含鉴权、服务、完整快照加密等。
PRAGMA foreign_keys = ON;

CREATE TABLE facets (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  max_values INTEGER NOT NULL DEFAULT 1 CHECK (max_values >= 1),
  search_inherit INTEGER NOT NULL DEFAULT 0 CHECK (search_inherit IN (0, 1))
);

CREATE TABLE concepts (
  id INTEGER PRIMARY KEY,
  global_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'deprecated')),
  owner TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE labels (
  id INTEGER PRIMARY KEY,
  concept_id INTEGER NOT NULL REFERENCES concepts(id),
  text TEXT NOT NULL CHECK (length(trim(text)) > 0),
  normalized TEXT NOT NULL CHECK (length(trim(normalized)) > 0),
  language TEXT NOT NULL DEFAULT 'zh',
  kind TEXT NOT NULL CHECK (kind IN ('preferred', 'alias', 'hidden')),
  scope TEXT NOT NULL DEFAULT 'global',
  -- draft/active 概念的正式名或别名有效时值为 1；停用后保留历史文字但释放独占。
  active_claim INTEGER NOT NULL DEFAULT 1 CHECK (active_claim IN (0, 1))
);

-- 同作用域、有效的正式名与别名不得被第二概念认领。
-- 使用显式列而非带子查询的部分索引：SQLite 禁止后者。
CREATE UNIQUE INDEX one_active_name_claim
  ON labels(scope, normalized) WHERE active_claim = 1;

CREATE UNIQUE INDEX one_preferred_per_language
  ON labels(concept_id, language) WHERE kind = 'preferred' AND active_claim = 1;

-- 停用一个概念必须立刻释放其认领，历史名称仍保留在 labels 中但不再阻挡新名称使用。
CREATE TRIGGER release_claims_when_concept_deprecated
AFTER UPDATE OF status ON concepts
WHEN NEW.status = 'deprecated' AND OLD.status <> 'deprecated'
BEGIN
  UPDATE labels SET active_claim = 0 WHERE concept_id = NEW.id;
END;

-- 只允许给 draft/active 概念插入正式名称；防止已停用概念通过默认 active_claim 重新占名。
CREATE TRIGGER reject_label_for_deprecated_concept
BEFORE INSERT ON labels
WHEN (SELECT status FROM concepts WHERE id = NEW.concept_id) = 'deprecated'
BEGIN
  SELECT RAISE(ABORT, 'deprecated concept cannot receive labels');
END;

-- 防止直接 UPDATE 把 deprecated 概念的历史名称重新变成有效认领。
CREATE TRIGGER reject_claim_reactivation_for_deprecated_concept
BEFORE UPDATE OF concept_id, active_claim ON labels
WHEN NEW.active_claim = 1
  AND (SELECT status FROM concepts WHERE id = NEW.concept_id) = 'deprecated'
BEGIN
  SELECT RAISE(ABORT, 'deprecated concept cannot claim active name');
END;

CREATE TABLE concept_facets (
  concept_id INTEGER NOT NULL REFERENCES concepts(id),
  facet_id INTEGER NOT NULL REFERENCES facets(id),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
  PRIMARY KEY (concept_id, facet_id)
);

CREATE TABLE relations (
  source_id INTEGER NOT NULL REFERENCES concepts(id),
  target_id INTEGER NOT NULL REFERENCES concepts(id),
  kind TEXT NOT NULL CHECK (kind IN ('broader', 'related', 'replaced_by')),
  UNIQUE (source_id, target_id, kind),
  CHECK (source_id <> target_id)
);

CREATE TABLE objects (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('work', 'expression', 'version', 'file')),
  parent_id INTEGER,
  parent_kind TEXT,
  title TEXT NOT NULL,
  UNIQUE (id, kind),
  -- 复合外键保证 parent_id 指向的父对象确实是 parent_kind 类型；
  -- CHECK 再强制原型采用严格的四层链：work → expression → version → file。
  FOREIGN KEY (parent_id, parent_kind) REFERENCES objects(id, kind),
  CHECK (
    (kind = 'work' AND parent_id IS NULL AND parent_kind IS NULL) OR
    (kind = 'expression' AND parent_id IS NOT NULL AND parent_kind = 'work') OR
    (kind = 'version' AND parent_id IS NOT NULL AND parent_kind = 'expression') OR
    (kind = 'file' AND parent_id IS NOT NULL AND parent_kind = 'version')
  )
);

CREATE TABLE object_concepts (
  object_id INTEGER NOT NULL REFERENCES objects(id),
  facet_id INTEGER NOT NULL REFERENCES facets(id),
  concept_id INTEGER NOT NULL REFERENCES concepts(id),
  PRIMARY KEY (object_id, facet_id, concept_id),
  FOREIGN KEY (concept_id, facet_id) REFERENCES concept_facets(concept_id, facet_id)
);

CREATE TABLE approvals (
  id INTEGER PRIMARY KEY,
  target_id INTEGER NOT NULL REFERENCES objects(id),
  scope CHECK (scope IN ('expression', 'version', 'file')),
  status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
  evidence TEXT NOT NULL CHECK (length(trim(evidence)) > 0)
);

CREATE TABLE rights (
  id INTEGER PRIMARY KEY,
  target_id INTEGER NOT NULL REFERENCES objects(id),
  holder TEXT NOT NULL,
  usage TEXT NOT NULL,
  region TEXT NOT NULL,
  valid_until TEXT NOT NULL,
  revoked_at TEXT,
  evidence TEXT NOT NULL CHECK (length(trim(evidence)) > 0),
  CHECK (revoked_at IS NULL OR revoked_at <> '')
);

CREATE TABLE change_requests (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('merge')),
  source_id INTEGER NOT NULL REFERENCES concepts(id),
  target_id INTEGER NOT NULL REFERENCES concepts(id),
  reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
  requester TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'approved', 'rejected')),
  approver TEXT,
  CHECK (source_id <> target_id),
  CHECK (status = 'open' AND approver IS NULL OR status <> 'open' AND approver IS NOT NULL)
);

CREATE TABLE publications (
  id INTEGER PRIMARY KEY,
  version INTEGER NOT NULL UNIQUE,
  diff TEXT NOT NULL CHECK (length(trim(diff)) > 0),
  published_by TEXT NOT NULL
);

CREATE TABLE migrations (
  request_id INTEGER PRIMARY KEY REFERENCES change_requests(id),
  source_id INTEGER NOT NULL,
  target_id INTEGER NOT NULL,
  stage TEXT NOT NULL CHECK (stage IN ('prepared', 'assigned', 'moved', 'verified', 'completed')),
  original_labels TEXT NOT NULL,
  publication_id INTEGER REFERENCES publications(id)
);

CREATE TABLE audit_events (
  id INTEGER PRIMARY KEY,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  object_type TEXT NOT NULL,
  object_id INTEGER NOT NULL,
  before_json TEXT,
  after_json TEXT,
  request_id INTEGER REFERENCES change_requests(id)
);
