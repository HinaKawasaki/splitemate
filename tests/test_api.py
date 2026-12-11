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

    # 3. 改工艺配置（按日期生效）
    response = post(
        "/api/config",
        {"items": {"seeding.c2.6": 0.6}, "effective_from": "2026-12-05", "updated_by": "tester"},
    )
    report.check("写入配置 200", response.status_code == 200, response.text[:120])
    response = requests.get(f"{base}/api/config", params={"date": "2026-12-05"}, timeout=10)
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

    return report.summary()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
