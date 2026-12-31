"""SQLite 访问层。

数据模型见 docs/software_engineering_class/02-设计文档.md 第 2 节：
    batch / action / action_batch / count_record
工艺配置见第 3 节：
    process_config（按 effective_from 取值，可追溯）

与旧版本的关系：
    * 旧的三张表 cells_details / match_details / experiments_details / cell_status
      已被上面的模型取代。它们若存在且为**空表**会在初始化时自动清理；
      若非空则直接报错，绝不静默丢数据。
    * 旧的 insert_data / select_parent_details / prepare_cell_data / get_source_data
      都是有 bug 的半成品（拼 SQL 拼错、占位符没换、查错表），已整体移除，
      对应能力由下面 Batch / Action 相关方法提供。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import sqlite3
import string
import threading
from contextlib import contextmanager
from pathlib import Path

import settings as _settings
import transfection

log = logging.getLogger(__name__)

SCHEMA_VERSION = 10

DDL = """
CREATE TABLE IF NOT EXISTS batch(
    batch_id   TEXT PRIMARY KEY,
    cell_line  TEXT NOT NULL,
    passage    INTEGER,
    status     TEXT NOT NULL DEFAULT 'ACTIVE',
    note       TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS action(
    action_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    type        TEXT NOT NULL,
    action_date TEXT NOT NULL,
    operator    TEXT DEFAULT '',
    note        TEXT DEFAULT '',
    params_json TEXT DEFAULT '{}',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS action_batch(
    action_id INTEGER NOT NULL,
    batch_id  TEXT NOT NULL,
    role      TEXT NOT NULL CHECK(role IN ('INPUT','OUTPUT')),
    PRIMARY KEY(action_id, batch_id, role)
);

CREATE TABLE IF NOT EXISTS count_record(
    count_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id         INTEGER NOT NULL,
    batch_id          TEXT,
    raw_counts_json   TEXT NOT NULL,
    avg_density       REAL NOT NULL,
    rd                REAL,
    cv                REAL,
    range_value       REAL,
    verdict           TEXT NOT NULL,
    check_details     TEXT DEFAULT '',
    c2                REAL,
    v2                REAL,
    v1                REAL,
    medium_volume     REAL,
    label_path        TEXT,
    label_fields_json TEXT DEFAULT '{}',
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS process_config(
    key            TEXT NOT NULL,
    value          TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    updated_by     TEXT DEFAULT '',
    updated_at     TEXT,
    PRIMARY KEY(key, effective_from)
);

-- 一次传代分出的多瓶：每个输出批次一行，保存它自己的配方与标签
CREATE TABLE IF NOT EXISTS passage_bottle(
    bottle_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id          INTEGER NOT NULL,
    batch_id           TEXT NOT NULL,
    condition          TEXT DEFAULT '',
    c2                 REAL,
    v2                 REAL,
    v1                 REAL,
    medium_volume      REAL,
    mix_type           TEXT DEFAULT '',
    additive           TEXT DEFAULT '',
    culture_type       TEXT DEFAULT '',
    label_path         TEXT,
    label_fields_json  TEXT DEFAULT '{}',
    note               TEXT DEFAULT '',
    created_at         TEXT NOT NULL
);

-- 生长实验：多瓶、多时间点的观测
CREATE TABLE IF NOT EXISTS growth_experiment(
    experiment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    cell_line     TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    planned_days  INTEGER,
    status        TEXT NOT NULL DEFAULT 'ACTIVE',
    note          TEXT DEFAULT '',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS growth_arm(
    arm_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id INTEGER NOT NULL,
    batch_id      TEXT NOT NULL,
    condition     TEXT NOT NULL DEFAULT '',
    note          TEXT DEFAULT '',
    created_at    TEXT NOT NULL,
    UNIQUE(experiment_id, batch_id)
);

CREATE TABLE IF NOT EXISTS growth_measurement(
    measurement_id INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id  INTEGER NOT NULL,
    arm_id         INTEGER NOT NULL,
    action_id      INTEGER NOT NULL,
    measured_at    TEXT NOT NULL,
    note           TEXT DEFAULT '',
    created_at     TEXT NOT NULL
);

-- 一次转染：TRANSFECT 动作 + 配方快照 + 来源/输出批次
CREATE TABLE IF NOT EXISTS transfection_run(
    run_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id       INTEGER NOT NULL,
    batch_id        TEXT NOT NULL,
    output_batch_id TEXT,
    vessel_label    TEXT DEFAULT '',
    performed_at    TEXT NOT NULL,
    operator        TEXT DEFAULT '',
    note            TEXT DEFAULT '',
    dna_lot         TEXT DEFAULT '',
    pei_lot         TEXT DEFAULT '',
    config_json     TEXT DEFAULT '{}',
    created_at      TEXT NOT NULL
);

-- 转染分组：一板多组时每组一行；单组也写一行，保证读取路径一致
CREATE TABLE IF NOT EXISTS transfection_group(
    group_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL,
    label       TEXT DEFAULT '',
    inputs_json TEXT NOT NULL,
    recipe_json TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- 转染后读数：每组可多次记录效率/存活率，可带多个重复孔
CREATE TABLE IF NOT EXISTS transfection_measurement(
    measurement_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id                 INTEGER NOT NULL,
    group_id               INTEGER NOT NULL,
    measured_at            TEXT NOT NULL,
    hours_after            REAL,
    efficiency_values_json TEXT DEFAULT '[]',
    viability_values_json  TEXT DEFAULT '[]',
    efficiency_avg         REAL,
    viability_avg          REAL,
    efficiency_rd          REAL,
    efficiency_cv          REAL,
    viability_rd           REAL,
    viability_cv           REAL,
    efficiency_verdict     TEXT DEFAULT '',
    viability_verdict      TEXT DEFAULT '',
    method                 TEXT DEFAULT '',
    note                   TEXT DEFAULT '',
    operator               TEXT DEFAULT '',
    created_at             TEXT NOT NULL
);

-- 转染实验方案：转染前可反复修改计数/稀释条件，执行后再转为转染记录
-- 项目：一次多组/多日期的实验计划（如 CHO 瞬转小试），组计划挂在项目下
CREATE TABLE IF NOT EXISTS project(
    project_id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    name                       TEXT NOT NULL,
    cell_line                  TEXT NOT NULL,
    operator                   TEXT DEFAULT '',
    note                       TEXT DEFAULT '',
    design_csv                 TEXT DEFAULT '',
    vessel_type                TEXT DEFAULT 'tube',
    vessel_label               TEXT DEFAULT '生物反应管',
    seeded_volume_ml           REAL DEFAULT 10.0,
    medium_volume_ml           REAL DEFAULT 0.0,
    vessels_per_condition      INTEGER DEFAULT 1,
    complex_volume_ml          REAL DEFAULT 0.5,
    complex_volume_mode        TEXT DEFAULT 'per_tube_final',
    dna_stock_a_ug_per_ul      REAL DEFAULT 1.0,
    dna_stock_b_ug_per_ul      REAL DEFAULT 1.0,
    pei_stock_mg_per_ml        REAL DEFAULT 1.0,
    plasmid_a_name             TEXT DEFAULT '质粒A',
    plasmid_a_target           TEXT DEFAULT '',
    plasmid_b_name             TEXT DEFAULT '质粒B',
    plasmid_b_target           TEXT DEFAULT '',
    dna_mass_ratio_a           REAL DEFAULT 1.0,
    dna_mass_ratio_b           REAL DEFAULT 1.0,
    feed_ratio                 REAL DEFAULT 0.1,
    harvest_days               REAL DEFAULT 7.0,
    density_tolerance          REAL DEFAULT 0.1,
    fixed_sop                  TEXT DEFAULT '',
    plasmids_json              TEXT DEFAULT '[]',
    created_at                 TEXT NOT NULL,
    updated_at                 TEXT NOT NULL
);

-- 项目分组：同一项目下不同日期/代次/培养基/摇床的独立实验组
CREATE TABLE IF NOT EXISTS project_group(
    group_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id       INTEGER NOT NULL,
    group_no         INTEGER NOT NULL,
    planned_date     TEXT,
    batch_prefix     TEXT DEFAULT '',
    batch_ids_json   TEXT DEFAULT '[]',
    cell_passage     TEXT DEFAULT '',
    media_lot        TEXT DEFAULT '',
    shaker           TEXT DEFAULT '',
    status           TEXT DEFAULT 'PLANNED',
    note             TEXT DEFAULT '',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    UNIQUE(project_id, group_no)
);

CREATE TABLE IF NOT EXISTS transfection_plan(
    plan_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    planned_at       TEXT NOT NULL,
    cell_line        TEXT DEFAULT '',
    operator         TEXT DEFAULT '',
    note             TEXT DEFAULT '',
    measured_density REAL,
    measured_at      TEXT,
    stock_volume_ml  REAL,
    project_id       INTEGER,
    group_id         INTEGER,
    vessel_type      TEXT DEFAULT 'plate',
    seeded_volume_ml REAL,
    settings_json    TEXT DEFAULT '{}',
    conditions_json  TEXT DEFAULT '[]',
    run_id           INTEGER,
    status           TEXT DEFAULT 'PLANNED',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

-- 转染过程追踪：每个条件一行，记录 D1/D3-5/收获的密度、活率、直径与表达量
CREATE TABLE IF NOT EXISTS transfection_process(
    process_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id          INTEGER NOT NULL,
    group_id         INTEGER,
    condition_id     TEXT NOT NULL,
    batch_id         TEXT DEFAULT '',
    d1_density       REAL,
    d1_viability     REAL,
    d1_diameter      REAL,
    d1_at            TEXT DEFAULT '',
    d35_density      REAL,
    d35_viability    REAL,
    d35_diameter     REAL,
    d35_at           TEXT DEFAULT '',
    harvest_density  REAL,
    harvest_viability REAL,
    harvest_diameter REAL,
    harvest_at       TEXT DEFAULT '',
    titer_mg_per_l   REAL,
    purity_percent   REAL,
    feed_volume_ml   REAL,
    note             TEXT DEFAULT '',
    updated_at       TEXT NOT NULL,
    UNIQUE(plan_id, condition_id)
);

-- 过程多次测量：同一样品同一天可多次取样，每次一行
CREATE TABLE IF NOT EXISTS transfection_process_measurement(
    measurement_id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id          INTEGER NOT NULL,
    group_id         INTEGER,
    condition_id     TEXT NOT NULL,
    batch_id         TEXT DEFAULT '',
    stage            TEXT NOT NULL CHECK(stage IN ('D1','D3-5','HARVEST')),
    measured_at      TEXT DEFAULT '',
    sample_no        INTEGER,
    density          REAL,
    viability        REAL,
    diameter         REAL,
    note             TEXT DEFAULT '',
    operator         TEXT DEFAULT '',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

-- 基础计数：先独立计数，保存后再搜索导入传代/生长/转染过程
CREATE TABLE IF NOT EXISTS basic_count(
    count_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id         TEXT DEFAULT '',
    cell_line        TEXT DEFAULT '',
    sample_name      TEXT DEFAULT '',
    measured_at      TEXT NOT NULL,
    raw_counts_json  TEXT NOT NULL,
    avg_density      REAL NOT NULL,
    rd               REAL,
    cv               REAL,
    range_value      REAL,
    verdict          TEXT NOT NULL,
    check_details    TEXT DEFAULT '',
    viability        REAL,
    diameter         REAL,
    operator         TEXT DEFAULT '',
    note             TEXT DEFAULT '',
    created_at       TEXT NOT NULL
);

-- 转染前密度调整：每个目标密度一份当前工作悬液状态，操作与复测写日志
CREATE TABLE IF NOT EXISTS density_work(
    work_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id          INTEGER NOT NULL,
    target_density   REAL NOT NULL,
    current_density  REAL NOT NULL,
    tolerance        REAL NOT NULL DEFAULT 0.1,
    status           TEXT NOT NULL DEFAULT 'NEEDS_ACTION',
    updated_at       TEXT NOT NULL,
    UNIQUE(plan_id, target_density)
);

CREATE TABLE IF NOT EXISTS density_adjustment_log(
    log_id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id                  INTEGER NOT NULL,
    target_density           REAL NOT NULL,
    from_density             REAL,
    action                   TEXT NOT NULL,
    stock_volume_ml          REAL,
    medium_volume_ml         REAL,
    supernatant_removed_ml   REAL,
    result_density           REAL,
    operator                 TEXT DEFAULT '',
    note                     TEXT DEFAULT '',
    created_at               TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_action_date ON action(action_date);
CREATE INDEX IF NOT EXISTS idx_action_batch_batch ON action_batch(batch_id);
CREATE INDEX IF NOT EXISTS idx_count_batch ON count_record(batch_id);
CREATE INDEX IF NOT EXISTS idx_passage_bottle_batch ON passage_bottle(batch_id);
CREATE INDEX IF NOT EXISTS idx_growth_arm_experiment ON growth_arm(experiment_id);
CREATE INDEX IF NOT EXISTS idx_growth_measurement_experiment ON growth_measurement(experiment_id);
CREATE INDEX IF NOT EXISTS idx_transfection_run_batch ON transfection_run(batch_id);
CREATE INDEX IF NOT EXISTS idx_transfection_run_output ON transfection_run(output_batch_id);
CREATE INDEX IF NOT EXISTS idx_transfection_group_run ON transfection_group(run_id);
CREATE INDEX IF NOT EXISTS idx_transfection_measurement_run ON transfection_measurement(run_id);
CREATE INDEX IF NOT EXISTS idx_transfection_measurement_group ON transfection_measurement(group_id);
CREATE INDEX IF NOT EXISTS idx_transfection_plan_date ON transfection_plan(planned_at);
CREATE INDEX IF NOT EXISTS idx_project_group_project ON project_group(project_id);
CREATE INDEX IF NOT EXISTS idx_transfection_process_plan ON transfection_process(plan_id);
CREATE INDEX IF NOT EXISTS idx_transfection_process_measurement_plan
    ON transfection_process_measurement(plan_id, condition_id, stage);
CREATE INDEX IF NOT EXISTS idx_basic_count_measured ON basic_count(measured_at);
CREATE INDEX IF NOT EXISTS idx_density_work_plan ON density_work(plan_id);
CREATE INDEX IF NOT EXISTS idx_density_adjustment_log_plan
    ON density_adjustment_log(plan_id, target_density);
"""

LEGACY_TABLES = ("cells_details", "match_details", "experiments_details", "cell_status")

# 初始工艺配置。这些是**示例值**，用来让程序第一次能跑起来，
# 必须由实验室按自己的工艺在 /settings 页面改写。
DEFAULT_PROCESS_CONFIG = {
    "seeding.c2.default": "1.0",
    "qc.rd.normal": "0.15",
    "qc.rd.warn": "0.25",
    "qc.cv.normal": "0.15",
    "qc.cv.warn": "0.25",
    "qc.ci.halfwidth": "0.15",
    "batch.id_template": "{type}{cell_line}-P{passage}-{date}-{seq:02d}",
    "batch.default_type": "",
    **transfection.TRANSFECTION_CONFIG_DEFAULTS,
}

ACTION_TYPES = ("SPLIT", "MERGE", "TRANSFER", "TRANSFECT", "FREEZE", "THAW", "COUNT", "MEDIA_CHANGE", "QC")

# 批次状态。注意区分「已用尽」（正常传代后丢弃）与「已遗弃」「污染」「死亡」，
# 它们在排查事故时的含义完全不同，不要混成一个 DEAD。
BATCH_STATUSES = ("ACTIVE", "CONSUMED", "DISCARDED", "CONTAMINATED", "DEAD", "FROZEN")
GROWTH_STATUSES = ("ACTIVE", "COMPLETED", "ABORTED")

# 批次编号模板可用的占位符。只允许这一组，避免用户塞进奇奇怪怪的表达式。
BATCH_ID_FIELDS = (
    "type",       # 培养类型，如 SUSP / ADH
    "cell_line",  # 细胞系
    "passage",    # 代次
    "date",       # 20261206
    "yy",         # 26
    "mm",         # 12
    "dd",         # 06
    "seq",        # 当日流水号
    "operator",   # 操作人
)

# 允许的格式说明，例如 {seq:02d}、{passage:>3d}
_BATCH_ID_SPEC = re.compile(r"^[<>=^]?0?[0-9]*[dD]?$")


def validate_batch_template(template: str) -> list[str]:
    """校验模板，返回其中用到的占位符列表；不合法时抛 ValueError。"""
    template = str(template or "")
    if not template.strip():
        raise ValueError("批次编号模板不能为空")

    fields: list[str] = []
    for _literal, field, spec, conversion in string.Formatter().parse(template):
        if field is None:
            continue
        if conversion:
            raise ValueError("模板不支持 !r / !s 这类转换")
        if "." in field or "[" in field:
            raise ValueError("模板不支持属性访问或下标，只能直接用占位符名")
        if field not in BATCH_ID_FIELDS:
            raise ValueError(
                f"未知占位符 {{{field}}}；可用："
                + "、".join("{" + name + "}" for name in BATCH_ID_FIELDS)
            )
        if spec and not _BATCH_ID_SPEC.match(spec):
            raise ValueError(f"不支持的格式 {{{field}:{spec}}}，一般只用 {{seq:02d}} 这种补零即可")
        if field not in fields:
            fields.append(field)

    if not fields:
        raise ValueError("模板里至少要有一个占位符，否则批次号永远不变")
    return fields


def render_batch_template(template: str, values: dict) -> str:
    """按模板渲染；先校验再格式化，把报错变成能看懂的提示。"""
    validate_batch_template(template)
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError) as exc:
        raise ValueError(f"批次编号模板无法渲染：{exc}") from exc


BATCH_STATUS_LABELS = {
    "ACTIVE": "活跃",
    "CONSUMED": "已用尽",
    "DISCARDED": "已遗弃",
    "CONTAMINATED": "污染",
    "DEAD": "死亡",
    "FROZEN": "已冻存",
}


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _to_date(value) -> dt.date:
    if value is None:
        return dt.date.today()
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value))


def _row_to_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


class Database:
    """一个 sqlite 文件的访问封装。每次操作独立连接，写操作加进程内锁。"""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _settings.get_settings().db_path
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.init_schema()
            self._cleanup_legacy()
            self.seed_defaults()
        except sqlite3.OperationalError as exc:
            message = str(exc).lower()
            if "readonly" in message or "read-only" in message:
                raise RuntimeError(
                    f"数据库不可写：{self.path}。\n"
                    "请检查该文件的权限 / ACL；如果刚升级到新表结构，"
                    "需要由拥有该文件的账户先启动一次服务，完成建表与旧表清理。"
                ) from exc
            raise

    # ---------- 连接 ----------

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def tx(self):
        """写事务：正常提交，异常回滚，退出关闭。"""
        with self._lock:
            conn = self.connect()
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()

    @contextmanager
    def read(self):
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    # ---------- 初始化 ----------

    def init_schema(self) -> None:
        with self.tx() as conn:
            conn.executescript(DDL)
            self._ensure_columns(
                conn,
                "transfection_plan",
                {
                    "project_id": "INTEGER",
                    "group_id": "INTEGER",
                    "vessel_type": "TEXT DEFAULT 'plate'",
                    "seeded_volume_ml": "REAL",
                },
            )
            self._ensure_columns(
                conn, "project", {"plasmids_json": "TEXT DEFAULT '[]'"}
            )
            self._ensure_columns(
                conn, "project", {"density_tolerance": "REAL DEFAULT 0.1"}
            )
            self._backfill_project_plasmids(conn)
            # 这两个索引依赖上面补的列；不能放进 DDL，否则旧库会在补列前失败。
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_transfection_plan_project "
                "ON transfection_plan(project_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_transfection_plan_group "
                "ON transfection_plan(group_id)"
            )
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"数据库版本 {version} 高于本程序支持的 {SCHEMA_VERSION}，请升级程序"
                )
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @staticmethod
    def _backfill_project_plasmids(conn) -> None:
        rows = conn.execute(
            "SELECT project_id, plasmid_a_name, plasmid_a_target,"
            " dna_stock_a_ug_per_ul, dna_mass_ratio_a,"
            " plasmid_b_name, plasmid_b_target,"
            " dna_stock_b_ug_per_ul, dna_mass_ratio_b"
            " FROM project"
            " WHERE COALESCE(plasmids_json, '') IN ('', '[]')"
        ).fetchall()
        for row in rows:
            plasmids = []
            for prefix in ("a", "b"):
                name = str(row[f"plasmid_{prefix}_name"] or "").strip()
                if not name:
                    continue
                plasmids.append(
                    {
                        "name": name,
                        "target": str(row[f"plasmid_{prefix}_target"] or "").strip(),
                        "dna_stock_ug_per_ul": float(
                            row[f"dna_stock_{prefix}_ug_per_ul"] or 1.0
                        ),
                        "mass_ratio": float(
                            row[f"dna_mass_ratio_{prefix}"] or 1.0
                        ),
                    }
                )
            if plasmids:
                conn.execute(
                    "UPDATE project SET plasmids_json = ? WHERE project_id = ?",
                    (json.dumps(plasmids, ensure_ascii=False), int(row["project_id"])),
                )

    @staticmethod
    def _ensure_columns(conn, table: str, columns: dict[str, str]) -> None:
        """为旧库补齐新增列；新库由 DDL 直接带列。"""
        existing = {
            row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for name, definition in columns.items():
            if name not in existing:
                conn.execute(
                    f'ALTER TABLE "{table}" ADD COLUMN "{name}" {definition}'
                )

    def _cleanup_legacy(self) -> None:
        """旧表为空则删除，非空则拒绝继续，避免误删真实数据。"""
        with self.tx() as conn:
            for table in LEGACY_TABLES:
                row = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone()
                if row is None:
                    continue
                count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                if count:
                    raise RuntimeError(
                        f"检测到旧表 {table} 中有 {count} 行数据，已停止自动迁移，"
                        "请先备份并手动迁移到 batch / action 模型"
                    )
                conn.execute(f'DROP TABLE "{table}"')
                log.info("已清理空的旧表：%s", table)

    def seed_defaults(self) -> None:
        """只在某个配置键完全不存在时写入初始值，不覆盖用户已改过的值。"""
        with self.tx() as conn:
            for key, value in DEFAULT_PROCESS_CONFIG.items():
                exists = conn.execute(
                    "SELECT 1 FROM process_config WHERE key = ? LIMIT 1", (key,)
                ).fetchone()
                if exists is None:
                    conn.execute(
                        "INSERT INTO process_config(key, value, effective_from, updated_by, updated_at) "
                        "VALUES (?, ?, '1970-01-01', 'system', ?)",
                        (key, value, _now()),
                    )

    # ---------- 工艺配置 ----------

    def get_process_config(self, key: str, on_date=None) -> str | None:
        day = _to_date(on_date).isoformat()
        with self.read() as conn:
            row = conn.execute(
                "SELECT value FROM process_config "
                "WHERE key = ? AND effective_from <= ? "
                "ORDER BY effective_from DESC LIMIT 1",
                (key, day),
            ).fetchone()
        return row["value"] if row else None

    def get_process_configs(self, prefix: str | None = None, on_date=None) -> dict[str, str]:
        """取某一天生效的全部配置（每个 key 取 effective_from 最新的一条）。"""
        day = _to_date(on_date).isoformat()
        sql = (
            "SELECT pc.key, pc.value FROM process_config pc "
            "WHERE pc.effective_from <= ? "
            "  AND pc.effective_from = ("
            "      SELECT MAX(p2.effective_from) FROM process_config p2 "
            "      WHERE p2.key = pc.key AND p2.effective_from <= ?)"
        )
        params: list = [day, day]
        if prefix:
            sql += " AND pc.key LIKE ?"
            params.append(f"{prefix}%")
        with self.read() as conn:
            rows = conn.execute(sql + " ORDER BY pc.key", params).fetchall()
        return {row["key"]: row["value"] for row in rows}

    def get_process_config_history(self, key: str, limit: int = 20) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT key, value, effective_from, updated_by, updated_at "
                "FROM process_config WHERE key = ? "
                "ORDER BY effective_from DESC LIMIT ?",
                (key, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_recent_config_changes(self, limit: int = 20) -> list[dict]:
        """最近的人工变更（排除初始化写入的 system 记录）。"""
        with self.read() as conn:
            rows = conn.execute(
                "SELECT key, value, effective_from, updated_by, updated_at "
                "FROM process_config WHERE updated_by != 'system' "
                "ORDER BY updated_at DESC, value DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_process_config(
        self, key: str, value, effective_from=None, updated_by: str = ""
    ) -> None:
        day = _to_date(effective_from).isoformat()
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO process_config(key, value, effective_from, updated_by, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(key, effective_from) DO UPDATE SET "
                "  value = excluded.value, "
                "  updated_by = excluded.updated_by, "
                "  updated_at = excluded.updated_at",
                (key, str(value), day, updated_by, _now()),
            )

    def set_process_configs(self, items: dict, effective_from=None, updated_by: str = "") -> None:
        day = _to_date(effective_from).isoformat()
        with self.tx() as conn:
            for key, value in items.items():
                conn.execute(
                    "INSERT INTO process_config(key, value, effective_from, updated_by, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(key, effective_from) DO UPDATE SET "
                    "  value = excluded.value, "
                    "  updated_by = excluded.updated_by, "
                    "  updated_at = excluded.updated_at",
                    (key, str(value), day, updated_by, _now()),
                )

    # ---------- 批次 ----------

    def batch_exists(self, batch_id: str) -> bool:
        with self.read() as conn:
            row = conn.execute(
                "SELECT 1 FROM batch WHERE batch_id = ? LIMIT 1", (batch_id,)
            ).fetchone()
        return row is not None

    def get_batch(self, batch_id: str) -> dict | None:
        with self.read() as conn:
            row = conn.execute("SELECT * FROM batch WHERE batch_id = ?", (batch_id,)).fetchone()
        return _row_to_dict(row)

    def list_batches(self, status: str | None = None, limit: int = 200) -> list[dict]:
        sql = (
            "SELECT b.batch_id, b.cell_line, b.passage, b.status, b.note, b.created_at, "
            "  (SELECT ab_in.batch_id FROM action_batch ab_out "
            "     JOIN action_batch ab_in ON ab_in.action_id = ab_out.action_id "
            "    WHERE ab_out.batch_id = b.batch_id AND ab_out.role = 'OUTPUT' "
            "      AND ab_in.role = 'INPUT' LIMIT 1) AS parent_batch_id "
            "FROM batch b"
        )
        params: list = []
        if status:
            sql += " WHERE b.status = ?"
            params.append(status)
        sql += " ORDER BY b.created_at DESC, b.batch_id DESC LIMIT ?"
        params.append(int(limit))
        with self.read() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_batch_template(self, operator: str = "", on_date=None) -> str:
        """取批次编号模板：优先用该操作人自己的，否则用全局的。

        这样多人共用一个服务端时，每个人可以有各自的编号习惯。
        """
        day = _to_date(on_date)
        operator = str(operator or "").strip()
        if operator:
            per_person = self.get_process_config(f"batch.id_template.{operator}", day)
            if per_person:
                return per_person
        return (
            self.get_process_config("batch.id_template", day)
            or DEFAULT_PROCESS_CONFIG["batch.id_template"]
        )

    def render_batch_id(
        self,
        template: str,
        *,
        cell_line: str,
        passage: int,
        on_date=None,
        seq: int = 1,
        culture_type: str = "",
        operator: str = "",
    ) -> str:
        """按模板渲染一个批次号（只渲染，不查重）。"""
        day = _to_date(on_date)
        slug = "".join(ch for ch in str(cell_line).strip() if ch.isalnum() or ch in "-_") or "CELL"
        values = {
            "type": culture_type,
            "cell_line": slug,
            "passage": passage,
            "date": day.strftime("%Y%m%d"),
            "yy": day.strftime("%y"),
            "mm": day.strftime("%m"),
            "dd": day.strftime("%d"),
            "seq": seq,
            "operator": operator,
        }
        return render_batch_template(template, values)

    def generate_batch_id(
        self,
        cell_line: str,
        passage: int,
        on_date=None,
        template: str | None = None,
        culture_type: str = "",
        operator: str = "",
        reserved: set[str] | None = None,
    ) -> str:
        """按模板生成唯一批次号，冲突时 seq 递增。"""
        day = _to_date(on_date)
        template = template or self.get_batch_template(operator, day)
        fields = validate_batch_template(template)
        if reserved is None:
            reserved = set()

        if "seq" not in fields:
            # 没有序号就一定重复，早点说清楚，别让用户等到第二次传代才炸
            candidate = self.render_batch_id(
                template,
                cell_line=cell_line,
                passage=passage,
                on_date=day,
                culture_type=culture_type,
                operator=operator,
            )
            if self.batch_exists(candidate) or candidate in reserved:
                raise ValueError(
                    f"模板 {template} 不含 {{seq}}，同一组合只能生成一个编号，"
                    "而它已被占用；请在模板里加上 {seq:02d}"
                )
            return candidate

        for seq in range(1, 1000):
            candidate = self.render_batch_id(
                template,
                cell_line=cell_line,
                passage=passage,
                on_date=day,
                seq=seq,
                culture_type=culture_type,
                operator=operator,
            )
            if not self.batch_exists(candidate) and candidate not in reserved:
                return candidate
        raise ValueError(f"批次号生成失败：模板 {template} 已用尽 seq 1..999")

    def create_batch(
        self,
        batch_id: str,
        cell_line: str,
        passage: int | None = None,
        status: str = "ACTIVE",
        note: str = "",
        created_at: str | None = None,
    ) -> None:
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO batch(batch_id, cell_line, passage, status, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (batch_id, cell_line, passage, status, note, created_at or _now()),
            )

    # ---------- 动作 ----------

    def create_action(
        self,
        action_type: str,
        action_date=None,
        operator: str = "",
        note: str = "",
        params: dict | None = None,
        inputs=(),
        outputs=(),
    ) -> int:
        if action_type not in ACTION_TYPES:
            raise ValueError(f"未知动作类型 {action_type}，可选：{', '.join(ACTION_TYPES)}")
        day = _to_date(action_date).isoformat()
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO action(type, action_date, operator, note, params_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    action_type,
                    day,
                    operator,
                    note,
                    json.dumps(params or {}, ensure_ascii=False),
                    _now(),
                ),
            )
            action_id = cursor.lastrowid
            for role, batch_ids in (("INPUT", inputs), ("OUTPUT", outputs)):
                for batch_id in batch_ids:
                    conn.execute(
                        "INSERT OR IGNORE INTO action_batch(action_id, batch_id, role) "
                        "VALUES (?, ?, ?)",
                        (action_id, batch_id, role),
                    )
        return action_id

    def list_actions(self, batch_id: str | None = None, limit: int = 100) -> list[dict]:
        sql = (
            "SELECT a.action_id, a.type, a.action_date, a.operator, a.note, a.params_json, "
            "       a.created_at "
            "FROM action a"
        )
        params: list = []
        if batch_id:
            sql += (
                " WHERE a.action_id IN ("
                "   SELECT action_id FROM action_batch WHERE batch_id = ?)"
            )
            params.append(batch_id)
        sql += " ORDER BY a.action_id DESC LIMIT ?"
        params.append(int(limit))
        with self.read() as conn:
            rows = conn.execute(sql, params).fetchall()
            actions = []
            for row in rows:
                item = dict(row)
                links = conn.execute(
                    "SELECT batch_id, role FROM action_batch WHERE action_id = ?",
                    (item["action_id"],),
                ).fetchall()
                item["inputs"] = [r["batch_id"] for r in links if r["role"] == "INPUT"]
                item["outputs"] = [r["batch_id"] for r in links if r["role"] == "OUTPUT"]
                item["params"] = json.loads(item.pop("params_json") or "{}")
                actions.append(item)
        return actions

    def get_lineage(self, batch_id: str, max_depth: int = 50) -> list[dict]:
        """沿 INPUT 边向上追溯祖先，返回 [父, 祖父, ...]。"""
        lineage: list[dict] = []
        current = batch_id
        seen = {batch_id}
        for _ in range(max_depth):
            with self.read() as conn:
                row = conn.execute(
                    "SELECT ab_in.batch_id FROM action_batch ab_out "
                    "  JOIN action_batch ab_in ON ab_in.action_id = ab_out.action_id "
                    " WHERE ab_out.batch_id = ? AND ab_out.role = 'OUTPUT' "
                    "   AND ab_in.role = 'INPUT' LIMIT 1",
                    (current,),
                ).fetchone()
            if row is None:
                break
            parent = row["batch_id"]
            if parent in seen:
                break
            seen.add(parent)
            lineage.append(self.get_batch(parent) or {"batch_id": parent})
            current = parent
        return lineage

    def get_passage_records_for_batch(self, batch_id: str) -> list[dict]:
        """查"产生该批次的那次传代"的完整记录（含当时的 C2/V1/标签）。

        count_record.batch_id 记的是来源批次，所以这里要通过 action_batch 的
        OUTPUT 边来关联，而不是直接匹配 batch_id。
        """
        with self.read() as conn:
            rows = conn.execute(
                "SELECT cr.* FROM count_record cr "
                "  JOIN action_batch ab ON ab.action_id = cr.action_id "
                " WHERE ab.batch_id = ? AND ab.role = 'OUTPUT' "
                " ORDER BY cr.count_id DESC",
                (batch_id,),
            ).fetchall()
            records = []
            for row in rows:
                item = dict(row)
                item["raw_counts"] = json.loads(item.pop("raw_counts_json") or "[]")
                item["label_fields"] = json.loads(item.pop("label_fields_json") or "{}")
                bottle_row = conn.execute(
                    "SELECT * FROM passage_bottle "
                    "WHERE action_id = ? AND batch_id = ? "
                    "ORDER BY bottle_id DESC LIMIT 1",
                    (item.get("action_id"), batch_id),
                ).fetchone()
                if bottle_row:
                    bottle = dict(bottle_row)
                    bottle["label_fields"] = json.loads(
                        bottle.pop("label_fields_json") or "{}"
                    )
                    item["bottle"] = bottle
                    for key in ("c2", "v2", "v1", "medium_volume", "label_path"):
                        if item.get(key) is None:
                            item[key] = bottle.get(key)
                    item["mix_type"] = bottle.get("mix_type") or ""
                    item["additive"] = bottle.get("additive") or ""
                    item["culture_type"] = bottle.get("culture_type") or ""
                    item["condition"] = bottle.get("condition") or ""
                    if not item.get("label_fields"):
                        item["label_fields"] = bottle.get("label_fields") or {}
                records.append(item)
        return records

    # ---------- 批次状态 ----------

    def update_batch_status(self, batch_id: str, status: str, note: str | None = None) -> bool:
        """改批次状态；批次不存在返回 False。"""
        status = str(status).upper()
        if status not in BATCH_STATUSES:
            raise ValueError(
                f"未知批次状态 {status}，可选：{', '.join(BATCH_STATUSES)}"
            )
        with self.tx() as conn:
            cursor = conn.execute(
                "UPDATE batch SET status = ? WHERE batch_id = ?", (status, batch_id)
            )
            if cursor.rowcount == 0:
                return False
            if note is not None:
                conn.execute("UPDATE batch SET note = ? WHERE batch_id = ?", (note, batch_id))
        return True

    # ---------- 谱系树 ----------

    def _parents_of(self, batch_id: str) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT ai.batch_id AS batch_id, a.action_id, a.type, a.action_date "
                "FROM action_batch ao "
                "  JOIN action a ON a.action_id = ao.action_id "
                "  JOIN action_batch ai ON ai.action_id = ao.action_id AND ai.role = 'INPUT' "
                "WHERE ao.batch_id = ? AND ao.role = 'OUTPUT'",
                (batch_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def _children_of(self, batch_id: str) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT ao.batch_id AS batch_id, a.action_id, a.type, a.action_date "
                "FROM action_batch ai "
                "  JOIN action a ON a.action_id = ai.action_id "
                "  JOIN action_batch ao ON ao.action_id = ai.action_id AND ao.role = 'OUTPUT' "
                "WHERE ai.batch_id = ? AND ai.role = 'INPUT'",
                (batch_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_tree(self, batch_id: str, max_depth: int = 10) -> dict:
        """以某个批次为中心，向上追祖先、向下追后代，返回节点与边。

        不做预存树结构：每次都从 action_batch 现算，加新操作类型不用改这里。
        """
        nodes: dict[str, dict] = {}
        edges: list[dict] = []
        seen_edges: set[tuple] = set()

        def add_node(bid: str) -> None:
            if bid in nodes:
                return
            nodes[bid] = self.get_batch(bid) or {"batch_id": bid}

        def add_edge(parent: str, child: str, info: dict) -> None:
            key = (info["action_id"], parent, child)
            if key in seen_edges:
                return
            seen_edges.add(key)
            edges.append(
                {
                    "from": parent,
                    "to": child,
                    "action_id": info["action_id"],
                    "type": info["type"],
                    "date": info["action_date"],
                }
            )

        add_node(batch_id)

        # 向上
        frontier = [batch_id]
        for _ in range(max_depth):
            nxt: list[str] = []
            for bid in frontier:
                for parent in self._parents_of(bid):
                    add_node(parent["batch_id"])
                    add_edge(parent["batch_id"], bid, parent)
                    nxt.append(parent["batch_id"])
            frontier = nxt
            if not frontier:
                break

        # 向下
        frontier = [batch_id]
        for _ in range(max_depth):
            nxt = []
            for bid in frontier:
                for child in self._children_of(bid):
                    add_node(child["batch_id"])
                    add_edge(bid, child["batch_id"], child)
                    nxt.append(child["batch_id"])
            frontier = nxt
            if not frontier:
                break

        return {
            "root": batch_id,
            "nodes": sorted(nodes.values(), key=lambda n: (n.get("created_at") or "", n["batch_id"])),
            "edges": edges,
            "status_labels": BATCH_STATUS_LABELS,
        }

    # ---------- 传代记录（一个业务动作，落在一次事务里） ----------

    def record_passage(
        self,
        *,
        batch_id: str,
        cell_line: str,
        passage: int,
        on_date=None,
        operator: str = "",
        note: str = "",
        parent_batch_id: str | None = None,
        close_parent: bool = False,
        counts,
        metrics: dict,
        verdict: str,
        details: str = "",
        c2: float | None = None,
        v2: float | None = None,
        v1: float | None = None,
        medium: float | None = None,
        label_path: str | None = None,
        label_fields: dict | None = None,
        params: dict | None = None,
    ) -> int:
        """记录一次 SPLIT：新批次 + 动作 + 计数记录，同一事务。"""
        day = _to_date(on_date).isoformat()
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO batch(batch_id, cell_line, passage, status, note, created_at) "
                "VALUES (?, ?, ?, 'ACTIVE', ?, ?)",
                (batch_id, cell_line, passage, note, _now()),
            )
            cursor = conn.execute(
                "INSERT INTO action(type, action_date, operator, note, params_json, created_at) "
                "VALUES ('SPLIT', ?, ?, ?, ?, ?)",
                (
                    day,
                    operator,
                    note,
                    json.dumps(params or {}, ensure_ascii=False),
                    _now(),
                ),
            )
            action_id = cursor.lastrowid
            if parent_batch_id:
                conn.execute(
                    "INSERT OR IGNORE INTO action_batch(action_id, batch_id, role) "
                    "VALUES (?, ?, 'INPUT')",
                    (action_id, parent_batch_id),
                )
            conn.execute(
                "INSERT OR IGNORE INTO action_batch(action_id, batch_id, role) "
                "VALUES (?, ?, 'OUTPUT')",
                (action_id, batch_id),
            )
            if close_parent and parent_batch_id:
                # 正常传代后原瓶通常被丢弃：标为「已用尽」而不是「死亡」
                conn.execute(
                    "UPDATE batch SET status = 'CONSUMED' WHERE batch_id = ?",
                    (parent_batch_id,),
                )
            conn.execute(
                "INSERT INTO count_record("
                " action_id, batch_id, raw_counts_json, avg_density, rd, cv, range_value,"
                " verdict, check_details, c2, v2, v1, medium_volume,"
                " label_path, label_fields_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    action_id,
                    parent_batch_id,  # 计数测的是来源批次；无父批次时留空
                    json.dumps(list(counts)),
                    metrics.get("avg", 0.0),
                    metrics.get("rd"),
                    metrics.get("cv"),
                    metrics.get("range"),
                    verdict,
                    details,
                    c2,
                    v2,
                    v1,
                    medium,
                    label_path,
                    json.dumps(label_fields or {}, ensure_ascii=False),
                    _now(),
                ),
            )
        return action_id

    def record_passage_multi(
        self,
        *,
        parent_batch_id: str | None,
        close_parent: bool = False,
        counts,
        metrics: dict,
        verdict: str,
        details: str = "",
        outputs: list[dict],
        params: dict | None = None,
        action_date=None,
        operator: str = "",
        note: str = "",
    ) -> int:
        """一次 SPLIT 动作产生 N 个输出批次（一次传多瓶）。

        每个输出批次的配方/标签写入 passage_bottle；父批次计数只写一条
        count_record。所有写入在同一个事务里。
        """
        if not outputs:
            raise ValueError("多瓶传代至少需要一个输出瓶")
        day = _to_date(action_date).isoformat()
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO action(type, action_date, operator, note, params_json, created_at) "
                "VALUES ('SPLIT', ?, ?, ?, ?, ?)",
                (
                    day,
                    operator,
                    note,
                    json.dumps(params or {}, ensure_ascii=False),
                    _now(),
                ),
            )
            action_id = cursor.lastrowid
            if parent_batch_id:
                conn.execute(
                    "INSERT OR IGNORE INTO action_batch(action_id, batch_id, role) "
                    "VALUES (?, ?, 'INPUT')",
                    (action_id, parent_batch_id),
                )
            for output in outputs:
                conn.execute(
                    "INSERT INTO batch(batch_id, cell_line, passage, status, note, created_at) "
                    "VALUES (?, ?, ?, 'ACTIVE', ?, ?)",
                    (
                        output["batch_id"],
                        output["cell_line"],
                        output["passage"],
                        output.get("note", ""),
                        _now(),
                    ),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO action_batch(action_id, batch_id, role) "
                    "VALUES (?, ?, 'OUTPUT')",
                    (action_id, output["batch_id"]),
                )
                conn.execute(
                    "INSERT INTO passage_bottle("
                    " action_id, batch_id, condition, c2, v2, v1, medium_volume,"
                    " mix_type, additive, culture_type, label_path, label_fields_json,"
                    " note, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        action_id,
                        output["batch_id"],
                        output.get("condition", ""),
                        output.get("c2"),
                        output.get("v2"),
                        output.get("v1"),
                        output.get("medium_volume"),
                        output.get("mix_type", ""),
                        output.get("additive", ""),
                        output.get("culture_type", ""),
                        output.get("label_path"),
                        json.dumps(output.get("label_fields") or {}, ensure_ascii=False),
                        output.get("note", ""),
                        _now(),
                    ),
                )
            if close_parent and parent_batch_id:
                conn.execute(
                    "UPDATE batch SET status = 'CONSUMED' WHERE batch_id = ?",
                    (parent_batch_id,),
                )
            conn.execute(
                "INSERT INTO count_record("
                " action_id, batch_id, raw_counts_json, avg_density, rd, cv, range_value,"
                " verdict, check_details, label_fields_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    action_id,
                    parent_batch_id,
                    json.dumps(list(counts)),
                    metrics.get("avg", 0.0),
                    metrics.get("rd"),
                    metrics.get("cv"),
                    metrics.get("range"),
                    verdict,
                    details,
                    "{}",
                    _now(),
                ),
            )
        return action_id

    # ---------- 转染记录 ----------

    def _transfection_run_dict(
        self, row, conn, *, include_recipes: bool = True
    ) -> dict:
        """把 transfection_run 行与分组转成接口结构。"""
        item = dict(row)
        item["config"] = json.loads(item.pop("config_json") or "{}")
        group_rows = conn.execute(
            "SELECT group_id, label, inputs_json, recipe_json, created_at "
            "FROM transfection_group WHERE run_id = ? ORDER BY group_id",
            (item["run_id"],),
        ).fetchall()
        groups = []
        for group_row in group_rows:
            group = dict(group_row)
            group["inputs"] = json.loads(group.pop("inputs_json") or "{}")
            recipe = json.loads(group.pop("recipe_json") or "{}")
            group["recipe"] = recipe if include_recipes else {}
            groups.append(group)
        item["groups"] = groups
        return item

    def record_transfection(
        self,
        *,
        batch_id: str,
        output_batch_id: str | None = None,
        vessel_label: str = "",
        performed_at=None,
        operator: str = "",
        note: str = "",
        action_note: str | None = None,
        dna_lot: str = "",
        pei_lot: str = "",
        config_snapshot: dict | None = None,
        groups: list[dict] | None = None,
        plan_id: int | None = None,
    ) -> dict:
        """保存一次转染：TRANSFECT 动作 + 可选输出批次 + 配方快照。

        与传代一样，动作、批次和配方在同一个事务里写入。来源批次不被消耗；
        只有显式给出 ``output_batch_id`` 时才创建输出批次并写入 OUTPUT 边。
        """
        if not groups:
            raise ValueError("转染记录至少需要一组配方")
        source = self.get_batch(batch_id)
        if source is None:
            raise ValueError(f"来源批次不存在：{batch_id}")
        if output_batch_id and source.get("passage") is None:
            raise ValueError("来源批次缺少代次，无法生成转染后批次")

        day = _to_date(performed_at).isoformat()
        summary_groups = []
        for group in groups:
            inputs = group.get("inputs") or {}
            summary_groups.append(
                {
                    "label": group.get("label", ""),
                    "vessels": inputs.get("vessels"),
                    "dna_ug_per_vessel": inputs.get("dna_ug_per_vessel"),
                    "complex_volume_ml": inputs.get("complex_volume_ml"),
                }
            )
        params = {
            "run": True,
            "vessel_label": vessel_label,
            "group_count": len(groups),
            "groups": summary_groups,
            "dna_lot": dna_lot,
            "pei_lot": pei_lot,
        }

        with self.tx() as conn:
            if output_batch_id:
                conn.execute(
                    "INSERT INTO batch(batch_id, cell_line, passage, status, note, created_at) "
                    "VALUES (?, ?, ?, 'ACTIVE', ?, ?)",
                    (
                        output_batch_id,
                        source["cell_line"],
                        source.get("passage"),
                        f"转染自 {batch_id}",
                        _now(),
                    ),
                )
            cursor = conn.execute(
                "INSERT INTO action(type, action_date, operator, note, params_json, created_at) "
                "VALUES ('TRANSFECT', ?, ?, ?, ?, ?)",
                (
                    day,
                    operator,
                    action_note if action_note is not None else note,
                    json.dumps(params, ensure_ascii=False),
                    _now(),
                ),
            )
            action_id = cursor.lastrowid
            conn.execute(
                "INSERT OR IGNORE INTO action_batch(action_id, batch_id, role) "
                "VALUES (?, ?, 'INPUT')",
                (action_id, batch_id),
            )
            if output_batch_id:
                conn.execute(
                    "INSERT OR IGNORE INTO action_batch(action_id, batch_id, role) "
                    "VALUES (?, ?, 'OUTPUT')",
                    (action_id, output_batch_id),
                )
            cursor = conn.execute(
                "INSERT INTO transfection_run("
                " action_id, batch_id, output_batch_id, vessel_label, performed_at,"
                " operator, note, dna_lot, pei_lot, config_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    action_id,
                    batch_id,
                    output_batch_id,
                    vessel_label,
                    day,
                    operator,
                    note,
                    dna_lot,
                    pei_lot,
                    json.dumps(config_snapshot or {}, ensure_ascii=False),
                    _now(),
                ),
            )
            run_id = cursor.lastrowid
            for group in groups:
                conn.execute(
                    "INSERT INTO transfection_group("
                    " run_id, label, inputs_json, recipe_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        run_id,
                        group.get("label", ""),
                        json.dumps(group.get("inputs") or {}, ensure_ascii=False),
                        json.dumps(group.get("recipe") or {}, ensure_ascii=False),
                        _now(),
                    ),
                )
            if plan_id is not None:
                updated = conn.execute(
                    "UPDATE transfection_plan SET run_id = ?, status = 'RECORDED', "
                    "updated_at = ? WHERE plan_id = ? AND run_id IS NULL",
                    (run_id, _now(), int(plan_id)),
                )
                if updated.rowcount == 0:
                    raise ValueError(f"转染实验方案不存在或已保存：{plan_id}")
        return {
            "run_id": run_id,
            "action_id": action_id,
            "output_batch_id": output_batch_id or None,
        }

    def list_transfection_runs(
        self, batch_id: str | None = None, limit: int = 50
    ) -> list[dict]:
        """转染记录摘要；给 batch_id 时匹配来源或输出批次。"""
        sql = (
            "SELECT r.*, b.cell_line AS batch_cell_line, "
            "       b.passage AS batch_passage "
            "FROM transfection_run r "
            "LEFT JOIN batch b ON b.batch_id = r.batch_id"
        )
        params: list = []
        if batch_id:
            sql += " WHERE r.batch_id = ? OR r.output_batch_id = ?"
            params.extend([batch_id, batch_id])
        sql += " ORDER BY r.run_id DESC LIMIT ?"
        params.append(int(limit))
        with self.read() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [
                self._transfection_run_dict(row, conn, include_recipes=False)
                for row in rows
            ]

    def get_transfection_run(self, run_id: int) -> dict | None:
        """单条转染记录（含每组完整配方快照）。"""
        with self.read() as conn:
            row = conn.execute(
                "SELECT r.*, b.cell_line AS batch_cell_line, "
                "       b.passage AS batch_passage "
                "FROM transfection_run r "
                "LEFT JOIN batch b ON b.batch_id = r.batch_id "
                "WHERE r.run_id = ?",
                (int(run_id),),
            ).fetchone()
            if row is None:
                return None
            return self._transfection_run_dict(row, conn, include_recipes=True)

    def _transfection_measurement_dict(self, row) -> dict:
        item = dict(row)
        item["efficiency_values"] = json.loads(
            item.pop("efficiency_values_json") or "[]"
        )
        item["viability_values"] = json.loads(
            item.pop("viability_values_json") or "[]"
        )
        return item

    def record_transfection_measurement(
        self,
        *,
        run_id: int,
        group_id: int,
        measured_at,
        hours_after=None,
        efficiency_values=(),
        viability_values=(),
        efficiency_metrics: dict | None = None,
        viability_metrics: dict | None = None,
        efficiency_verdict: str = "",
        viability_verdict: str = "",
        method: str = "",
        note: str = "",
        operator: str = "",
    ) -> dict:
        """记录一次转染后读数；效率与存活率至少填一项。"""
        ef_values = [float(value) for value in (efficiency_values or [])]
        vi_values = [float(value) for value in (viability_values or [])]
        if not ef_values and not vi_values:
            raise ValueError("效率与存活率至少填一项")
        with self.read() as conn:
            run = conn.execute(
                "SELECT run_id FROM transfection_run WHERE run_id = ?",
                (int(run_id),),
            ).fetchone()
            group = conn.execute(
                "SELECT group_id FROM transfection_group "
                "WHERE group_id = ? AND run_id = ?",
                (int(group_id), int(run_id)),
            ).fetchone()
        if run is None:
            raise ValueError(f"转染记录不存在：{run_id}")
        if group is None:
            raise ValueError(f"分组不存在或不属于该转染记录：{group_id}")

        ef_metrics = efficiency_metrics or {}
        vi_metrics = viability_metrics or {}
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO transfection_measurement("
                " run_id, group_id, measured_at, hours_after,"
                " efficiency_values_json, viability_values_json,"
                " efficiency_avg, viability_avg, efficiency_rd, viability_rd,"
                " efficiency_cv, viability_cv, efficiency_verdict, viability_verdict,"
                " method, note, operator, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(run_id),
                    int(group_id),
                    measured_at,
                    hours_after,
                    json.dumps(ef_values, ensure_ascii=False),
                    json.dumps(vi_values, ensure_ascii=False),
                    ef_metrics.get("avg"),
                    vi_metrics.get("avg"),
                    ef_metrics.get("rd"),
                    vi_metrics.get("rd"),
                    ef_metrics.get("cv"),
                    vi_metrics.get("cv"),
                    efficiency_verdict,
                    viability_verdict,
                    method,
                    note,
                    operator,
                    _now(),
                ),
            )
            measurement_id = cursor.lastrowid
        measurement = self.get_transfection_measurement(measurement_id)
        if measurement is None:
            raise RuntimeError("转染测量写入后读取失败")
        return measurement

    def get_transfection_measurement(self, measurement_id: int) -> dict | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT m.*, g.label AS group_label "
                "FROM transfection_measurement m "
                "LEFT JOIN transfection_group g ON g.group_id = m.group_id "
                "WHERE m.measurement_id = ?",
                (int(measurement_id),),
            ).fetchone()
        return self._transfection_measurement_dict(row) if row is not None else None

    def list_transfection_measurements(self, run_id: int) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT m.*, g.label AS group_label "
                "FROM transfection_measurement m "
                "LEFT JOIN transfection_group g ON g.group_id = m.group_id "
                "WHERE m.run_id = ? ORDER BY m.measurement_id",
                (int(run_id),),
            ).fetchall()
        return [self._transfection_measurement_dict(row) for row in rows]

    # ---------- 转染实验方案 ----------

    # ---------- 项目 / 分组 / 过程追踪 ----------

    def create_project(
        self,
        *,
        name: str,
        cell_line: str,
        operator: str = "",
        note: str = "",
        design_csv: str = "",
        vessel_type: str = "tube",
        vessel_label: str = "生物反应管",
        seeded_volume_ml: float = 10.0,
        medium_volume_ml: float = 0.0,
        vessels_per_condition: int = 1,
        complex_volume_ml: float = 0.5,
        complex_volume_mode: str = "per_tube_final",
        dna_stock_a_ug_per_ul: float = 1.0,
        dna_stock_b_ug_per_ul: float = 1.0,
        pei_stock_mg_per_ml: float = 1.0,
        plasmid_a_name: str = "质粒A",
        plasmid_a_target: str = "",
        plasmid_b_name: str = "质粒B",
        plasmid_b_target: str = "",
        dna_mass_ratio_a: float = 1.0,
        dna_mass_ratio_b: float = 1.0,
        feed_ratio: float = 0.1,
        harvest_days: float = 7.0,
        density_tolerance: float = 0.1,
        fixed_sop: str = "",
        plasmids: list[dict] | None = None,
        groups: list[dict] | None = None,
    ) -> dict:
        """创建项目及 1–3 个实验组；组内批量号按 JSON 原样保存。"""
        now = _now()
        plasmid_list = []
        for item in plasmids or []:
            item_name = str(item.get("name") or "").strip()
            if not item_name:
                continue
            plasmid_list.append(
                {
                    "name": item_name,
                    "target": str(item.get("target") or "").strip(),
                    "dna_stock_ug_per_ul": float(
                        item.get("dna_stock_ug_per_ul") or 1.0
                    ),
                    "mass_ratio": float(item.get("mass_ratio") or 1.0),
                }
            )
        if not plasmid_list:
            for p_name, p_target, p_stock, p_ratio in (
                (
                    plasmid_a_name,
                    plasmid_a_target,
                    dna_stock_a_ug_per_ul,
                    dna_mass_ratio_a,
                ),
                (
                    plasmid_b_name,
                    plasmid_b_target,
                    dna_stock_b_ug_per_ul,
                    dna_mass_ratio_b,
                ),
            ):
                if str(p_name or "").strip():
                    plasmid_list.append(
                        {
                            "name": str(p_name).strip(),
                            "target": str(p_target or "").strip(),
                            "dna_stock_ug_per_ul": float(p_stock or 1.0),
                            "mass_ratio": float(p_ratio or 1.0),
                        }
                    )
        if plasmid_list:
            plasmid_a_name = plasmid_list[0]["name"]
            plasmid_a_target = plasmid_list[0]["target"]
            dna_stock_a_ug_per_ul = plasmid_list[0]["dna_stock_ug_per_ul"]
            dna_mass_ratio_a = plasmid_list[0]["mass_ratio"]
            if len(plasmid_list) > 1:
                plasmid_b_name = plasmid_list[1]["name"]
                plasmid_b_target = plasmid_list[1]["target"]
                dna_stock_b_ug_per_ul = plasmid_list[1]["dna_stock_ug_per_ul"]
                dna_mass_ratio_b = plasmid_list[1]["mass_ratio"]
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO project("
                " name, cell_line, operator, note, design_csv, vessel_type,"
                " vessel_label, seeded_volume_ml, medium_volume_ml,"
                " vessels_per_condition, complex_volume_ml, complex_volume_mode,"
                " dna_stock_a_ug_per_ul, dna_stock_b_ug_per_ul,"
                " pei_stock_mg_per_ml, plasmid_a_name, plasmid_a_target,"
                " plasmid_b_name, plasmid_b_target, dna_mass_ratio_a,"
                " dna_mass_ratio_b, feed_ratio, harvest_days, density_tolerance,"
                " fixed_sop,"
                " plasmids_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name,
                    cell_line,
                    operator,
                    note,
                    design_csv,
                    vessel_type,
                    vessel_label,
                    seeded_volume_ml,
                    medium_volume_ml,
                    vessels_per_condition,
                    complex_volume_ml,
                    complex_volume_mode,
                    dna_stock_a_ug_per_ul,
                    dna_stock_b_ug_per_ul,
                    pei_stock_mg_per_ml,
                    plasmid_a_name,
                    plasmid_a_target,
                    plasmid_b_name,
                    plasmid_b_target,
                    dna_mass_ratio_a,
                    dna_mass_ratio_b,
                    feed_ratio,
                    harvest_days,
                    density_tolerance,
                    fixed_sop,
                    json.dumps(plasmid_list, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            project_id = cursor.lastrowid
            created_groups = []
            for index, group in enumerate(groups or [], start=1):
                group_no = int(group.get("group_no") or index)
                batch_ids = [
                    str(value).strip()
                    for value in (group.get("batch_ids") or [])
                    if str(value).strip()
                ]
                cursor = conn.execute(
                    "INSERT INTO project_group("
                    " project_id, group_no, planned_date, batch_prefix,"
                    " batch_ids_json, cell_passage, media_lot, shaker, status,"
                    " note, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        project_id,
                        group_no,
                        group.get("planned_date") or None,
                        str(group.get("batch_prefix") or "").strip(),
                        json.dumps(batch_ids, ensure_ascii=False),
                        str(group.get("cell_passage") or "").strip(),
                        str(group.get("media_lot") or "").strip(),
                        str(group.get("shaker") or "").strip(),
                        str(group.get("status") or "PLANNED").strip(),
                        str(group.get("note") or "").strip(),
                        now,
                        now,
                    ),
                )
                created_groups.append(
                    {"group_id": cursor.lastrowid, "group_no": group_no}
                )
        return {"project_id": project_id, "groups": created_groups}

    def create_project_group(
        self,
        project_id: int,
        *,
        group_no: int,
        planned_date=None,
        batch_prefix: str = "",
        batch_ids: list[str] | None = None,
        cell_passage: str = "",
        media_lot: str = "",
        shaker: str = "",
        status: str = "PLANNED",
        note: str = "",
    ) -> dict:
        now = _now()
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO project_group("
                " project_id, group_no, planned_date, batch_prefix, batch_ids_json,"
                " cell_passage, media_lot, shaker, status, note, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(project_id),
                    int(group_no),
                    planned_date,
                    str(batch_prefix or "").strip(),
                    json.dumps(list(batch_ids or []), ensure_ascii=False),
                    str(cell_passage or "").strip(),
                    str(media_lot or "").strip(),
                    str(shaker or "").strip(),
                    str(status or "PLANNED").strip(),
                    str(note or "").strip(),
                    now,
                    now,
                ),
            )
            group_id = cursor.lastrowid
        return {"group_id": group_id, "group_no": int(group_no)}

    def _project_group_dict(self, row) -> dict:
        item = dict(row)
        item["batch_ids"] = json.loads(item.pop("batch_ids_json") or "[]")
        return item

    def list_projects(self, limit: int = 100) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT p.*,"
                " (SELECT COUNT(*) FROM project_group g"
                "   WHERE g.project_id = p.project_id) AS group_count,"
                " (SELECT COUNT(*) FROM transfection_plan tp"
                "   WHERE tp.project_id = p.project_id) AS plan_count,"
                " (SELECT COUNT(*) FROM transfection_plan tp"
                "   WHERE tp.project_id = p.project_id AND ("
                "     tp.run_id IS NOT NULL"
                "     OR EXISTS (SELECT 1 FROM transfection_process x"
                "                WHERE x.plan_id = tp.plan_id)"
                "     OR EXISTS (SELECT 1 FROM transfection_process_measurement m"
                "                WHERE m.plan_id = tp.plan_id)"
                "   )) AS executed_plan_count"
                " FROM project p ORDER BY p.project_id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [self._project_dict(row) for row in rows]

    def _project_dict(self, row) -> dict:
        item = dict(row)
        raw = item.pop("plasmids_json", "[]")
        try:
            plasmids = json.loads(raw or "[]")
        except (TypeError, ValueError):
            plasmids = []
        if not plasmids:
            for prefix in ("a", "b"):
                name = str(item.get(f"plasmid_{prefix}_name") or "").strip()
                if not name:
                    continue
                plasmids.append(
                    {
                        "name": name,
                        "target": str(
                            item.get(f"plasmid_{prefix}_target") or ""
                        ).strip(),
                        "dna_stock_ug_per_ul": float(
                            item.get(f"dna_stock_{prefix}_ug_per_ul") or 1.0
                        ),
                        "mass_ratio": float(
                            item.get(f"dna_mass_ratio_{prefix}") or 1.0
                        ),
                    }
                )
        item["plasmids"] = plasmids
        return item

    def get_project(self, project_id: int) -> dict | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM project WHERE project_id = ?", (int(project_id),)
            ).fetchone()
        return self._project_dict(row) if row is not None else None

    def list_project_groups(self, project_id: int) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT * FROM project_group WHERE project_id = ? ORDER BY group_no",
                (int(project_id),),
            ).fetchall()
        return [self._project_group_dict(row) for row in rows]

    def get_project_group(self, group_id: int) -> dict | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM project_group WHERE group_id = ?", (int(group_id),)
            ).fetchone()
        return self._project_group_dict(row) if row is not None else None

    def project_is_editable(self, project_id: int) -> bool:
        """项目还没有已执行方案/过程数据时才允许编辑。"""
        with self.read() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM transfection_plan tp"
                " WHERE tp.project_id = ? AND ("
                "   tp.run_id IS NOT NULL"
                "   OR EXISTS (SELECT 1 FROM transfection_process x"
                "              WHERE x.plan_id = tp.plan_id)"
                "   OR EXISTS (SELECT 1 FROM transfection_process_measurement m"
                "              WHERE m.plan_id = tp.plan_id)"
                " )",
                (int(project_id),),
            ).fetchone()
        return int(row[0] or 0) == 0

    def update_project(
        self,
        project_id: int,
        *,
        fields: dict,
        groups: list[dict] | None = None,
    ) -> dict:
        """更新未执行项目的字段和实验组；已有方案的组不能删除。"""
        allowed = (
            "name",
            "cell_line",
            "operator",
            "note",
            "design_csv",
            "vessel_type",
            "vessel_label",
            "seeded_volume_ml",
            "medium_volume_ml",
            "vessels_per_condition",
            "complex_volume_ml",
            "complex_volume_mode",
            "dna_stock_a_ug_per_ul",
            "dna_stock_b_ug_per_ul",
            "pei_stock_mg_per_ml",
            "plasmid_a_name",
            "plasmid_a_target",
            "plasmid_b_name",
            "plasmid_b_target",
            "dna_mass_ratio_a",
            "dna_mass_ratio_b",
            "feed_ratio",
            "harvest_days",
            "density_tolerance",
            "fixed_sop",
            "plasmids_json",
        )
        now = _now()
        fields = dict(fields)
        if "plasmids" in fields:
            plasmid_list = []
            for item in fields.pop("plasmids") or []:
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                plasmid_list.append(
                    {
                        "name": name,
                        "target": str(item.get("target") or "").strip(),
                        "dna_stock_ug_per_ul": float(
                            item.get("dna_stock_ug_per_ul") or 1.0
                        ),
                        "mass_ratio": float(item.get("mass_ratio") or 1.0),
                    }
                )
            fields["plasmids_json"] = json.dumps(
                plasmid_list, ensure_ascii=False
            )
            if plasmid_list:
                fields.setdefault("plasmid_a_name", plasmid_list[0]["name"])
                fields.setdefault("plasmid_a_target", plasmid_list[0]["target"])
                fields.setdefault(
                    "dna_stock_a_ug_per_ul",
                    plasmid_list[0]["dna_stock_ug_per_ul"],
                )
                fields.setdefault("dna_mass_ratio_a", plasmid_list[0]["mass_ratio"])
            if len(plasmid_list) > 1:
                fields.setdefault("plasmid_b_name", plasmid_list[1]["name"])
                fields.setdefault("plasmid_b_target", plasmid_list[1]["target"])
                fields.setdefault(
                    "dna_stock_b_ug_per_ul",
                    plasmid_list[1]["dna_stock_ug_per_ul"],
                )
                fields.setdefault("dna_mass_ratio_b", plasmid_list[1]["mass_ratio"])
        with self.tx() as conn:
            existing = conn.execute(
                "SELECT * FROM project WHERE project_id = ?", (int(project_id),)
            ).fetchone()
            if existing is None:
                raise ValueError(f"项目不存在：{project_id}")
            assignments = [f"{key} = ?" for key in allowed if key in fields]
            values = [fields[key] for key in allowed if key in fields]
            if assignments:
                conn.execute(
                    "UPDATE project SET "
                    + ", ".join(assignments)
                    + ", updated_at = ? WHERE project_id = ?",
                    (*values, now, int(project_id)),
                )
            existing_groups = {
                int(row["group_no"]): dict(row)
                for row in conn.execute(
                    "SELECT * FROM project_group WHERE project_id = ?",
                    (int(project_id),),
                ).fetchall()
            }
            keep_group_nos = set()
            for index, group in enumerate(groups or [], start=1):
                group_no = int(group.get("group_no") or index)
                keep_group_nos.add(group_no)
                batch_ids = [
                    str(value).strip()
                    for value in (group.get("batch_ids") or [])
                    if str(value).strip()
                ]
                values = (
                    group.get("planned_date") or None,
                    str(group.get("batch_prefix") or "").strip(),
                    json.dumps(batch_ids, ensure_ascii=False),
                    str(group.get("cell_passage") or "").strip(),
                    str(group.get("media_lot") or "").strip(),
                    str(group.get("shaker") or "").strip(),
                    str(group.get("status") or "PLANNED").strip(),
                    str(group.get("note") or "").strip(),
                    now,
                )
                if group_no in existing_groups:
                    conn.execute(
                        "UPDATE project_group SET planned_date = ?, batch_prefix = ?,"
                        " batch_ids_json = ?, cell_passage = ?, media_lot = ?,"
                        " shaker = ?, status = ?, note = ?, updated_at = ?"
                        " WHERE project_id = ? AND group_no = ?",
                        (*values, int(project_id), group_no),
                    )
                else:
                    conn.execute(
                        "INSERT INTO project_group("
                        " project_id, group_no, planned_date, batch_prefix,"
                        " batch_ids_json, cell_passage, media_lot, shaker, status,"
                        " note, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            int(project_id),
                            group_no,
                            *values[:-1],
                            now,
                            now,
                        ),
                    )
            for group_no, group in existing_groups.items():
                if group_no in keep_group_nos:
                    continue
                plan_count = conn.execute(
                    "SELECT COUNT(*) FROM transfection_plan"
                    " WHERE project_id = ? AND group_id = ?",
                    (int(project_id), int(group["group_id"])),
                ).fetchone()[0]
                if plan_count:
                    raise ValueError(
                        f"第 {group_no} 组已有方案，不能删除该实验组"
                    )
                conn.execute(
                    "DELETE FROM project_group WHERE group_id = ?",
                    (int(group["group_id"]),),
                )
        return self.get_project(project_id)

    def list_transfection_process(self, plan_id: int) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT * FROM transfection_process WHERE plan_id = ?"
                " ORDER BY condition_id",
                (int(plan_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def upsert_transfection_process_rows(
        self, plan_id: int, group_id, rows: list[dict]
    ) -> list[dict]:
        """按条件整体保存过程读数；空字符串表示清空该数值字段。"""
        now = _now()
        allowed = (
            "d1_density",
            "d1_viability",
            "d1_diameter",
            "d1_at",
            "d35_density",
            "d35_viability",
            "d35_diameter",
            "d35_at",
            "harvest_density",
            "harvest_viability",
            "harvest_diameter",
            "harvest_at",
            "titer_mg_per_l",
            "purity_percent",
            "feed_volume_ml",
            "note",
        )
        with self.tx() as conn:
            for row in rows or []:
                condition_id = str(row.get("condition_id") or "").strip()
                if not condition_id:
                    continue
                values = [row.get(field) for field in allowed]
                conn.execute(
                    "INSERT INTO transfection_process("
                    " plan_id, group_id, condition_id, batch_id, "
                    + ", ".join(allowed)
                    + ", updated_at) VALUES ("
                    + ", ".join(["?"] * (4 + len(allowed) + 1))
                    + ") ON CONFLICT(plan_id, condition_id) DO UPDATE SET "
                    + "group_id=excluded.group_id, batch_id=excluded.batch_id, "
                    + ", ".join(f"{field}=excluded.{field}" for field in allowed)
                    + ", updated_at=excluded.updated_at",
                    (
                        int(plan_id),
                        group_id,
                        condition_id,
                        str(row.get("batch_id") or "").strip(),
                        *values,
                        now,
                    ),
                )
        return self.list_transfection_process(plan_id)

    def list_transfection_process_measurements(self, plan_id: int) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT * FROM transfection_process_measurement"
                " WHERE plan_id = ?"
                " ORDER BY condition_id,"
                " CASE stage WHEN 'D1' THEN 1 WHEN 'D3-5' THEN 2 ELSE 3 END,"
                " measured_at, measurement_id",
                (int(plan_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_transfection_process_measurements(self, plan_id: int) -> int:
        with self.read() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM transfection_process_measurement"
                " WHERE plan_id = ?",
                (int(plan_id),),
            ).fetchone()
        return int(row[0] or 0)

    def add_transfection_process_measurement(
        self,
        plan_id: int,
        *,
        group_id,
        condition_id: str,
        batch_id: str = "",
        stage: str,
        measured_at: str = "",
        sample_no=None,
        density=None,
        viability=None,
        diameter=None,
        note: str = "",
        operator: str = "",
    ) -> dict:
        """追加一次过程测量；同条件/阶段/日期可多次，sample_no 留空自动递增。"""
        now = _now()
        with self.tx() as conn:
            if sample_no is None or str(sample_no).strip() == "":
                row = conn.execute(
                    "SELECT COALESCE(MAX(sample_no), 0) + 1"
                    " FROM transfection_process_measurement"
                    " WHERE plan_id = ? AND condition_id = ? AND stage = ?"
                    " AND measured_at = ?",
                    (
                        int(plan_id),
                        str(condition_id),
                        str(stage),
                        str(measured_at or ""),
                    ),
                ).fetchone()
                sample_no = int(row[0] or 1)
            else:
                sample_no = int(sample_no)
            cursor = conn.execute(
                "INSERT INTO transfection_process_measurement("
                " plan_id, group_id, condition_id, batch_id, stage, measured_at,"
                " sample_no, density, viability, diameter, note, operator,"
                " created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(plan_id),
                    group_id,
                    str(condition_id),
                    str(batch_id or ""),
                    str(stage),
                    str(measured_at or ""),
                    int(sample_no),
                    density,
                    viability,
                    diameter,
                    str(note or ""),
                    str(operator or ""),
                    now,
                    now,
                ),
            )
            measurement_id = cursor.lastrowid
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM transfection_process_measurement"
                " WHERE measurement_id = ?",
                (int(measurement_id),),
            ).fetchone()
        return dict(row) if row is not None else {}

    def delete_transfection_process_measurement(
        self, plan_id: int, measurement_id: int
    ) -> bool:
        with self.tx() as conn:
            cursor = conn.execute(
                "DELETE FROM transfection_process_measurement"
                " WHERE measurement_id = ? AND plan_id = ?",
                (int(measurement_id), int(plan_id)),
            )
            return cursor.rowcount > 0

    def create_basic_count(
        self,
        *,
        raw_counts,
        avg_density: float,
        rd=None,
        cv=None,
        range_value=None,
        verdict: str = "",
        check_details: str = "",
        batch_id: str = "",
        cell_line: str = "",
        sample_name: str = "",
        measured_at: str = "",
        viability=None,
        diameter=None,
        operator: str = "",
        note: str = "",
    ) -> dict:
        now = _now()
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO basic_count("
                " batch_id, cell_line, sample_name, measured_at,"
                " raw_counts_json, avg_density, rd, cv, range_value,"
                " verdict, check_details, viability, diameter, operator, note,"
                " created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(batch_id or ""),
                    str(cell_line or ""),
                    str(sample_name or ""),
                    str(measured_at or ""),
                    json.dumps(list(raw_counts or [])),
                    float(avg_density),
                    rd,
                    cv,
                    range_value,
                    str(verdict or ""),
                    str(check_details or ""),
                    viability,
                    diameter,
                    str(operator or ""),
                    str(note or ""),
                    now,
                ),
            )
            count_id = int(cursor.lastrowid)
        return self.get_basic_count(count_id)

    def _basic_count_dict(self, row) -> dict:
        item = dict(row)
        item["raw_counts"] = json.loads(item.pop("raw_counts_json") or "[]")
        return item

    def get_basic_count(self, count_id: int) -> dict | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM basic_count WHERE count_id = ?",
                (int(count_id),),
            ).fetchone()
        return self._basic_count_dict(row) if row is not None else None

    def list_basic_counts(self, limit: int = 100) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT * FROM basic_count ORDER BY count_id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [self._basic_count_dict(row) for row in rows]

    def list_density_work(self, plan_id: int) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT * FROM density_work WHERE plan_id = ?"
                " ORDER BY target_density",
                (int(plan_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def upsert_density_work(
        self,
        plan_id: int,
        *,
        target_density: float,
        current_density: float,
        tolerance: float,
        status: str,
    ) -> dict:
        now = _now()
        with self.tx() as conn:
            conn.execute(
                "INSERT INTO density_work("
                " plan_id, target_density, current_density, tolerance, status,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(plan_id, target_density) DO UPDATE SET"
                " current_density=excluded.current_density,"
                " tolerance=excluded.tolerance, status=excluded.status,"
                " updated_at=excluded.updated_at",
                (
                    int(plan_id),
                    float(target_density),
                    float(current_density),
                    float(tolerance),
                    str(status),
                    now,
                ),
            )
        work = next(
            (
                item
                for item in self.list_density_work(plan_id)
                if abs(float(item["target_density"]) - float(target_density)) < 1e-12
            ),
            {},
        )
        return work

    def reset_density_work(self, plan_id: int) -> None:
        with self.tx() as conn:
            conn.execute(
                "DELETE FROM density_work WHERE plan_id = ?", (int(plan_id),)
            )

    def add_density_adjustment_log(
        self,
        plan_id: int,
        *,
        target_density: float,
        from_density,
        action: str,
        stock_volume_ml=None,
        medium_volume_ml=None,
        supernatant_removed_ml=None,
        result_density=None,
        operator: str = "",
        note: str = "",
    ) -> dict:
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO density_adjustment_log("
                " plan_id, target_density, from_density, action,"
                " stock_volume_ml, medium_volume_ml, supernatant_removed_ml,"
                " result_density, operator, note, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(plan_id),
                    float(target_density),
                    from_density,
                    str(action),
                    stock_volume_ml,
                    medium_volume_ml,
                    supernatant_removed_ml,
                    result_density,
                    str(operator or ""),
                    str(note or ""),
                    _now(),
                ),
            )
            log_id = cursor.lastrowid
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM density_adjustment_log WHERE log_id = ?",
                (int(log_id),),
            ).fetchone()
        return dict(row) if row is not None else {}

    def list_density_adjustment_logs(self, plan_id: int) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT * FROM density_adjustment_log"
                " WHERE plan_id = ? ORDER BY log_id",
                (int(plan_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def _transfection_plan_dict(self, row) -> dict:
        item = dict(row)
        item["settings"] = json.loads(item.pop("settings_json") or "{}")
        item["conditions"] = json.loads(item.pop("conditions_json") or "[]")
        return item

    def create_transfection_plan(
        self,
        *,
        name: str,
        planned_at: str,
        cell_line: str,
        operator: str = "",
        note: str = "",
        measured_density=None,
        measured_at=None,
        stock_volume_ml=None,
        project_id=None,
        group_id=None,
        vessel_type: str = "plate",
        seeded_volume_ml=None,
        settings: dict | None = None,
        conditions: list[dict] | None = None,
    ) -> dict:
        now = _now()
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO transfection_plan("
                " name, planned_at, cell_line, operator, note, measured_density,"
                " measured_at, stock_volume_ml, project_id, group_id, vessel_type,"
                " seeded_volume_ml, settings_json, conditions_json,"
                " status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PLANNED', ?, ?)",
                (
                    name,
                    planned_at,
                    cell_line,
                    operator,
                    note,
                    measured_density,
                    measured_at,
                    stock_volume_ml,
                    project_id,
                    group_id,
                    vessel_type,
                    seeded_volume_ml,
                    json.dumps(settings or {}, ensure_ascii=False),
                    json.dumps(conditions or [], ensure_ascii=False),
                    now,
                    now,
                ),
            )
            plan_id = cursor.lastrowid
        return {"plan_id": plan_id}

    def list_transfection_plans(
        self,
        limit: int = 100,
        project_id: int | None = None,
        group_id: int | None = None,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list = []
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(int(project_id))
        if group_id is not None:
            clauses.append("group_id = ?")
            params.append(int(group_id))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(int(limit))
        with self.read() as conn:
            rows = conn.execute(
                "SELECT plan_id, name, planned_at, cell_line, operator, note,"
                " measured_density, measured_at, stock_volume_ml, settings_json,"
                " conditions_json, run_id, status, project_id, group_id,"
                " vessel_type, seeded_volume_ml, created_at, updated_at "
                f"FROM transfection_plan{where} ORDER BY plan_id DESC LIMIT ?",
                params,
            ).fetchall()
        plans = []
        for row in rows:
            item = dict(row)
            conditions = json.loads(item.pop("conditions_json") or "[]")
            item["settings"] = json.loads(item.pop("settings_json") or "{}")
            item["condition_count"] = len(conditions)
            item["plasmid_count"] = sum(
                len(condition.get("plasmids") or []) for condition in conditions
            )
            plans.append(item)
        return plans

    def get_transfection_plan(self, plan_id: int) -> dict | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM transfection_plan WHERE plan_id = ?",
                (int(plan_id),),
            ).fetchone()
        return self._transfection_plan_dict(row) if row is not None else None

    def update_transfection_plan(self, plan_id: int, fields: dict) -> dict | None:
        """更新方案元数据或计数结果；settings/conditions 允许整体替换。"""
        allowed = {
            "name",
            "planned_at",
            "cell_line",
            "operator",
            "note",
            "measured_density",
            "measured_at",
            "stock_volume_ml",
            "project_id",
            "group_id",
            "vessel_type",
            "seeded_volume_ml",
            "run_id",
            "status",
        }
        clauses: list[str] = []
        values: list = []
        for key, value in fields.items():
            if key in ("settings", "conditions"):
                clauses.append(f"{key}_json = ?")
                values.append(json.dumps(value or {}, ensure_ascii=False))
            elif key in allowed:
                clauses.append(f"{key} = ?")
                values.append(value)
            else:
                raise ValueError(f"未知的方案字段：{key}")
        if not clauses:
            return self.get_transfection_plan(plan_id)
        clauses.append("updated_at = ?")
        values.append(_now())
        values.append(int(plan_id))
        with self.tx() as conn:
            cursor = conn.execute(
                "UPDATE transfection_plan SET " + ", ".join(clauses) + " WHERE plan_id = ?",
                values,
            )
            if cursor.rowcount == 0:
                return None
        return self.get_transfection_plan(plan_id)

    def mark_transfection_plan_recorded(
        self, plan_id: int, run_id: int
    ) -> dict | None:
        return self.update_transfection_plan(
            plan_id, {"run_id": int(run_id), "status": "RECORDED"}
        )

    # ---------- 生长实验 ----------

    def get_last_passage_bottle(self, batch_id: str) -> dict | None:
        """某批次最近一次作为分瓶输出时的记录（取 condition 等）。"""
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM passage_bottle WHERE batch_id = ? "
                "ORDER BY bottle_id DESC LIMIT 1",
                (batch_id,),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["label_fields"] = json.loads(item.pop("label_fields_json") or "{}")
        return item

    def create_growth_experiment(
        self,
        *,
        name: str,
        cell_line: str,
        started_at: str,
        planned_days: int | None = None,
        note: str = "",
    ) -> int:
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO growth_experiment("
                " name, cell_line, started_at, planned_days, status, note, created_at) "
                "VALUES (?, ?, ?, ?, 'ACTIVE', ?, ?)",
                (name, cell_line, started_at, planned_days, note, _now()),
            )
            return int(cursor.lastrowid)

    def list_growth_experiments(self) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT e.*, "
                "  (SELECT COUNT(*) FROM growth_arm a "
                "   WHERE a.experiment_id = e.experiment_id) AS arm_count, "
                "  (SELECT COUNT(*) FROM growth_measurement m "
                "   WHERE m.experiment_id = e.experiment_id) AS measurement_count, "
                "  (SELECT MAX(m.measured_at) FROM growth_measurement m "
                "   WHERE m.experiment_id = e.experiment_id) AS last_measured_at "
                "FROM growth_experiment e ORDER BY e.experiment_id DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_growth_experiment(self, experiment_id: int) -> dict | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT e.*, "
                "  (SELECT COUNT(*) FROM growth_arm a "
                "   WHERE a.experiment_id = e.experiment_id) AS arm_count, "
                "  (SELECT COUNT(*) FROM growth_measurement m "
                "   WHERE m.experiment_id = e.experiment_id) AS measurement_count, "
                "  (SELECT MAX(m.measured_at) FROM growth_measurement m "
                "   WHERE m.experiment_id = e.experiment_id) AS last_measured_at "
                "FROM growth_experiment e WHERE e.experiment_id = ?",
                (experiment_id,),
            ).fetchone()
        return dict(row) if row else None

    def update_growth_experiment(
        self,
        experiment_id: int,
        *,
        status: str | None = None,
        note: str | None = None,
    ) -> bool:
        sets = []
        params: list = []
        if status is not None:
            status = str(status).upper()
            if status not in GROWTH_STATUSES:
                raise ValueError(
                    f"未知生长实验状态 {status}，可选：{', '.join(GROWTH_STATUSES)}"
                )
            sets.append("status = ?")
            params.append(status)
        if note is not None:
            sets.append("note = ?")
            params.append(str(note))
        if not sets:
            return False
        params.append(int(experiment_id))
        with self.tx() as conn:
            cursor = conn.execute(
                f"UPDATE growth_experiment SET {', '.join(sets)} WHERE experiment_id = ?",
                params,
            )
        return cursor.rowcount > 0

    def list_growth_arms(self, experiment_id: int) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT a.arm_id, a.experiment_id, a.batch_id, a.condition, a.note,"
                "       a.created_at, b.cell_line, b.passage, b.status,"
                "       (SELECT COUNT(*) FROM growth_measurement m "
                "        WHERE m.arm_id = a.arm_id) AS measurement_count "
                "FROM growth_arm a LEFT JOIN batch b ON b.batch_id = a.batch_id "
                "WHERE a.experiment_id = ? ORDER BY a.arm_id",
                (experiment_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_growth_arm(
        self,
        experiment_id: int,
        batch_id: str,
        condition: str = "",
        note: str = "",
    ) -> int:
        condition = str(condition or "").strip()
        if not condition:
            previous = self.get_last_passage_bottle(batch_id)
            if previous:
                condition = str(previous.get("condition") or "").strip()
        try:
            with self.tx() as conn:
                cursor = conn.execute(
                    "INSERT INTO growth_arm("
                    " experiment_id, batch_id, condition, note, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (experiment_id, batch_id, condition, note, _now()),
                )
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError:
            raise ValueError(f"该批次已经在实验里：{batch_id}") from None

    def record_growth_measurements(
        self,
        *,
        experiment_id: int,
        measured_at: str,
        operator: str = "",
        note: str = "",
        rows: list[dict],
    ) -> list[dict]:
        """一次提交多条瓶测量；整批在同一个事务里。"""
        if not rows:
            raise ValueError("没有要记录的测量")
        action_date = str(measured_at)[:10]
        created = []
        with self.tx() as conn:
            for row in rows:
                cursor = conn.execute(
                    "INSERT INTO action(type, action_date, operator, note, params_json, created_at) "
                    "VALUES ('COUNT', ?, ?, ?, ?, ?)",
                    (
                        action_date,
                        operator,
                        note,
                        json.dumps(
                            {
                                "growth": True,
                                "experiment_id": experiment_id,
                                "arm_id": row["arm_id"],
                                "measured_at": measured_at,
                                "growth_note": row.get("note", ""),
                            },
                            ensure_ascii=False,
                        ),
                        _now(),
                    ),
                )
                action_id = int(cursor.lastrowid)
                conn.execute(
                    "INSERT INTO count_record("
                    " action_id, batch_id, raw_counts_json, avg_density, rd, cv, range_value,"
                    " verdict, check_details, label_fields_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        action_id,
                        row["batch_id"],
                        json.dumps(list(row["counts"])),
                        row["metrics"].get("avg", 0.0),
                        row["metrics"].get("rd"),
                        row["metrics"].get("cv"),
                        row["metrics"].get("range"),
                        row["verdict"],
                        row.get("message", ""),
                        "{}",
                        _now(),
                    ),
                )
                cursor = conn.execute(
                    "INSERT INTO growth_measurement("
                    " experiment_id, arm_id, action_id, measured_at, note, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        experiment_id,
                        row["arm_id"],
                        action_id,
                        measured_at,
                        row.get("note", ""),
                        _now(),
                    ),
                )
                created.append(
                    {
                        "measurement_id": int(cursor.lastrowid),
                        "action_id": action_id,
                        "arm_id": row["arm_id"],
                        "batch_id": row["batch_id"],
                    }
                )
        return created

    def list_growth_measurements(self, experiment_id: int) -> list[dict]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT m.measurement_id, m.experiment_id, m.arm_id, m.action_id,"
                "       m.measured_at, m.note AS measurement_note, a.operator,"
                "       a.note AS action_note, cr.batch_id, cr.raw_counts_json,"
                "       cr.avg_density, cr.rd, cr.cv, cr.range_value, cr.verdict,"
                "       cr.check_details, arm.condition "
                "FROM growth_measurement m "
                "JOIN action a ON a.action_id = m.action_id "
                "JOIN count_record cr ON cr.action_id = m.action_id "
                "JOIN growth_arm arm ON arm.arm_id = m.arm_id "
                "WHERE m.experiment_id = ? "
                "ORDER BY m.measured_at, m.measurement_id",
                (experiment_id,),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["raw_counts"] = json.loads(item.pop("raw_counts_json") or "[]")
            item["n"] = len(item["raw_counts"])
            item["note"] = item.pop("measurement_note") or item.get("action_note") or ""
            items.append(item)
        return items

    def get_count_record(self, action_id: int) -> dict | None:
        with self.read() as conn:
            row = conn.execute(
                "SELECT * FROM count_record WHERE action_id = ? ORDER BY count_id DESC LIMIT 1",
                (action_id,),
            ).fetchone()
        item = _row_to_dict(row)
        if item:
            item["raw_counts"] = json.loads(item.pop("raw_counts_json") or "[]")
            item["label_fields"] = json.loads(item.pop("label_fields_json") or "{}")
        return item


_db: Database | None = None


def get_db() -> Database:
    global _db
    if _db is None:
        _db = Database()
    return _db


def reset_db(path: str | Path | None = None) -> Database:
    global _db
    _db = Database(path)
    return _db
