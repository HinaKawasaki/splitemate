"""客户端流程测试：MockPage + 真实 HTTP 服务，不需要图形界面。

单独运行：
    SPLITEMATE_TEST_API=http://127.0.0.1:8010 python3 tests/test_client.py
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import Reporter, api_base, bootstrap  # noqa: E402

# 测试期间把客户端配置写到临时文件，避免污染用户家目录、也避免上次的地址串到本次
import os  # noqa: E402
import tempfile  # noqa: E402

os.environ.setdefault(
    "SPLITEMATE_CLIENT_CONFIG",
    str(__import__("pathlib").Path(tempfile.mkdtemp(prefix="splitemate-client-")) / "client.json"),
)

bootstrap()

import flet as ft  # noqa: E402
from api_client import SplitMateApi  # noqa: E402
import backend_discovery  # noqa: E402
import i18n  # noqa: E402
import main as client_main  # noqa: E402


class MockPage:
    """只实现 SplitMateApp 用到的那几个方法。"""

    def __init__(self) -> None:
        self.controls: list = []
        self.title = ""
        self.padding = None
        self.updates = 0
        self.launched: list[str] = []
        self.scrolled: list[dict] = []

    def add(self, *controls) -> None:
        self.controls.extend(controls)

    def update(self) -> None:
        self.updates += 1

    def launch_url(self, url: str) -> None:
        self.launched.append(url)

    def run_task(self, handler, *args, **kwargs):
        """真 Flet 是把协程丢到事件循环里；测试里直接跑完，省掉线程。"""
        import asyncio

        if asyncio.iscoroutinefunction(handler):
            asyncio.run(handler(*args, **kwargs))

    async def scroll_to(self, **kwargs) -> None:
        self.scrolled.append(kwargs)


class NoLaunchPage(MockPage):
    """Flet 1.x 的 Page 没有 launch_url，用来覆盖 UrlLauncher 分支。"""

    launch_url = None


class QueryPage(MockPage):
    """带 URL query 的页面，用来测基础计数带出到传代表单。"""

    query = {"count_id": "1", "target": "passage"}


def texts(column) -> str:
    return "\n".join(str(c.value) for c in column.controls if getattr(c, "value", None))


def main() -> int:
    report = Reporter("客户端流程")
    page = MockPage()
    app = client_main.SplitMateApp(page, SplitMateApi(api_base()))

    report.check("界面已挂载", len(page.controls) >= 3, f"{len(page.controls)} 个控件")
    report.check("启动即连上服务", "已连接" in app.status_text.value, app.status_text.value)
    report.check("批次下拉已填充", len(app.parent_dd.options) >= 2, f"{len(app.parent_dd.options)} 项")
    report.check(
        "全局主题与中文字体已加载",
        app.page.theme is not None and bool(app.page.fonts),
        str(getattr(app.page, "fonts", None)),
    )
    label_style = getattr(
        getattr(app.page.theme, "input_decoration_theme", None), "label_style", None
    )
    report.check(
        "输入框标签字体注册了拉丁 fallback（修复 ⁶ / µ 空白）",
        bool(label_style)
        and label_style.font_family_fallback == [client_main.UI_LATIN_FONT_FAMILY],
        str(getattr(label_style, "font_family_fallback", None)),
    )

    # 0. 密度规划视图：算法未接入时给出明确提示，输入仍被校验
    app.switch_view("density")
    report.check("密度视图可切换", app.current_view == "density", app.current_view)
    app.plan_cell_line_field.value = "HEK293"
    app.plan_use_case_field.value = "转染"
    app.plan_low_field.value = "0.3"
    app.plan_high_field.value = "3.0"
    app.plan_expected_field.value = "2.5"
    app.plan_interval_field.value = "3"
    app.plan_interval_unit.value = "天"
    app.plan_current_field.value = "3.5"
    app.plan_volume_field.value = "50"
    app.do_density_plan()
    density_body = texts(app.plan_result_column)
    report.check("密度页提示算法待接入", "算法待接入" in density_body, density_body[:160])
    report.check("密度页回显 72 小时", "72" in density_body, density_body[:160])
    report.check("密度页未启用填入按钮", app.plan_apply_button.visible is False)
    app.plan_low_field.value = "3"
    app.plan_high_field.value = "1"
    app.do_density_plan()
    report.check("密度页拦截倒序范围", "上限" in app.status_text.value, app.status_text.value)

    # 算法接入后的两条路径：结果显示 + 填入传代 C2（用假的 API 返回值，不依赖真实算法）
    app.plan_low_field.value = "0.3"
    app.plan_high_field.value = "3.0"
    original_plan = app.api.plan_density
    app.api.plan_density = lambda **kwargs: {
        "ok": True,
        "algorithm_ready": True,
        "target_density": 0.39,
        "fold": 6.35,
        "predicted_density": 2.5,
        "inputs": {"hours_until_sampling": 72},
        "warnings": [],
    }
    try:
        app.do_density_plan()
        report.check(
            "密度结果可显示", "0.39" in texts(app.plan_result_column), texts(app.plan_result_column)[:80]
        )
        report.check("填入按钮已启用", app.plan_apply_button.visible is True)
        app.apply_plan_density()
        report.check("C2 已填入传代页", app.density_field.value == "0.39", app.density_field.value)
        report.check("填入后回到传代页", app.current_view == "passage", app.current_view)
    finally:
        app.api.plan_density = original_plan
        app.density_field.value = ""
    app.switch_view("passage")
    report.check("可返回传代视图", app.current_view == "passage", app.current_view)

    # 0.5 转染 DNA/PEI 视图：预填 SOP、计算、非法输入
    app.switch_view("transfection")
    report.check("转染视图可切换", app.current_view == "transfection", app.current_view)
    report.check(
        "转染默认值已预填",
        bool((app.tx_dna_ug_field.value or "").strip())
        and bool((app.tx_dna_stock_field.value or "").strip())
        and bool((app.tx_pei_stock_field.value or "").strip()),
        f"{app.tx_dna_ug_field.value!r} / {app.tx_dna_stock_field.value!r} / "
        f"{app.tx_pei_stock_field.value!r}",
    )
    report.check(
        "转染口径与移液下限已预填",
        app.tx_mode_dd.value == "final"
        and (app.tx_share_field.value or "").strip() == "50"
        and (app.tx_min_pipette_field.value or "").strip() == "1",
        f"{app.tx_mode_dd.value!r} / {app.tx_share_field.value!r} / "
        f"{app.tx_min_pipette_field.value!r}",
    )
    report.check(
        "转染板型预设已加载",
        len(app.tx_preset_dd.options) >= 4,
        str(len(app.tx_preset_dd.options)),
    )
    plan_launch_before = len(page.launched)
    app.open_transfection_plans()
    report.check(
        "客户端打开转染实验方案页",
        len(page.launched) == plan_launch_before + 1
        and page.launched[-1].endswith("/transfection/plans"),
        page.launched[-1] if page.launched else "",
    )
    counts_launch_before = len(page.launched)
    app.open_counts()
    report.check(
        "客户端打开基础计数页",
        len(page.launched) == counts_launch_before + 1
        and page.launched[-1].endswith("/counts"),
        page.launched[-1] if page.launched else "",
    )
    projects_launch_before = len(page.launched)
    app.open_projects()
    report.check(
        "客户端打开项目页",
        len(page.launched) == projects_launch_before + 1
        and page.launched[-1].endswith("/projects"),
        page.launched[-1] if page.launched else "",
    )
    # Flet 1.x：Page 没有 launch_url；网页版必须通过 UrlLauncher 打开新标签
    async_page = NoLaunchPage()
    original_page = app.page
    original_url_launcher = client_main.ft.UrlLauncher

    class FakeUrlLauncher:
        launched = []

        async def launch_url(self, url, **kwargs):
            FakeUrlLauncher.launched.append((url, kwargs))

    try:
        client_main.ft.UrlLauncher = FakeUrlLauncher
        app.page = async_page
        app.open_transfection_plans()
        app.open_projects()
    finally:
        app.page = original_page
        client_main.ft.UrlLauncher = original_url_launcher
    report.check(
        "Flet 1.x 网页按钮通过 UrlLauncher 在新标签打开",
        len(FakeUrlLauncher.launched) == 2
        and FakeUrlLauncher.launched[0][0].endswith("/transfection/plans")
        and FakeUrlLauncher.launched[1][0].endswith("/projects")
        and all(
            item[1].get("web_only_window_name") == "_blank"
            for item in FakeUrlLauncher.launched
        ),
        str(FakeUrlLauncher.launched),
    )
    app.tx_preset_dd.value = "96well"
    app.on_tx_preset_change()
    report.check(
        "选板型预设填入 DNA 与复合物体积",
        app.tx_vessel_field.value == "96 孔板"
        and app.tx_dna_ug_field.value == "0.1"
        and app.tx_complex_field.value == "0.02",
        f"{app.tx_vessel_field.value!r} / {app.tx_dna_ug_field.value!r} / "
        f"{app.tx_complex_field.value!r}",
    )
    app.tx_preset_dd.value = ""
    app.tx_vessel_field.value = "6 孔板"
    app.tx_vessels_field.value = "2"
    app.tx_cells_field.value = "2000000"
    app.tx_dna_ug_field.value = "2"
    app.tx_dna_stock_field.value = "1"
    app.tx_pei_stock_field.value = "1"
    app.tx_ratio_field.value = "2"
    app.tx_complex_field.value = "0.2"
    app.tx_overage_field.value = "10"
    app.do_transfection_calc()
    tx_body = texts(app.tx_result_column)
    report.check("转染计算显示每孔用量", "每孔用量" in tx_body, tx_body[:160])
    report.check(
        "转染计算显示稀释液",
        "稀释液" in tx_body and "194" in tx_body,
        tx_body[:240],
    )
    report.check(
        "转染计算显示双管分液",
        "DNA 管" in tx_body and "PEI 管" in tx_body and "97" in tx_body,
        tx_body[:240],
    )
    report.check(
        "转染计算显示建议配制",
        "建议配制" in tx_body and "426.8" in tx_body,
        tx_body[:320],
    )
    report.check(
        "转染计算未写入记录",
        "未写入记录" in app.status_text.value,
        app.status_text.value,
    )
    app.tx_complex_field.value = "0.001"
    app.do_transfection_calc()
    report.check(
        "转染非法复合物体积被拦下",
        "计算失败" in app.status_text.value,
        app.status_text.value,
    )
    report.check(
        "转染错误显示在结果区",
        "复合物体积太小" in texts(app.tx_result_column),
        texts(app.tx_result_column)[:240],
    )
    app.tx_complex_field.value = "0.2"
    app.tx_mode_dd.value = "per_tube"
    app.do_transfection_calc()
    per_tube_body = texts(app.tx_result_column)
    report.check(
        "转染每管稀释液口径可切换",
        "每管稀释液" in per_tube_body
        and "406" in per_tube_body
        and "893.2" in per_tube_body,
        per_tube_body[:320],
    )
    app.tx_mode_dd.value = "final"
    app.add_tx_group(label="A", vessels="2", dna_ug_per_vessel="2")
    app.add_tx_group(label="B", vessels="3", dna_ug_per_vessel="1")
    app.do_transfection_calc()
    group_body = texts(app.tx_result_column)
    report.check(
        "一板多组在客户端显示各组",
        "A · 每孔用量" in group_body and "B · 每孔用量" in group_body,
        group_body[:240],
    )
    report.check(
        "一板多组在客户端显示合计",
        "各组总计" in group_body and "7" in group_body,
        group_body[:520],
    )
    app.clear_tx_groups()
    report.check(
        "分组可清空",
        len(app.tx_groups) == 0 and len(app.tx_groups_column.controls) == 0,
        str(len(app.tx_groups)),
    )
    report.check(
        "转染来源批次可选择",
        len(app.tx_batch_dd.options) > 1,
        str(len(app.tx_batch_dd.options)),
    )
    source_batch = next(
        (
            batch
            for batch in app.batches_by_id.values()
            if batch.get("status") == "ACTIVE" and batch.get("passage") is not None
        ),
        None,
    )
    report.check("存在可转染的活跃批次", source_batch is not None, str(source_batch))
    if source_batch is not None:
        app.tx_batch_dd.value = source_batch["batch_id"]
        app.tx_dna_lot_field.value = "DNA-LOT-CLIENT"
        app.tx_pei_lot_field.value = "PEI-LOT-CLIENT"
        app.tx_operator_field.value = "client-tester"
        app.tx_note_field.value = "client tx"
        app.tx_create_output.value = True
        app.do_transfection_record()
        report.check(
            "客户端保存转染记录",
            "已保存转染记录" in app.status_text.value
            and "输出批次" in app.status_text.value,
            app.status_text.value,
        )
        report.check(
            "保存后结果标记为已保存",
            "已保存为转染记录" in texts(app.tx_result_column),
            texts(app.tx_result_column)[-80:],
        )
        runs_body = texts(app.tx_runs_column)
        report.check(
            "客户端显示最近转染记录",
            "DNA-LOT-CLIENT" in runs_body and "client-tester" in runs_body,
            runs_body[:240],
        )
        report.check(
            "转染后批次已刷新进列表",
            any(
                "转染自" in (batch.get("note") or "")
                for batch in app.batches_by_id.values()
            ),
        )
        count_before_no_output = len(app.batches_by_id)
        app.tx_vessels_field.value = "1"
        app.tx_create_output.value = False
        app.do_transfection_record()
        report.check(
            "客户端可不建输出批次",
            "已保存转染记录" in app.status_text.value
            and "输出批次" not in app.status_text.value,
            app.status_text.value,
        )
        report.check(
            "不建输出批次不新增批次",
            len(app.batches_by_id) == count_before_no_output,
            f"{count_before_no_output} -> {len(app.batches_by_id)}",
        )
        measurement_run = app.tx_current_run or {}
        measurement_group = (app.tx_measure_group_dd.value or "").strip()
        report.check(
            "保存后自动选中新记录并加载分组",
            bool(measurement_run.get("run_id") and measurement_group),
            f'{measurement_run.get("run_id")} / {measurement_group}',
        )
        app.tx_eff_field.value = "80 82 78"
        app.tx_via_field.value = "90 92"
        app.tx_hours_field.value = "48"
        app.tx_method_field.value = "flow"
        app.tx_measure_operator_field.value = "measure-client"
        app.tx_measure_note_field.value = "client measurement"
        app.do_transfection_measure()
        report.check(
            "客户端保存效率与存活率",
            "已保存读数" in app.status_text.value,
            app.status_text.value,
        )
        measurement_body = texts(app.tx_measurements_column)
        report.check(
            "客户端显示读数与重复孔 QC",
            "效率 80%" in measurement_body
            and "存活率 91%" in measurement_body
            and "正常" in measurement_body
            and "48 h" in measurement_body,
            measurement_body[:240],
        )
        report.check(
            "保存读数后刷新记录详情",
            len((app.tx_current_run or {}).get("measurements") or []) == 1
            and (app.tx_eff_field.value or "") == "",
            str(len((app.tx_current_run or {}).get("measurements") or [])),
        )
        app.do_transfection_measure()
        report.check(
            "读数至少填一项",
            "至少填一项" in app.status_text.value,
            app.status_text.value,
        )
        launched_before = len(page.launched)
        app.open_transfection_card()
        report.check(
            "客户端打开操作卡",
            len(page.launched) == launched_before + 1
            and page.launched[-1].startswith(
                "data:text/html;charset=utf-8,"
            ),
            page.launched[-1] if page.launched else "",
        )
        app.open_transfection_tube_label("dna")
        report.check(
            "客户端下载 DNA 管标签",
            len(page.launched) == launched_before + 2
            and f'/labels/{measurement_group}/dna' in page.launched[-1],
            page.launched[-1] if page.launched else "",
        )
        app.open_transfection_tube_label("pei")
        report.check(
            "客户端下载 PEI 管标签",
            len(page.launched) == launched_before + 3
            and f'/labels/{measurement_group}/pei' in page.launched[-1],
            page.launched[-1] if page.launched else "",
        )
        app.tx_batch_dd.value = ""
        app.do_transfection_record()
        report.check(
            "保存转染要求来源批次",
            "请先选择来源细胞批次" in app.status_text.value,
            app.status_text.value,
        )
    app.switch_view("passage")
    report.check("可从转染返回传代", app.current_view == "passage", app.current_view)

    # 1. 只计算
    app.counts_field.value = "2.50 2.60 2.45 2.55"
    app.volume_field.value = "50"
    app.date_field.value = "2026-12-05"
    app.do_calc()
    body = texts(app.result_column)
    report.check("计算显示平均密度", "平均密度" in body, body.replace("\n", " | ")[:120])
    report.check("校验横条已显示", app.verdict_banner.visible is True)
    report.check(
        "通过时为绿色横条", app.verdict_banner.bgcolor == "#E8F5E9", str(app.verdict_banner.bgcolor)
    )
    report.check("计算显示 V1 与培养基", "原液" in body and "补加培养基" in body)
    report.check("计算阶段不显示批次号", "批次号" not in body)
    report.check("计算阶段无标签", app.label_image.visible is False)

    # 1.5 编号预览
    app.culture_type_field.value = "SUSP"
    app.preview_batch_id()
    report.check(
        "编号预览成功", "下一个编号" in app.status_text.value, app.status_text.value
    )

    # 2. 正式记录
    app.cell_line_field.value = "CELL_LINE_Y"
    app.passage_field.value = "3"
    app.operator_field.value = "tester"
    app.do_record()
    body = texts(app.result_column)
    report.check("记录后显示批次号", "批次号" in body, body.replace("\n", " | ")[:160])
    report.check("记录后有标签文件名", bool(app.state["filename"]), str(app.state["filename"]))
    report.check("标签预览已显示", app.label_image.visible is True)
    report.check("预览走 PNG 接口", "/api/preview/" in app.label_image.src, app.label_image.src)
    report.check("标签地址可复制", "download=1" in app.label_url_field.value, app.label_url_field.value)
    report.check(
        "标签图有加载失败提示",
        getattr(app.label_image, "error_content", None) is not None,
        str(getattr(app.label_image, "error_content", None))[:60],
    )
    report.check("状态栏提示已记录", "已记录" in app.status_text.value, app.status_text.value)
    report.check(
        "按钮下方也有已记录提示",
        app.action_status.visible is True and "已记录" in app.action_status.content.value,
        f'{app.action_status.visible} / {app.action_status.content.value}',
    )
    report.check("记录完按钮解锁", app.record_button.disabled is False)

    # 2.5 手机上点了按钮要有可见变化：把结果滚进视野
    app.is_narrow = True
    app.is_workbench_narrow = True
    app.passage_field.value = "4"  # 换一笔数据，避开连点去重
    page.scrolled.clear()
    app.do_record()
    report.check(
        "窄屏记录后自动滚到结果",
        bool(page.scrolled) and page.scrolled[-1].get("offset") == -1,
        str(page.scrolled[-1:]),
    )
    page.scrolled.clear()
    app.do_calc()
    report.check(
        "窄屏计算后也滚到结果",
        bool(page.scrolled) and page.scrolled[-1].get("offset") == -1,
        str(page.scrolled[-1:]),
    )
    app.is_narrow = False
    app.is_workbench_narrow = False
    page.scrolled.clear()
    app.do_calc()
    report.check("宽屏不滚动", not page.scrolled, str(page.scrolled))

    # 2.6 连点两下：同一笔数据只记一条
    app.passage_field.value = "5"
    before = len(app.api.list_batches(limit=500))

    async def _noop():
        return None

    app._scroll_to_results = lambda delay=0: page.run_task(_noop)  # 别让测试等滚动动画
    app.do_record()
    app.do_record()  # 第二次是连点，应被去重
    after = len(app.api.list_batches(limit=500))
    report.check("连点两下只记一条", after == before + 1, f"{before} -> {after}")
    report.check(
        "去重后按钮仍可用",
        app.record_button.disabled is False and app._recording is False,
        f"disabled={app.record_button.disabled} recording={app._recording}",
    )

    # 3. 下载按钮
    app.download_label()
    report.check("下载触发打开链接", any("download=1" in url for url in page.launched), str(page.launched[-1:]))

    # 4. 不可靠数据 → 出现强制按钮
    app.counts_field.value = "2.0 3.0 1.5 3.5"
    app.do_record()
    report.check("不可靠数据被拦下", app.force_button.visible is True)
    report.check("状态栏提示未写入", "未写入" in app.status_text.value, app.status_text.value)
    report.check(
        "按钮下方提示未写入",
        "未写入" in app.action_status.content.value,
        app.action_status.content.value,
    )

    # 5. 强制记录
    app.do_record(force=True)
    report.check(
        "强制后记录成功",
        app.force_button.visible is False and "已记录" in app.status_text.value,
        app.status_text.value,
    )

    # 6. 输入校验
    app.counts_field.value = "abc"
    app.do_record()
    report.check("非法计数给出提示", "输入有误" in app.status_text.value, app.status_text.value)

    app.counts_field.value = "2.5"
    app.cell_line_field.value = ""
    app.do_record()
    report.check("缺细胞系给出提示", "请填写细胞系" in app.status_text.value, app.status_text.value)

    # 6.5 父批次联动
    candidates = [option.key for option in app.parent_dd.options if option.key]
    report.check("下拉里有可选批次", bool(candidates), str(candidates[:3]))
    if candidates:
        app.parent_dd.value = candidates[0]
        app.on_parent_change()
        parent = app.batches_by_id[candidates[0]]
        report.check(
            "选父批次自动带出细胞系",
            app.cell_line_field.value == str(parent.get("cell_line")),
            f'{app.cell_line_field.value} vs {parent.get("cell_line")}',
        )
        report.check(
            "代次自动 +1",
            app.passage_field.value == str(int(parent["passage"]) + 1),
            f'{app.passage_field.value} vs {int(parent["passage"]) + 1}',
        )
        report.check(
            "细胞系与代次被锁定",
            app.cell_line_field.read_only and app.passage_field.read_only,
            f'cell_line.read_only={app.cell_line_field.read_only}',
        )
        app.parent_dd.value = ""
        app.on_parent_change()
        report.check(
            "清空父批次后解锁",
            not app.cell_line_field.read_only and not app.passage_field.read_only,
        )

    # 6.6 未通过时横条变红
    app.counts_field.value = "2.0 3.0 1.5 3.5"
    app.do_calc()
    report.check(
        "未通过时红色横条", app.verdict_banner.bgcolor == "#FFEBEE", str(app.verdict_banner.bgcolor)
    )

    # 6.7 谱系视图与状态标记
    tree_candidates = [option.key for option in app.tree_dd.options if option.key]
    report.check("谱系下拉已填充", bool(tree_candidates), str(tree_candidates[:2]))
    if tree_candidates:
        parent_ids = {
            str(batch.get("parent_batch_id"))
            for batch in app.batches_by_id.values()
            if batch.get("parent_batch_id")
        }
        tree_root = next(
            (key for key in tree_candidates if key in parent_ids), tree_candidates[0]
        )
        app.tree_dd.value = tree_root
        app.view_tree()
        report.check(
            "谱系画出节点", len(app.tree_rendered_ids) >= 1, str(app.tree_rendered_ids[:3])
        )
        report.check(
            "根节点是被选批次",
            bool(app.tree_rendered_ids) and app.tree_dd.value in app.tree_rendered_ids,
            str(app.tree_rendered_ids[:4]),
        )
        report.check("自动切到谱系视图", app.current_view == "tree", app.current_view)
        app.show_batch_detail(app.tree_dd.value)
        report.check(
            "点节点后详情已填充", "批次" in app.tree_detail.value, app.tree_detail.value[:60]
        )
        descendants = [
            node_id for node_id in app.tree_rendered_ids if node_id != app.tree_dd.value
        ]
        if descendants:
            child_id = descendants[0]
            app.select_tree_batch(child_id)
            report.check(
                "点击子代后切换当前操作批次",
                app.tree_selected_batch == child_id
                and child_id in app.tree_selected_text.value,
                f"{app.tree_selected_batch} / {app.tree_selected_text.value}",
            )
            app.set_batch_status("CONTAMINATED")
            child_after = (app.api.get_batch(child_id).get("batch") or {})
            report.check(
                "标记按钮作用于选中的子代",
                child_after.get("status") == "CONTAMINATED",
                str(child_after.get("status")),
            )
            app.select_tree_batch(app.tree_dd.value)

        due_batch = next(
            (batch for batch in app.batches_by_id.values() if batch.get("status") == "ACTIVE"),
            None,
        )
        if due_batch:
            original_due_api = app.api.passages_due
            fake_due = {
                "ok": True,
                "on_date": "2026-12-31",
                "passage_weekdays": [1, 5],
                "count": 1,
                "batches": [
                    {
                        "batch_id": due_batch["batch_id"],
                        "cell_line": due_batch["cell_line"],
                        "passage": due_batch.get("passage"),
                        "status": "ACTIVE",
                        "created_at": due_batch.get("created_at"),
                        "due_date": "2026-12-31",
                        "age_days": 2,
                        "overdue_days": 0,
                    }
                ],
            }
            try:
                app.api.passages_due = lambda on_date=None: fake_due
                app.load_passage_reminders()
                report.check(
                    "传代提醒列出到期批次与传代日",
                    len(app.tree_due_batches) == 1
                    and len(app.tree_reminder_list.controls) == 1
                    and app.tree_reminder_empty.visible is False
                    and "周一" in app.tree_reminder_schedule.value,
                    f"{len(app.tree_reminder_list.controls)} / {app.tree_reminder_schedule.value}",
                )
            finally:
                app.api.passages_due = original_due_api
                app.load_passage_reminders()
            app.jump_to_passage(due_batch["batch_id"])
            report.check(
                "V 跳转自动填入父批次",
                app.current_view == "passage"
                and app.parent_dd.value == due_batch["batch_id"]
                and app.cell_line_field.value == due_batch.get("cell_line")
                and app.passage_field.value
                == str(int(due_batch.get("passage") or 0) + 1),
                f"{app.current_view} / {app.parent_dd.value} / "
                f"{app.cell_line_field.value} / {app.passage_field.value}",
            )
        app.switch_view("passage")
        report.check("可切回传代视图", app.current_view == "passage", app.current_view)
        report.check(
            "导航高亮当前项", app.nav_buttons["cellops"].disabled is True
        )
        app.set_batch_status("CONTAMINATED")
        report.check("状态标记成功", "已标记为" in app.status_text.value, app.status_text.value)

    # 6.8 高级设置
    app.open_settings()
    report.check("进入设置视图", app.current_view == "settings", app.current_view)
    report.check(
        "设置视图显示生效预览",
        "C2" in str(app.config_preview_text.value),
        str(app.config_preview_text.value),
    )
    report.check(
        "设置已加载 C2",
        app.settings_fields["seeding.c2.default"].value != "",
        str(app.settings_fields["seeding.c2.default"].value),
    )
    report.check(
        "设置已加载转染默认值",
        app.settings_fields["transfection.dna_ug_per_vessel"].value != "",
        str(app.settings_fields["transfection.dna_ug_per_vessel"].value),
    )
    app.settings_fields["seeding.c2.2"].value = "0.42"
    app.settings_operator_field.value = "client-tester"
    app.save_settings()
    report.check("保存成功提示", "已保存" in app.status_text.value, app.status_text.value)
    report.check(
        "保存后预览已刷新",
        "C2" in str(app.config_preview_text.value),
        str(app.config_preview_text.value),
    )
    config_now = app.api.get_config().get("config") or {}
    report.check(
        "保存已生效", config_now.get("seeding.c2.2") == "0.42", str(config_now.get("seeding.c2.2"))
    )
    app.settings_fields["seeding.c2.3"].value = "99"
    app.save_settings()
    report.check("非法值被拒", "保存失败" in app.status_text.value, app.status_text.value)
    app.switch_view("passage")
    report.check("可返回传代视图", app.current_view == "passage", app.current_view)

    # 6.9 图谱布局（用合成数据，不依赖服务端）
    fake = {
        "root": "B-1",
        "nodes": [
            {"batch_id": "B-1", "cell_line": "X", "passage": 1, "status": "ACTIVE", "created_at": "2026-12-06"},
            {"batch_id": "B-2", "cell_line": "X", "passage": 2, "status": "CONSUMED", "created_at": "2026-12-07"},
            {"batch_id": "B-3", "cell_line": "X", "passage": 3, "status": "CONTAMINATED", "created_at": "2026-12-08"},
        ],
        "edges": [
            {"from": "B-1", "to": "B-2", "action_id": 1, "type": "SPLIT", "date": "2026-12-07"},
            {"from": "B-2", "to": "B-3", "action_id": 2, "type": "SPLIT", "date": "2026-12-08"},
        ],
        "status_labels": client_main.STATUS_LABELS,
    }
    app._render_tree(fake)
    report.check(
        "图谱画出 3 个节点",
        sorted(app.tree_rendered_ids) == ["B-1", "B-2", "B-3"],
        str(app.tree_rendered_ids),
    )
    stack = app.tree_graph.controls[-1]
    if isinstance(stack, ft.Row):  # 谱系外包一层横向滚动：手机上左右滑动看全
        report.check("谱系可横向滚动", stack.scroll == ft.ScrollMode.AUTO, str(stack.scroll))
        stack = stack.controls[0]
    report.check("使用 Stack 绝对布局", isinstance(stack, ft.Stack))
    cards = [c for c in stack.controls if isinstance(c, ft.Container) and c.width == app.NODE_W]
    report.check("卡片数量正确", len(cards) == 3, str(len(cards)))
    tops = sorted(c.top for c in cards)
    report.check(
        "按层分行",
        tops == [0, app.NODE_H + app.V_GAP, 2 * (app.NODE_H + app.V_GAP)],
        str(tops),
    )
    report.check(
        "单链父子同列",
        len({c.left for c in cards}) == 1,
        str(sorted({c.left for c in cards})),
    )
    connectors = [c for c in stack.controls if isinstance(c, ft.Container) and c.width in (2, None) and c.height]
    report.check("画了连接线", len(connectors) >= 2, str(len(connectors)))

    # 6.10 国际化
    report.check("默认中文", i18n.t("传代计算") == "传代计算", i18n.t("传代计算"))
    i18n.set_language("en")
    report.check("英文翻译", i18n.t("传代计算") == "Passage", i18n.t("传代计算"))
    report.check(
        "英文状态消息", i18n.t_dynamic("已记录，批次 X").startswith("Recorded"),
        i18n.t_dynamic("已记录，批次 X"),
    )
    report.check(
        "英文模式补全首次传代/方案/标签",
        i18n.t("（无 / 首次传代）") == "(none / first passage)"
        and i18n.t("方案") == "Plans"
        and i18n.t("标签") == "Label",
        f'{i18n.t("（无 / 首次传代）")} / {i18n.t("方案")} / {i18n.t("标签")}',
    )
    report.check(
        "英文模式补全谱系/复核",
        i18n.t("【当前】") == "Current: "
        and i18n.t("统计复核通过") == "Statistical review passed"
        and i18n.t("原始计数: ") == "Raw counts: ",
        f'{i18n.t("【当前】")} / {i18n.t("统计复核通过")}',
    )
    report.check("未翻译时回落原文", i18n.t("随便一句") == "随便一句")
    i18n.set_language("zh")
    report.check("可切回中文", i18n.t("传代计算") == "传代计算")

    # 6.11 响应式布局：手机窄屏折叠侧栏、结果与标签堆叠；宽屏恢复
    app.switch_view("passage")
    app._apply_layout(390)
    report.check(
        "窄屏折叠侧栏",
        app.nav_box.visible is False and app.nav_mobile.visible is True,
        f"nav_box={app.nav_box.visible} nav_mobile={app.nav_mobile.visible}",
    )
    report.check(
        "窄屏提供顶部导航",
        len(app.nav_mobile_buttons) == 5
        and sorted(app.nav_mobile_buttons)
        == ["cellops", "counts", "plans", "projects", "tree"],
        str(sorted(app.nav_mobile_buttons)),
    )
    report.check(
        "窄屏结果区内部为结果卡片 + 标签卡片",
        len(app.results_section.controls) == 2
        and app.results_section.controls[0] is app.result_panel
        and app.results_section.controls[1] is app.label_panel,
        str(len(app.results_section.controls)),
    )
    report.check(
        "窄屏表单与结果上下堆叠",
        len(app.passage_workbench.controls) == 2
        and app.passage_workbench.controls[0] is app.passage_form
        and app.passage_workbench.controls[1] is app.results_section,
        str(len(app.passage_workbench.controls)),
    )
    report.check(
        "窄屏输入框收缩到卡片内宽",
        app.counts_field.width == 390 - 48 - 40,
        str(app.counts_field.width),
    )
    report.check(
        "窄屏标签地址随卡片收缩",
        app.label_url_field.width == 390 - 48 - 40,
        str(app.label_url_field.width),
    )
    report.check(
        "窄屏结果区按内容长高",
        app.result_column.height is None,
        str(app.result_column.height),
    )
    app._apply_layout(1280)
    report.check(
        "宽屏恢复侧栏",
        app.nav_box.visible is True and app.nav_mobile.visible is False,
        f"nav_box={app.nav_box.visible} nav_mobile={app.nav_mobile.visible}",
    )
    report.check(
        "宽屏表单与结果左右并排",
        len(app.passage_workbench.controls) == 1
        and isinstance(app.passage_workbench.controls[0], ft.Row),
        str(type(app.passage_workbench.controls[0]).__name__),
    )
    report.check(
        "宽屏输入框恢复设计宽度", app.counts_field.width == 520, str(app.counts_field.width)
    )
    report.check(
        "宽屏结果区高度随内容增长", app.result_column.height is None, str(app.result_column.height)
    )

    # 7. 父批次下拉刷新
    app.cell_line_field.value = "CELL_LINE_Y"
    app.counts_field.value = "2.5 2.55"
    app.refresh_batches()
    keys = [option.key for option in app.parent_dd.options]
    report.check("下拉含刚记录的批次", any("CELL_LINE_Y-P3" in k for k in keys), str(keys[:3]))

    # 8. 后端地址：规范化 / 探测 / 手填 / 断线提示
    report.check(
        "裸主机名补协议与默认端口",
        backend_discovery.normalize_base_url("192.168.1.5") == "http://192.168.1.5:8010",
        backend_discovery.normalize_base_url("192.168.1.5"),
    )
    report.check(
        "显式端口保留",
        backend_discovery.normalize_base_url("192.168.1.5:9000") == "http://192.168.1.5:9000",
        backend_discovery.normalize_base_url("192.168.1.5:9000"),
    )
    report.check(
        "https 不擅自补端口",
        backend_discovery.normalize_base_url("https://split.example.com")
        == "https://split.example.com",
        backend_discovery.normalize_base_url("https://split.example.com"),
    )
    report.check(
        "反代子路径保持原样",
        backend_discovery.normalize_base_url("http://host/splitmate/")
        == "http://host/splitmate",
        backend_discovery.normalize_base_url("http://host/splitmate/"),
    )
    try:
        backend_discovery.normalize_base_url("ftp://host")
        report.check("非 http 协议被拒", False, "没有抛异常")
    except ValueError as exc:
        report.check("非 http 协议被拒", True, str(exc))
    report.check("空输入返回空串", backend_discovery.normalize_base_url("   ") == "")

    health = backend_discovery.probe(api_base(), timeout=2)
    report.check("探测到真实后端", bool(health and health.get("version")), str(health)[:80])
    report.check(
        "探测不到就返回 None",
        backend_discovery.probe("http://127.0.0.1:1", timeout=0.5) is None,
    )

    # 断线：地址不可达 + 不自动探测，横幅与胶囊必须变红并给出可点的入口
    dead_page = MockPage()
    dead = client_main.SplitMateApp(
        dead_page,
        SplitMateApi("http://127.0.0.1:1"),
        discover_backends=False,
    )
    report.check(
        "断线时显示红色横幅", dead.conn_banner.visible is True, str(dead.conn_banner.visible)
    )
    report.check(
        "断线时胶囊提示点击设置",
        "后端未连接" in dead.conn_pill.content.value,
        dead.conn_pill.content.value,
    )
    report.check(
        "断线提示引导手动填写",
        "没有扫描到后端服务" in dead.status_text.value,
        dead.status_text.value,
    )
    report.check("断线时胶囊可点击", dead.conn_pill.on_click is not None)

    # 手动指定地址：模拟用户在对话框里填了一个对的地址
    dead.open_connection_dialog()
    report.check(
        "对话框带出当前地址",
        dead.conn_field.value == "http://127.0.0.1:1",
        str(dead.conn_field.value),
    )
    dead.conn_field.value = api_base()
    dead.test_dialog_address()
    report.check("测试连接通过", "可用" in dead.conn_status.value, dead.conn_status.value)
    dead.apply_base_url()
    report.check("手填地址生效", dead.api.base_url == api_base(), dead.api.base_url)
    report.check("恢复后横幅隐藏", dead.conn_banner.visible is False)
    report.check(
        "恢复后胶囊变绿",
        "后端已连接" in dead.conn_pill.content.value,
        dead.conn_pill.content.value,
    )
    report.check("恢复后提示已连接", "已连接" in dead.status_text.value, dead.status_text.value)

    # 填错地址：要报错，而且不能悄悄把用户填的值改掉
    dead.conn_field.value = "http://127.0.0.1:1"
    dead.apply_base_url()
    report.check("错的地址给出明确失败", "连不上" in dead.conn_status.value, dead.conn_status.value)
    report.check(
        "错地址依然被应用（尊重用户输入）",
        dead.api.base_url == "http://127.0.0.1:1",
        dead.api.base_url,
    )
    report.check("错地址后横幅重现", dead.conn_banner.visible is True)

    # 浏览器视角地址有别于服务端地址时，标签图片要走浏览器地址
    split = SplitMateApi(api_base(), browser_base_url="http://192.168.1.5:8010")
    report.check(
        "标签预览走浏览器地址",
        split.label_preview_url("a.png") == "http://192.168.1.5:8010/api/preview/a.png",
        split.label_preview_url("a.png"),
    )
    report.check(
        "标签下载走浏览器地址",
        "192.168.1.5:8010" in split.label_url("a.png", download=True),
        split.label_url("a.png", download=True),
    )

    # 扫描：把「自动找后端」跑一遍，结果要能直接点「用这个」
    scanner = client_main.SplitMateApp(MockPage(), SplitMateApi(api_base()))
    scanner.open_connection_dialog()
    scanner.scan_backends()
    report.check(
        "扫描填出结果列表",
        len(scanner.conn_results.controls) >= 1,
        str(len(scanner.conn_results.controls)),
    )
    report.check("扫描状态有反馈", "发现" in scanner.conn_status.value, scanner.conn_status.value)
    report.check(
        "扫描结果含当前可用地址",
        any(api_base() in str(getattr(row, "controls", "")) for row in scanner.conn_results.controls),
        scanner.conn_status.value,
    )

    # 网页版多人共用进程：地址只能按会话存，不能写到服务端用户的家目录
    class FakeStore(dict):
        def set(self, key, value):  # noqa: D102 - 只实现用到的两个方法
            self[key] = value

        def get(self, key):  # noqa: D102
            return dict.get(self, key)

    class FakeSession:
        def __init__(self):
            self.store = FakeStore()

    class SessionPage(MockPage):
        def __init__(self):
            super().__init__()
            self.session = FakeSession()

    session_page = SessionPage()
    session_app = client_main.SplitMateApp(
        session_page, SplitMateApi("http://127.0.0.1:1"), discover_backends=False
    )
    session_app._remember_base_url("http://10.0.0.9:8010")
    report.check(
        "地址写进本会话存储",
        session_page.session.store.get("base_url") == "http://10.0.0.9:8010",
        str(dict(session_page.session.store)),
    )
    report.check(
        "会话里存过的地址优先作为初始值",
        session_app._resolve_initial_base()[0] == "http://10.0.0.9:8010",
        str(session_app._resolve_initial_base()),
    )

    # 6.10 数据复核：Warning 暂存 → 跨实验统计 → 统计复核记录
    review_parent = next(
        (batch for batch in app.api.list_batches() if batch.get("passage") is not None),
        None,
    )
    report.check("有可用于待复核的父批次", review_parent is not None, str(review_parent))
    if review_parent:
        app.parent_dd.value = review_parent["batch_id"]
        app.on_parent_change()
        app.date_field.value = "2026-11-30"
        app.volume_field.value = "50"
        app.operator_field.value = "review-tester"
        app.culture_type_field.value = "SUSP"
        app.close_parent_check.value = False
        for counts in (
            [2.0, 3.0, 2.2, 2.8],
            [2.05, 2.95, 2.25, 2.75],
            [1.95, 3.05, 2.15, 2.85],
        ):
            app.counts_field.value = " ".join(str(value) for value in counts)
            app.do_record()
        report.check(
            "Warning 被暂存待复核",
            "暂存" in str(app.action_status.content.value),
            str(app.action_status.content.value),
        )
        app.open_review()
        report.check("数据复核视图可进入", app.current_view == "review", app.current_view)
        target_session = next(
            (
                item
                for item in app.review_sessions
                if item.get("batch_id") == review_parent["batch_id"]
                and item.get("count_date") == "2026-11-30"
            ),
            None,
        )
        report.check(
            "待复核列表包含刚暂存的 3 次尝试",
            target_session is not None and target_session.get("attempt_count") == 3,
            str(target_session)[:160],
        )
        if target_session:
            app.review_dd.value = target_session["session_key"]
            app.on_review_session_change()
            report.check(
                "达到 3 次后统计按钮可用",
                app.review_analyze_button.disabled is False,
            )
            app.do_review_analysis()
            analysis_body = app.review_analysis_text.value
            report.check(
                "跨实验统计显示合并结论",
                "统计复核有警告" in analysis_body and "95% CI" in analysis_body,
                analysis_body[:160],
            )
            report.check(
                "统计复核结果允许记录",
                app.review_record_button.disabled is False,
            )
            before_batches = len(app.api.list_batches())
            app.do_review_record()
            report.check(
                "统计复核生成记录",
                len(app.api.list_batches()) == before_batches + 1,
                f"{before_batches} -> {len(app.api.list_batches())}",
            )
            review_batch = app.state.get("last_batch")
            report.check(
                "复核后回到传代页并显示标签",
                app.current_view == "passage"
                and app.label_image.visible is True
                and bool(review_batch),
                f'{app.current_view} / {review_batch}',
            )
            report.check(
                "状态提示为统计复核记录",
                "统计复核" in app.status_text.value,
                app.status_text.value,
            )
            if review_batch:
                detail = app.api.get_batch(review_batch)
                records = detail.get("records") or []
                report.check(
                    "正式记录 verdict 为 STATISTICAL_REVIEW",
                    bool(records) and records[0].get("verdict") == "STATISTICAL_REVIEW",
                    str(records[0].get("verdict")) if records else "",
                )
            report.check(
                "复核成功后待复核会话被清理",
                all(
                    item.get("session_key") != target_session["session_key"]
                    for item in app.api.list_pending()
                ),
            )

    # 6.11 一级「细胞操作」与二级标签
    report.check(
        "一级导航含细胞操作/批次谱系/计数，另有项目入口",
        sorted(app.nav_buttons)
        == ["cellops", "counts", "plans", "projects", "tree"]
        and len(app.nav_mobile.controls) == 5,
        f"{sorted(app.nav_buttons)} / {len(app.nav_mobile.controls)}",
    )
    app.switch_view("counts")
    report.check(
        "客户端基础计数视图可进入",
        app.current_view == "counts" and app.nav_buttons["counts"].disabled is True,
        app.current_view,
    )
    app.bc_raw_field.value = "2.4 2.5"
    app.bc_date_field.value = "2026-12-31"
    app.bc_sample_field.value = "Flet 客户端计数"
    app.create_basic_count()
    report.check(
        "客户端可新建基础计数并看到目标列表",
        bool(app.bc_current_count)
        and app.bc_current_count.get("sample_name") == "Flet 客户端计数"
        and len(app.bc_targets) >= 1,
        f"{app.bc_current_count} / {len(app.bc_targets)} / {app.status_text.value}",
    )
    app.switch_view("projects")
    report.check(
        "客户端项目列表视图可进入",
        app.current_view == "projects"
        and app.nav_buttons["projects"].disabled is True
        and len(app.projects) >= 1,
        f"{app.current_view} / {len(getattr(app, 'projects', []))}",
    )
    if app.projects:
        app.show_project_detail(int(app.projects[0]["project_id"]))
        report.check(
            "客户端可显示项目详情、组与方案入口",
            bool(app.project_current)
            and app.project_detail_view.visible is True
            and len((app.project_current or {}).get("groups") or []) >= 1,
            str((app.project_current or {}).get("project", {}).get("name")),
        )
    app.open_project_new_form()
    app.pf_name.value = "Flet 项目表单"
    app.pf_cell_line.value = "CHO"
    app.pf_groups[0]["count"].value = "2"
    app.pf_design_csv.value = (
        "节点编号,细胞密度,DNA用量,mDNA:mPEI\n"
        "1,2,0.5,1:1\n"
        "2,6,1.5,1:5"
    )
    app.add_pf_plasmid(name="质粒C", target="第三", stock="1.2", ratio="2")
    app.save_project_form()
    report.check(
        "客户端可新建项目（3 质粒）并进入详情",
        bool(app.project_current)
        and app.project_current.get("project", {}).get("name") == "Flet 项目表单"
        and len(app.project_current.get("project", {}).get("plasmids") or []) == 3
        and len(app.project_current.get("plans") or []) >= 1,
        f"{app.project_current} / {app.status_text.value}",
    )
    if app.project_current:
        new_project_id = int(app.project_current["project"]["project_id"])
        app.open_project_edit_form(new_project_id)
        app.pf_tolerance.value = "0.2"
        app.save_project_form()
        report.check(
            "客户端可编辑项目密度容差",
            bool(app.project_current)
            and float(
                app.project_current.get("project", {}).get("density_tolerance")
                or 0
            )
            == 0.2,
            str(app.status_text.value),
        )
    app.switch_view("plans")
    report.check(
        "客户端方案列表视图可进入",
        app.current_view == "plans"
        and app.nav_buttons["plans"].disabled is True
        and len(app.plans) >= 1,
        f"{app.current_view} / {len(getattr(app, 'plans', []))}",
    )
    app.show_plan_new_form()
    app.pn_name.value = "Flet 新建方案"
    app.pn_cell_line.value = "HEK293"
    app.pn_csv_text.value = (
        "condition_id,target_density_x1e6_per_ml,seeded_volume_ml,"
        "medium_volume_ml,wells,complex_volume_ml,plasmid_name,"
        "dna_ug_per_million_cells,dna_stock_ug_per_ul\n"
        "N1,2,10,0,1,0.5,pA,0.5,1"
    )
    app.create_plan_form()
    report.check(
        "客户端可用 Flet 表单新建转染方案",
        app.current_view == "plandetail"
        and (app.plan_detail_data or {}).get("plan", {}).get("name")
        == "Flet 新建方案"
        and len(
            (app.plan_detail_data or {}).get("plan", {}).get("conditions")
            or []
        )
        == 1,
        str(app.status_text.value),
    )
    density_plan = next(
        (plan for plan in app.plans if plan.get("measured_density") is not None),
        None,
    )
    if density_plan:
        app.show_plan_detail(int(density_plan["plan_id"]))
        report.check(
            "客户端方案详情可显示条件与密度调整",
            app.current_view == "plandetail"
            and bool(app.plan_detail_data)
            and len((app.plan_detail_data or {}).get("plan", {}).get("conditions") or []) >= 1
            and len((app.plan_detail_data or {}).get("density", {}).get("groups") or []) >= 1,
            str(app.status_text.value),
        )
        sheet_launch_before = len(page.launched)
        app.open_plan_sheet(int(density_plan["plan_id"]))
        report.check(
            "客户端可生成 A4 操作表的打印 HTML",
            len(page.launched) == sheet_launch_before + 1
            and page.launched[-1].startswith("data:text/html;charset=utf-8,"),
            str(page.launched[-1][:60]) if page.launched else "",
        )
    if density_plan:
        app.show_process(int(density_plan["plan_id"]))
        report.check(
            "客户端过程追踪可显示读数与多次测量",
            app.current_view == "process"
            and bool(app.process_data)
            and len((app.process_data or {}).get("plan", {}).get("conditions") or []) >= 1
            and "process_rows" in (app.process_data or {}),
            str(app.status_text.value),
        )
    untouched_plan = next(
        (
            plan
            for plan in app.plans
            if plan.get("project_id") == 2
            and plan.get("measured_density") is None
        ),
        None,
    )
    if untouched_plan:
        app.show_plan_detail(int(untouched_plan["plan_id"]))
        app.pd_measured_field.value = "3.0"
        app.save_plan_count()
        groups = (app.plan_detail_data or {}).get("density", {}).get("groups") or []
        app.confirm_plan_density_action(2.0)
        recount_field = getattr(app, "pd_recount_fields", {}).get(2.0)
        if recount_field is not None:
            recount_field.value = "2.05"
            app.recount_plan_density_action(2.0, recount_field)
        groups_after = (
            (app.plan_detail_data or {}).get("density", {}).get("groups") or []
        )
        report.check(
            "客户端可录入计数并完成一次密度确认/复测",
            len(groups) == 2
            and len(groups_after) == 2
            and len((app.plan_detail_data or {}).get("density", {}).get("logs") or [])
            >= 2,
            str(app.status_text.value),
        )
    report.check(
        "细胞操作下有普通传代/生长实验/密度规划/转染用量",
        sorted(app.subview_buttons) == ["density", "growth", "passage", "transfection"],
        str(sorted(app.subview_buttons)),
    )
    app.switch_view("growth")
    report.check(
        "生长实验二级视图可进入",
        app.current_view == "growth" and app.nav_buttons["cellops"].disabled is True,
        app.current_view,
    )
    app.switch_view("passage")
    report.check("可回到普通传代", app.current_view == "passage", app.current_view)

    # 6.12 一次传多瓶
    multi_parent = next(
        (batch for batch in app.api.list_batches() if batch.get("passage") is not None),
        None,
    )
    report.check("有可用于多瓶传代的父批次", multi_parent is not None, str(multi_parent))
    new_batches = []
    if multi_parent:
        app.parent_dd.value = multi_parent["batch_id"]
        app.on_parent_change()
        app.date_field.value = "2026-11-29"
        app.counts_field.value = "2.50 2.60 2.45 2.55"
        app.close_parent_check.value = False
        app.multi_bottle_check.value = True
        app.toggle_multi_bottle()
        report.check(
            "多瓶模式隐藏单瓶目标体积并添加一行",
            app.volume_field.visible is False and len(app.bottle_rows) == 1,
            f'{app.volume_field.visible} / {len(app.bottle_rows)}',
        )
        app.add_bottle_row()
        rows = app.bottle_rows
        rows[0]["condition"].value = "低血清"
        rows[0]["volume"].value = "50"
        rows[0]["density"].value = "0.5"
        rows[0]["culture_type"].value = "SUSP"
        rows[1]["condition"].value = "对照"
        rows[1]["volume"].value = "30"
        rows[1]["density"].value = "0.3"
        rows[1]["culture_type"].value = "SUSP"
        app.do_calc()
        calc_body = texts(app.result_column)
        report.check(
            "多瓶计算显示两瓶配方",
            "第 1 瓶" in calc_body and "第 2 瓶" in calc_body,
            calc_body[:160],
        )
        before_ids = {item["batch_id"] for item in app.api.list_batches()}
        app.do_record()
        after_batches = app.api.list_batches()
        new_batches = [item for item in after_batches if item["batch_id"] not in before_ids]
        report.check(
            "多瓶传代生成两个新批次与两个标签行",
            len(new_batches) == 2
            and len(app.output_label_rows.controls) == 2
            and "共 2 瓶" in texts(app.result_column),
            f'{len(new_batches)} / {len(app.output_label_rows.controls)} / '
            f'{app.status_text.value} / {app.action_status.content.value}',
        )
        app.multi_bottle_check.value = False
        app.toggle_multi_bottle()
        report.check(
            "关闭多瓶模式恢复单瓶输入",
            app.volume_field.visible is True,
            str(app.volume_field.visible),
        )

    # 6.13 生长实验：创建、加瓶、测量、绘图接口提示
    app.switch_view("growth")
    if multi_parent and len(new_batches) == 2:
        app.growth_name_field.value = "UI 生长实验"
        app.growth_cell_line_field.value = multi_parent["cell_line"]
        app.growth_started_field.value = "2026-12-01T09:00:00"
        app.growth_planned_field.value = "21"
        app.create_growth_experiment()
        report.check(
            "客户端新建生长实验",
            "UI 生长实验" in str((app.growth_detail.get("experiment") or {}).get("name")),
            str(app.growth_detail.get("experiment")),
        )
        app.growth_batch_dd.value = new_batches[0]["batch_id"]
        app.growth_condition_field.value = "低血清"
        app.add_growth_arm()
        app.growth_batch_dd.value = new_batches[1]["batch_id"]
        app.growth_condition_field.value = "对照"
        app.add_growth_arm()
        report.check(
            "客户端添加两瓶到生长实验",
            len(app.growth_detail.get("arms") or []) == 2,
            str(app.growth_detail.get("arms")),
        )
        arms = app.growth_detail.get("arms") or []
        if len(arms) == 2:
            app.growth_measurement_fields[arms[0]["arm_id"]].value = "2.5 2.6 2.45 2.55"
            app.growth_measurement_fields[arms[1]["arm_id"]].value = "2.0 3.0 1.5 3.5"
            app.growth_measure_time_field.value = "2026-12-02T09:00:00"
            app.record_growth_measurement()
            report.check(
                "客户端保存两瓶测量并标记失败",
                "已保存 2 条测量" in app.status_text.value
                and "NORMAL" in app.growth_measurements_text.value
                and "ERROR" in app.growth_measurements_text.value,
                app.status_text.value,
            )
            report.check(
                "生长视图显示绘图接口未接入",
                app.growth_plot_available is False
                and "绘图接口待接入" in app.growth_plot_status.value,
                app.growth_plot_status.value,
            )
            # 同一天再记一次（只填第一瓶）
            app.growth_measurement_fields[arms[0]["arm_id"]].value = "2.0 3.0 2.2 2.8"
            app.growth_measure_time_field.value = "2026-12-02T17:00:00"
            app.record_growth_measurement()
            report.check(
                "客户端允许同一天多次测量",
                "已保存 1 条测量" in app.status_text.value
                and app.growth_measurements_text.value.count("·") >= 3,
                app.status_text.value,
            )
            app.toggle_growth_status()
            report.check(
                "客户端可切换生长实验完成状态",
                (app.growth_detail.get("experiment") or {}).get("status") == "COMPLETED",
                str(app.growth_detail.get("experiment")),
            )

    # 6.14 基础计数带出到传代表单
    query_app = client_main.SplitMateApp(QueryPage(), SplitMateApi(api_base()))
    query_app.api.get_basic_count = lambda count_id: {
        "ok": True,
        "count": {
            "count_id": int(count_id),
            "raw_counts": [2.4, 2.5],
            "measured_at": "2026-12-31",
            "operator": "count-tester",
            "batch_id": "",
        },
    }
    query_app.apply_query_count()
    report.check(
        "基础计数可按 count_id 带出到传代表单",
        query_app.current_view == "passage"
        and query_app.counts_field.value == "2.4 2.5"
        and query_app.date_field.value == "2026-12-31"
        and "基础计数" in query_app.status_text.value,
        f"{query_app.current_view} / {query_app.counts_field.value} / {query_app.status_text.value}",
    )

    return report.summary()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
