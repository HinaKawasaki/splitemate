"""核心逻辑测试：数据库 + 计算 + 标签。不依赖 flask / 网络。

运行：python3 tests/test_core.py
"""
from __future__ import annotations

import datetime as dt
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
import manage_database as db_module  # noqa: E402
import pending_counts  # noqa: E402
import settings  # noqa: E402
import transfection  # noqa: E402


def main() -> int:
    report = Reporter("核心逻辑")
    workdir = temp_dir()
    db_path = workdir / "core.db"
    label_dir = workdir / "labels"
    os.environ["SPLITEMATE_PENDING_DIR"] = str(workdir / "pending")

    try:
        database = db_module.Database(db_path)
        report.check("建库", db_path.exists(), str(db_path))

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

        for bad_tx, label in (
            ({**tx_input, "complex_volume_ml": 0.001}, "转染复合物体积不足被拒"),
            ({**tx_input, "vessels": 1.5}, "转染孔数非整数被拒"),
            ({**tx_input, "dna_ug_per_vessel": 0}, "转染 DNA 为 0 被拒"),
            ({**tx_input, "overage_percent": 101}, "转染余量超过 100% 被拒"),
            ({**tx_input, "cells_per_vessel": -1}, "转染负细胞数被拒"),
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
