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


def texts(column) -> str:
    return "\n".join(str(c.value) for c in column.controls if getattr(c, "value", None))


def main() -> int:
    report = Reporter("客户端流程")
    page = MockPage()
    app = client_main.SplitMateApp(page, SplitMateApi(api_base()))

    report.check("界面已挂载", len(page.controls) >= 3, f"{len(page.controls)} 个控件")
    report.check("启动即连上服务", "已连接" in app.status_text.value, app.status_text.value)
    report.check("批次下拉已填充", len(app.parent_dd.options) >= 2, f"{len(app.parent_dd.options)} 项")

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
        app.tree_dd.value = tree_candidates[0]
        app.view_tree()
        report.check(
            "谱系画出节点", len(app.tree_rendered_ids) >= 1, str(app.tree_rendered_ids[:3])
        )
        report.check(
            "根节点是被选批次",
            bool(app.tree_rendered_ids) and app.tree_rendered_ids[0] == app.tree_dd.value,
            str(app.tree_rendered_ids[:2]),
        )
        report.check("自动切到谱系视图", app.current_view == "tree", app.current_view)
        app.show_batch_detail(app.tree_dd.value)
        report.check(
            "点节点后详情已填充", "批次" in app.tree_detail.value, app.tree_detail.value[:60]
        )
        app.switch_view("passage")
        report.check("可切回传代视图", app.current_view == "passage", app.current_view)
        report.check(
            "导航高亮当前项", app.nav_buttons["passage"].disabled is True
        )
        app.set_batch_status("CONTAMINATED")
        report.check("状态标记成功", "已标记为" in app.status_text.value, app.status_text.value)

    # 6.8 高级设置
    app.open_settings()
    report.check("进入设置视图", app.current_view == "settings", app.current_view)
    report.check(
        "设置已加载 C2",
        app.settings_fields["seeding.c2.default"].value != "",
        str(app.settings_fields["seeding.c2.default"].value),
    )
    app.settings_fields["seeding.c2.2"].value = "0.42"
    app.settings_operator_field.value = "client-tester"
    app.save_settings()
    report.check("保存成功提示", "已保存" in app.status_text.value, app.status_text.value)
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
        len(app.nav_mobile_buttons) == 3,
        str(sorted(app.nav_mobile_buttons)),
    )
    report.check(
        "窄屏结果与标签上下堆叠",
        len(app.results_section.controls) == 2
        and app.results_section.controls[0] is app.result_panel
        and app.results_section.controls[1] is app.label_panel,
        str(len(app.results_section.controls)),
    )
    report.check(
        "窄屏输入框收缩到屏宽",
        app.counts_field.width == 390 - 48,
        str(app.counts_field.width),
    )
    report.check(
        "窄屏标签按钮整行", app.label_url_field.width == 390 - 48, str(app.label_url_field.width)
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
        "宽屏结果与标签左右并列",
        len(app.results_section.controls) == 1
        and isinstance(app.results_section.controls[0], ft.Row),
        str(type(app.results_section.controls[0]).__name__),
    )
    report.check(
        "宽屏输入框恢复设计宽度", app.counts_field.width == 520, str(app.counts_field.width)
    )
    report.check(
        "宽屏结果区恢复固定高度", app.result_column.height == 230, str(app.result_column.height)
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

    return report.summary()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
