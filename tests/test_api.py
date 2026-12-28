"""HTTP 接口测试：需要一个已经启动的服务端（run_all.py 会负责拉起）。

单独运行：
    SPLITEMATE_TEST_API=http://127.0.0.1:8010 python3 tests/test_api.py
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import Reporter, api_base  # noqa: E402

import requests  # noqa: E402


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

    return report.summary()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
