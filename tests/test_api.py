"""HTTP 接口测试：需要一个已经启动的服务端（run_all.py 会负责拉起）。

单独运行：
    SPLITEMATE_TEST_API=http://127.0.0.1:8010 python3 tests/test_api.py
"""
from __future__ import annotations

import sys
import traceback
import re
import datetime as dt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import Reporter, api_base  # noqa: E402

import requests  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import project  # noqa: E402


def main() -> int:
    report = Reporter("HTTP 接口")
    base = api_base()

    def post(path: str, payload: dict):
        return requests.post(f"{base}{path}", json=payload, timeout=10)

    # 1. 健康检查
    response = requests.get(f"{base}/api/health", timeout=10)
    data = response.json()
    report.check("health 200", response.status_code == 200, str(response.status_code))
    report.check("health 返回版本", bool(data.get("version")), str(data.get("version")))
    report.check(
        "health 显示标签尺寸",
        data.get("label", {}).get("size_mm") == [20.0, 10.0],
        str(data.get("label")),
    )
    api_root = requests.get(f"{base}/api", timeout=10)
    api_root_data = api_root.json()
    api_missing = requests.get(f"{base}/api/no-such-route", timeout=10)
    report.check(
        "API 根返回英文索引，未知接口返回英文错误",
        api_root.status_code == 200
        and api_root_data.get("ok") is True
        and api_root_data.get("service") == "SplitMate API"
        and "/api/health" in (api_root_data.get("endpoints") or [])
        and api_missing.status_code == 404
        and api_missing.json().get("error") == "Not found",
    )
    api_bad = requests.post(
        f"{base}/api/transfection/plans", json={}, timeout=10
    )
    report.check(
        "API 校验错误默认返回英文",
        api_bad.status_code == 400
        and api_bad.json().get("error") == "Invalid request",
        api_bad.text[:120],
    )

    # 2. 读工艺配置
    response = requests.get(f"{base}/api/config", params={"date": "2026-12-05"}, timeout=10)
    config = response.json()["config"]
    report.check("config 可读", config.get("seeding.c2.default") == "1.0", str(config))
    report.check(
        "config 含统计复核 CI 阈值",
        config.get("qc.ci.halfwidth") == "0.15",
        str(config.get("qc.ci.halfwidth")),
    )

    # 3. 改工艺配置（按日期生效）
    response = post(
        "/api/config",
        {"items": {"seeding.c2.6": 0.6}, "effective_from": "2026-12-05", "updated_by": "tester"},
    )
    report.check("写入配置 200", response.status_code == 200, response.text[:120])
    preview = response.json().get("preview") or {}
    report.check(
        "保存后返回生效预览",
        preview.get("date") == "2026-12-05"
        and preview.get("c2") == 0.6
        and preview.get("label", {}).get("dpi") == 300,
        str(preview),
    )
    report.check(
        "生效预览带标签尺寸",
        preview.get("label", {}).get("width_mm") == 20.0
        and "下次传代" in str(preview.get("text")),
        str(preview.get("text")),
    )
    response = requests.get(f"{base}/api/config", params={"date": "2026-12-05"}, timeout=10)
    report.check(
        "读取配置也带生效预览",
        bool((response.json().get("preview") or {}).get("text")),
        str(response.json().get("preview")),
    )
    report.check(
        "配置已生效",
        response.json()["config"].get("seeding.c2.6") == "0.6",
        str(response.json()["config"].get("seeding.c2.6")),
    )

    # 4. 非法配置被拒
    response = post("/api/config", {"items": {"seeding.c2.6": 99}})
    report.check("越界配置被拒", response.status_code == 400, f"{response.status_code}")
    response = post("/api/config", {"items": {"qc.rd.normal": 0.9, "qc.rd.warn": 0.2}})
    report.check("阈值倒序被拒", response.status_code == 400, f"{response.status_code}")
    response = post("/api/config", {"items": {"qc.ci.halfwidth": 0}})
    report.check("统计复核 CI 阈值 0 被拒", response.status_code == 400, f"{response.status_code}")

    # 4.5 细胞用途 → 目标密度：算法未接入时必须是 501，而不是 500
    density_payload = {
        "cell_line": "HEK293",
        "use_case": "转染",
        "log_phase_low": 0.3,
        "log_phase_high": 3.0,
        "expected_density": 2.5,
        "interval_days": 3,
        "current_density": 3.5,
        "target_volume_ml": 50,
    }
    response = post("/api/density/plan", density_payload)
    density_data = response.json()
    report.check("密度规划 501", response.status_code == 501, response.text[:160])
    report.check(
        "密度规划标记算法未接入",
        density_data.get("algorithm_ready") is False,
        str(density_data.get("algorithm_ready")),
    )
    report.check(
        "密度规划回显归一化间隔",
        (density_data.get("inputs") or {}).get("hours_until_sampling") == 72,
        str((density_data.get("inputs") or {}).get("hours_until_sampling")),
    )
    response = post(
        "/api/density/plan",
        {**density_payload, "log_phase_low": 3.0, "log_phase_high": 1.0},
    )
    report.check("密度规划倒序范围 400", response.status_code == 400, str(response.status_code))
    response = post(
        "/api/density/plan",
        {"log_phase_low": 0.3, "log_phase_high": 3.0, "expected_density": 2.5},
    )
    report.check("密度规划缺间隔 400", response.status_code == 400, str(response.status_code))

    # 4.6 转染 DNA/PEI：默认值、计算、参数覆盖与非法输入
    response = requests.get(f"{base}/api/transfection/defaults", timeout=10)
    tx_defaults = response.json()
    report.check(
        "转染默认值接口 200",
        response.status_code == 200 and tx_defaults.get("ok") is True,
        response.text[:160],
    )
    report.check(
        "转染默认值含示例 SOP",
        (tx_defaults.get("defaults") or {}).get("dna_ug_per_vessel") == 2.0
        and (tx_defaults.get("defaults") or {}).get("pei_dna_mass_ratio") == 2.0,
        str(tx_defaults.get("defaults")),
    )
    report.check(
        "转染默认值含口径与移液下限",
        (tx_defaults.get("defaults") or {}).get("complex_volume_mode") == "final"
        and (tx_defaults.get("defaults") or {}).get("dna_diluent_share_percent") == 50.0
        and (tx_defaults.get("defaults") or {}).get("min_pipette_volume_ul") == 1.0,
        str(tx_defaults.get("defaults")),
    )
    report.check(
        "转染默认值接口含板型预设",
        any(item.get("id") == "96well" for item in (tx_defaults.get("presets") or [])),
        str(tx_defaults.get("presets"))[:160],
    )

    response = post(
        "/api/transfection/calc",
        {
            "vessel_label": "6 孔板",
            "vessels": 2,
            "cells_per_vessel": 2000000,
            "overage_percent": 10,
        },
    )
    tx_calc = response.json()
    report.check(
        "转染计算 200",
        response.status_code == 200 and tx_calc.get("ok") is True,
        response.text[:160],
    )
    report.check(
        "转染计算使用 SOP 默认值",
        tx_calc["per_vessel"]["dna_volume_ul"] == 2.0
        and tx_calc["per_vessel"]["pei_volume_ul"] == 4.0
        and tx_calc["per_vessel"]["diluent_volume_ul"] == 194.0,
        str(tx_calc.get("per_vessel")),
    )
    report.check(
        "转染总量与余量",
        tx_calc["requested"]["dna_ug"] == 4.0
        and tx_calc["prepared"]["dna_ug"] == 4.4
        and tx_calc["prepared"]["diluent_volume_ul"] == 426.8,
        str(tx_calc.get("prepared")),
    )
    report.check(
        "转染计算回显默认来源",
        "dna_ug_per_vessel" in (tx_calc.get("defaults_used") or [])
        and "vessels" not in (tx_calc.get("defaults_used") or []),
        str(tx_calc.get("defaults_used")),
    )
    report.check(
        "转染返回双管分液",
        tx_calc["per_vessel"]["tube_a_diluent_ul"] == 97.0
        and tx_calc["per_vessel"]["tube_b_diluent_ul"] == 97.0
        and tx_calc["per_vessel"]["final_volume_ul"] == 200.0,
        str(tx_calc.get("per_vessel")),
    )
    response = post(
        "/api/transfection/calc",
        {
            "preset": "96well",
            "vessels": 20,
            "overage_percent": 0,
            "date": "2026-12-28",
        },
    )
    preset_calc = response.json()
    report.check(
        "板型预设覆盖 SOP 默认值",
        response.status_code == 200
        and preset_calc["inputs"]["vessel_label"] == "96 孔板"
        and preset_calc["inputs"]["dna_ug_per_vessel"] == 0.1
        and preset_calc["per_vessel"]["final_volume_ul"] == 20.0,
        str(preset_calc.get("per_vessel")),
    )
    report.check(
        "板型预设回显来源",
        set(preset_calc.get("preset_used") or [])
        == {"vessel_label", "dna_ug_per_vessel", "complex_volume_ml"}
        and preset_calc.get("preset") == "96well"
        and "vessels" not in (preset_calc.get("defaults_used") or []),
        f'{preset_calc.get("preset_used")} / {preset_calc.get("defaults_used")}',
    )
    response = post(
        "/api/transfection/calc",
        {"preset": "no_such_plate"},
    )
    report.check("未知板型预设 400", response.status_code == 400, response.text[:120])
    response = post(
        "/api/transfection/calc",
        {
            "vessels": 2,
            "complex_volume_mode": "per_tube",
            "overage_percent": 0,
        },
    )
    per_tube_calc = response.json()
    report.check(
        "每管稀释液口径经接口生效",
        response.status_code == 200
        and per_tube_calc["per_vessel"]["diluent_volume_ul"] == 400.0
        and per_tube_calc["per_vessel"]["final_volume_ul"] == 406.0,
        str(per_tube_calc.get("per_vessel")),
    )
    response = post(
        "/api/transfection/calc",
        {
            "vessels": 1,
            "overage_percent": 0,
            "groups": [
                {"label": "A", "vessels": 2, "dna_ug_per_vessel": 2},
                {"label": "B", "vessels": 3, "dna_ug_per_vessel": 1},
            ],
        },
    )
    grouped_calc = response.json()
    report.check(
        "一板多组经接口返回各组",
        response.status_code == 200
        and len(grouped_calc.get("groups") or []) == 2
        and [item["label"] for item in grouped_calc["groups"]] == ["A", "B"]
        and grouped_calc["groups"][0]["requested"]["dna_ug"] == 4.0
        and grouped_calc["groups"][1]["requested"]["dna_ug"] == 3.0,
        str(grouped_calc.get("groups"))[:200],
    )
    report.check(
        "一板多组经接口返回合计",
        grouped_calc["aggregate"]["requested"]["dna_ug"] == 7.0
        and grouped_calc["aggregate"]["requested"]["vessels"] == 5.0,
        str(grouped_calc.get("aggregate")),
    )
    response = post(
        "/api/transfection/calc",
        {
            "vessels": 1,
            "dna_ug_per_vessel": 0.1,
            "complex_volume_ml": 0.02,
            "overage_percent": 0,
        },
    )
    small_calc = response.json()
    report.check(
        "接口返回预稀释建议",
        any(
            item.get("reagent") == "dna"
            and item.get("dilution_factor") == 10
            for item in (small_calc.get("dilution_advice") or [])
        ),
        str(small_calc.get("dilution_advice"))[:180],
    )
    report.check(
        "接口返回移液告警",
        any("低于移液下限" in warning for warning in small_calc.get("warnings") or []),
        str(small_calc.get("warnings"))[:180],
    )
    response = post(
        "/api/transfection/calc",
        {
            "vessels": 1,
            "dna_ug_per_vessel": 3,
            "dna_stock_ug_per_ul": 2,
            "pei_stock_mg_per_ml": 1.5,
            "pei_dna_mass_ratio": 3,
            "complex_volume_ml": 0.3,
            "overage_percent": 0,
            "date": "2026-12-28",
        },
    )
    custom = response.json()
    report.check(
        "转染计算按显式参数覆盖",
        response.status_code == 200
        and custom["per_vessel"]["dna_volume_ul"] == 1.5
        and custom["per_vessel"]["pei_volume_ul"] == 6.0
        and custom["per_vessel"]["diluent_volume_ul"] == 292.5,
        str(custom.get("per_vessel")),
    )

    for bad_payload, label in (
        ({"complex_volume_ml": 0.001}, "转染复合物体积不足 400"),
        ({"vessels": 0}, "转染孔数为 0 400"),
        ({"overage_percent": 101}, "转染余量越界 400"),
    ):
        response = post("/api/transfection/calc", bad_payload)
        report.check(label, response.status_code == 400, response.text[:120])

    response = post(
        "/api/config",
        {
            "items": {
                "transfection.dna_ug_per_vessel": 3.5,
                "transfection.pei_dna_mass_ratio": 2.5,
            },
            "effective_from": "2026-12-20",
            "updated_by": "tx-tester",
        },
    )
    report.check("转染配置可更新", response.status_code == 200, response.text[:160])
    response = requests.get(
        f"{base}/api/transfection/defaults",
        params={"date": "2026-12-20"},
        timeout=10,
    )
    updated_defaults = response.json().get("defaults") or {}
    report.check(
        "转染配置按生效日读取",
        updated_defaults.get("dna_ug_per_vessel") == 3.5
        and updated_defaults.get("pei_dna_mass_ratio") == 2.5,
        str(updated_defaults),
    )
    response = post(
        "/api/config",
        {"items": {"transfection.overage_percent": 101}},
    )
    report.check("转染配置越界被拒", response.status_code == 400, response.text[:120])
    response = post(
        "/api/config",
        {"items": {"transfection.no_such_key": 1}},
    )
    report.check("未知转染配置被拒", response.status_code == 400, response.text[:120])
    response = post(
        "/api/config",
        {
            "items": {"transfection.vessel_label": "10 cm dish"},
            "effective_from": "2026-12-20",
            "updated_by": "tx-tester",
        },
    )
    report.check("转染板型标签可更新", response.status_code == 200, response.text[:160])
    response = post(
        "/api/config",
        {
            "items": {
                "transfection.complex_volume_mode": "per_tube",
                "transfection.dna_diluent_share_percent": 60,
                "transfection.min_pipette_volume_ul": 2.0,
            },
            "effective_from": "2026-12-19",
            "updated_by": "tx-tester",
        },
    )
    report.check("转染口径与移液参数可更新", response.status_code == 200, response.text[:160])
    response = requests.get(
        f"{base}/api/transfection/defaults",
        params={"date": "2026-12-19"},
        timeout=10,
    )
    mode_defaults = response.json().get("defaults") or {}
    report.check(
        "转染口径与移液参数按生效日读取",
        mode_defaults.get("complex_volume_mode") == "per_tube"
        and mode_defaults.get("dna_diluent_share_percent") == 60.0
        and mode_defaults.get("min_pipette_volume_ul") == 2.0,
        str(mode_defaults),
    )
    response = post(
        "/api/config",
        {"items": {"transfection.complex_volume_mode": "bogus"}},
    )
    report.check("非法复合物体积口径配置被拒", response.status_code == 400, response.text[:120])
    response = post(
        "/api/config",
        {"items": {"transfection.dna_diluent_share_percent": 101}},
    )
    report.check("DNA 管比例配置越界被拒", response.status_code == 400, response.text[:120])
    response = post(
        "/api/config",
        {
            "items": {
                "transfection.complex_volume_mode": "final",
                "transfection.dna_diluent_share_percent": 50,
                "transfection.min_pipette_volume_ul": 1.0,
            },
            "effective_from": "2026-12-20",
            "updated_by": "tx-tester",
        },
    )
    report.check(
        "转染口径恢复为 final",
        response.status_code == 200
        and (response.json().get("config") or {}).get(
            "transfection.complex_volume_mode"
        )
        == "final",
        response.text[:160],
    )

    # 5. 只计算
    response = post(
        "/api/passage/calc",
        {"raw_counts": [2.50, 2.60, 2.45, 2.55], "target_volume_ml": 50, "date": "2026-12-05"},
    )
    calc = response.json()
    report.check("calc 200", response.status_code == 200, response.text[:120])
    report.check("calc 判定通过", calc["reliability"]["ok"], str(calc["reliability"]))
    report.check("calc 无副作用", calc.get("batch_id") is None)
    recipe = calc["recipe"]
    report.check(
        "配方自洽",
        abs(recipe["v1"] + recipe["medium"] - recipe["v2"]) < 1e-6,
        f'{recipe["v1"]}+{recipe["medium"]}={recipe["v2"]}',
    )
    report.check("C2 取自工艺表(周六=0.6)", recipe["c2"] == 0.6, str(recipe["c2"]))

    # 6. 正式记录
    payload = {
        "raw_counts": "2.50 2.60 2.45 2.55",
        "target_volume_ml": 50,
        "cell_line": "CELL_LINE_X",
        "passage": 12,
        "date": "2026-12-05",
        "operator": "tester",
        "note": "api test",
    }
    response = post("/api/passage", payload)
    created = response.json()
    report.check("passage 200", response.status_code == 200, response.text[:150])
    report.check("已记录", created.get("recorded") is True, str(created.get("recorded")))
    report.check(
        "批次号生成",
        created.get("batch_id") == "CELL_LINE_X-P12-20261205-01",
        str(created.get("batch_id")),
    )
    report.check("动作号返回", isinstance(created.get("action_id"), int), str(created.get("action_id")))
    label = created.get("label") or {}
    report.check("标签信息完整", bool(label.get("filename")), str(label.get("url")))

    # 7. 标签下载
    response = requests.get(f"{base}{label['url']}", timeout=10)
    report.check("标签 200", response.status_code == 200, str(response.status_code))
    report.check(
        "标签 Content-Type",
        response.headers.get("Content-Type", "").startswith("image/bmp"),
        response.headers.get("Content-Type"),
    )
    report.check("标签是 BMP 字节", response.content[:2] == b"BM")
    response = requests.get(f"{base}{label['download_url']}", timeout=10)
    report.check(
        "download 带附件头",
        "attachment" in response.headers.get("Content-Disposition", ""),
        response.headers.get("Content-Disposition"),
    )

    # 7.5 PNG 预览
    response = requests.get(f"{base}/api/preview/{label['filename']}", timeout=10)
    report.check("预览 200", response.status_code == 200, str(response.status_code))
    report.check("预览是 PNG", response.content[:8] == b"\x89PNG\r\n\x1a\n", str(response.content[:8]))
    report.check("预览 Content-Type", response.headers.get("Content-Type", "").startswith("image/png"))

    # 8. 非法文件名
    response = requests.get(f"{base}/api/label/evil.txt", timeout=10)
    report.check("非法标签名 400", response.status_code == 400, str(response.status_code))

    # 9. 可靠度不通过 → 默认不记录
    unreliable = dict(payload)
    unreliable["raw_counts"] = [2.0, 3.0, 1.5, 3.5]
    response = post("/api/passage", unreliable)
    result = response.json()
    report.check("不可靠数据被拦下", result.get("recorded") is False, str(result.get("recorded")))
    report.check("给出 force 提示", "force" in (result.get("hint") or ""), str(result.get("hint")))

    # 10. 强制记录
    unreliable["force"] = True
    response = post("/api/passage", unreliable)
    forced = response.json()
    report.check("force 后记录成功", forced.get("recorded") is True, str(forced.get("recorded")))
    report.check(
        "强制记录批次号递增",
        forced.get("batch_id") == "CELL_LINE_X-P12-20261205-02",
        str(forced.get("batch_id")),
    )

    # 11. 缺参数
    response = post("/api/passage", {"raw_counts": [2.5], "target_volume_ml": 50, "passage": 1})
    report.check("缺细胞系 400", response.status_code == 400, f"{response.status_code}")
    response = post("/api/passage", {"raw_counts": [], "target_volume_ml": 50, "cell_line": "X", "passage": 1})
    report.check("空计数 400", response.status_code == 400, f"{response.status_code}")
    response = post(
        "/api/passage", {"raw_counts": [2.5], "target_volume_ml": -5, "cell_line": "X", "passage": 1}
    )
    report.check("负体积 400", response.status_code == 400, f"{response.status_code}")

    # 12. 批次列表与谱系
    response = requests.get(f"{base}/api/batches", timeout=10)
    batches = response.json()["batches"]
    report.check("批次列表 2 条", len(batches) == 2, str([b["batch_id"] for b in batches]))
    response = requests.get(f"{base}/api/batches/{created['batch_id']}", timeout=10)
    report.check("单批次可查", response.status_code == 200, str(response.status_code))
    response = requests.get(f"{base}/api/batches/NOT-EXIST", timeout=10)
    report.check("不存在批次 404", response.status_code == 404, str(response.status_code))

    # 13. 带父批次 → 谱系
    payload2 = dict(payload)
    payload2.update(
        {"passage": 13, "parent_batch_id": created["batch_id"], "raw_counts": [2.5, 2.55, 2.45]}
    )
    response = post("/api/passage", payload2)
    child = response.json()
    report.check("带父批次记录成功", child.get("recorded") is True, str(child.get("error")))
    response = requests.get(f"{base}/api/batches/{child['batch_id']}", timeout=10)
    detail = response.json()
    report.check(
        "谱系可追溯",
        detail["lineage"] and detail["lineage"][0]["batch_id"] == created["batch_id"],
        str(detail["lineage"]),
    )
    report.check(
        "动作流水含 SPLIT", detail["actions"] and detail["actions"][0]["type"] == "SPLIT", ""
    )

    # 13.5 父批次代次不连续 → 警告但不拦截
    payload3 = dict(payload)
    payload3.update(
        {"passage": 20, "parent_batch_id": created["batch_id"], "raw_counts": [2.5, 2.5, 2.5]}
    )
    response = post("/api/passage", payload3)
    third = response.json()
    report.check("代次不连续仍可记录", third.get("recorded") is True, str(third.get("error")))
    report.check(
        "代次不连续给出警告",
        any("代次不连续" in warning for warning in third.get("warnings") or []),
        str(third.get("warnings")),
    )

    # 14. 手动覆盖目标密度
    response = post(
        "/api/passage/calc",
        {"raw_counts": [2.5, 2.5], "target_volume_ml": 50, "target_density": 2.0, "date": "2026-12-05"},
    )
    report.check("手动覆盖 C2", response.json()["recipe"]["c2"] == 2.0, str(response.json()["recipe"]["c2"]))

    # 15. 设置页可访问
    response = requests.get(f"{base}/settings", timeout=10)
    report.check("设置页 200", response.status_code == 200, str(response.status_code))
    report.check("设置页含表单", "process_config" in response.text or "seeding.c2" in response.text)
    report.check("设置页显示生效预览", "生效预览" in response.text, response.text[:120])
    report.check("设置页含统计复核 CI 阈值", "qc.ci.halfwidth" in response.text)
    report.check(
        "设置页含转染口径与移液参数",
        "transfection.complex_volume_mode" in response.text
        and "transfection.dna_diluent_share_percent" in response.text
        and "transfection.min_pipette_volume_ul" in response.text,
    )

    # 16. 设置页表单提交（HTML form，不是 JSON）
    response = requests.post(
        f"{base}/settings",
        data={
            "seeding.c2.2": "0.55",
            "qc.rd.normal": "0.15",
            "qc.rd.warn": "0.25",
            "qc.cv.normal": "0.15",
            "qc.cv.warn": "0.25",
            "effective_from": "2026-12-06",
            "updated_by": "form-tester",
        },
        allow_redirects=False,
        timeout=10,
    )
    report.check("设置页提交 302", response.status_code == 302, str(response.status_code))
    report.check(
        "设置页保存后跳回生效日预览",
        "date=2026-12-06" in response.headers.get("Location", ""),
        response.headers.get("Location", ""),
    )
    config_now = requests.get(
        f"{base}/api/config", params={"date": "2026-12-06"}, timeout=10
    ).json()["config"]
    report.check(
        "表单写入生效", config_now.get("seeding.c2.2") == "0.55", str(config_now.get("seeding.c2.2"))
    )
    response = requests.post(
        f"{base}/settings", data={"seeding.c2.2": "999"}, allow_redirects=False, timeout=10
    )
    report.check("表单越界值被拒", response.status_code == 400, str(response.status_code))

    # 17. 批次状态与谱系树
    target = created["batch_id"]
    response = requests.patch(
        f"{base}/api/batches/{target}", json={"status": "CONTAMINATED"}, timeout=10
    )
    report.check("改状态 200", response.status_code == 200, str(response.status_code))
    report.check("状态已生效", response.json()["batch"]["status"] == "CONTAMINATED")

    response = requests.patch(f"{base}/api/batches/{target}", json={"status": "NOPE"}, timeout=10)
    report.check("非法状态 400", response.status_code == 400, str(response.status_code))
    response = requests.patch(
        f"{base}/api/batches/NOT-EXIST", json={"status": "DEAD"}, timeout=10
    )
    report.check("未知批次 404", response.status_code == 404, str(response.status_code))

    response = requests.get(f"{base}/api/tree/{target}", timeout=10)
    tree = response.json()
    report.check("谱系树有节点", len(tree.get("nodes", [])) >= 2, str(len(tree.get("nodes", []))))
    report.check("谱系树有边", len(tree.get("edges", [])) >= 1, str(len(tree.get("edges", []))))
    report.check("谱系树带状态标签", bool(tree.get("status_labels")), "")

    # 17.5 跨域头（网页版客户端跨端口取图需要）
    response = requests.get(
        f"{base}/api/health", headers={"Origin": "http://192.168.1.90:8550"}, timeout=10
    )
    report.check(
        "接口带跨域头",
        response.headers.get("Access-Control-Allow-Origin") == "*",
        str(response.headers.get("Access-Control-Allow-Origin")),
    )

    # 18. 批次编号预览
    response = requests.post(
        f"{base}/api/batch-id/preview",
        json={"cell_line": "CELL_LINE_X", "passage": 5, "culture_type": "SUSP", "date": "2026-12-09"},
        timeout=10,
    )
    preview = response.json()
    report.check("编号预览 200", response.status_code == 200, str(response.status_code))
    report.check("预览返回编号", bool(preview.get("next_id")), str(preview.get("next_id")))
    report.check(
        "预览含培养类型",
        "SUSP" in str(preview.get("next_id")),
        str(preview.get("next_id")),
    )
    report.check("预览返回可用占位符", "seq" in (preview.get("available_fields") or []))

    response = requests.post(
        f"{base}/api/batch-id/preview",
        json={"template": "{bad}", "cell_line": "X", "passage": 1},
        timeout=10,
    )
    report.check("非法模板 400", response.status_code == 400, str(response.status_code))

    # 19. 批次详情附带当时的传代记录
    response = requests.get(f"{base}/api/batches/{created['batch_id']}", timeout=10)
    detail = response.json()
    records = detail.get("records") or []
    report.check("批次详情带传代记录", len(records) >= 1, str(len(records)))
    report.check(
        "记录里存了当时的配置",
        records and records[0].get("c2") is not None and records[0].get("v1") is not None,
        str(records[0].get("c2")) if records else "",
    )
    report.check(
        "记录里存了原始计数",
        bool(records and records[0].get("raw_counts")),
        str(records[0].get("raw_counts")) if records else "",
    )

    # 20. Warning 暂存 → 跨实验统计 → STATISTICAL_REVIEW 记录
    review_payload = {
        "raw_counts": [2.0, 3.0, 2.2, 2.8],
        "target_volume_ml": 50,
        "cell_line": "CELL_LINE_X",
        "passage": 21,
        "parent_batch_id": third["batch_id"],
        "date": "2026-12-04",
        "operator": "review-tester",
    }
    before = len(requests.get(f"{base}/api/batches", timeout=10).json()["batches"])
    last = None
    for _ in range(3):
        response = post("/api/passage", review_payload)
        last = response.json()
    report.check(
        "Warning 不直接记录",
        last.get("recorded") is False and last.get("reliability", {}).get("level") == "warning",
        str(last.get("reliability")),
    )
    pending = last.get("pending") or {}
    report.check(
        "Warning 进入待复核并达到 3 次",
        pending.get("count") == 3 and pending.get("review_ready") is True,
        str(pending),
    )
    report.check(
        "暂存不会写入正式批次",
        len(requests.get(f"{base}/api/batches", timeout=10).json()["batches"]) == before,
    )
    review_key = pending.get("session_key", "")
    response = requests.get(f"{base}/api/pending", timeout=10)
    sessions = response.json().get("sessions") or []
    report.check(
        "待复核列表可见",
        any(item.get("session_key") == review_key for item in sessions),
        str([item.get("session_key") for item in sessions]),
    )
    response = post("/api/pending/analyze", {"session_key": review_key})
    analysis = response.json()
    review = analysis.get("statistical_review") or {}
    report.check(
        "跨实验统计返回合并结果",
        response.status_code == 200
        and analysis.get("attempt_count") == 3
        and review.get("ci", {}).get("n") == 12,
        str(review)[:200],
    )
    report.check(
        "双判据给出 Warning 且允许记录",
        review.get("level") == "warning" and analysis.get("can_record") is True,
        str(review.get("level")),
    )
    response = post("/api/passage", {"review_session_key": review_key})
    reviewed = response.json()
    report.check(
        "统计复核可写入记录",
        response.status_code == 200 and reviewed.get("recorded") is True,
        response.text[:200],
    )
    report.check(
        "统计复核生成标签",
        bool((reviewed.get("label") or {}).get("filename")),
        str(reviewed.get("label")),
    )
    response = requests.get(
        f"{base}/api/batches/{reviewed.get('batch_id')}", timeout=10
    )
    review_records = response.json().get("records") or []
    report.check(
        "记录 verdict 为 STATISTICAL_REVIEW",
        bool(review_records)
        and review_records[0].get("verdict") == "STATISTICAL_REVIEW",
        str(review_records[0].get("verdict")) if review_records else "",
    )
    response = requests.get(f"{base}/api/pending", timeout=10)
    report.check(
        "复核成功后临时会话被清理",
        all(item.get("session_key") != review_key for item in response.json().get("sessions") or []),
    )

    # 21. 一次传代多瓶（同一父批次 → 一个 SPLIT 动作 → N 个批次/标签）
    multi_payload = {
        "raw_counts": [2.5, 2.6, 2.45, 2.55],
        "cell_line": "CELL_LINE_X",
        "passage": 22,
        "parent_batch_id": reviewed["batch_id"],
        "date": "2026-12-07",
        "operator": "multi-tester",
        "bottles": [
            {
                "condition": "低血清",
                "target_volume_ml": 50,
                "target_density": 0.5,
                "culture_type": "SUSP",
            },
            {
                "condition": "对照组",
                "target_volume_ml": 30,
                "target_density": 0.3,
                "culture_type": "ADH",
            },
        ],
    }
    response = post("/api/passage/calc", multi_payload)
    calc_multi = response.json()
    report.check(
        "多瓶计算返回两瓶配方",
        response.status_code == 200
        and len(calc_multi.get("bottles") or []) == 2
        and calc_multi["bottles"][1]["recipe"]["v2"] == 30.0,
        str(calc_multi.get("bottles"))[:200],
    )
    before_multi = len(requests.get(f"{base}/api/batches", timeout=10).json()["batches"])
    response = post("/api/passage", multi_payload)
    multi = response.json()
    report.check(
        "多瓶传代记录成功",
        response.status_code == 200 and multi.get("recorded") is True,
        response.text[:200],
    )
    outputs = multi.get("outputs") or []
    report.check(
        "一次传代生成两瓶批次与标签",
        len(outputs) == 2
        and len({item.get("batch_id") for item in outputs}) == 2
        and all((item.get("label") or {}).get("filename") for item in outputs),
        str([item.get("batch_id") for item in outputs]),
    )
    report.check(
        "多瓶传代只增加两个批次",
        len(requests.get(f"{base}/api/batches", timeout=10).json()["batches"])
        == before_multi + 2,
    )
    response = requests.get(
        f"{base}/api/batches/{outputs[0]['batch_id']}", timeout=10
    )
    multi_detail = response.json()
    multi_actions = multi_detail.get("actions") or []
    report.check(
        "多瓶动作是一条 SPLIT 且有 2 个输出",
        bool(multi_actions)
        and multi_actions[0].get("type") == "SPLIT"
        and len(multi_actions[0].get("outputs") or []) == 2,
        str(multi_actions[:1])[:200],
    )
    report.check(
        "多瓶输出沿用父批次谱系",
        bool(multi_detail.get("lineage"))
        and multi_detail["lineage"][0].get("batch_id") == reviewed["batch_id"],
        str(multi_detail.get("lineage")),
    )
    report.check(
        "多瓶配方进 passage_bottle（params.outputs）",
        bool(multi_actions)
        and len((multi_actions[0].get("params") or {}).get("outputs") or []) == 2,
        str((multi_actions[0].get("params") or {}).get("outputs"))[:200],
    )
    multi_records = multi_detail.get("records") or []
    report.check(
        "多瓶输出批次详情带本瓶配方与条件",
        bool(multi_records)
        and multi_records[0].get("c2") == 0.5
        and multi_records[0].get("condition") == "低血清",
        str(multi_records[:1])[:200],
    )

    # 22. 多瓶 Warning 暂存 → 统计复核 → 一次写出两瓶
    multi_warn = dict(multi_payload)
    multi_warn.update({"date": "2026-12-08", "raw_counts": [2.0, 3.0, 2.2, 2.8]})
    last_multi = None
    for _ in range(3):
        response = post("/api/passage", multi_warn)
        last_multi = response.json()
    report.check(
        "多瓶 Warning 暂存",
        last_multi.get("recorded") is False
        and (last_multi.get("pending") or {}).get("count") == 3,
        str(last_multi.get("pending")),
    )
    multi_review_key = (last_multi.get("pending") or {}).get("session_key", "")
    response = post("/api/pending/analyze", {"session_key": multi_review_key})
    multi_analysis = response.json()
    report.check(
        "多瓶会话统计复核返回瓶配方",
        response.status_code == 200
        and len(multi_analysis.get("bottles") or []) == 2
        and (multi_analysis.get("statistical_review") or {}).get("level") == "warning",
        str(multi_analysis.get("statistical_review"))[:120],
    )
    response = post("/api/passage", {"review_session_key": multi_review_key})
    multi_reviewed = response.json()
    report.check(
        "多瓶统计复核写出两瓶",
        response.status_code == 200
        and multi_reviewed.get("recorded") is True
        and len(multi_reviewed.get("outputs") or []) == 2,
        response.text[:200],
    )
    report.check(
        "多瓶统计复核记录为 STATISTICAL_REVIEW",
        (multi_reviewed.get("statistical_review") or {}).get("level") == "warning",
        str(multi_reviewed.get("statistical_review")),
    )

    # 23. 生长实验：多瓶、同日多次测量、失败数据保留、series 过滤、绘图 501
    response = post(
        "/api/growth/experiments",
        {
            "name": "生长对比测试",
            "cell_line": "CELL_LINE_X",
            "started_at": "2026-12-08T09:00:00",
            "planned_days": 21,
            "note": "api growth test",
        },
    )
    growth_created = response.json()
    growth_exp = growth_created.get("experiment") or {}
    growth_id = growth_exp.get("experiment_id")
    report.check(
        "生长实验创建",
        response.status_code == 200 and bool(growth_id),
        response.text[:160],
    )
    arm_batches = [item["batch_id"] for item in outputs]
    response = post(
        f"/api/growth/experiments/{growth_id}/arms",
        {
            "arms": [
                {"batch_id": arm_batches[0], "condition": "低血清"},
                {"batch_id": arm_batches[1], "condition": "对照"},
            ]
        },
    )
    arms_data = response.json()
    arms = arms_data.get("arms") or []
    report.check(
        "生长实验添加两瓶",
        response.status_code == 200 and len(arms) == 2,
        response.text[:160],
    )
    response = post(
        f"/api/growth/experiments/{growth_id}/arms",
        {"batch_id": arm_batches[0], "condition": "重复"},
    )
    report.check("同一实验重复加瓶被拒", response.status_code == 400, str(response.status_code))
    arm_id_1 = arms[0]["arm_id"]
    arm_id_2 = arms[1]["arm_id"]
    response = post(
        f"/api/growth/experiments/{growth_id}/measurements",
        {
            "measured_at": "2026-12-09T09:00:00",
            "operator": "growth-tester",
            "measurements": [
                {"arm_id": arm_id_1, "raw_counts": [2.5, 2.6, 2.45, 2.55]},
                {"arm_id": arm_id_2, "raw_counts": [2.0, 3.0, 1.5, 3.5]},
            ],
        },
    )
    measured = response.json()
    measured_items = measured.get("measurements") or []
    report.check(
        "生长测量一次写入两瓶",
        response.status_code == 200 and len(measured_items) == 2,
        response.text[:200],
    )
    report.check(
        "生长测量失败数据也保存并标记",
        any(item.get("verdict") == "ERROR" for item in measured_items)
        and any(item.get("verdict") == "NORMAL" for item in measured_items),
        str([item.get("verdict") for item in measured_items]),
    )
    response = post(
        f"/api/growth/experiments/{growth_id}/measurements",
        {
            "measured_at": "2026-12-09T17:00:00",
            "measurements": [
                {"arm_id": arm_id_1, "raw_counts": [2.0, 3.0, 2.2, 2.8]},
            ],
        },
    )
    report.check(
        "同一天可以多次测量",
        response.status_code == 200
        and len(response.json().get("measurements") or []) == 1,
        response.text[:160],
    )
    response = post(
        f"/api/growth/experiments/{growth_id}/measurements",
        {
            "measured_at": "2026-12-07T08:00:00",
            "measurements": [{"arm_id": arm_id_1, "raw_counts": [2.5]}],
        },
    )
    report.check(
        "测量早于实验开始被拒",
        response.status_code == 400,
        str(response.status_code),
    )
    response = requests.get(
        f"{base}/api/growth/experiments/{growth_id}", timeout=10
    )
    growth_detail = response.json()
    report.check(
        "生长详情返回两瓶与 3 条测量",
        len(growth_detail.get("arms") or []) == 2
        and len(growth_detail.get("measurements") or []) == 3,
        str((len(growth_detail.get("arms") or []), len(growth_detail.get("measurements") or []))),
    )
    report.check(
        "生长详情报告绘图未接入",
        growth_detail.get("plot_available") is False,
    )
    response = requests.patch(
        f"{base}/api/growth/experiments/{growth_id}",
        json={"status": "COMPLETED"},
        timeout=10,
    )
    report.check(
        "生长实验可标记完成",
        response.status_code == 200
        and (response.json().get("experiment") or {}).get("status") == "COMPLETED",
        response.text[:160],
    )
    response = requests.patch(
        f"{base}/api/growth/experiments/{growth_id}",
        json={"status": "NOPE"},
        timeout=10,
    )
    report.check("非法生长实验状态 400", response.status_code == 400, str(response.status_code))
    response = requests.get(
        f"{base}/api/growth/experiments/{growth_id}/series", timeout=10
    )
    series = response.json()
    points = series.get("points") or []
    report.check(
        "series 返回 3 个点并计算经过时间",
        len(points) == 3
        and abs((points[0].get("elapsed_hours") or 0) - 24.0) < 0.01,
        str(points[:1])[:200],
    )
    response = requests.get(
        f"{base}/api/growth/experiments/{growth_id}/series",
        params={"include_warning": 0, "include_error": 0},
        timeout=10,
    )
    filtered_points = response.json().get("points") or []
    report.check(
        "series 可过滤 Warning/Error",
        len(filtered_points) == 1
        and filtered_points[0].get("verdict") == "NORMAL",
        str([item.get("verdict") for item in filtered_points]),
    )
    response = requests.get(
        f"{base}/api/growth/experiments/{growth_id}/plot.png", timeout=10
    )
    report.check(
        "绘图未实现返回 501",
        response.status_code == 501
        and response.json().get("plot_available") is False,
        str(response.status_code),
    )
    report.check(
        "plot 501 不返回图片",
        not response.headers.get("Content-Type", "").startswith("image/"),
        response.headers.get("Content-Type", ""),
    )

    # 18. 保存转染记录：TRANSFECT 动作 + 配方快照 + 可选输出批次
    source_batch_id = outputs[0]["batch_id"]
    tx_record_payload = {
        "batch_id": source_batch_id,
        "vessel_label": "6 孔板",
        "vessels": 2,
        "dna_ug_per_vessel": 2,
        "dna_stock_ug_per_ul": 1,
        "pei_stock_mg_per_ml": 1,
        "pei_dna_mass_ratio": 2,
        "complex_volume_ml": 0.2,
        "overage_percent": 10,
        "date": "2026-12-28",
        "operator": "tx-api",
        "note": "api tx",
        "dna_lot": "DNA-LOT-API",
        "pei_lot": "PEI-LOT-API",
        "create_output": True,
    }
    before_tx_batches = len(
        requests.get(f"{base}/api/batches", timeout=10).json()["batches"]
    )
    response = post("/api/transfection/runs", tx_record_payload)
    tx_recorded = response.json()
    report.check(
        "转染记录保存成功",
        response.status_code == 200
        and tx_recorded.get("recorded") is True
        and (tx_recorded.get("run") or {}).get("run_id"),
        response.text[:200],
    )
    tx_run = tx_recorded.get("run") or {}
    tx_result = tx_recorded.get("result") or {}
    report.check(
        "转染记录保存配方快照",
        tx_result["per_vessel"]["diluent_volume_ul"] == 194.0
        and tx_result["prepared"]["dna_ug"] == 4.4
        and tx_run["groups"][0]["recipe"]["per_vessel"]["diluent_volume_ul"] == 194.0
        and tx_run["config"]["defaults"]["dna_ug_per_vessel"] == 3.5,
        str(tx_result.get("per_vessel")),
    )
    report.check(
        "转染记录生成输出批次",
        bool(tx_run.get("output_batch_id"))
        and tx_run["output_batch"]["cell_line"] == "CELL_LINE_X"
        and tx_run["output_batch"]["passage"] == tx_run["batch"]["passage"]
        and len(
            requests.get(f"{base}/api/batches", timeout=10).json()["batches"]
        )
        == before_tx_batches + 1,
        str(tx_run.get("output_batch")),
    )
    report.check(
        "转染记录保存批号",
        tx_run.get("dna_lot") == "DNA-LOT-API"
        and tx_run.get("pei_lot") == "PEI-LOT-API"
        and tx_run.get("operator") == "tx-api",
    )
    response = requests.get(
        f"{base}/api/batches/{tx_run['output_batch_id']}", timeout=10
    )
    output_detail = response.json()
    report.check(
        "转染动作进入输出批次流水",
        any(
            item.get("type") == "TRANSFECT"
            and item.get("action_id") == tx_recorded.get("action_id")
            for item in (output_detail.get("actions") or [])
        ),
        str((output_detail.get("actions") or [])[:1])[:200],
    )
    response = requests.get(f"{base}/api/tree/{source_batch_id}", timeout=10)
    tx_tree = response.json()
    report.check(
        "转染进入批次谱系",
        any(
            edge.get("from") == source_batch_id
            and edge.get("to") == tx_run.get("output_batch_id")
            and edge.get("type") == "TRANSFECT"
            for edge in (tx_tree.get("edges") or [])
        ),
        str((tx_tree.get("edges") or []))[:200],
    )
    response = requests.get(
        f"{base}/api/transfection/runs",
        params={"batch_id": source_batch_id},
        timeout=10,
    )
    tx_runs = response.json()
    report.check(
        "转染记录列表可查",
        response.status_code == 200
        and (tx_runs.get("count") or 0) >= 1
        and any(item.get("run_id") == tx_run.get("run_id") for item in tx_runs.get("runs") or []),
        str(tx_runs.get("runs"))[:200],
    )
    response = requests.get(
        f"{base}/api/transfection/runs/{tx_run['run_id']}", timeout=10
    )
    tx_run_detail = response.json().get("run") or {}
    report.check(
        "转染记录详情可查",
        response.status_code == 200
        and tx_run_detail.get("run_id") == tx_run["run_id"]
        and tx_run_detail.get("config", {}).get("preset") is None
        and tx_run_detail.get("measurements") == []
        and tx_run_detail["groups"][0]["inputs"]["dna_ug_per_vessel"] == 2.0,
        str(tx_run_detail)[:200],
    )
    tx_group_id = tx_run["groups"][0]["group_id"]
    response = post(
        f"/api/transfection/runs/{tx_run['run_id']}/measurements",
        {
            "group_id": tx_group_id,
            "efficiency_values": "80 82 78",
            "viability_values": [90, 92],
            "measured_at": "2026-12-30T10:00:00",
            "hours_after": 48,
            "method": "flow",
            "operator": "measure-api",
            "note": "api measurement",
        },
    )
    tx_measurement = response.json().get("measurement") or {}
    report.check(
        "转染读数保存成功",
        response.status_code == 200
        and tx_measurement.get("efficiency_avg") == 80.0
        and tx_measurement.get("viability_avg") == 91.0
        and tx_measurement.get("efficiency_values") == [80.0, 82.0, 78.0]
        and tx_measurement.get("viability_values") == [90.0, 92.0]
        and abs((tx_measurement.get("efficiency_rd") or 0) - 1 / 60) < 1e-9
        and tx_measurement.get("efficiency_cv") == 0.025
        and tx_measurement.get("efficiency_verdict") == "NORMAL"
        and tx_measurement.get("group_label") == "6 孔板",
        response.text[:300],
    )
    report.check(
        "转染读数保留时间与小时数",
        tx_measurement.get("measured_at") == "2026-12-30T10:00:00"
        and tx_measurement.get("hours_after") == 48.0
        and tx_measurement.get("method") == "flow"
        and tx_measurement.get("operator") == "measure-api",
    )
    response = requests.get(
        f"{base}/api/transfection/runs/{tx_run['run_id']}/measurements",
        timeout=10,
    )
    measurements = response.json()
    report.check(
        "转染读数列表可查",
        response.status_code == 200
        and measurements.get("count") == 1
        and measurements["measurements"][0]["measurement_id"]
        == tx_measurement.get("measurement_id"),
        response.text[:200],
    )
    response = requests.get(
        f"{base}/api/transfection/runs/{tx_run['run_id']}", timeout=10
    )
    report.check(
        "转染详情附带读数",
        len((response.json().get("run") or {}).get("measurements") or []) == 1,
        response.text[:200],
    )
    for bad_measure_payload, label in (
        ({"group_id": tx_group_id}, "转染读数至少一项 400"),
        (
            {"group_id": tx_group_id, "efficiency_values": [101]},
            "转染效率越界 400",
        ),
        (
            {"group_id": tx_group_id, "efficiency_values": ["abc"]},
            "转染效率非数字 400",
        ),
        (
            {"group_id": 999999, "efficiency_values": [80]},
            "转染读数分组不存在 400",
        ),
    ):
        response = post(
            f"/api/transfection/runs/{tx_run['run_id']}/measurements",
            bad_measure_payload,
        )
        report.check(label, response.status_code == 400, response.text[:120])
    response = post(
        "/api/transfection/runs/999999/measurements",
        {"efficiency_values": [80]},
    )
    report.check("未知记录读数 404", response.status_code == 404, str(response.status_code))
    response = requests.get(
        f"{base}/transfection/runs/{tx_run['run_id']}/card", timeout=10
    )
    report.check(
        "转染操作卡可打印",
        response.status_code == 200
        and "text/html" in response.headers.get("Content-Type", "")
        and "转染操作卡" in response.text
        and "建议配制" in response.text
        and "PEI" in response.text,
        response.text[:160],
    )
    response = requests.get(
        f"{base}/api/transfection/runs/{tx_run['run_id']}/labels/{tx_group_id}/dna",
        timeout=10,
    )
    report.check(
        "转染 DNA 管标签可下载",
        response.status_code == 200
        and response.headers.get("Content-Type", "").startswith("image/bmp")
        and response.content[:2] == b"BM",
        str(response.status_code),
    )
    response = requests.get(
        f"{base}/api/transfection/runs/{tx_run['run_id']}/labels/{tx_group_id}/pei",
        timeout=10,
    )
    report.check(
        "转染 PEI 管标签可下载",
        response.status_code == 200 and response.content[:2] == b"BM",
        str(response.status_code),
    )
    response = requests.get(
        f"{base}/api/transfection/runs/{tx_run['run_id']}/labels/{tx_group_id}/dna",
        params={"download": 1},
        timeout=10,
    )
    report.check(
        "转染管标签支持附件下载",
        response.status_code == 200
        and "attachment" in response.headers.get("Content-Disposition", ""),
        response.headers.get("Content-Disposition", ""),
    )
    response = requests.get(
        f"{base}/api/transfection/runs/{tx_run['run_id']}/labels/{tx_group_id}/rna",
        timeout=10,
    )
    report.check("未知管标签 400", response.status_code == 400, response.text[:120])
    response = post(
        "/api/transfection/runs",
        {**tx_record_payload, "create_output": False, "vessels": 1},
    )
    tx_recorded_no_output = response.json()
    report.check(
        "转染记录可不建输出批次",
        response.status_code == 200
        and tx_recorded_no_output.get("output_batch_id") is None
        and (tx_recorded_no_output.get("run") or {}).get("output_batch_id") is None,
        response.text[:200],
    )
    report.check(
        "不建输出批次时不新增批次",
        len(requests.get(f"{base}/api/batches", timeout=10).json()["batches"])
        == before_tx_batches + 1,
    )
    response = post("/api/transfection/runs", {"vessel_label": "6 孔板"})
    report.check("转染记录缺少来源批次 400", response.status_code == 400, response.text[:120])
    response = post(
        "/api/transfection/runs",
        {**tx_record_payload, "batch_id": "NO-SUCH-BATCH"},
    )
    report.check("转染记录来源批次不存在 400", response.status_code == 400, response.text[:120])
    response = requests.get(f"{base}/api/transfection/runs/999999", timeout=10)
    report.check("未知转染记录 404", response.status_code == 404, str(response.status_code))

    # 19. 转染实验方案：长表 CSV、共转染、计数更新、导出与 Web 页面
    plan_csv = (
        "condition_id,condition_label,cell_line,target_density_x1e6_per_ml,"
        "seeded_volume_ml,medium_volume_ml,wells,complex_volume_ml,plasmid_name,"
        "target_gene,dna_ug_per_million_cells,dna_stock_ug_per_ul\n"
        "A,条件 A,HEK293,0.5,2,2,3,0.2,pGFP,GFP,0.5,1.0\n"
        "A,条件 A,HEK293,0.5,2,2,3,0.2,pBFP,BFP,0.25,1.0\n"
        "B,条件 B,HEK293,1.0,2,2,2,0.2,pGFP,GFP,0.5,1.0\n"
    )
    plan_payload = {
        "name": "API 转染方案",
        "planned_at": "2026-12-30",
        "cell_line": "HEK293",
        "operator": "plan-api",
        "measured_density": 2.0,
        "csv_text": plan_csv,
        "pei_stock_mg_per_ml": 1.0,
        "pei_dna_mass_ratio": 2.0,
        "complex_volume_mode": "final",
        "dna_diluent_share_percent": 50,
        "overage_percent": 0,
        "min_pipette_volume_ul": 1.0,
    }
    response = post("/api/transfection/plans", plan_payload)
    created_plan = response.json()
    plan_id = created_plan.get("plan_id")
    plan_detail = created_plan.get("plan") or {}
    plan_a = (plan_detail.get("conditions") or [{}])[0]
    plan_a_calc = plan_a.get("calculation") or {}
    report.check(
        "转染方案创建并计算",
        response.status_code == 200
        and plan_id
        and len(plan_detail.get("conditions") or []) == 2
        and plan_a_calc.get("adjustment") == "dilute"
        and plan_a_calc.get("cell_stock_volume_ml") == 1.5
        and plan_a_calc.get("dna_ug_per_well_total") == 0.75
        and plan_a_calc.get("pei_ug_per_well") == 1.5
        and plan_detail.get("provisional") is False,
        response.text[:300],
    )
    report.check(
        "转染方案合计",
        plan_detail["totals"]["wells"] == 5
        and abs(plan_detail["totals"]["cell_stock_volume_ml"] - 3.5) < 1e-9
        and abs(plan_detail["totals"]["dna_ug_prepared"] - 4.25) < 1e-9,
        str(plan_detail.get("totals")),
    )
    response = requests.get(f"{base}/api/transfection/plans", timeout=10)
    plan_list = response.json()
    report.check(
        "转染方案列表可查",
        response.status_code == 200
        and plan_list.get("count", 0) >= 1
        and any(item.get("plan_id") == plan_id for item in plan_list.get("plans") or []),
        str(plan_list)[:200],
    )
    response = requests.get(f"{base}/api/transfection/plans/{plan_id}", timeout=10)
    report.check(
        "转染方案详情可查",
        response.status_code == 200
        and (response.json().get("plan") or {}).get("name") == "API 转染方案",
        response.text[:200],
    )
    response = requests.patch(
        f"{base}/api/transfection/plans/{plan_id}",
        json={"measured_density": 1.5},
        timeout=10,
    )
    patched_plan = response.json().get("plan") or {}
    report.check(
        "转染方案计数更新后重算",
        response.status_code == 200
        and patched_plan["conditions"][0]["calculation"]["cell_stock_volume_ml"] == 2.0
        and patched_plan["conditions"][0]["calculation"]["dna_ug_per_well_total"] == 0.75,
        response.text[:200],
    )
    response = requests.get(
        f"{base}/api/transfection/plans/{plan_id}/export.csv", timeout=10
    )
    report.check(
        "转染方案 CSV 可导出",
        response.status_code == 200
        and response.content.startswith(b"\xef\xbb\xbf")
        and b"API " in response.content
        and b"dna_stock_volume_ul_prepared" in response.content,
        str(response.status_code),
    )
    response = requests.get(
        f"{base}/api/transfection/plans/{plan_id}/export.xlsx", timeout=10
    )
    report.check(
        "转染方案 XLSX 可导出",
        response.status_code == 200
        and "spreadsheetml" in response.headers.get("Content-Type", "")
        and response.content[:2] == b"PK",
        response.headers.get("Content-Type", ""),
    )
    response = requests.get(
        f"{base}/api/transfection/plans/import-template.csv", timeout=10
    )
    report.check(
        "转染方案导入模板可下载",
        response.status_code == 200
        and b"condition_id" in response.content
        and b"dna_stock_ug_per_ul" in response.content,
        str(response.status_code),
    )
    response = requests.get(f"{base}/transfection/plans", timeout=10)
    report.check(
        "转染方案列表页可打开",
        response.status_code == 200
        and "新建方案" in response.text
        and "API 转染方案" in response.text,
        response.text[:120],
    )
    response = requests.get(
        f"{base}/transfection/plans/{plan_id}", timeout=10
    )
    report.check(
        "转染方案详情页可打开",
        response.status_code == 200
        and "打开操作指导表" in response.text
        and "条件 A" in response.text
        and "导出 XLSX" in response.text
        and "保存为转染记录" in response.text,
        response.text[:120],
    )
    response = requests.get(
        f"{base}/transfection/plans/{plan_id}/sheet", timeout=10
    )
    report.check(
        "转染操作指导表页面可打开",
        response.status_code == 200
        and "转染操作指导表" in response.text
        and response.text.count('class="tx-box"') == 2,
        str(response.text.count('class="tx-box"')),
    )
    file_import_data = {
        "name": "页面导入方案",
        "planned_at": "2026-12-30",
        "cell_line": "HEK293",
        "operator": "web",
        "measured_density": "2.0",
        "pei_stock_mg_per_ml": "1.0",
        "pei_dna_mass_ratio": "2.0",
        "complex_volume_mode": "final",
        "dna_diluent_share_percent": "50",
        "overage_percent": "0",
        "min_pipette_volume_ul": "1.0",
    }
    response = requests.post(
        f"{base}/transfection/plans/import",
        data=file_import_data,
        files={"file": ("plan.csv", plan_csv.encode("utf-8"), "text/csv")},
        allow_redirects=False,
        timeout=10,
    )
    report.check(
        "转染方案页面可上传 CSV 导入",
        response.status_code == 302
        and "/transfection/plans/" in response.headers.get("Location", ""),
        f'{response.status_code} {response.headers.get("Location", "")}',
    )
    location = response.headers.get("Location", "")
    if location:
        response = requests.get(f"{base}{location}", timeout=10)
        report.check(
            "上传导入后进入方案详情",
            response.status_code == 200 and "页面导入方案" in response.text,
            str(response.status_code),
        )
    imported_plan_id = None
    if "/transfection/plans/" in location:
        try:
            imported_plan_id = int(
                location.split("/transfection/plans/")[1].split("?")[0]
            )
        except (IndexError, ValueError):
            imported_plan_id = None
    if imported_plan_id:
        response = requests.post(
            f"{base}/transfection/plans/{imported_plan_id}/run",
            data={
                "batch_id": source_batch_id,
                "date": "2026-12-30",
                "operator": "web-commit",
                "note": "",
                "dna_lot": "",
                "pei_lot": "",
                "create_output": "0",
            },
            allow_redirects=False,
            timeout=10,
        )
        report.check(
            "方案页面可保存为转染记录",
            response.status_code == 302
            and "recorded=1" in response.headers.get("Location", ""),
            f'{response.status_code} {response.headers.get("Location", "")}',
        )
        response = requests.get(
            f"{base}/transfection/plans/{imported_plan_id}", timeout=10
        )
        report.check(
            "方案页面显示已保存",
            response.status_code == 200
            and "已保存为转染记录" in response.text,
            response.text[:120],
        )
    response = requests.post(
        f"{base}/transfection/plans/import",
        data=file_import_data,
        files={
            "file": (
                "bad.csv",
                b"condition_id,plasmid_name\nA,pGFP\n",
                "text/csv",
            )
        },
        allow_redirects=False,
        timeout=10,
    )
    report.check(
        "转染方案导入错误回显",
        response.status_code == 400 and "缺少必需列" in response.text,
        f"{response.status_code} {response.text[:120]}",
    )
    response = post(
        "/api/transfection/plans",
        {"name": "缺细胞系", "csv_text": plan_csv},
    )
    report.check("转染方案缺细胞系 400", response.status_code == 400, response.text[:120])
    response = post("/api/transfection/plans", {"name": "空内容"})
    report.check("转染方案缺 CSV 400", response.status_code == 400, response.text[:120])
    response = requests.get(f"{base}/api/transfection/plans/999999", timeout=10)
    report.check("未知转染方案 404", response.status_code == 404, str(response.status_code))
    response = requests.get(
        f"{base}/api/transfection/plans/{plan_id}/export.xlsx",
        timeout=10,
        params={},
    )
    report.check("转染方案导出仍可读", response.status_code == 200)
    before_commit_batches = len(
        requests.get(f"{base}/api/batches", timeout=10).json()["batches"]
    )
    response = post(
        f"/api/transfection/plans/{plan_id}/run",
        {
            "batch_id": source_batch_id,
            "date": "2026-12-30",
            "operator": "plan-commit",
            "note": "from plan",
            "create_output": True,
        },
    )
    committed = response.json()
    committed_run = committed.get("run") or {}
    committed_plan = committed.get("plan") or {}
    report.check(
        "转染方案可保存为转染记录",
        response.status_code == 200
        and committed.get("recorded") is True
        and committed.get("run_id")
        and committed.get("action_id")
        and committed_run.get("vessel_label") == "API 转染方案"
        and len(committed_run.get("groups") or []) == 2
        and len(
            (committed_run.get("groups") or [{}])[0]
            .get("inputs", {})
            .get("plasmids")
            or []
        )
        == 2,
        response.text[:300],
    )
    report.check(
        "方案转记录保留共转染与细胞调整快照",
        committed_run["groups"][0]["recipe"]["plan_calculation"]["adjustment"]
        == "dilute"
        and committed_run["groups"][0]["recipe"]["plan_calculation"][
            "dna_ug_per_well_total"
        ]
        == 0.75
        and committed_run["groups"][0]["recipe"]["prepared"]["dna_volume_ul"]
        > 0
        and committed_run.get("batch", {}).get("batch_id") == source_batch_id,
        str(committed_run.get("groups", [{}])[0].get("recipe"))[:200],
    )
    report.check(
        "方案保存后生成输出批次",
        bool(committed.get("output_batch_id"))
        and committed_run.get("output_batch")
        and len(
            requests.get(f"{base}/api/batches", timeout=10).json()["batches"]
        )
        == before_commit_batches + 1,
        str(committed.get("output_batch_id")),
    )
    report.check(
        "方案保存后标记已记录",
        committed_plan.get("run_id") == committed.get("run_id")
        and committed_plan.get("status") == "RECORDED",
        str(committed_plan)[:160],
    )
    response = requests.get(
        f"{base}/transfection/plans/{plan_id}", timeout=10
    )
    report.check(
        "方案详情页显示已保存状态",
        response.status_code == 200
        and "已保存为转染记录" in response.text
        and "查看转染操作卡" in response.text,
        response.text[:160],
    )
    response = requests.get(
        f"{base}/api/transfection/runs/{committed.get('run_id')}", timeout=10
    )
    committed_run_detail = response.json().get("run") or {}
    report.check(
        "方案转出的转染记录可查",
        response.status_code == 200
        and len(committed_run_detail.get("groups") or []) == 2
        and committed_run_detail.get("config", {}).get("source")
        == "transfection_plan"
        and committed_run_detail.get("config", {}).get("plan_id") == plan_id,
        response.text[:200],
    )
    response = post(
        f"/api/transfection/plans/{plan_id}/run",
        {"batch_id": source_batch_id},
    )
    report.check("方案不能重复保存", response.status_code == 400, response.text[:120])
    response = requests.patch(
        f"{base}/api/transfection/plans/{plan_id}",
        json={"measured_density": 2.5},
        timeout=10,
    )
    report.check("已记录方案不可再修改", response.status_code == 400, response.text[:120])

    # CHO 项目：新建项目、3 组批次号、首组方案、过程追踪与第 2 组生成
    project_new_page = requests.get(f"{base}/projects/new", timeout=10)
    report.check(
        "项目表单使用可变长质粒列表",
        project_new_page.status_code == 200
        and "plasmid_name_0" in project_new_page.text
        and "plasmid-template" in project_new_page.text
        and "addPlasmidRow" in project_new_page.text
        and "质粒组分（1..N）" in project_new_page.text
        and "density_tolerance" in project_new_page.text,
    )
    project_form = dict(project.project_form_defaults())
    project_form["design_csv"] = (
        "节点编号,细胞密度,DNA用量,mDNA:mPEI\n"
        "1,2,0.5,1:1\n"
        "2,6,1.5,1:5\n"
    )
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
            "group_1_count": "2",
            "group_2_date": "2027-01-05",
            "group_2_prefix": "TF20260108",
            "group_2_count": "2",
            "group_3_date": "2027-01-07",
            "group_3_prefix": "TF20260115",
            "group_3_count": "2",
        }
    )
    project_form["group_1_passage"] = "P12"
    project_form["group_1_media_lot"] = "M20261230"
    project_form["group_1_shaker"] = "S1"
    project_response = requests.post(
        f"{base}/projects/new",
        data=project_form,
        timeout=30,
        allow_redirects=True,
    )
    project_list_page = requests.get(f"{base}/projects", timeout=10)
    report.check(
        "新建项目页创建项目并生成首组方案",
        project_response.status_code == 200
        and "CHO" in project_response.text
        and "第 1 组" in project_response.text
        and "第 3 组" in project_response.text
        and "TF-20260101-1" in project_response.text
        and "编辑" in project_list_page.text
        and 'href="http://127.0.0.1:8550/"' in project_list_page.text,
        project_response.url,
    )
    match = re.search(r"/projects/(\d+)", project_response.url)
    project_id = int(match.group(1)) if match else None
    report.check("项目编号可识别", project_id is not None, project_response.url)
    project_plans = [
        item
        for item in requests.get(
            f"{base}/api/transfection/plans", timeout=10
        ).json().get("plans", [])
        if item.get("project_id") == project_id
    ]
    report.check(
        "项目首组方案含 2 条件与双质粒",
        len(project_plans) == 1
        and project_plans[0].get("condition_count") == 2
        and project_plans[0].get("plasmid_count") == 4
        and str(project_plans[0].get("name") or "").startswith("CHO")
        and project_plans[0].get("group_id") is not None,
        str(project_plans[:1]),
    )
    project_plan_id = project_plans[0]["plan_id"]
    api_project_list = requests.get(f"{base}/api/projects", timeout=10)
    api_project_detail = requests.get(
        f"{base}/api/projects/{project_id}", timeout=10
    )
    api_project_plan = requests.post(
        f"{base}/api/projects/{project_id}/groups/"
        f"{project_plans[0]['group_id']}/plan",
        timeout=20,
    )
    api_project_data = api_project_detail.json()
    report.check(
        "Flet 项目可走 JSON API 列表/详情/生成方案",
        api_project_list.status_code == 200
        and any(
            int(item.get("project_id")) == project_id
            for item in api_project_list.json().get("projects") or []
        )
        and api_project_detail.status_code == 200
        and len(api_project_data.get("project", {}).get("plasmids") or []) == 2
        and len(api_project_data.get("groups") or []) == 3
        and len(api_project_data.get("design_rows") or []) == 2
        and api_project_plan.status_code == 200
        and int(api_project_plan.json().get("plan_id")) == project_plan_id,
    )
    api_project_defaults = requests.get(
        f"{base}/api/projects/form-defaults", timeout=10
    )
    api_project_edit_form = requests.get(
        f"{base}/api/projects/{project_id}/edit-form", timeout=10
    )
    report.check(
        "Flet 项目新建/编辑表单可读取默认值与回显",
        api_project_defaults.status_code == 200
        and len(
            api_project_defaults.json().get("form", {}).get("plasmids") or []
        )
        == 2
        and api_project_edit_form.status_code == 200
        and len(
            api_project_edit_form.json().get("form", {}).get("plasmids") or []
        )
        == 2
        and api_project_edit_form.json()
        .get("form", {})
        .get("name")
        == "CHO 瞬转小试",
    )
    edit_page = requests.get(
        f"{base}/projects/{project_id}/edit", timeout=10
    )
    edit_form = dict(project_form)
    edit_form["dna_stock_a_ug_per_ul"] = "2.0"
    edit_form["group_1_passage"] = "P13"
    edit_response = requests.post(
        f"{base}/projects/{project_id}/edit",
        data=edit_form,
        timeout=60,
        allow_redirects=True,
    )
    report.check(
        "未执行项目页面可编辑并重算首组方案",
        edit_page.status_code == 200
        and edit_page.text.count("保存并重新生成未执行方案") == 1
        and edit_response.status_code == 200
        and "项目已更新" in edit_response.text
        and "P13" in edit_response.text,
        f"get={edit_page.status_code} post={edit_response.status_code} "
        f"label={edit_page.text.count('保存并重新生成未执行方案')} "
        f"updated={'项目已更新' in edit_response.text} "
        f"p13={'P13' in edit_response.text}",
    )
    project_detail = requests.get(
        f"{base}/transfection/plans/{project_plan_id}", timeout=10
    )
    report.check(
        "项目方案详情显示 10 mL 管、批次号与过程追踪",
        project_detail.status_code == 200
        and "CHO" in project_detail.text
        and "生物反应管" in project_detail.text
        and "TF-20260101-1" in project_detail.text
        and f"/transfection/plans/{project_plan_id}/process" in project_detail.text,
        project_detail.text[:160],
    )
    project_sheet = requests.get(
        f"{base}/transfection/plans/{project_plan_id}/sheet", timeout=10
    )
    report.check(
        "项目操作表使用每管口径并打印固定 SOP",
        project_sheet.status_code == 200
        and project_sheet.text.count('class="tx-box') == 2
        and "每管" in project_sheet.text
        and "DNA 加入 PEI" in project_sheet.text,
        f"boxes={project_sheet.text.count('class=\"tx-box')}",
    )
    process_response = requests.get(
        f"{base}/transfection/plans/{project_plan_id}/process", timeout=10
    )
    report.check(
        "过程追踪页按条件渲染并显示批次号",
        process_response.status_code == 200
        and "TF-20260101-1" in process_response.text
        and "d1_density__N01" in process_response.text,
    )
    processed = requests.post(
        f"{base}/transfection/plans/{project_plan_id}/process",
        data={
            "d1_density__N01": "4.1",
            "d1_viability__N01": "97.5",
            "d35_viability__N01": "95.0",
            "harvest_density__N01": "9.5",
            "titer_mg_per_l__N01": "120.5",
            "purity_percent__N01": "98.2",
            "feed_volume_ml__N01": "1.1",
        },
        timeout=20,
        allow_redirects=True,
    )
    report.check(
        "过程追踪读数保存成功",
        processed.status_code == 200
        and "过程读数已保存" in processed.text
        and "120.5" in processed.text,
    )
    measurements_page = requests.get(
        f"{base}/transfection/plans/{project_plan_id}/measurements", timeout=10
    )
    measure_posts = []
    for density in ("4.0", "4.2"):
        measure_posts.append(
            requests.post(
                f"{base}/transfection/plans/{project_plan_id}/measurements",
                data={
                    "condition_id": "N01",
                    "stage": "D1",
                    "measured_at": "2026-12-31",
                    "density": density,
                    "viability": "97.5",
                    "diameter": "12.5",
                },
                timeout=20,
                allow_redirects=True,
            )
        )
    measurements_after = requests.get(
        f"{base}/transfection/plans/{project_plan_id}/measurements", timeout=10
    )
    report.check(
        "过程多次测量页可保存同一天两组数据并显示汇总",
        measurements_page.status_code == 200
        and all(response.status_code == 200 for response in measure_posts)
        and measurements_after.status_code == 200
        and "共 2 条" in measurements_after.text
        and "4.1" in measurements_after.text
        and "CV%" in measurements_after.text,
        f"page={measurements_page.status_code} "
        f"posts={[r.status_code for r in measure_posts]} "
        f"after={measurements_after.status_code} "
        f"count2={'共 2 条' in measurements_after.text} "
        f"mean={'4.1' in measurements_after.text} "
        f"cv={'CV%' in measurements_after.text}",
    )
    counts_page = requests.get(f"{base}/counts", timeout=10)
    count_create = requests.post(
        f"{base}/counts",
        data={
            "raw_counts": "4.0 4.2",
            "measured_at": "2026-12-31",
            "sample_name": "API 基础计数",
            "viability": "97.5",
            "diameter": "12.5",
        },
        timeout=20,
        allow_redirects=True,
    )
    count_match = re.search(r"/counts/(\d+)", count_create.url)
    basic_count_id = int(count_match.group(1)) if count_match else None
    count_detail = requests.get(
        f"{base}/counts/{basic_count_id}", timeout=10
    )
    report.check(
        "基础计数保存后可按路径搜索目标操作",
        counts_page.status_code == 200
        and count_create.status_code == 200
        and basic_count_id is not None
        and "基础计数已保存" in count_create.text
        and "target-search" in count_detail.text
        and "转染项目 / CHO 瞬转小试 / 第1组 / 1 / D1"
        in count_detail.text
        and "生长实验 / 生长对比测试 / 低血清" in count_detail.text,
    )
    process_import = requests.post(
        f"{base}/counts/{basic_count_id}/import-process",
        data={
            "plan_id": project_plan_id,
            "condition_id": "N01",
            "stage": "D1",
            "measured_at": "2026-12-31",
        },
        timeout=20,
        allow_redirects=True,
    )
    measurements_imported = requests.get(
        f"{base}/transfection/plans/{project_plan_id}/measurements", timeout=10
    )
    report.check(
        "基础计数可导入转染过程某条件阶段",
        process_import.status_code == 200
        and "已导入转染过程测量" in process_import.text
        and "共 3 条" in measurements_imported.text
        and f"基础计数 #{basic_count_id}" in measurements_imported.text,
    )
    growth_import = requests.post(
        f"{base}/counts/{basic_count_id}/import-growth",
        data={
            "experiment_id": growth_id,
            "arm_id": arm_id_1,
            "measured_at": "2026-12-31",
        },
        timeout=20,
        allow_redirects=True,
    )
    report.check(
        "基础计数可导入生长实验某瓶的某天",
        growth_import.status_code == 200
        and "已导入生长实验测量" in growth_import.text,
    )
    api_counts = requests.get(f"{base}/api/basic-counts", timeout=10)
    api_targets = requests.get(
        f"{base}/api/basic-counts/{basic_count_id}/targets", timeout=10
    )
    api_count_create = requests.post(
        f"{base}/api/basic-counts",
        json={
            "raw_counts": "3.0 3.1",
            "measured_at": "2026-12-31",
            "sample_name": "API JSON 基础计数",
        },
        timeout=20,
    )
    report.check(
        "Flet 基础计数可走 JSON API 列表/创建/目标",
        api_counts.status_code == 200
        and api_counts.json().get("count", 0) >= 1
        and api_targets.status_code == 200
        and len(api_targets.json().get("targets") or []) >= 1
        and any(
            item.get("kind") == "growth"
            for item in api_targets.json().get("targets") or []
        )
        and api_count_create.status_code == 200
        and api_count_create.json().get("count", {}).get("sample_name")
        == "API JSON 基础计数",
    )
    api_count_id = int(api_count_create.json()["count"]["count_id"])
    api_target_list = api_targets.json().get("targets") or []
    api_growth_target = next(
        item for item in api_target_list if item.get("kind") == "growth"
    )
    api_process_target = next(
        item for item in api_target_list if item.get("kind") == "process"
    )
    api_json_growth = requests.post(
        f"{base}/api/basic-counts/{api_count_id}/import-growth",
        json={
            "experiment_id": api_growth_target["experiment_id"],
            "arm_id": api_growth_target["arm_id"],
            "measured_at": "2027-01-02",
        },
        timeout=20,
    )
    api_json_process = requests.post(
        f"{base}/api/basic-counts/{api_count_id}/import-process",
        json={
            "plan_id": api_process_target["plan_id"],
            "condition_id": api_process_target["condition_id"],
            "stage": api_process_target["stage"],
            "measured_at": "2027-01-02",
        },
        timeout=20,
    )
    report.check(
        "Flet 基础计数可走 JSON API 导入生长/转染过程",
        api_json_growth.status_code == 200
        and api_json_process.status_code == 200
        and bool(api_json_growth.json().get("measurements"))
        and bool(api_json_process.json().get("measurement")),
    )
    density_patch = requests.patch(
        f"{base}/api/transfection/plans/{project_plan_id}",
        json={"measured_density": 3.0},
        timeout=20,
    )
    density_plan_page = requests.get(
        f"{base}/transfection/plans/{project_plan_id}", timeout=10
    )
    density_page = requests.get(
        f"{base}/transfection/plans/{project_plan_id}/density", timeout=10
    )
    report.check(
        "方案计数后弹出密度调整提示并按目标密度给方案",
        density_patch.status_code == 200
        and density_plan_page.status_code == 200
        and "density-dialog" in density_plan_page.text
        and "目标密度 2" in density_page.text
        and "目标密度 6" in density_page.text
        and "稀释" in density_page.text
        and "浓缩" in density_page.text,
    )
    density_confirm = requests.post(
        f"{base}/transfection/plans/{project_plan_id}/density/confirm",
        data={"target_density": "2.0"},
        timeout=20,
        allow_redirects=True,
    )
    density_recount = requests.post(
        f"{base}/transfection/plans/{project_plan_id}/density/recount",
        data={"target_density": "2.0", "result_density": "2.05"},
        timeout=20,
        allow_redirects=True,
    )
    density_after = requests.get(
        f"{base}/transfection/plans/{project_plan_id}/density", timeout=10
    )
    report.check(
        "密度调整确认写日志，复测进入容差后结束该梯度循环",
        density_confirm.status_code == 200
        and "请复测" in density_confirm.text
        and density_recount.status_code == 200
        and "复测密度已保存" in density_recount.text
        and "密度调整日志（共 2 条）" in density_after.text
        and "目标密度 2" in density_after.text,
    )
    api_density = requests.get(
        f"{base}/api/transfection/plans/{project_plan_id}/density", timeout=10
    )
    api_density_confirm = requests.post(
        f"{base}/api/transfection/plans/{project_plan_id}/density/confirm",
        json={"target_density": 6.0},
        timeout=20,
    )
    api_density_recount = requests.post(
        f"{base}/api/transfection/plans/{project_plan_id}/density/recount",
        json={"target_density": 6.0, "result_density": 6.05},
        timeout=20,
    )
    api_density_after = requests.get(
        f"{base}/api/transfection/plans/{project_plan_id}/density", timeout=10
    )
    report.check(
        "Flet 密度调整可走 JSON API：目标/确认/复测",
        api_density.status_code == 200
        and len(api_density.json().get("groups") or []) == 2
        and api_density_confirm.status_code == 200
        and api_density_recount.status_code == 200
        and len(api_density_after.json().get("logs") or []) == 4
        and all(
            item.get("status") == "READY"
            for item in api_density_after.json().get("groups") or []
        ),
    )
    api_process = requests.get(
        f"{base}/api/transfection/plans/{project_plan_id}/process", timeout=10
    )
    api_process_save = requests.post(
        f"{base}/api/transfection/plans/{project_plan_id}/process",
        json={
            "condition_id": "N01",
            "d1_density": "4.5",
            "d1_viability": "96",
            "d1_diameter": "13",
            "d1_at": "2027-01-02",
            "note": "Flet 过程 API",
        },
        timeout=20,
    )
    api_measurement_add = requests.post(
        f"{base}/api/transfection/plans/{project_plan_id}/measurements",
        json={
            "condition_id": "N01",
            "stage": "D1",
            "measured_at": "2027-01-03",
            "density": "4.8",
            "viability": "97",
        },
        timeout=20,
    )
    api_measurement_id = (
        api_measurement_add.json().get("measurement", {}).get("measurement_id")
    )
    api_measurement_delete = requests.delete(
        f"{base}/api/transfection/plans/{project_plan_id}/measurements/"
        f"{api_measurement_id}",
        timeout=20,
    )
    report.check(
        "Flet 过程追踪可走 JSON API：读数/多次测量/删除",
        api_process.status_code == 200
        and len(api_process.json().get("plan", {}).get("conditions") or []) >= 1
        and api_process_save.status_code == 200
        and len(api_process_save.json().get("rows") or []) == 1
        and api_measurement_add.status_code == 200
        and bool(api_measurement_id)
        and api_measurement_delete.status_code == 200,
    )
    group_actions = re.findall(
        r'/projects/(\d+)/groups/(\d+)/plan', project_response.text
    )
    report.check(
        "项目页给出待生成组的方案入口",
        len(group_actions) >= 1,
        str(group_actions),
    )
    if group_actions:
        project_id_from_action, group_id = group_actions[0]
        group_response = requests.post(
            f"{base}/projects/{project_id_from_action}/groups/{group_id}/plan",
            timeout=20,
            allow_redirects=True,
        )
        report.check(
            "第 2 组可生成独立方案并跳转",
            group_response.status_code == 200
            and "/transfection/plans/" in group_response.url,
            group_response.url,
        )
        group_plan_id = int(
            group_response.url.split("/transfection/plans/")[1].split("?")[0]
        )
        group_plan_detail = requests.get(
            f"{base}/transfection/plans/{group_plan_id}", timeout=10
        )
        report.check(
            "第 2 组方案使用自己的批次前缀",
            "TF20260108-1" in group_plan_detail.text,
        )

    # 24. 传代提醒：按 C2 星期推算「今天」到期的 ACTIVE 批次
    weekday_items = {f"seeding.c2.{index}": 0.5 for index in range(1, 8)}
    response = post(
        "/api/config",
        {
            "items": weekday_items,
            "effective_from": dt.date.today().isoformat(),
            "updated_by": "tester",
        },
    )
    report.check(
        "可为传代提醒配置全部 C2 星期",
        response.status_code == 200,
        response.text[:120],
    )
    today = dt.date.today()
    tomorrow = (today + dt.timedelta(days=1)).isoformat()
    batch_list = requests.get(f"{base}/api/batches", params={"limit": 1000}, timeout=10)
    all_batches = batch_list.json().get("batches") or []
    expected_today = {
        batch["batch_id"]
        for batch in all_batches
        if str(batch.get("status") or "").upper() == "ACTIVE"
        and str(batch.get("created_at") or "")[:10] == today.isoformat()
    }
    due_response = requests.get(
        f"{base}/api/passages/due", params={"date": tomorrow}, timeout=10
    )
    due_data = due_response.json()
    got_due = {item.get("batch_id") for item in due_data.get("batches") or []}
    report.check(
        "传代提醒接口返回次日到期的 ACTIVE 批次",
        due_response.status_code == 200
        and due_data.get("ok") is True
        and due_data.get("passage_weekdays") == [1, 2, 3, 4, 5, 6, 7]
        and expected_today.issubset(got_due),
        f"{sorted(expected_today)} / {sorted(got_due)} / {due_data.get('passage_weekdays')}",
    )
    report.check(
        "传代提醒条目包含批次号、细胞系和传代日",
        bool(due_data.get("batches"))
        and all(
            item.get("batch_id") and item.get("cell_line") and item.get("due_date")
            for item in due_data.get("batches") or []
        ),
        str((due_data.get("batches") or [])[:2]),
    )

    return report.summary()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
