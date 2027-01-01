"""核心逻辑测试：数据库 + 计算 + 标签。不依赖 flask / 网络。

运行：python3 tests/test_core.py
"""
from __future__ import annotations

import datetime as dt
import io
import os
import shutil
import sqlite3
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import Reporter, bootstrap, temp_dir  # noqa: E402

bootstrap()

import density  # noqa: E402
import functions  # noqa: E402
import basic_count_page  # noqa: E402
import app_split  # noqa: E402
import density_adjust  # noqa: E402
import manage_database as db_module  # noqa: E402
import pending_counts  # noqa: E402
import settings  # noqa: E402
import transfection  # noqa: E402
import transfection_plan  # noqa: E402
import transfection_plan_export  # noqa: E402
import transfection_plan_page  # noqa: E402
import transfection_process_page  # noqa: E402
import project  # noqa: E402


def main() -> int:
    report = Reporter("核心逻辑")
    workdir = temp_dir()
    db_path = workdir / "core.db"
    label_dir = workdir / "labels"
    os.environ["SPLITEMATE_PENDING_DIR"] = str(workdir / "pending")

    try:
        database = db_module.Database(db_path)
        report.check("建库", db_path.exists(), str(db_path))

        api_app = app_split.make_api_app()
        web_app = app_split.make_web_app()
        api_rules = {
            rule.rule for rule in api_app.url_map.iter_rules() if rule.endpoint != "static"
        }
        web_rules = {
            rule.rule for rule in web_app.url_map.iter_rules() if rule.endpoint != "static"
        }
        api_client = api_app.test_client()
        web_client = web_app.test_client()
        report.check(
            "API 与 WebUI 路由拆成两个独立应用",
            all(rule == "/" or rule.startswith("/api") for rule in api_rules)
            and "/projects" in web_rules
            and not any(rule == "/api" or rule.startswith("/api/") for rule in web_rules)
            and api_client.get("/api/health").status_code == 200
            and api_client.get("/projects").status_code == 404
            and api_client.get("/").is_json
            and web_client.get("/projects").status_code == 200
            and web_client.get("/api/health").status_code == 404,
            f"api={sorted(api_rules)} web={sorted(web_rules)[:8]}",
        )

        cfg = database.get_process_configs(on_date="2026-12-06")
        report.check("默认工艺配置非空", bool(cfg), str(cfg))
        report.check("默认批次模板存在", "batch.id_template" in cfg)
        report.check(
            "默认包含转染 SOP 示例值",
            cfg.get("transfection.dna_ug_per_vessel") == "2.0"
            and cfg.get("transfection.pei_dna_mass_ratio") == "2.0",
            str({k: v for k, v in cfg.items() if k.startswith("transfection.")}),
        )

        # 2026-12-06 是周日（weekday=7），2026-12-05 是周六（weekday=6）
        database.set_process_config(
            "seeding.c2.7", "0.8", effective_from="2026-12-06", updated_by="tester"
        )
        report.check("当天取到新值", database.get_process_config("seeding.c2.7", "2026-12-06") == "0.8")
        report.check(
            "前一天不受影响",
            database.get_process_config("seeding.c2.7", "2026-12-05") is None,
            str(database.get_process_config("seeding.c2.7", "2026-12-05")),
        )
        history = database.get_process_config_history("seeding.c2.7")
        report.check("变更留痕", len(history) >= 1 and history[0]["updated_by"] == "tester", str(history))

        # C2 取值：旧实现在周末返回 None
        saturday = dt.date(2026, 12, 5)
        sunday = dt.date(2026, 12, 6)
        c2_sat = functions.get_c2(saturday, database.get_process_configs(on_date=saturday))
        report.check("周六取到默认 C2", c2_sat == 1.0, str(c2_sat))
        c2_sun = functions.get_c2(sunday, database.get_process_configs(on_date=sunday))
        report.check("周日取到按星期覆盖值", c2_sun == 0.8, str(c2_sun))

        # 生效预览：找到下一个显式配置了 C2 的星期，并带上标签设备参数
        preview = functions.config_preview(
            database.get_process_configs(on_date=sunday),
            sunday,
            settings.get_settings().label,
        )
        report.check(
            "预览指向下次传代日期",
            preview["date"] == "2026-12-06" and preview["c2"] == 0.8,
            str(preview),
        )
        report.check(
            "预览使用按星期配置",
            preview["c2_source"] == "seeding.c2.7" and not preview["from_default"],
            str(preview.get("c2_source")),
        )
        report.check(
            "预览带标签尺寸与 DPI",
            preview["label"]["dpi"] == 300
            and preview["label"]["width_mm"] == 20.0
            and "dpi" in preview["text"],
            str(preview["label"]),
        )
        fallback_preview = functions.config_preview(
            {"seeding.c2.default": "0.5"},
            dt.date(2026, 12, 7),
            {"dpi": 300, "width_mm": 20, "height_mm": 10},
        )
        report.check(
            "预览无排期时退回默认值",
            fallback_preview["from_default"] and fallback_preview["c2"] == 0.5,
            str(fallback_preview),
        )
        missing_preview = functions.config_preview({}, dt.date(2026, 12, 7), {})
        report.check(
            "预览缺 C2 时不崩溃",
            missing_preview["c2"] is None and bool(missing_preview["warning"]),
            str(missing_preview),
        )

        # 传代提醒：按 C2 星期表找「下一个传代日」，只提醒当天到期的 ACTIVE 批次
        passage_cfg = {"seeding.c2.1": "0.5", "seeding.c2.5": "0.3"}
        report.check(
            "传代日只取显式配置的星期",
            functions.configured_passage_weekdays(passage_cfg) == [1, 5],
            str(functions.configured_passage_weekdays(passage_cfg)),
        )
        report.check(
            "周一之后的传代日是周五",
            functions.next_passage_day(dt.date(2026, 12, 28), passage_cfg)
            == dt.date(2027, 1, 1),
            str(functions.next_passage_day(dt.date(2026, 12, 28), passage_cfg)),
        )
        report.check(
            "周五之后的下一个传代日是周一",
            functions.next_passage_day(dt.date(2027, 1, 1), passage_cfg)
            == dt.date(2027, 1, 4),
            str(functions.next_passage_day(dt.date(2027, 1, 1), passage_cfg)),
        )
        reminder_batches = [
            {
                "batch_id": "A",
                "cell_line": "HEK293",
                "status": "ACTIVE",
                "created_at": "2026-12-28T10:00:00",
            },
            {
                "batch_id": "B",
                "cell_line": "CHO",
                "status": "ACTIVE",
                "created_at": "2026-12-31T10:00:00",
            },
            {
                "batch_id": "C",
                "cell_line": "HEK293",
                "status": "ACTIVE",
                "created_at": "2027-01-01T10:00:00",
            },
            {
                "batch_id": "D",
                "cell_line": "HEK293",
                "status": "CONSUMED",
                "created_at": "2026-12-28T10:00:00",
            },
        ]
        due_today = functions.due_passages(
            reminder_batches, passage_cfg, on_date=dt.date(2027, 1, 1)
        )
        report.check(
            "只提醒当天到期的 ACTIVE 批次",
            [item["batch_id"] for item in due_today] == ["A", "B"],
            str([item["batch_id"] for item in due_today]),
        )
        report.check(
            "待传代批次带出细胞系与已培养天数",
            due_today[0]["cell_line"] == "HEK293"
            and due_today[0]["age_days"] == 4
            and due_today[0]["due_date"] == "2027-01-01",
            str(due_today[0]),
        )
        report.check(
            "次日不再重复提醒昨日到期批次",
            functions.due_passages(
                reminder_batches, passage_cfg, on_date=dt.date(2027, 1, 2)
            )
            == [],
            str(functions.due_passages(
                reminder_batches, passage_cfg, on_date=dt.date(2027, 1, 2)
            )),
        )
        report.check(
            "没有配置传代日时不产生提醒",
            functions.due_passages(reminder_batches, {}, on_date=dt.date(2027, 1, 1))
            == [],
        )

        # 可靠度判定
        good = [2.50, 2.60, 2.45, 2.55]
        bad = [2.0, 3.0, 1.5, 3.5]
        ok, msg = functions.analyze_reliability(good)
        report.check("正常数据通过", ok, msg)
        ok_bad, msg_bad = functions.analyze_reliability(bad)
        report.check("离散数据不通过", not ok_bad, msg_bad)
        ok0, msg0 = functions.analyze_reliability([])
        report.check("空数据报错", not ok0, msg0)
        ok1, msg1 = functions.analyze_reliability([2.5])
        report.check("单数据通过但警告", ok1 and "Warning" in msg1, msg1)
        ok2, msg2 = functions.analyze_reliability([2.5, 2.6])
        report.check("两数据只用 RD", ok2, msg2)

        # 统计复核：置信区间 + RD/CV 双判据
        ci = functions.confidence_interval_95([2.0, 3.0, 2.2, 2.8])
        report.check(
            "均值置信区间可算",
            ci["n"] == 4 and ci["ci_low"] < ci["avg"] < ci["ci_high"],
            str(ci),
        )
        pooled = [2.0, 3.0, 2.2, 2.8] * 3
        review = functions.statistical_review(pooled)
        report.check(
            "合并后 CI 通过但离散度仍警告",
            review["level"] == "warning"
            and review["ci_ok"]
            and review["dispersion"]["level"] == "warning",
            str(review),
        )
        report.check(
            "错误级别识别",
            functions.reliability_level(False, "Error: x") == "error"
            and functions.reliability_level(True, "Warning: x") == "warning",
        )
        bad_pooled = [1.0, 3.0, 1.2, 2.8, 0.9, 3.1, 1.1, 2.9]
        bad_review = functions.statistical_review(bad_pooled, ci_halfwidth=0.05)
        report.check(
            "CI 与离散度都不过时不可用",
            bad_review["level"] == "error"
            and not bad_review["ci_ok"]
            and bad_review["dispersion"]["level"] == "error",
            str(bad_review),
        )

        # /tmp 待复核存储：按父批次+日期分组，最多保留 20 条
        pending_key = pending_counts.session_key("PARENT-1", "2026-12-18")
        report.check(
            "待复核 key 使用父批次+日期",
            pending_key == "PARENT-1|2026-12-18",
            pending_key,
        )
        report.check(
            "无父批次也有兜底 key",
            pending_counts.session_key(None, "2026-12-18", cell_line="X", passage=2)
            == "__no_parent__|2026-12-18|X|2",
        )
        for index in range(21):
            pending_counts.add(
                pending_key,
                batch_id="PARENT-1",
                count_date="2026-12-18",
                cell_line="X",
                passage=2,
                attempt={"raw_counts": [float(index + 1)], "level": "error"},
            )
        stored = pending_counts.get_session(pending_key)
        report.check(
            "待复核最多保留 20 条",
            stored and stored["attempt_count"] == 20,
            str(stored["attempt_count"] if stored else None),
        )
        report.check(
            "超过上限淘汰最旧一条",
            stored and stored["attempts"][0]["raw_counts"] == [2.0],
            str(stored["attempts"][0] if stored else None),
        )
        report.check("累计 3 条后可复核", stored and stored["review_ready"])
        report.check(
            "按原始计数移除一条",
            pending_counts.remove_attempt(pending_key, raw_counts=[20.0]),
        )
        report.check(
            "强制记录后可清理会话",
            pending_counts.clear(pending_key) and pending_counts.get_session(pending_key) is None,
        )

        thresholds = functions.thresholds_from_config(cfg)
        report.check("阈值来自工艺表", thresholds["qc.rd.normal"] == 0.15, str(thresholds))

        # 配方
        avg = functions.get_avg(good)
        recipe = functions.get_passage_recipe(avg, c2_sun, 50)
        report.check("V1 = C2*V2/avg", abs(recipe["v1"] - c2_sun * 50 / avg) < 1e-9, str(recipe))
        report.check("培养基 = V2 - V1", abs(recipe["medium"] - (50 - recipe["v1"])) < 1e-9)
        report.check("配方可行", recipe["feasible"])
        infeasible = functions.get_passage_recipe(0.2, 1.0, 50)
        report.check("密度过低时判定无解", not infeasible["feasible"], str(infeasible["v1"]))

        # 批次号
        batch_id = database.generate_batch_id("CELL_LINE_X", 5, dt.date(2026, 12, 6))
        report.check("批次号保留下划线", batch_id == "CELL_LINE_X-P5-20261206-01", batch_id)
        database.create_batch(batch_id, "CELL_LINE_X", 5)
        batch_id2 = database.generate_batch_id("CELL_LINE_X", 5, dt.date(2026, 12, 6))
        report.check("重复时 seq 递增", batch_id2 == "CELL_LINE_X-P5-20261206-02", batch_id2)

        # 记录传代 + 谱系
        child = database.generate_batch_id("CELL_LINE_X", 6, dt.date(2026, 12, 7))
        metrics = functions.reliability_metrics(good)
        label_fields = {
            "cell_line": "CELL_LINE_X",
            "passage": 6,
            "batch_id": child,
            "mix_type": "48.0+2.0",
            "volume": 50,
            "additive": "",
        }
        label_conf = dict(settings.get_settings().label)
        label_conf["out_dir"] = str(label_dir)
        label_path = functions.create_label(label_fields, label_conf)
        report.check("标签文件已生成", os.path.exists(label_path), label_path)
        with open(label_path, "rb") as handle:
            report.check("标签是 BMP", handle.read(2) == b"BM")
        inline_bmp = functions.label_bmp(
            ["TX#1 A DNA", "DNA 4.4µL", "稀释 213.4µL"], label_conf
        )
        report.check(
            "按需标签返回 BMP 字节",
            inline_bmp[:2] == b"BM" and len(inline_bmp) > 100,
            str(len(inline_bmp)),
        )

        action_id = database.record_passage(
            batch_id=child,
            cell_line="CELL_LINE_X",
            passage=6,
            on_date=dt.date(2026, 12, 7),
            operator="tester",
            parent_batch_id=batch_id,
            counts=good,
            metrics=metrics,
            verdict="OK",
            details="Normal",
            c2=c2_sun,
            v2=50,
            v1=recipe["v1"],
            medium=recipe["medium"],
            label_path=label_path,
            label_fields=label_fields,
        )
        report.check("动作已记录", action_id >= 1, str(action_id))

        batches = database.list_batches()
        report.check("批次列表 2 条", len(batches) == 2, str([b["batch_id"] for b in batches]))
        parent_of_child = next(
            (b.get("parent_batch_id") for b in batches if b["batch_id"] == child), None
        )
        report.check("父批次关系正确", parent_of_child == batch_id, str(parent_of_child))

        lineage = database.get_lineage(child)
        report.check("谱系能追溯", bool(lineage) and lineage[0]["batch_id"] == batch_id, str(lineage))

        count = database.get_count_record(action_id) or {}
        report.check(
            "计数记录可读",
            count.get("avg_density") and count.get("raw_counts") == good,
            str(count.get("raw_counts")),
        )

        actions = database.list_actions(batch_id=child)
        report.check("动作流水可读", bool(actions) and actions[0]["type"] == "SPLIT", str(actions))

        # 批次状态与谱系
        grandchild = database.generate_batch_id("CELL_LINE_X", 7, dt.date(2026, 12, 8))
        database.record_passage(
            batch_id=grandchild,
            cell_line="CELL_LINE_X",
            passage=7,
            on_date=dt.date(2026, 12, 8),
            parent_batch_id=child,
            close_parent=True,
            counts=good,
            metrics=metrics,
            verdict="OK",
            details="Normal",
            c2=c2_sun,
            v2=50,
            v1=recipe["v1"],
            medium=recipe["medium"],
        )
        parent_status = (database.get_batch(child) or {}).get("status")
        report.check("传代后父批次自动标为已用尽", parent_status == "CONSUMED", str(parent_status))

        report.check("手动改状态成功", database.update_batch_status(child, "CONTAMINATED"))
        report.check(
            "状态已生效", (database.get_batch(child) or {}).get("status") == "CONTAMINATED"
        )
        try:
            database.update_batch_status(child, "NOPE")
            report.check("非法状态被拒", False, "竟然没报错")
        except ValueError:
            report.check("非法状态被拒", True)
        report.check(
            "未知批次返回 False", database.update_batch_status("NOT-EXIST", "DEAD") is False
        )

        tree = database.get_tree(child)
        report.check(
            "谱系含 3 个节点",
            len(tree["nodes"]) == 3,
            str([n["batch_id"] for n in tree["nodes"]]),
        )
        report.check("谱系含 2 条边", len(tree["edges"]) == 2, str(len(tree["edges"])))
        report.check(
            "谱系带状态标签", tree["status_labels"].get("CONSUMED") == "已用尽", ""
        )

        # 批次编号模板
        report.check(
            "模板占位符解析",
            db_module.validate_batch_template("{type}{date}-{seq:02d}")
            == ["type", "date", "seq"],
        )
        rendered = database.render_batch_id(
            "{type}{date}-{seq:02d}",
            cell_line="CELL_LINE_X",
            passage=3,
            on_date=dt.date(2026, 12, 6),
            seq=3,
            culture_type="SUSP",
        )
        report.check("自定义模板渲染", rendered == "SUSP20261206-03", rendered)

        for bad in ("{nope}", "{seq!r}", "{seq.__class__}", "NO_FIELD", "{seq:{x}}"):
            try:
                db_module.validate_batch_template(bad)
                report.check(f"非法模板被拒 {bad}", False, "竟然通过了")
            except ValueError:
                report.check(f"非法模板被拒 {bad}", True)

        database.set_process_config(
            "batch.id_template", "{type}-{date}", effective_from="2026-12-06"
        )
        no_seq = database.generate_batch_id(
            "CELL_LINE_X", 3, dt.date(2026, 12, 6), culture_type="SUSP"
        )
        report.check("无 seq 模板首次可用", no_seq == "SUSP-20261206", no_seq)
        database.create_batch(no_seq, "CELL_LINE_X", 3)
        try:
            database.generate_batch_id(
                "CELL_LINE_X", 3, dt.date(2026, 12, 6), culture_type="SUSP"
            )
            report.check("无 seq 模板重复时报错", False, "竟然没报错")
        except ValueError as exc:
            report.check("无 seq 模板重复时报错", "不含 {seq}" in str(exc), str(exc))

        # 细胞用途 → 目标密度：输入归一化 + 算法桩
        plan_input = {
            "cell_line": "HEK293",
            "use_case": "转染",
            "log_phase_low": 0.3,
            "log_phase_high": 3.0,
            "expected_density": 2.5,
            "interval_days": 3,
            "current_density": 3.5,
            "target_volume_ml": 50,
        }
        normalized = density.normalize_inputs(plan_input)
        report.check(
            "密度输入天转小时",
            normalized["hours_until_sampling"] == 72,
            str(normalized["hours_until_sampling"]),
        )
        report.check(
            "密度输入保留单位",
            normalized["unit"] == "×10⁶ cells/mL",
            str(normalized["unit"]),
        )
        for bad_input, label in (
            ({**plan_input, "log_phase_low": 3.0, "log_phase_high": 1.0}, "密度上下限倒序被拒"),
            ({**plan_input, "interval_days": None, "hours_until_sampling": None}, "缺取样间隔被拒"),
            ({**plan_input, "expected_density": "abc"}, "非数字密度被拒"),
        ):
            try:
                density.normalize_inputs(bad_input)
                report.check(label, False, "竟然通过了")
            except ValueError:
                report.check(label, True)

        try:
            density.plan(plan_input)
            report.check("密度算法桩抛 NotImplementedError", False, "竟然没抛")
        except NotImplementedError:
            report.check("密度算法桩抛 NotImplementedError", True)

        # 算法接入后：结果合并、输入回显、告警拼接
        original_compute = density.compute_target_density
        try:
            density.compute_target_density = lambda inputs: {
                "target_density": 0.39,
                "fold": 6.35,
                "warnings": ["算法自己的提醒"],
            }
            planned = density.plan(plan_input)
            report.check(
                "算法结果被合并",
                planned["target_density"] == 0.39 and planned["fold"] == 6.35,
                str(planned.get("target_density")),
            )
            report.check(
                "算法告警被拼接",
                "算法自己的提醒" in (planned.get("warnings") or []),
                str(planned.get("warnings")),
            )
            report.check(
                "结果回显归一化输入",
                planned["inputs"]["hours_until_sampling"] == 72,
                str(planned["inputs"].get("hours_until_sampling")),
            )
        finally:
            density.compute_target_density = original_compute

        try:
            density.merge_result(normalized, {"target_density": 0})
            report.check("算法返回 0 密度被拒", False, "竟然通过了")
        except ValueError:
            report.check("算法返回 0 密度被拒", True)

        # 转染 DNA/PEI：默认值、每孔用量、总量与余量放大
        tx_defaults = transfection.defaults_from_config(cfg)
        report.check(
            "转染默认值来自配置",
            tx_defaults["dna_ug_per_vessel"] == 2.0
            and tx_defaults["pei_stock_mg_per_ml"] == 1.0
            and tx_defaults["vessel_label"] == "6 孔板",
            str(tx_defaults),
        )
        tx_input = {
            "vessel_label": "6 孔板",
            "vessels": 2,
            "cells_per_vessel": 2_000_000,
            "dna_ug_per_vessel": 2,
            "dna_stock_ug_per_ul": 1,
            "pei_stock_mg_per_ml": 1,
            "pei_dna_mass_ratio": 2,
            "complex_volume_ml": 0.2,
            "overage_percent": 10,
        }
        tx_recipe = transfection.calculate(tx_input)
        per_vessel = tx_recipe["per_vessel"]
        report.check(
            "转染每孔 DNA/PEI 体积",
            per_vessel["dna_volume_ul"] == 2.0
            and per_vessel["pei_ug"] == 4.0
            and per_vessel["pei_volume_ul"] == 4.0,
            str(per_vessel),
        )
        report.check(
            "转染稀释液 = 复合物体积 - DNA - PEI",
            per_vessel["diluent_volume_ul"] == 194.0,
            str(per_vessel["diluent_volume_ul"]),
        )
        report.check(
            "转染按 2 孔放大",
            tx_recipe["requested"]["dna_ug"] == 4.0
            and tx_recipe["requested"]["pei_volume_ul"] == 8.0
            and tx_recipe["requested"]["diluent_volume_ul"] == 388.0,
            str(tx_recipe["requested"]),
        )
        report.check(
            "转染按 10% 余量放大",
            tx_recipe["prepared"]["dna_ug"] == 4.4
            and tx_recipe["prepared"]["pei_volume_ul"] == 8.8
            and tx_recipe["prepared"]["diluent_volume_ul"] == 426.8,
            str(tx_recipe["prepared"]),
        )
        report.check(
            "转染细胞数只影响换算展示",
            per_vessel["dna_ug_per_million_cells"] == 1.0
            and tx_recipe["prepared"]["dna_ug"]
            == per_vessel["dna_ug"] * 2.2,
            str(per_vessel.get("dna_ug_per_million_cells")),
        )
        report.check(
            "转染结果回显输入",
            tx_recipe["inputs"]["vessels"] == 2
            and tx_recipe["inputs"]["overage_percent"] == 10.0,
            str(tx_recipe["inputs"]),
        )

        # 不同 PEI 母液浓度：PEI 体积按质量浓度换算
        concentrated = transfection.normalize_inputs(
            {**tx_input, "pei_stock_mg_per_ml": 2, "overage_percent": 0}
        )
        concentrated_recipe = transfection.compute_recipe(concentrated)
        report.check(
            "PEI 母液 2 mg/mL 时体积减半",
            concentrated_recipe["per_vessel"]["pei_volume_ul"] == 2.0
            and concentrated_recipe["per_vessel"]["diluent_volume_ul"] == 196.0,
            str(concentrated_recipe["per_vessel"]),
        )
        report.check(
            "未填余量按 0 处理",
            transfection.normalize_inputs(
                {**tx_input, "overage_percent": None}
            )["overage_percent"]
            == 0.0,
        )

        # 双管分液、复合物体积口径、移液下限与预稀释建议
        report.check(
            "转染双管稀释液各一半",
            per_vessel["tube_a_diluent_ul"] == 97.0
            and per_vessel["tube_b_diluent_ul"] == 97.0
            and per_vessel["tube_a_volume_ul"] == 99.0
            and per_vessel["tube_b_volume_ul"] == 101.0
            and per_vessel["final_volume_ul"] == 200.0,
            str(per_vessel),
        )
        report.check(
            "转染余量也放大双管分液",
            tx_recipe["prepared"]["tube_a_diluent_ul"] == 213.4
            and tx_recipe["prepared"]["tube_b_diluent_ul"] == 213.4
            and tx_recipe["prepared"]["final_volume_ul"] == 440.0,
            str(tx_recipe["prepared"]),
        )
        skewed = transfection.calculate(
            {
                **tx_input,
                "vessels": 1,
                "dna_diluent_share_percent": 25,
                "overage_percent": 0,
            }
        )
        report.check(
            "转染可按比例拆分稀释液",
            skewed["per_vessel"]["tube_a_diluent_ul"] == 48.5
            and skewed["per_vessel"]["tube_b_diluent_ul"] == 145.5,
            str(skewed["per_vessel"]),
        )
        per_tube = transfection.calculate(
            {
                **tx_input,
                "complex_volume_mode": "per_tube",
                "overage_percent": 0,
            }
        )
        report.check(
            "复合物体积口径 per_tube",
            per_tube["per_vessel"]["diluent_volume_ul"] == 400.0
            and per_tube["per_vessel"]["tube_a_diluent_ul"] == 200.0
            and per_tube["per_vessel"]["tube_b_diluent_ul"] == 200.0
            and per_tube["per_vessel"]["final_volume_ul"] == 406.0,
            str(per_tube["per_vessel"]),
        )
        report.check(
            "转染标准配方无移液告警",
            tx_recipe["warnings"] == [] and tx_recipe["dilution_advice"] == [],
            str(tx_recipe["warnings"]),
        )
        tiny = transfection.calculate(
            {
                **tx_input,
                "vessels": 1,
                "dna_ug_per_vessel": 0.1,
                "complex_volume_ml": 0.02,
                "overage_percent": 0,
            }
        )
        tiny_advice = {item["reagent"]: item for item in tiny["dilution_advice"]}
        report.check(
            "低于移液下限给出 DNA 预稀释建议",
            tiny_advice["dna"]["dilution_factor"] == 10
            and tiny_advice["dna"]["working_concentration"] == 0.1
            and tiny_advice["dna"]["prepare_volume_ul"] == 10.0
            and tiny_advice["dna"]["stock_volume_ul"] == 1.0
            and tiny_advice["dna"]["extra_volume_ul"] == 0.9
            and tiny_advice["dna"]["tube_diluent_after_ul"] == 8.95,
            str(tiny_advice.get("dna")),
        )
        report.check(
            "低于移液下限给出 PEI 预稀释建议",
            tiny_advice["pei"]["dilution_factor"] == 5
            and tiny_advice["pei"]["prepare_volume_ul"] == 5.0
            and any("低于移液下限" in warning for warning in tiny["warnings"]),
            str(tiny_advice.get("pei")),
        )
        thin_tube = transfection.calculate(
            {
                **tx_input,
                "vessels": 1,
                "dna_diluent_share_percent": 0.4,
                "overage_percent": 0,
            }
        )
        report.check(
            "单管稀释液过小只告警",
            any("DNA 管稀释液" in warning for warning in thin_tube["warnings"]),
            str(thin_tube["warnings"]),
        )

        # 板型预设：显式 preset 才生效，未知 id 被拒
        presets = {item["id"]: item for item in transfection.list_presets()}
        report.check(
            "板型预设含常用板型",
            {"6well", "12well", "24well", "96well", "dish10cm", "t25", "t75"}
            <= set(presets),
            str(sorted(presets)),
        )
        report.check(
            "96 孔板预设数值",
            presets["96well"]["vessel_label"] == "96 孔板"
            and presets["96well"]["dna_ug_per_vessel"] == 0.1
            and presets["96well"]["complex_volume_ml"] == 0.02,
            str(presets["96well"]),
        )
        report.check(
            "预设只返回可覆盖字段",
            transfection.preset_values("24well")
            == {
                "vessel_label": "24 孔板",
                "dna_ug_per_vessel": 0.5,
                "complex_volume_ml": 0.1,
            },
            str(transfection.preset_values("24well")),
        )
        try:
            transfection.preset_values("no_such_plate")
            report.check("未知板型预设被拒", False, "竟然通过了")
        except ValueError:
            report.check("未知板型预设被拒", True)

        # 一板多组：每组覆盖自己的字段，返回各组与合计
        grouped = transfection.calculate_groups(
            {**tx_input, "overage_percent": 0},
            [
                {"label": "A", "vessels": 2, "dna_ug_per_vessel": 2},
                {"label": "B", "vessels": 3, "dna_ug_per_vessel": 1},
            ],
        )
        report.check(
            "一板多组每组独立配方",
            [item["label"] for item in grouped["groups"]] == ["A", "B"]
            and grouped["groups"][0]["requested"]["dna_ug"] == 4.0
            and grouped["groups"][1]["requested"]["dna_ug"] == 3.0,
            str([(g["label"], g["requested"]["dna_ug"]) for g in grouped["groups"]]),
        )
        report.check(
            "一板多组返回合计",
            grouped["aggregate"]["requested"]["dna_ug"] == 7.0
            and grouped["aggregate"]["requested"]["vessels"] == 5.0,
            str(grouped["aggregate"]["requested"]),
        )
        report.check(
            "分组字段可覆盖复合物体积",
            transfection.calculate_groups(
                {**tx_input, "overage_percent": 0},
                [{"vessels": 1, "complex_volume_ml": 0.1}],
            )["groups"][0]["per_vessel"]["final_volume_ul"]
            == 100.0,
        )
        for bad_group, label in (
            ([], "空分组被拒"),
            (["not an object"], "分组必须是对象"),
            ([{"no_such_field": 1}], "分组未知字段被拒"),
        ):
            try:
                transfection.calculate_groups(tx_input, bad_group)
                report.check(label, False, "竟然通过了")
            except ValueError:
                report.check(label, True)

        tx_default_cfg = transfection.defaults_from_config({})
        report.check(
            "转染新配置键有默认值",
            tx_default_cfg["complex_volume_mode"] == "final"
            and tx_default_cfg["dna_diluent_share_percent"] == 50.0
            and tx_default_cfg["min_pipette_volume_ul"] == 1.0,
            str(tx_default_cfg),
        )
        try:
            transfection.defaults_from_config(
                {"transfection.complex_volume_mode": "bogus"}
            )
            report.check("非法复合物体积口径被拒", False, "竟然通过了")
        except ValueError:
            report.check("非法复合物体积口径被拒", True)

        for bad_tx, label in (
            ({**tx_input, "complex_volume_ml": 0.001}, "转染复合物体积不足被拒"),
            ({**tx_input, "vessels": 1.5}, "转染孔数非整数被拒"),
            ({**tx_input, "dna_ug_per_vessel": 0}, "转染 DNA 为 0 被拒"),
            ({**tx_input, "overage_percent": 101}, "转染余量超过 100% 被拒"),
            ({**tx_input, "cells_per_vessel": -1}, "转染负细胞数被拒"),
            ({**tx_input, "complex_volume_mode": "bogus"}, "非法复合物体积口径输入被拒"),
            ({**tx_input, "dna_diluent_share_percent": 101}, "DNA 管比例越界被拒"),
            ({**tx_input, "min_pipette_volume_ul": 0}, "移液下限为 0 被拒"),
        ):
            try:
                transfection.calculate(bad_tx)
                report.check(label, False, "竟然通过了")
            except ValueError:
                report.check(label, True)

        report.check(
            "转染默认值缺失时仍可兜底",
            transfection.defaults_from_config({})["pei_dna_mass_ratio"] == 2.0,
        )

        # 多瓶传代 + 生长实验（存储层）
        seed_id = "CORE-SEED-1"
        database.create_batch(seed_id, "CELL_LINE_X", 1)
        multi_metrics = functions.reliability_metrics(good)
        multi_outputs = [
            {
                "batch_id": "CORE-B1",
                "cell_line": "CELL_LINE_X",
                "passage": 2,
                "note": "",
                "condition": "低血清",
                "culture_type": "SUSP",
                "c2": 0.5,
                "v2": 50.0,
                "v1": 10.0,
                "medium_volume": 40.0,
                "mix_type": "40.0+10.0",
                "additive": "",
                "label_path": None,
                "label_fields": {},
            },
            {
                "batch_id": "CORE-B2",
                "cell_line": "CELL_LINE_X",
                "passage": 2,
                "note": "",
                "condition": "对照",
                "culture_type": "ADH",
                "c2": 0.3,
                "v2": 30.0,
                "v1": 3.6,
                "medium_volume": 26.4,
                "mix_type": "26.4+3.6",
                "additive": "",
                "label_path": None,
                "label_fields": {},
            },
        ]
        multi_action = database.record_passage_multi(
            parent_batch_id=seed_id,
            close_parent=False,
            counts=good,
            metrics=multi_metrics,
            verdict="OK",
            details="Normal",
            outputs=multi_outputs,
            action_date=dt.date(2026, 12, 19),
            operator="core-tester",
            note="multi",
        )
        multi_actions = database.list_actions(batch_id=seed_id)
        report.check(
            "多瓶 SPLIT 一个动作两个输出",
            bool(multi_actions)
            and multi_actions[0]["type"] == "SPLIT"
            and len(multi_actions[0]["outputs"]) == 2,
            str(multi_actions[:1])[:120],
        )
        report.check(
            "多瓶批次均已创建",
            database.get_batch("CORE-B1") is not None and database.get_batch("CORE-B2") is not None,
        )
        report.check(
            "多瓶条件进入 passage_bottle",
            (database.get_last_passage_bottle("CORE-B1") or {}).get("condition") == "低血清",
            str(database.get_last_passage_bottle("CORE-B1")),
        )
        growth_id = database.create_growth_experiment(
            name="存储层生长实验",
            cell_line="CELL_LINE_X",
            started_at="2026-12-19T09:00:00",
            planned_days=10,
            note="",
        )
        arm1 = database.add_growth_arm(growth_id, "CORE-B1", condition="低血清")
        arm2 = database.add_growth_arm(growth_id, "CORE-B2", condition="对照")
        report.check("生长实验创建并加两瓶", growth_id and arm1 and arm2)
        growth_metrics = functions.reliability_metrics(good)
        created_measurements = database.record_growth_measurements(
            experiment_id=growth_id,
            measured_at="2026-12-20T09:00:00",
            operator="core-tester",
            note="",
            rows=[
                {
                    "arm_id": arm1,
                    "batch_id": "CORE-B1",
                    "counts": good,
                    "metrics": growth_metrics,
                    "verdict": "NORMAL",
                    "message": "Normal",
                    "note": "",
                }
            ],
        )
        report.check("生长测量落库", len(created_measurements) == 1)
        report.check(
            "同一天可以再记一次",
            len(
                database.record_growth_measurements(
                    experiment_id=growth_id,
                    measured_at="2026-12-20T17:00:00",
                    operator="core-tester",
                    note="",
                    rows=[
                        {
                            "arm_id": arm1,
                            "batch_id": "CORE-B1",
                            "counts": [2.0, 3.0, 2.2, 2.8],
                            "metrics": functions.reliability_metrics([2.0, 3.0, 2.2, 2.8]),
                            "verdict": "WARNING",
                            "message": "Warning: test",
                            "note": "",
                        }
                    ],
                )
            )
            == 1,
        )
        growth_measurements = database.list_growth_measurements(growth_id)
        report.check(
            "生长测量可查且保留失败判定",
            len(growth_measurements) == 2
            and {item["verdict"] for item in growth_measurements} == {"NORMAL", "WARNING"},
            str([(item["verdict"], item["measured_at"]) for item in growth_measurements]),
        )
        growth_experiment = database.get_growth_experiment(growth_id)
        report.check(
            "生长实验统计瓶数与测量数",
            growth_experiment
            and growth_experiment["arm_count"] == 2
            and growth_experiment["measurement_count"] == 2,
            str(growth_experiment),
        )

        # 转染记录：TRANSFECT 动作、输出批次、配方快照与谱系
        database.create_batch("CORE-TX-SRC", "CELL_LINE_X", 5)
        tx_record_recipe = transfection.calculate(
            {**tx_input, "overage_percent": 0}
        )
        tx_record_recipe_json = {
            key: tx_record_recipe[key]
            for key in (
                "per_vessel",
                "requested",
                "prepared",
                "units",
                "warnings",
                "dilution_advice",
            )
        }
        tx_record = database.record_transfection(
            batch_id="CORE-TX-SRC",
            output_batch_id="CORE-TX-OUT",
            vessel_label="6 孔板",
            performed_at="2026-12-21",
            operator="tx-tester",
            note="core record",
            action_note="转染 6 孔板，1 组，共 2 孔",
            dna_lot="DNA-LOT-1",
            pei_lot="PEI-LOT-2",
            config_snapshot={
                "date": "2026-12-21",
                "defaults": {"dna_ug_per_vessel": 2.0},
            },
            groups=[
                {
                    "label": "A",
                    "inputs": tx_record_recipe["inputs"],
                    "recipe": tx_record_recipe_json,
                }
            ],
        )
        report.check(
            "转染记录返回动作与批次",
            tx_record["run_id"] == 1
            and tx_record["action_id"] > 0
            and tx_record["output_batch_id"] == "CORE-TX-OUT",
            str(tx_record),
        )
        tx_output_batch = database.get_batch("CORE-TX-OUT")
        report.check(
            "转染输出批次继承细胞系与代次",
            tx_output_batch
            and tx_output_batch["cell_line"] == "CELL_LINE_X"
            and tx_output_batch["passage"] == 5
            and "转染自 CORE-TX-SRC" in (tx_output_batch.get("note") or ""),
            str(tx_output_batch),
        )
        source_actions = database.list_actions(batch_id="CORE-TX-SRC")
        transfection_action = next(
            (item for item in source_actions if item["type"] == "TRANSFECT"), None
        )
        report.check(
            "转染动作写入 INPUT/OUTPUT 边",
            transfection_action is not None
            and "CORE-TX-SRC" in transfection_action["inputs"]
            and "CORE-TX-OUT" in transfection_action["outputs"]
            and transfection_action["operator"] == "tx-tester",
            str(transfection_action),
        )
        tx_tree = database.get_tree("CORE-TX-SRC")
        report.check(
            "转染出现在批次谱系",
            any(
                edge["from"] == "CORE-TX-SRC"
                and edge["to"] == "CORE-TX-OUT"
                and edge["type"] == "TRANSFECT"
                for edge in tx_tree.get("edges", [])
            ),
            str(tx_tree.get("edges")),
        )
        stored_tx = database.get_transfection_run(tx_record["run_id"])
        report.check(
            "转染配方快照可回溯",
            stored_tx
            and stored_tx["dna_lot"] == "DNA-LOT-1"
            and stored_tx["pei_lot"] == "PEI-LOT-2"
            and stored_tx["config"]["defaults"]["dna_ug_per_vessel"] == 2.0
            and stored_tx["groups"][0]["recipe"]["prepared"]["dna_ug"] == 4.0,
            str(stored_tx)[:300],
        )
        report.check(
            "转染列表按批次可查",
            len(database.list_transfection_runs(batch_id="CORE-TX-SRC")) == 1
            and len(database.list_transfection_runs(batch_id="CORE-TX-OUT")) == 1,
        )
        tx_group_id = stored_tx["groups"][0]["group_id"]
        ef_values = [80, 82, 78]
        vi_values = [90, 92]
        tx_measurement = database.record_transfection_measurement(
            run_id=tx_record["run_id"],
            group_id=tx_group_id,
            measured_at="2026-12-22T10:00:00",
            hours_after=48,
            efficiency_values=ef_values,
            viability_values=vi_values,
            efficiency_metrics=functions.reliability_metrics(ef_values),
            viability_metrics=functions.reliability_metrics(vi_values),
            efficiency_verdict="NORMAL",
            viability_verdict="NORMAL",
            method="flow",
            note="core measurement",
            operator="tx-tester",
        )
        report.check(
            "转染读数落库",
            tx_measurement["efficiency_avg"] == 80.0
            and tx_measurement["viability_avg"] == 91.0
            and tx_measurement["efficiency_values"] == [80.0, 82.0, 78.0]
            and abs(tx_measurement["efficiency_rd"] - 1 / 60) < 1e-9
            and tx_measurement["efficiency_cv"] == 0.025
            and tx_measurement["group_label"] == "A",
            str(tx_measurement)[:300],
        )
        report.check(
            "转染读数按记录可查",
            len(database.list_transfection_measurements(tx_record["run_id"])) == 1
            and database.get_transfection_measurement(
                tx_measurement["measurement_id"]
            )["hours_after"] == 48.0,
        )
        for bad_measurement, label in (
            (
                {
                    "run_id": tx_record["run_id"],
                    "group_id": tx_group_id,
                    "measured_at": "2026-12-22",
                    "efficiency_values": [],
                    "viability_values": [],
                },
                "转染读数至少一项被拒",
            ),
            (
                {
                    "run_id": tx_record["run_id"],
                    "group_id": 99999,
                    "measured_at": "2026-12-22",
                    "efficiency_values": [80],
                },
                "转染读数分组归属被校验",
            ),
        ):
            try:
                database.record_transfection_measurement(**bad_measurement)
                report.check(label, False, "竟然通过了")
            except ValueError:
                report.check(label, True)
        tx_no_output = database.record_transfection(
            batch_id="CORE-TX-SRC",
            output_batch_id=None,
            vessel_label="6 孔板",
            performed_at="2026-12-22",
            operator="tx-tester",
            note="",
            groups=[
                {
                    "label": "B",
                    "inputs": tx_record_recipe["inputs"],
                    "recipe": tx_record_recipe_json,
                }
            ],
        )
        no_output_action = next(
            (
                item
                for item in database.list_actions(batch_id="CORE-TX-SRC")
                if item["action_id"] == tx_no_output["action_id"]
            ),
            {},
        )
        report.check(
            "转染可以不建输出批次",
            tx_no_output["output_batch_id"] is None
            and no_output_action.get("type") == "TRANSFECT"
            and no_output_action.get("outputs") == [],
            str(no_output_action),
        )
        try:
            database.record_transfection(
                batch_id="CORE-TX-SRC",
                output_batch_id=None,
                vessel_label="6 孔板",
                performed_at="2026-12-22",
                groups=[],
            )
            report.check("转染记录必须有配方", False, "竟然通过了")
        except ValueError:
            report.check("转染记录必须有配方", True)

        # 转染实验方案：长表 CSV、共转染、稀释/浓缩、按每 10^6 细胞计算 DNA
        plan_settings = {
            "pei_stock_mg_per_ml": 1.0,
            "pei_dna_mass_ratio": 2.0,
            "complex_volume_mode": "final",
            "dna_diluent_share_percent": 50,
            "overage_percent": 0,
            "min_pipette_volume_ul": 1.0,
        }
        plan_csv = transfection_plan.template_csv()
        parsed_conditions = transfection_plan.parse_conditions_csv(
            plan_csv, plan_settings, "HEK293"
        )
        report.check(
            "方案长表 CSV 按条件聚合共转染质粒",
            len(parsed_conditions) == 2
            and [item["condition_id"] for item in parsed_conditions] == ["A", "B"]
            and len(parsed_conditions[0]["plasmids"]) == 2
            and len(parsed_conditions[1]["plasmids"]) == 1
            and parsed_conditions[0]["plasmids"][1]["name"] == "pBFP",
            str([(item["condition_id"], len(item["plasmids"])) for item in parsed_conditions]),
        )
        built_plan = transfection_plan.build_plan(
            {
                "name": "核心方案",
                "planned_at": "2026-12-30",
                "cell_line": "HEK293",
                "operator": "plan-tester",
                "measured_density": 2.0,
                "csv_text": plan_csv,
            },
            plan_settings,
        )
        computed_plan = transfection_plan.compute_plan(built_plan)
        calc_a = computed_plan["conditions"][0]["calculation"]
        calc_b = computed_plan["conditions"][1]["calculation"]
        report.check(
            "方案按实测密度决定稀释并算细胞悬液",
            calc_a["adjustment"] == "dilute"
            and calc_a["cell_stock_volume_ml"] == 1.5
            and calc_a["medium_to_add_ml"] == 4.5
            and calc_a["cells_per_well"] == 1_000_000.0
            and abs(calc_a["host_medium_total_ml"] - 10.5) < 1e-9,
            str({k: calc_a.get(k) for k in ("adjustment", "cell_stock_volume_ml", "medium_to_add_ml", "cells_per_well")}),
        )
        report.check(
            "共转染 DNA 按每 10^6 细胞分别计算",
            abs(calc_a["dna_ug_per_well_total"] - 0.75) < 1e-9
            and abs(calc_a["plasmids"][0]["dna_ug_per_well"] - 0.5) < 1e-9
            and abs(calc_a["plasmids"][1]["dna_ug_per_well"] - 0.25) < 1e-9
            and abs(calc_a["pei_ug_per_well"] - 1.5) < 1e-9
            and calc_a["plasmids"][0]["dna_stock_volume_ul_per_well"] == 0.5,
            str(calc_a.get("plasmids")),
        )
        report.check(
            "条件级 PEI/余量覆盖生效",
            calc_b["adjustment"] == "dilute"
            and abs(calc_b["cell_stock_volume_ml"] - 3.3) < 1e-9
            and abs(calc_b["dna_ug_per_well_total"] - 1.0) < 1e-9
            and abs(calc_b["dna_ug_prepared_total"] - 3.3) < 1e-9
            and abs(calc_b["pei_ug_per_well"] - 3.0) < 1e-9
            and abs(calc_b["pei_ug_prepared"] - 9.9) < 1e-9,
            str({k: calc_b.get(k) for k in ("dna_ug_per_well_total", "dna_ug_prepared_total", "pei_ug_per_well")}),
        )
        report.check(
            "方案合计与告警",
            computed_plan["totals"]["condition_count"] == 2
            and computed_plan["totals"]["wells"] == 6
            and abs(computed_plan["totals"]["cell_stock_volume_ml"] - 4.8) < 1e-9
            and abs(computed_plan["totals"]["host_medium_ml"] - 20.4) < 1e-9
            and abs(computed_plan["totals"]["dna_ug_prepared"] - 5.55) < 1e-9
            and any("pBFP" in item for item in calc_a["warnings"]),
            str(computed_plan["totals"]),
        )
        provisional_plan = transfection_plan.compute_plan(
            {**built_plan, "measured_density": None}
        )
        report.check(
            "方案未计数时按目标暂算并标记",
            provisional_plan["provisional"] is True
            and provisional_plan["conditions"][0]["calculation"]["provisional"] is True
            and any("尚未录入计数" in item for item in provisional_plan["warnings"]),
            str(provisional_plan["warnings"]),
        )
        concentrated_plan = transfection_plan.compute_plan(
            {**built_plan, "measured_density": 0.25}
        )
        conc_a = concentrated_plan["conditions"][0]["calculation"]
        report.check(
            "实测密度低于目标时给出浓缩与去上清体积",
            conc_a["adjustment"] == "concentrate"
            and conc_a["cell_stock_volume_ml"] == 12.0
            and conc_a["medium_to_add_ml"] == 6.0
            and conc_a["supernatant_removed_ml"] == 6.0
            and conc_a["cells_per_well"] == 1_000_000.0,
            str({k: conc_a.get(k) for k in ("adjustment", "cell_stock_volume_ml", "medium_to_add_ml", "supernatant_removed_ml")}),
        )
        no_adjust = transfection_plan.compute_condition(
            {**built_plan["conditions"][0], "adjust_density": False}, 2.0
        )["calculation"]
        report.check(
            "不调整时按实测密度重算实际 DNA",
            no_adjust["adjustment"] == "no_adjust"
            and no_adjust["cells_per_well"] == 4_000_000.0
            and abs(no_adjust["dna_ug_per_well_total"] - 3.0) < 1e-9,
            str({k: no_adjust.get(k) for k in ("adjustment", "cells_per_well", "dna_ug_per_well_total")}),
        )

        minimal_header = (
            "condition_id,target_density_x1e6_per_ml,seeded_volume_ml,"
            "medium_volume_ml,wells,complex_volume_ml,plasmid_name,"
            "dna_ug_per_million_cells,dna_stock_ug_per_ul\n"
        )
        for bad_csv, label in (
            ("condition_id,plasmid_name\nA,pGFP\n", "方案 CSV 缺必需列被拒"),
            (
                minimal_header
                + "A,0.5,2,2,3,0.2,pGFP,0.5,1\nA,0.5,2,2,4,0.2,pBFP,0.25,1\n",
                "方案 CSV 条件字段冲突被拒",
            ),
            (
                minimal_header + "A,0.5,2,2,3,0.2,pGFP,0.5,1\nA,0.5,2,2,3,0.2,pGFP,0.25,1\n",
                "方案 CSV 质粒重复被拒",
            ),
        ):
            try:
                transfection_plan.parse_conditions_csv(
                    bad_csv, plan_settings, "HEK293"
                )
                report.check(label, False, "竟然通过了")
            except ValueError:
                report.check(label, True)

        plan_record = database.create_transfection_plan(
            name=built_plan["name"],
            planned_at=built_plan["planned_at"],
            cell_line=built_plan["cell_line"],
            operator=built_plan["operator"],
            note=built_plan["note"],
            measured_density=built_plan["measured_density"],
            measured_at=built_plan["measured_at"],
            stock_volume_ml=built_plan["stock_volume_ml"],
            settings=built_plan["settings"],
            conditions=built_plan["conditions"],
        )
        stored_plan = database.get_transfection_plan(plan_record["plan_id"])
        report.check(
            "转染方案落库并可读回",
            stored_plan
            and stored_plan["name"] == "核心方案"
            and len(stored_plan["conditions"]) == 2
            and stored_plan["settings"]["pei_dna_mass_ratio"] == 2.0
            and stored_plan["run_id"] is None,
            str(stored_plan)[:200],
        )
        listed_plans = database.list_transfection_plans()
        report.check(
            "转染方案列表含条件/质粒计数",
            len(listed_plans) == 1
            and listed_plans[0]["condition_count"] == 2
            and listed_plans[0]["plasmid_count"] == 3,
            str(listed_plans[:1])[:200],
        )
        updated_plan = database.update_transfection_plan(
            plan_record["plan_id"], {"measured_density": 1.5}
        )
        report.check(
            "转染方案可更新计数结果",
            updated_plan and updated_plan["measured_density"] == 1.5,
            str(updated_plan)[:160],
        )
        report.check(
            "方案更新后 DNA 重算基础正确",
            abs(
                transfection_plan.compute_plan(updated_plan)["conditions"][0][
                    "calculation"
                ]["cell_stock_volume_ml"]
                - 2.0
            )
            < 1e-9,
            str(
                transfection_plan.compute_plan(updated_plan)["conditions"][0][
                    "calculation"
                ]["cell_stock_volume_ml"]
            ),
        )
        recorded_plan = database.mark_transfection_plan_recorded(
            plan_record["plan_id"], 999
        )
        report.check(
            "方案可标记为已保存为转染记录",
            recorded_plan
            and recorded_plan["run_id"] == 999
            and recorded_plan["status"] == "RECORDED",
            str(recorded_plan)[:160],
        )

        export_rows = transfection_plan_export.flatten_rows(computed_plan)
        csv_bytes = transfection_plan_export.csv_bytes(computed_plan)
        xlsx_bytes = transfection_plan_export.xlsx_bytes(computed_plan)
        import openpyxl

        workbook = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
        report.check(
            "方案导出 CSV 按条件-质粒展开",
            len(export_rows) == 3
            and export_rows[0]["plan_name"] == "核心方案"
            and export_rows[0]["condition_id"] == "A"
            and export_rows[0]["plasmid_name"] == "pGFP"
            and export_rows[1]["plasmid_name"] == "pBFP",
            str([(row["condition_id"], row.get("plasmid_name")) for row in export_rows]),
        )
        report.check(
            "方案导出 CSV 带 BOM 与元数据",
            csv_bytes.startswith(b"\xef\xbb\xbf")
            and "核心方案".encode("utf-8") in csv_bytes
            and b"dna_stock_volume_ul_prepared" in csv_bytes,
        )
        report.check(
            "方案导出 XLSX 含三个工作表",
            {"实验信息", "条件汇总", "质粒明细"} <= set(workbook.sheetnames)
            and workbook["条件汇总"].max_row == 3
            and workbook["质粒明细"].max_row == 4,
            str(workbook.sheetnames),
        )

        seven_header = minimal_header
        seven_rows = "\n".join(
            f"{chr(65 + index)},0.5,2,2,2,0.2,p{index},0.5,1.0"
            for index in range(7)
        )
        seven_plan = transfection_plan.compute_plan(
            transfection_plan.build_plan(
                {
                    "name": "七条件方案",
                    "planned_at": "2026-12-30",
                    "cell_line": "HEK293",
                    "measured_density": 2.0,
                    "csv_text": seven_header + seven_rows + "\n",
                },
                plan_settings,
            )
        )
        seven_plan["plan_id"] = 7
        sheet_html = transfection_plan_page.render_sheet(seven_plan)
        detail_html = transfection_plan_page.render_detail(seven_plan)
        report.check(
            "操作指导表每页 6 个条件框并自动分页",
            sheet_html.count('class="sheet-page"') == 2
            and sheet_html.count('class="tx-box"') == 7
            and "转染操作指导表" in sheet_html
            and "第 1/2 页" in sheet_html,
            f"{sheet_html.count('class=\"sheet-page\"')} / {sheet_html.count('class=\"tx-box\"')}",
        )
        report.check(
            "方案详情页展示条件与导出入口",
            "条件 A" in detail_html
            and "导出 CSV" in detail_html
            and "重新导入条件" in detail_html
            and "细胞悬液取用量" in detail_html,
        )

        # CHO 项目：宽表设计、18 条件、3 组、10 mL 管、双质粒、每管最终体积与过程追踪
        wide_csv = "节点编号,细胞密度,DNA用量,mDNA:mPEI\n"
        node_no = 0
        for target_density in (2, 6):
            for total_dose in (0.5, 1.0, 1.5):
                for ratio in ("1:1", "1:3", "1:5"):
                    node_no += 1
                    wide_csv += f"{node_no},{target_density},{total_dose},{ratio}\n"
        project_form = dict(project.project_form_defaults())
        project_form.update(
            {
                "name": "CHO 瞬转小试",
                "cell_line": "CHO",
                "vessel_type": "tube",
                "vessel_label": "生物反应管",
                "seeded_volume_ml": "10",
                "medium_volume_ml": "0",
                "complex_volume_ml": "0.5",
                "complex_volume_mode": "per_tube_final",
                "plasmid_a_name": "质粒A（轻链）",
                "plasmid_a_target": "抗体轻链",
                "plasmid_b_name": "质粒B（重链）",
                "plasmid_b_target": "抗体重链",
                "fixed_sop": project.DEFAULT_FIXED_SOP,
                "group_1_date": "2026-12-31",
                "group_1_prefix": "TF-20260101",
                "group_1_count": "18",
                "group_2_date": "2027-01-05",
                "group_2_prefix": "TF20260108",
                "group_2_count": "18",
                "group_3_date": "2027-01-07",
                "group_3_prefix": "TF20260115",
                "group_3_count": "18",
            }
        )
        project_form["design_csv"] = wide_csv
        project_form["group_1_passage"] = "P12"
        project_form["group_1_media_lot"] = "M20261230"
        project_form["group_1_shaker"] = "S1"
        project_fields, project_groups = project.parse_project_form(project_form)
        report.check(
            "CHO 项目数据是 10 mL 生物反应管与每管 0.5 mL 复合物",
            project_fields["cell_line"] == "CHO"
            and project_fields["seeded_volume_ml"] == 10.0
            and project_fields["vessel_type"] == "tube"
            and project_fields["complex_volume_ml"] == 0.5
            and project_fields["complex_volume_mode"] == "per_tube_final",
            str({k: project_fields[k] for k in ("cell_line", "seeded_volume_ml", "vessel_type", "complex_volume_ml", "complex_volume_mode")}),
        )
        report.check(
            "项目生成 3 个实验组与 18 个基础批次号",
            len(project_groups) == 3
            and project_groups[0]["batch_ids"][0] == "TF-20260101-1"
            and project_groups[0]["batch_ids"][-1] == "TF-20260101-18"
            and project_groups[1]["batch_ids"][0] == "TF20260108-1"
            and project_groups[2]["batch_ids"][0] == "TF20260115-1",
            str([(g["group_no"], len(g["batch_ids"]), g["batch_ids"][0]) for g in project_groups]),
        )
        created_project = database.create_project(
            **project_fields, groups=project_groups
        )
        project_row = database.get_project(created_project["project_id"])
        project_group_rows = database.list_project_groups(
            created_project["project_id"]
        )
        with database.tx() as conn:
            conn.execute(
                "UPDATE project SET plasmids_json = '[]' WHERE project_id = ?",
                (created_project["project_id"],),
            )
            database._backfill_project_plasmids(conn)
        project_row = database.get_project(created_project["project_id"])
        report.check(
            "旧 A/B 项目数据自动回填质粒列表",
            len(project_row.get("plasmids") or []) == 2
            and project_row["plasmids"][0]["name"] == "质粒A（轻链）"
            and project_row["plasmids"][1]["name"] == "质粒B（重链）",
        )
        cho_plan_id = project.create_plan_for_group(
            database, project_row, project_group_rows[0]
        )
        cho_plan = database.get_transfection_plan(cho_plan_id)
        cho_plan["project"] = project_row
        cho_plan["group"] = project_group_rows[0]
        cho_computed = transfection_plan.compute_plan(cho_plan)
        cho_first = cho_computed["conditions"][0]
        cho_last = cho_computed["conditions"][17]
        cho_first_calc = cho_first["calculation"]
        cho_last_calc = cho_last["calculation"]
        report.check(
            "CHO 方案 18 条件、双质粒与批次号",
            len(cho_computed["conditions"]) == 18
            and cho_first["batch_id"] == "TF-20260101-1"
            and cho_last["batch_id"] == "TF-20260101-18"
            and [
                item["name"] for item in cho_first["plasmids"]
            ]
            == ["质粒A（轻链）", "质粒B（重链）"]
            and all(
                abs(item["dna_ug_per_million_cells"] - 0.25) < 1e-9
                for item in cho_first["plasmids"]
            ),
            str([(c["condition_id"], c.get("batch_id"), len(c.get("plasmids") or [])) for c in cho_computed["conditions"][:2]]),
        )
        three_form = dict(project_form)
        for index, (name, ratio) in enumerate(
            (("质粒X", "1"), ("质粒Y", "2"), ("质粒Z", "3"))
        ):
            three_form[f"plasmid_name_{index}"] = name
            three_form[f"plasmid_target_{index}"] = f"目标{index + 1}"
            three_form[f"plasmid_stock_{index}"] = "1.0"
            three_form[f"plasmid_ratio_{index}"] = ratio
        three_fields, three_groups = project.parse_project_form(three_form)
        three_plan = project.build_plan_from_project(
            {**three_fields, "project_id": project_row["project_id"]},
            {
                **three_groups[0],
                "group_id": project_group_rows[0]["group_id"],
            },
        )
        one_form = dict(project_form)
        one_form["plasmid_name_0"] = "单质粒"
        one_form["plasmid_target_0"] = "目标"
        one_form["plasmid_stock_0"] = "1.0"
        one_form["plasmid_ratio_0"] = "1"
        one_fields, one_groups = project.parse_project_form(one_form)
        one_plan = project.build_plan_from_project(
            {**one_fields, "project_id": project_row["project_id"]},
            {
                **one_groups[0],
                "group_id": project_group_rows[0]["group_id"],
            },
        )
        report.check(
            "质粒组分支持 1 个与 3 个（可变长列表）",
            len(three_fields["plasmids"]) == 3
            and len(one_fields["plasmids"]) == 1
            and len(three_plan["conditions"][0]["plasmids"]) == 3
            and len(one_plan["conditions"][0]["plasmids"]) == 1
            and abs(
                sum(
                    item["dna_ug_per_million_cells"]
                    for item in three_plan["conditions"][0]["plasmids"]
                )
                - 0.5
            )
            < 1e-5
            and abs(
                sum(
                    item["dna_ug_per_million_cells"]
                    for item in one_plan["conditions"][0]["plasmids"]
                )
                - 0.5
            )
            < 1e-5,
            "1/3 质粒组分均能按质量比拆分",
        )
        report.check(
            "每管最终 0.5 mL：10 mL 体系下 18 条件均为 500/500 µL",
            cho_computed["totals"]["error_count"] == 0
            and abs(cho_first_calc["dna_ug_per_well_total"] - 10.0) < 1e-9
            and abs(cho_first_calc["dna_tube_volume_ul_prepared"] - 500.0) < 1e-9
            and abs(cho_first_calc["pei_tube_volume_ul_prepared"] - 500.0) < 1e-9
            and abs(cho_last_calc["dna_ug_per_well_total"] - 90.0) < 1e-9
            and abs(cho_last_calc["pei_ug_per_well"] - 450.0) < 1e-9
            and abs(cho_last_calc["dna_tube_volume_ul_prepared"] - 500.0) < 1e-9
            and abs(cho_last_calc["pei_tube_volume_ul_prepared"] - 500.0) < 1e-9
            and abs(cho_first_calc["final_volume_ul_per_well"] - 1000.0) < 1e-9,
            str({
                "first": {k: cho_first_calc.get(k) for k in ("dna_ug_per_well_total", "dna_tube_volume_ul_prepared", "pei_tube_volume_ul_prepared")},
                "last": {k: cho_last_calc.get(k) for k in ("dna_ug_per_well_total", "pei_ug_per_well", "dna_tube_volume_ul_prepared", "pei_tube_volume_ul_prepared")},
            }),
        )
        cho_sheet = transfection_plan_page.render_sheet(cho_computed)
        cho_detail = transfection_plan_page.render_detail(cho_computed)
        report.check(
            "CHO 操作表 18 框 3 页，显示管单位、批次号与固定 SOP",
            cho_sheet.count('class="sheet-page"') == 3
            and cho_sheet.count('class="tx-box') == 18
            and "TF-20260101-18" in cho_sheet
            and "每管" in cho_sheet
            and "DNA 加入 PEI" in cho_sheet
            and "24 h 补料 1.1 mL/管" in cho_sheet,
            f"pages={cho_sheet.count('class=\"sheet-page\"')} boxes={cho_sheet.count('class=\"tx-box')}",
        )
        report.check(
            "CHO 方案详情显示项目、组、管单位与过程追踪入口",
            "项目与实验组" in cho_detail
            and "CHO" in cho_detail
            and "TF-20260101-1" in cho_detail
            and "生物反应管" in cho_detail
            and f"/transfection/plans/{cho_plan_id}/process" in cho_detail,
        )
        edit_form = project.project_edit_form(project_row, project_group_rows)
        edit_form["plasmids"][0]["dna_stock_ug_per_ul"] = "2.0"
        edit_form["group_1_passage"] = "P13"
        report.check(
            "未执行项目可进入编辑",
            database.project_is_editable(project_row["project_id"]) is True,
        )
        updated_project = project.edit_project(
            database, project_row["project_id"], edit_form
        )
        edited_group = database.get_project_group(
            project_group_rows[0]["group_id"]
        )
        edited_plan = database.get_transfection_plan(cho_plan_id)
        edited_plan["project"] = updated_project
        edited_plan["group"] = edited_group
        cho_computed = transfection_plan.compute_plan(edited_plan)
        cho_first = cho_computed["conditions"][0]
        cho_last = cho_computed["conditions"][17]
        cho_first_calc = cho_first["calculation"]
        cho_last_calc = cho_last["calculation"]
        report.check(
            "未执行项目编辑后更新组并重算方案",
            updated_project["dna_stock_a_ug_per_ul"] == 2.0
            and edited_group["cell_passage"] == "P13"
            and abs(
                cho_first["plasmids"][0]["dna_stock_ug_per_ul"] - 2.0
            )
            < 1e-9,
        )
        process_rows = database.upsert_transfection_process_rows(
            cho_plan_id,
            project_group_rows[0]["group_id"],
            [
                {
                    "condition_id": "N01",
                    "batch_id": "TF-20260101-1",
                    "d1_density": "4.1",
                    "d35_viability": "95.0",
                    "harvest_density": "9.5",
                    "titer_mg_per_l": "120.5",
                    "purity_percent": "98.2",
                    "feed_volume_ml": "1.1",
                }
            ],
        )
        report.check(
            "过程追踪按条件保存并可读回",
            len(process_rows) == 1
            and process_rows[0]["condition_id"] == "N01"
            and process_rows[0]["batch_id"] == "TF-20260101-1"
            and process_rows[0]["titer_mg_per_l"] == 120.5,
            str(process_rows[:1]),
        )
        first_measure = database.add_transfection_process_measurement(
            cho_plan_id,
            group_id=project_group_rows[0]["group_id"],
            condition_id="N01",
            batch_id="TF-20260101-1",
            stage="D1",
            measured_at="2026-12-31",
            density=4.1,
            viability=97.0,
            diameter=12.5,
        )
        second_measure = database.add_transfection_process_measurement(
            cho_plan_id,
            group_id=project_group_rows[0]["group_id"],
            condition_id="N01",
            batch_id="TF-20260101-1",
            stage="D1",
            measured_at="2026-12-31",
            density=4.3,
            viability=98.0,
            diameter=12.7,
        )
        measures = database.list_transfection_process_measurements(cho_plan_id)
        measure_html = transfection_process_page.render_measurements(
            cho_computed, measures
        )
        report.check(
            "过程同一天可多次测量并显示均值和 CV",
            first_measure["sample_no"] == 1
            and second_measure["sample_no"] == 2
            and len(measures) == 2
            and "4.2" in measure_html
            and "CV%" in measure_html
            and database.count_transfection_process_measurements(cho_plan_id) == 2
            and database.project_is_editable(project_row["project_id"]) is False
            and next(
                item
                for item in database.list_projects(limit=200)
                if item["project_id"] == project_row["project_id"]
            )["executed_plan_count"]
            == 1,
            str(measures),
        )
        deleted = database.delete_transfection_process_measurement(
            cho_plan_id, second_measure["measurement_id"]
        )
        report.check(
            "过程多次测量可删除",
            deleted
            and len(database.list_transfection_process_measurements(cho_plan_id)) == 1,
        )
        basic_metrics = basic_count_page.compute_metrics(
            database, [2.4, 2.6], "2026-12-31"
        )
        basic_row = database.create_basic_count(
            raw_counts=[2.4, 2.6],
            measured_at="2026-12-31",
            batch_id="TF-20260101-1",
            cell_line="CHO",
            sample_name="第1组 N01",
            **basic_metrics,
        )
        report.check(
            "基础计数独立保存并计算均值/判定",
            basic_row["count_id"] == 1
            and basic_row["raw_counts"] == [2.4, 2.6]
            and abs(basic_row["avg_density"] - 2.5) < 1e-9
            and basic_row["sample_name"] == "第1组 N01"
            and basic_row["verdict"],
            str(basic_row),
        )
        dilution = density_adjust.operation(2.0, 3.0, 10.0, 0.1)
        concentration = density_adjust.operation(6.0, 3.0, 10.0, 0.1)
        within = density_adjust.operation(2.0, 2.05, 10.0, 0.1)
        report.check(
            "密度调整给出稀释/浓缩体积与项目容差判定",
            dilution["action"] == "dilute"
            and abs(dilution["stock_volume_ml"] - 20.0 / 3.0) < 1e-9
            and abs(dilution["medium_volume_ml"] - 10.0 / 3.0) < 1e-9
            and concentration["action"] == "concentrate"
            and abs(concentration["stock_volume_ml"] - 20.0) < 1e-9
            and abs(concentration["medium_volume_ml"] - 10.0) < 1e-9
            and abs(concentration["supernatant_removed_ml"] - 10.0) < 1e-9
            and within["status"] == "READY",
        )
        cho_computed["process"] = process_rows
        cho_workbook = openpyxl.load_workbook(
            io.BytesIO(transfection_plan_export.xlsx_bytes(cho_computed))
        )
        report.check(
            "CHO XLSX 导出增加过程追踪工作表",
            "过程追踪" in cho_workbook.sheetnames
            and cho_workbook["过程追踪"].max_row == 2,
            str(cho_workbook.sheetnames),
        )
        group2_plan_id = project.create_plan_for_group(
            database, project_row, project_group_rows[1]
        )
        group2_plan = database.get_transfection_plan(group2_plan_id)
        report.check(
            "第 2 组可独立生成方案并使用自己的批次号",
            group2_plan["group_id"] == project_group_rows[1]["group_id"]
            and group2_plan["conditions"][0]["batch_id"] == "TF20260108-1",
            str(group2_plan["conditions"][0].get("batch_id")),
        )

        # v5 旧库升级：旧 plan 表没有项目/组/管单位列，DDL 的索引必须在补列后创建
        migration_path = workdir / "migration-v5.db"
        handle = sqlite3.connect(migration_path)
        handle.execute(
            """CREATE TABLE transfection_plan(
                plan_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                planned_at TEXT NOT NULL,
                cell_line TEXT DEFAULT '',
                operator TEXT DEFAULT '',
                note TEXT DEFAULT '',
                measured_density REAL,
                measured_at TEXT,
                stock_volume_ml REAL,
                settings_json TEXT DEFAULT '{}',
                conditions_json TEXT DEFAULT '[]',
                run_id INTEGER,
                status TEXT DEFAULT 'PLANNED',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        handle.execute(
            "INSERT INTO transfection_plan(name, planned_at, cell_line,"
            " settings_json, conditions_json, created_at, updated_at)"
            " VALUES ('旧方案', '2026-12-30', 'HEK293', '{}', '[]',"
            " '2026-12-30T00:00:00', '2026-12-30T00:00:00')"
        )
        handle.execute("PRAGMA user_version = 5")
        handle.commit()
        handle.close()
        migrated_db = db_module.Database(migration_path)
        migrated_plan = migrated_db.get_transfection_plan(1)
        with migrated_db.read() as conn:
            plan_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(transfection_plan)")
            }
            project_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(project)")
            }
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            migrated_version = conn.execute("PRAGMA user_version").fetchone()[0]
        report.check(
            "v5 旧库可迁移到项目层且旧方案保留",
            migrated_version == 10
            and {"project_id", "group_id", "vessel_type", "seeded_volume_ml"}
            <= plan_columns
            and {"plasmids_json", "density_tolerance", "plasmid_a_name"}
            <= project_columns
            and {
                "project",
                "project_group",
                "transfection_process",
                "transfection_process_measurement",
                "basic_count",
                "density_work",
                "density_adjustment_log",
            }
            <= tables
            and migrated_plan["name"] == "旧方案"
            and migrated_plan["vessel_type"] == "plate"
            and migrated_plan["project_id"] is None,
            str((migrated_version, migrated_plan.get("name"), migrated_plan.get("vessel_type"))),
        )

        # 旧表非空时必须拒绝迁移
        legacy_path = workdir / "legacy.db"
        handle = sqlite3.connect(legacy_path)
        handle.execute("CREATE TABLE cells_details(batch_id TEXT PRIMARY KEY)")
        handle.execute("INSERT INTO cells_details VALUES ('REAL-001')")
        handle.commit()
        handle.close()
        try:
            db_module.Database(legacy_path)
            report.check("旧表非空时拒绝迁移", False, "竟然没报错")
        except RuntimeError as exc:
            report.check("旧表非空时拒绝迁移", "已停止自动迁移" in str(exc), str(exc))

        return report.summary()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
