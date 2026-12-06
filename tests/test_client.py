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

    def add(self, *controls) -> None:
        self.controls.extend(controls)

    def update(self) -> None:
        self.updates += 1

    def launch_url(self, url: str) -> None:
        self.launched.append(url)


def texts(column) -> str:
    return "\n".join(str(c.value) for c in column.controls if getattr(c, "value", None))


def main() -> int:
    report = Reporter("客户端流程")
    page = MockPage()
    app = client_main.SplitMateApp(page, SplitMateApi(api_base()))

    report.check("界面已挂载", len(page.controls) >= 3, f"{len(page.controls)} 个控件")
    report.check("启动即连上服务", "已连接" in app.status_text.value, app.status_text.value)
    report.check("批次下拉已填充", len(app.parent_dd.options) >= 2, f"{len(app.parent_dd.options)} 项")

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
    report.check("状态栏提示已记录", "已记录" in app.status_text.value, app.status_text.value)

    # 3. 下载按钮
    app.download_label()
    report.check("下载触发打开链接", any("download=1" in url for url in page.launched), str(page.launched[-1:]))

    # 4. 不可靠数据 → 出现强制按钮
    app.counts_field.value = "2.0 3.0 1.5 3.5"
    app.do_record()
    report.check("不可靠数据被拦下", app.force_button.visible is True)
    report.check("状态栏提示未写入", "未写入" in app.status_text.value, app.status_text.value)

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

    # 7. 父批次下拉刷新
    app.cell_line_field.value = "CELL_LINE_Y"
    app.counts_field.value = "2.5 2.55"
    app.refresh_batches()
    keys = [option.key for option in app.parent_dd.options]
    report.check("下拉含刚记录的批次", any("CELL_LINE_Y-P3" in k for k in keys), str(keys[:3]))

    return report.summary()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
