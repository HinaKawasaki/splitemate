"""SplitMate Flet 客户端（demo）。

使用前先启动服务端：
    cd server && python3 app.py

再启动客户端：
    python3 client/main.py

兼容性说明：
    flet 1.x 移除了 ElevatedButton / ft.colors / ft.app / page.launch_url，
    这里用几个小垫片同时兼容 0.2x 与 1.x，避免换版本就跑不起来。

结构说明：
    界面逻辑集中在 SplitMateApp 里，不依赖真实窗口，便于脱离界面做流程测试；
    后续加"批次谱系""工艺设置"只需新增一个 builder，不必改现有逻辑。
"""
from __future__ import annotations

import datetime
import os
import sys
import time
import webbrowser

import flet as ft

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import client_settings  # noqa: E402
import i18n  # noqa: E402
from i18n import t  # noqa: E402

i18n.init_from_env()
from api_client import ApiError, SplitMateApi  # noqa: E402

DEFAULT_BASE_URL = os.environ.get("SPLITEMATE_API", "http://127.0.0.1:8010")

# 静态资源（目前只有中文字体）。网页端 CanvasKit 不自带中文字形，
# 不显式注册就会显示成方块。
ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
UI_FONT_FAMILY = "SplitMateCJK"
UI_FONT_FILE = "fonts/NotoSansCJK-Subset.otf"

# 高级设置里可编辑的工艺键（与 server/app.py 的 EDITABLE_CONFIG_KEYS 对应）
CONFIG_FIELDS = (
    [("seeding.c2.1", "周一 C2"), ("seeding.c2.2", "周二 C2"), ("seeding.c2.3", "周三 C2"),
     ("seeding.c2.4", "周四 C2"), ("seeding.c2.5", "周五 C2"), ("seeding.c2.6", "周六 C2"),
     ("seeding.c2.7", "周日 C2"), ("seeding.c2.default", "默认 C2")]
    + [("qc.rd.normal", "RD 正常上限"), ("qc.rd.warn", "RD 警告上限"),
       ("qc.cv.normal", "CV 正常上限"), ("qc.cv.warn", "CV 警告上限")]
    + [("batch.id_template", "批次编号模板"), ("batch.default_type", "默认培养类型")]
)

# 与 server/manage_database.py 保持一致
STATUS_LABELS = {
    "ACTIVE": "活跃",
    "CONSUMED": "已用尽",
    "DISCARDED": "已遗弃",
    "CONTAMINATED": "污染",
    "DEAD": "死亡",
    "FROZEN": "已冻存",
}


# 状态配色：(底色, 字色)。灰色表示"已经不在养了"，但污染/死亡的文字用红色区分开。
STATUS_COLORS = {
    "ACTIVE": ("#E8F5E9", "#1B5E20"),
    "FROZEN": ("#E3F2FD", "#0D47A1"),
    "CONSUMED": ("#F0F0F0", "#616161"),
    "DISCARDED": ("#F0F0F0", "#757575"),
    "CONTAMINATED": ("#F0F0F0", "#B71C1C"),
    "DEAD": ("#F0F0F0", "#B71C1C"),
}
# flet 0.2x: ft.colors / 1.x: ft.Colors
COLORS = getattr(ft, "Colors", None) or getattr(ft, "colors", None)


def make_button(label: str, on_click=None, visible: bool = True):
    """flet 0.2x 用 ElevatedButton(text=)，1.x 用 Button(content=)。"""
    if hasattr(ft, "ElevatedButton"):
        return ft.ElevatedButton(text=label, on_click=on_click, visible=visible)
    return ft.Button(content=label, on_click=on_click, visible=visible)


def bind_change(control, handler) -> None:
    """下拉框的选中事件在不同版本里叫法不同：1.x 是 on_select，0.2x 是 on_change。"""
    for name in ("on_select", "on_change"):
        if hasattr(control, name):
            try:
                setattr(control, name, handler)
                return
            except Exception:  # noqa: BLE001 - 该版本不支持这个属性名
                continue


def safe_set(obj, name: str, value) -> None:
    """窗口尺寸、padding 这类外观属性在不同版本里可能不存在，失败就跳过。"""
    try:
        setattr(obj, name, value)
    except Exception:  # noqa: BLE001
        pass


def has_display() -> bool:
    """Windows / macOS 视为有桌面；Linux 看 DISPLAY 或 WAYLAND_DISPLAY。"""
    if sys.platform.startswith("win") or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def run_app(target) -> None:
    """flet 1.x 用 ft.run，0.2x 用 ft.app。

    两个坑：
      * 没有图形界面时 flet 会自动切到 web 模式，并且把端口硬编码成 8000；
        这台机器的 8000 被 Zotero WebDAV 占着，所以这里显式指定端口。
      * SPLITEMATE_WEB=1 可强制浏览器模式（手机也能访问）。
    """
    want_web = bool(os.environ.get("SPLITEMATE_WEB")) or not has_display()
    if want_web:
        port = int(os.environ.get("SPLITEMATE_WEB_PORT", "8550"))
        host = os.environ.get("SPLITEMATE_WEB_HOST", "127.0.0.1")
        print(f"浏览器模式：http://{host}:{port}")

        # 两个兼容性开关：
        #   no_cdn       —— 用本地 canvaskit 资源，不从 CDN 拉，避免网络问题卡在启动画面
        #   web_renderer —— 默认用 CanvasKit 而不是 skwasm（后者需要较新的浏览器）
        renderer_name = os.environ.get("SPLITEMATE_WEB_RENDERER", "canvas").lower()
        renderer = {
            "canvas": getattr(ft.WebRenderer, "CANVAS_KIT", None),
            "canvaskit": getattr(ft.WebRenderer, "CANVAS_KIT", None),
            "skwasm": getattr(ft.WebRenderer, "SKWASM", None),
            "auto": getattr(ft.WebRenderer, "AUTO", None),
        }.get(renderer_name)

        kwargs = {
            "view": ft.AppView.WEB_BROWSER,
            "host": host,
            "port": port,
            "assets_dir": ASSETS_DIR,
        }
        if renderer is not None:
            kwargs["web_renderer"] = renderer
        kwargs["no_cdn"] = True

        runner = ft.run if hasattr(ft, "run") else ft.app
        try:
            runner(target, **kwargs)
        except TypeError:
            # 老版本 flet 不认这些参数，退回最小调用
            runner(target, view=ft.AppView.WEB_BROWSER, host=host, port=port)
        return
    if hasattr(ft, "run"):
        ft.run(target)
    else:
        ft.app(target=target)


class SplitMateApp:
    def __init__(self, page, api: SplitMateApi | None = None) -> None:
        self.page = page
        self.local = client_settings.load()
        # 网页版是多人共用一个进程，不能沿用别人存过的地址
        is_web = bool(os.environ.get("SPLITEMATE_WEB"))
        remembered = "" if is_web else str(self.local.get("base_url") or "").strip()
        self.is_web = is_web
        self.api = api or SplitMateApi(remembered or DEFAULT_BASE_URL)
        self.state: dict = {"filename": None, "last_batch": None}
        self.batches_by_id: dict = {}
        self._build_controls()
        self._build_layout()
        self.test_connection()

    # ---------------- 控件 ----------------

    def _build_controls(self) -> None:
        self.base_url_field = ft.TextField(
            label=t("服务端地址"), value=self.api.base_url, width=300, text_size=13
        )
        self.status_text = ft.Text(value="就绪", size=12)

        self.cell_line_field = ft.TextField(
            label=t("细胞系"), value="", width=180, hint_text="如 CELL_LINE_X"
        )
        self.passage_field = ft.TextField(label=t("传代代次"), value="1", width=110)
        self.date_field = ft.TextField(
            label=t("操作日期"), value=datetime.date.today().isoformat(), width=150, hint_text="YYYY-MM-DD"
        )
        self.volume_field = ft.TextField(label=t("目标体积 V2 (mL)"), value="50", width=170)
        self.counts_field = ft.TextField(
            label=t("计数结果（空格或逗号分隔，单位 10⁶ cells/mL）"),
            value="",
            multiline=True,
            min_lines=1,
            max_lines=3,
            width=520,
            hint_text="如 2.50 2.60 2.45",
        )
        self.density_field = ft.TextField(
            label=t("目标密度 C2（留空则用工艺表）"), value="", width=260, hint_text="留空=按工艺表"
        )
        self.operator_field = ft.TextField(label=t("操作人"), value="", width=150)
        self.note_field = ft.TextField(label=t("备注"), value="", width=250)
        self.mix_field = ft.TextField(
            label=t("配比文本（留空自动生成）"), value="", width=260, hint_text="如 30.4+19.6"
        )
        self.additive_field = ft.TextField(label=t("添加物"), value="", width=180)
        self.culture_type_field = ft.TextField(
            label=t("培养类型（填进编号的 {type}）"), value="", width=220
        )
        self.parent_dd = ft.Dropdown(
            label=t("父批次（先选这个，会自动带出细胞系与代次）"),
            width=360,
            options=[ft.dropdown.Option(key="", text="（无 / 首次传代）")],
            value="",
        )
        bind_change(self.parent_dd, self.on_parent_change)

        # 校验结果横条：通过=绿，有警告=橙，未通过=红
        self.verdict_banner = ft.Container(
            content=ft.Text("", size=12),
            padding=10,
            border_radius=8,
            visible=False,
        )
        self.close_parent_check = ft.Checkbox(
            label=t("传代后把父批次标记为「已用尽」"), value=True
        )
        self.tree_dd = ft.Dropdown(
            label=t("选择批次查看谱系"),
            width=360,
            options=[ft.dropdown.Option(key="", text="（先刷新）")],
            value="",
        )
        self.settings_fields = {
            key: ft.TextField(label=label, width=180, text_size=13)
            for key, label in CONFIG_FIELDS
        }
        self.effective_date_field = ft.TextField(
            label=t("生效日期"), value=datetime.date.today().isoformat(), width=150
        )
        self.settings_operator_field = ft.TextField(label=t("操作人"), value="", width=150)
        self.tree_detail = ft.Text(
            value="单击树上的节点，查看那次传代的原始数据", size=11, selectable=True
        )
        self.depth_dd = ft.Dropdown(
            label=t("显示层数"),
            width=120,
            value="4",
            options=[ft.dropdown.Option(key=str(n), text=f"{n} 代") for n in (2, 3, 4, 6, 10)],
        )
        self.tree_graph = ft.Column(spacing=2, scroll=ft.ScrollMode.AUTO)
        self.tree_rendered_ids: list[str] = []
        self.status_note = ft.TextField(label=t("状态备注（可选）"), width=220)
        self.result_column = ft.Column(spacing=4, scroll=ft.ScrollMode.AUTO, height=230)
        self.label_image = ft.Image(src="", width=340, visible=False)
        self.label_url_field = ft.TextField(
            label=t("标签地址（可复制到浏览器打印）"), value="", read_only=True, width=360, text_size=11
        )
        self.force_button = make_button(
            "仍要记录（强制）", on_click=lambda e: self.do_record(force=True), visible=False
        )

    def _build_layout(self) -> None:
        font_path = os.path.join(ASSETS_DIR, UI_FONT_FILE)
        if os.path.exists(font_path):
            safe_set(self.page, "fonts", {UI_FONT_FAMILY: UI_FONT_FILE})
            try:
                self.page.theme = ft.Theme(font_family=UI_FONT_FAMILY)
            except Exception:  # noqa: BLE001 - 主题 API 跨版本可能有差异
                pass

        safe_set(self.page, "title", "SplitMate")
        safe_set(self.page, "padding", 12)
        safe_set(self.page, "scroll", ft.ScrollMode.AUTO)

        self.nav_buttons: dict = {}
        nav_column = ft.Column(spacing=6)
        for key, label in (("passage", "传代计算"), ("tree", "批次谱系")):
            button = make_button(t(label), on_click=(lambda e, k=key: self.switch_view(k)))
            self.nav_buttons[key] = button
            nav_column.controls.append(button)

        self.views = {
            "passage": ft.Column(self._passage_controls(), spacing=8),
            "tree": ft.Column(self._tree_controls(), spacing=8),
            "settings": ft.Column(self._settings_controls(), spacing=8),
        }
        self.content = ft.Container(content=self.views["passage"], expand=True, padding=12)
        self.current_view = "passage"
        self.nav_buttons["passage"].disabled = True

        nav_box = ft.Container(
            content=ft.Column(
                [
                    ft.Text(t("SplitMate"), size=15, weight="bold"),
                    ft.Divider(height=8),
                    nav_column,
                ],
                spacing=6,
            ),
            width=170,
            bgcolor="#F4F4F6",
            padding=10,
            border_radius=10,
        )

        self.page.add(
            ft.Row(
                [
                    ft.Text(t("SplitMate"), size=20, weight="bold"),
                    ft.Container(expand=True),
                    self.status_text,
                    make_button(
                        "EN" if i18n.get_language() == "zh" else "中文",
                        on_click=self.toggle_language,
                    ),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Divider(height=8),
            ft.Row(
                [nav_box, self.content],
                expand=True,
                vertical_alignment=ft.CrossAxisAlignment.START,
            ),
        )

    def _passage_controls(self) -> list:
        """传代计算视图的控件（顺序即界面顺序）。"""
        return [
            ft.Row(
                [
                    ft.Text(t("传代计算"), size=16, weight="bold"),
                    ft.Container(expand=True),
                    make_button(t("⚙ 设置"), on_click=self.open_settings),
                ]
            ),
            ft.Row([self.parent_dd], wrap=True),
            ft.Row(
                [self.cell_line_field, self.passage_field, self.date_field, self.volume_field],
                wrap=True,
            ),
            self.counts_field,
            ft.Row(
                [self.density_field, self.mix_field, self.additive_field, self.culture_type_field],
                wrap=True,
            ),
            ft.Row([self.operator_field, self.note_field], wrap=True),
            ft.Row(
                [
                    make_button(t("计算配方"), on_click=self.do_calc),
                    make_button(t("预览批次号"), on_click=self.preview_batch_id),
                    make_button(t("生成标签并记录"), on_click=lambda e: self.do_record()),
                    self.close_parent_check,
                    self.force_button,
                ],
                wrap=True,
            ),
            ft.Divider(height=8),
            self.verdict_banner,
            ft.Row(
                [
                    ft.Column(
                        [ft.Text(t("结果"), size=14, weight="bold"), self.result_column],
                        width=600,
                    ),
                    ft.Column(
                        [
                            ft.Text(t("标签预览"), size=14, weight="bold"),
                            self.label_image,
                            make_button(t("下载 / 打印标签"), on_click=self.download_label),
                            self.label_url_field,
                        ],
                        width=380,
                    ),
                ],
                vertical_alignment=ft.CrossAxisAlignment.START,
            ),
        ]

    def _tree_controls(self) -> list:
        """批次谱系视图的控件。"""
        status_buttons = ft.Row(
            [
                make_button(
                    f"标记{label}",
                    on_click=(lambda e, s=key: self.set_batch_status(s)),
                )
                for key, label in STATUS_LABELS.items()
            ],
            wrap=True,
        )
        return [
            ft.Text(t("批次谱系"), size=16, weight="bold"),
            ft.Text(
                "选一个批次作为根节点，向下展开后代。"
                "绿色=在养，蓝色=冻存，灰色=已用尽/已遗弃/污染/死亡。",
                size=11,
            ),
            ft.Row(
                [
                    self.tree_dd,
                    self.depth_dd,
                    make_button(t("刷新批次"), on_click=self.refresh_batches),
                    make_button(t("展开谱系"), on_click=self.view_tree),
                ],
                wrap=True,
            ),
            ft.Row([self.status_note], wrap=True),
            status_buttons,
            ft.Container(
                content=self.tree_graph,
                padding=12,
                border_radius=10,
                bgcolor="#FAFAFA",
                height=420,
            ),
            ft.Text(t("该次传代的记录"), size=12, weight="bold"),
            ft.Container(
                content=self.tree_detail,
                padding=10,
                border_radius=8,
                bgcolor="#FFFFFF",
            ),
        ]

    def _settings_controls(self) -> list:
        """高级设置视图：C2、QC 阈值、编号体系。"""
        weekday_fields = [self.settings_fields[f"seeding.c2.{index}"] for index in range(1, 8)]
        qc_fields = [
            self.settings_fields["qc.rd.normal"],
            self.settings_fields["qc.rd.warn"],
            self.settings_fields["qc.cv.normal"],
            self.settings_fields["qc.cv.warn"],
        ]
        return [
            ft.Row(
                [
                    ft.Text(t("高级设置"), size=16, weight="bold"),
                    ft.Container(expand=True),
                    make_button(t("返回传代"), on_click=lambda e: self.switch_view("passage")),
                ]
            ),
            ft.Text(t("接种密度 C2（×10⁶ cells/mL）。留空表示该天沿用「默认」值。"), size=11),
            ft.Row(
                weekday_fields + [self.settings_fields["seeding.c2.default"]], wrap=True
            ),
            ft.Divider(height=8),
            ft.Text(t("可靠度校验阈值（相对偏差 RD / 变异系数 CV）"), size=11),
            ft.Row(qc_fields, wrap=True),
            ft.Divider(height=8),
            ft.Text(t("批次编号"), size=11),
            ft.Row(
                [
                    self.settings_fields["batch.id_template"],
                    self.settings_fields["batch.default_type"],
                ],
                wrap=True,
            ),
            ft.Text(
                "可用占位符：{type} {cell_line} {passage} {date} {yy} {mm} {dd} {seq:02d} {operator}",
                size=10,
            ),
            ft.Divider(height=8),
            ft.Row([self.effective_date_field, self.settings_operator_field], wrap=True),
            ft.Row(
                [
                    make_button(t("保存设置"), on_click=self.save_settings),
                    make_button(t("重新加载"), on_click=self.load_settings),
                ],
                wrap=True,
            ),
            ft.Text(
                "改动从「生效日期」起用于计算；更早日期的记录仍按当时配置。", size=10
            ),
        ]

    def open_settings(self, _event=None) -> None:
        self.load_settings()
        self.switch_view("settings")

    def load_settings(self, _event=None) -> None:
        try:
            data = self.api.get_config()
        except ApiError as exc:
            self.set_status(f"读取设置失败：{exc}", error=True)
            return
        config = data.get("config") or {}
        for key, field in self.settings_fields.items():
            field.value = str(config.get(key, "") or "")
        self.page.update()
        self.set_status(f'已读取 {data.get("date")} 生效的配置')

    def save_settings(self, _event=None) -> None:
        items = {
            key: field.value.strip()
            for key, field in self.settings_fields.items()
            if field.value and field.value.strip()
        }
        if not items:
            self.set_status("没有填写任何设置项", error=True)
            return
        try:
            data = self.api.update_config(
                items,
                updated_by=self.settings_operator_field.value.strip(),
                effective_from=self.effective_date_field.value.strip() or None,
            )
        except ApiError as exc:
            self.set_status(f"保存失败：{exc}", error=True)
            return
        self.load_settings()
        self.set_status(f'已保存，从 {data.get("effective_from")} 起生效')

    def toggle_language(self, _event=None) -> None:
        """中英切换：重建整个界面（未保存的输入会丢）。"""
        i18n.set_language("en" if i18n.get_language() == "zh" else "zh")
        self.page.controls.clear()
        self.state = {"filename": None, "last_batch": None}
        self._build_controls()
        self._build_layout()
        self.test_connection()

    def switch_view(self, name: str) -> None:
        if name not in self.views:
            return
        self.content.content = self.views[name]
        for key, button in self.nav_buttons.items():
            button.disabled = key == name
        self.current_view = name
        self.page.update()

    # ---------------- 工具 ----------------

    def set_status(self, message: str, error: bool = False) -> None:
        self.status_text.value = i18n.t_dynamic(message)
        self.status_text.color = COLORS.RED if error else COLORS.GREEN
        self.page.update()

    def apply_base_url(self, _event=None) -> None:
        url = self.base_url_field.value.strip() or DEFAULT_BASE_URL
        self.api = SplitMateApi(url)
        self._remember_base_url(url)
        self.refresh_batches()

    def _remember_base_url(self, url: str) -> None:
        """把服务器地址存起来，下次启动不用重填（APK 场景尤其需要）。"""
        if getattr(self, "is_web", False):
            return  # 网页版不落盘，避免覆盖其他使用者的地址
        self.local["base_url"] = url
        if not client_settings.save(self.local):
            # 写不进去不影响使用，只是下次要重填
            pass

    def _open_url(self, url: str) -> None:
        launcher = getattr(self.page, "launch_url", None)
        if callable(launcher):
            launcher(url)
            return
        # flet 1.x 没有 page.launch_url，退回到本机浏览器（桌面模式下正好是用户那台机器）
        try:
            webbrowser.open(url)
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"无法打开浏览器，请手动复制标签地址：{exc}", error=True)

    # ---------------- 渲染 ----------------

    def render(self, data: dict) -> None:
        self.result_column.controls.clear()

        reliability = data.get("reliability") or {}
        metrics = reliability.get("metrics") or {}
        recipe = data.get("recipe") or {}

        self._update_verdict_banner(reliability, metrics)
        self.result_column.controls.append(
            ft.Text(
                f'平均密度 {metrics.get("avg")} ×10⁶ cells/mL'
                f'（n={metrics.get("n")}，RD={metrics.get("rd")}，CV={metrics.get("cv")}）'
            )
        )
        self.result_column.controls.append(
            ft.Text(
                f'目标密度 C2={recipe.get("c2")} ×10⁶ cells/mL　目标体积 V2={recipe.get("v2")} mL'
            )
        )
        self.result_column.controls.append(
            ft.Text(
                f'原液 V1={recipe.get("v1")} mL　补加培养基={recipe.get("medium")} mL',
                weight="bold",
            )
        )
        self.result_column.controls.append(
            ft.Text(f'配比 {recipe.get("mix_type")}={recipe.get("v2")}')
        )

        for warning in data.get("warnings") or []:
            self.result_column.controls.append(ft.Text(f"⚠ {warning}", color=COLORS.ORANGE))

        if data.get("batch_id"):
            self.result_column.controls.append(
                ft.Text(f'批次号 {data["batch_id"]}（动作 #{data.get("action_id")}）', weight="bold")
            )
        if data.get("hint"):
            self.result_column.controls.append(ft.Text(data["hint"], italic=True, size=12))

        label = data.get("label")
        if label:
            self.state["filename"] = label["filename"]
            url = self.api.label_preview_url(label["filename"])
            self.label_url_field.value = self.api.label_url(label["filename"], download=True)
            # 加时间戳绕过图片缓存
            self.label_image.src = f"{url}?t={int(time.time())}"
            self.label_image.visible = True
        else:
            self.label_image.visible = False
        self.page.update()

    def _update_verdict_banner(self, reliability: dict, metrics: dict) -> None:
        """把可靠度判定放大成一条醒目的横条，避免结果里的一行字被忽略。"""
        ok = bool(reliability.get("ok"))
        message = str(reliability.get("message") or "")
        warningish = message.strip().lower().startswith("warning")

        if not ok:
            bg, fg, head = "#FFEBEE", "#B71C1C", "可靠度校验未通过 · 请先复核计数"
        elif warningish:
            bg, fg, head = "#FFF3E0", "#E65100", "可靠度校验通过（有警告）"
        else:
            bg, fg, head = "#E8F5E9", "#1B5E20", "可靠度校验通过"

        thresholds = reliability.get("thresholds") or {}
        detail = (
            f'{message}　|　RD={metrics.get("rd")}（阈值 ≤{thresholds.get("qc.rd.normal")}）'
            f'　|　CV={metrics.get("cv")}（≤{thresholds.get("qc.cv.normal")}）'
            f'　|　n={metrics.get("n")}'
        )
        self.verdict_banner.bgcolor = bg
        self.verdict_banner.content = ft.Column(
            [
                ft.Text(head, color=fg, weight="bold"),
                ft.Text(detail, color=fg, size=12),
            ],
            spacing=2,
        )
        self.verdict_banner.visible = True

    def on_parent_change(self, _event=None) -> None:
        """选中父批次后锁定细胞系与代次；清空则解锁。"""
        batch_id = (self.parent_dd.value or "").strip()
        if not batch_id:
            self.cell_line_field.read_only = False
            self.passage_field.read_only = False
            self.page.update()
            return

        batch = self.batches_by_id.get(batch_id)
        if not batch:
            return
        self.cell_line_field.value = batch.get("cell_line") or ""
        passage = batch.get("passage")
        if passage is not None:
            self.passage_field.value = str(int(passage) + 1)
        self.cell_line_field.read_only = True
        self.passage_field.read_only = True
        self.page.update()

    # ---------------- 动作 ----------------

    def collect(self, require_meta: bool) -> dict:
        try:
            counts = SplitMateApi.parse_counts(self.counts_field.value)
            volume = float(self.volume_field.value)
        except ValueError as exc:
            raise ValueError(f"输入有误：{exc}") from exc

        payload: dict = {
            "raw_counts": counts,
            "target_volume_ml": volume,
            "date": self.date_field.value.strip() or None,
            "additive": self.additive_field.value.strip(),
            "culture_type": self.culture_type_field.value.strip(),
        }
        if self.density_field.value.strip():
            payload["target_density"] = float(self.density_field.value)
        if self.mix_field.value.strip():
            payload["mix_type"] = self.mix_field.value.strip()
        if require_meta:
            cell_line = self.cell_line_field.value.strip()
            if not cell_line:
                raise ValueError("请填写细胞系")
            try:
                passage = int(self.passage_field.value)
            except (TypeError, ValueError):
                raise ValueError("传代代次必须是整数") from None
            payload.update(
                {
                    "cell_line": cell_line,
                    "passage": passage,
                    "parent_batch_id": self.parent_dd.value or None,
                    "operator": self.operator_field.value.strip(),
                    "note": self.note_field.value.strip(),
                    "close_parent": bool(self.close_parent_check.value),
                }
            )
        return payload

    def do_calc(self, _event=None) -> None:
        try:
            payload = self.collect(require_meta=False)
        except ValueError as exc:
            self.set_status(str(exc), error=True)
            return
        try:
            data = self.api.passage_calc(**payload)
        except ApiError as exc:
            self.set_status(str(exc), error=True)
            return
        self.force_button.visible = False
        self.render(data)
        self.set_status("已计算，尚未写入记录")

    def do_record(self, force: bool = False) -> None:
        try:
            payload = self.collect(require_meta=True)
        except ValueError as exc:
            self.set_status(str(exc), error=True)
            return
        try:
            data = self.api.create_passage(**payload, force=force)
        except ApiError as exc:
            self.set_status(str(exc), error=True)
            return

        self.render(data)
        if data.get("recorded"):
            self.force_button.visible = False
            self.state["last_batch"] = data.get("batch_id")
            self.set_status(f'已记录，批次 {data.get("batch_id")}')
            self.refresh_batches()
        else:
            self.force_button.visible = True
            self.page.update()
            self.set_status("未写入记录，可修正数据或强制记录", error=True)

    def _format_tree(self, data: dict) -> str:
        """把节点/边渲染成三段文字：当前、来源链、后代。"""
        nodes = {node["batch_id"]: node for node in data.get("nodes", [])}
        labels = data.get("status_labels") or STATUS_LABELS

        parents: dict[str, list[str]] = {}
        children: dict[str, list[str]] = {}
        for edge in data.get("edges", []):
            parents.setdefault(edge["to"], []).append(edge["from"])
            children.setdefault(edge["from"], []).append(edge["to"])

        def describe(batch_id: str) -> str:
            node = nodes.get(batch_id, {})
            status = labels.get(node.get("status", ""), node.get("status", "?"))
            passage = node.get("passage")
            suffix = f" · P{passage}" if passage is not None else ""
            return f"{batch_id}{suffix} · {status}"

        root = data["root"]
        lines = [f"【当前】{describe(root)}"]

        chain: list[str] = []
        cursor = root
        for _ in range(50):
            ups = parents.get(cursor) or []
            if not ups:
                break
            cursor = ups[0]
            chain.append(describe(cursor))
        lines.append("【来源】" + (" ← ".join(chain) if chain else "（无，首次传代）"))

        descendants: list[str] = []
        queue = [(root, 0)]
        seen = {root}
        while queue:
            current, depth = queue.pop(0)
            for child in children.get(current, []):
                if child in seen:
                    continue
                seen.add(child)
                descendants.append("  " * depth + f"→ {describe(child)}")
                queue.append((child, depth + 1))
        if descendants:
            lines.append("【后代】\n" + "\n".join(descendants))
        else:
            lines.append("【后代】（暂无）")
        return "\n".join(lines)

    # 图谱布局常量
    NODE_W = 200
    NODE_H = 66
    H_GAP = 26
    V_GAP = 58

    def _node_card(self, node: dict):
        """两行卡片：第一行细胞系 + 编号，第二行时间 + 状态。"""
        status = str(node.get("status") or "ACTIVE")
        background, foreground = STATUS_COLORS.get(status, ("#F0F0F0", "#333333"))
        cell_line = str(node.get("cell_line") or "?")
        batch_id = str(node.get("batch_id") or "?")
        created = str(node.get("created_at") or "")[:10]
        return ft.Container(
            width=self.NODE_W,
            height=self.NODE_H,
            padding=8,
            border_radius=8,
            bgcolor=background,
            on_click=(lambda e, b=batch_id: self.show_batch_detail(b)),
            content=ft.Column(
                [
                    ft.Text(
                        f"{cell_line} · {batch_id}",
                        size=9,
                        weight="bold",
                        color=foreground,
                    ),
                    ft.Text(
                        f'{created} · {t(STATUS_LABELS.get(status, status))}',
                        size=9,
                        color=foreground,
                    ),
                ],
                spacing=2,
            ),
        )

    def _connector(self, x1: int, y1: int, x2: int, y2: int) -> list:
        """用细长容器画折线：先下、再横、再下。"""
        color = "#C8C8C8"
        thickness = 2
        mid_y = y1 + (y2 - y1) // 2
        segments = [
            ft.Container(left=x1 - 1, top=y1, width=thickness, height=mid_y - y1, bgcolor=color),
        ]
        if x2 != x1:
            segments.append(
                ft.Container(
                    left=min(x1, x2),
                    top=mid_y,
                    width=abs(x2 - x1),
                    height=thickness,
                    bgcolor=color,
                )
            )
        segments.append(
            ft.Container(
                left=x2 - 1, top=mid_y, width=thickness, height=y2 - mid_y, bgcolor=color
            )
        )
        return segments

    def _render_tree(self, data: dict) -> None:
        """分层布局：同一代的节点排成一行，父节点居中于子节点之上。"""
        nodes = {node["batch_id"]: node for node in data.get("nodes", [])}
        children: dict[str, list[str]] = {}
        parents: dict[str, list[str]] = {}
        for edge in data.get("edges", []):
            children.setdefault(edge["from"], []).append(edge["to"])
            parents.setdefault(edge["to"], []).append(edge["from"])

        root = data["root"]
        self.tree_graph.controls.clear()
        self.tree_rendered_ids = []

        # 祖先链：根节点不在最上层时，给一行提示
        chain: list[str] = []
        cursor = root
        for _ in range(50):
            ups = parents.get(cursor) or []
            if not ups:
                break
            cursor = ups[0]
            chain.append(cursor)
        if chain:
            self.tree_graph.controls.append(
                ft.Text(t("来源：") + " ← ".join(chain), size=10, color="#666666")
            )

        positions: dict[str, tuple[int, int]] = {}
        cursor_x = [0]
        visiting: set = set()

        def place(batch_id: str, depth: int) -> int:
            if batch_id in positions:
                return positions[batch_id][0]
            if batch_id in visiting:
                return cursor_x[0]
            visiting.add(batch_id)

            kids = [k for k in children.get(batch_id, []) if k not in visiting]
            if kids:
                child_xs = [place(kid, depth + 1) for kid in kids]
                x = (child_xs[0] + child_xs[-1]) // 2
            else:
                x = cursor_x[0]
                cursor_x[0] += self.NODE_W + self.H_GAP

            positions[batch_id] = (x, depth * (self.NODE_H + self.V_GAP))
            self.tree_rendered_ids.append(batch_id)
            visiting.discard(batch_id)
            return x

        place(root, 0)

        width = max(x for x, _ in positions.values()) + self.NODE_W
        height = max(y for _, y in positions.values()) + self.NODE_H

        layer = ft.Stack(width=width, height=height)
        for batch_id, (x, y) in positions.items():
            for kid in children.get(batch_id, []):
                if kid not in positions:
                    continue
                child_x, child_y = positions[kid]
                layer.controls.extend(
                    self._connector(
                        x + self.NODE_W // 2,
                        y + self.NODE_H,
                        child_x + self.NODE_W // 2,
                        child_y,
                    )
                )
        for batch_id, (x, y) in positions.items():
            card = self._node_card(nodes.get(batch_id, {"batch_id": batch_id}))
            card.left = x
            card.top = y
            layer.controls.append(card)

        self.tree_graph.controls.append(layer)

    def show_batch_detail(self, batch_id: str) -> None:
        """点节点：显示该批次的元信息 + 产生它那次传代的完整数据。"""
        if not batch_id:
            return
        try:
            data = self.api.get_batch(batch_id)
        except ApiError as exc:
            self.set_status(str(exc), error=True)
            return

        batch = data.get("batch") or {}
        records = data.get("records") or []
        status = str(batch.get("status") or "")
        lines = [
            f'批次 {batch.get("batch_id")} · P{batch.get("passage")} · '
            f'{t(STATUS_LABELS.get(status, status))}',
            f'创建 {str(batch.get("created_at") or "")[:19]}　备注 {batch.get("note") or "-"}',
        ]

        actions = data.get("actions") or []
        if actions:
            lines.append(
                f'最近动作 {actions[0].get("type")} · {actions[0].get("action_date")} · '
                f'{actions[0].get("operator") or "-"}'
            )

        if not records:
            lines.append("（这条批次没有关联的传代计算记录）")
        for record in records[:3]:
            counts = record.get("raw_counts") or []
            lines.append("─" * 30)
            lines.append(f'计数 {counts}　平均 {record.get("avg_density"):.3f} ×10⁶ cells/mL')
            lines.append(
                f'判定 {record.get("verdict")}　RD={record.get("rd")}　CV={record.get("cv")}　'
                f'{record.get("check_details") or ""}'
            )
            lines.append(
                f'目标 C2={record.get("c2")} ×10⁶ cells/mL　目标体积 V2={record.get("v2")} mL'
            )
            lines.append(
                f'原液 V1={record.get("v1")} mL　补加培养基 {record.get("medium_volume")} mL'
            )
            fields = record.get("label_fields") or {}
            if fields:
                additive = fields.get("additive") or ""
                lines.append(
                    f'标签 {fields.get("mix_type")} = {fields.get("volume")} {additive}'.rstrip()
                )
            if record.get("label_path"):
                lines.append(f'标签文件 {str(record["label_path"]).rsplit("/", 1)[-1]}')

        self.tree_detail.value = "\n".join(lines)
        self.page.update()

    def view_tree(self, _event=None, silent: bool = False) -> None:
        batch_id = (self.tree_dd.value or "").strip()
        if not batch_id:
            self.set_status("请先选择批次", error=True)
            return
        try:
            data = self.api.get_tree(batch_id, depth=int(self.depth_dd.value or 4))
        except ApiError as exc:
            self.set_status(str(exc), error=True)
            return
        self._render_tree(data)
        if self.current_view != "tree":
            self.switch_view("tree")
        if not silent:
            self.set_status(f"已展开 {len(self.tree_rendered_ids)} 个批次")

    def set_batch_status(self, status: str) -> None:
        batch_id = (self.tree_dd.value or "").strip()
        if not batch_id:
            self.set_status("请先选择批次", error=True)
            return
        try:
            self.api.update_batch_status(batch_id, status, self.status_note.value or None)
        except ApiError as exc:
            self.set_status(str(exc), error=True)
            return
        self.set_status(f'批次 {batch_id} 已标记为 {t(STATUS_LABELS.get(status, status))}')
        self.view_tree(silent=True)
        self.refresh_batches()

    def preview_batch_id(self, _event=None) -> None:
        """按当前工艺模板算一下"这批会生成什么编号"，不写库。"""
        try:
            data = self.api.preview_batch_id(
                cell_line=self.cell_line_field.value.strip(),
                passage=int(self.passage_field.value or 1),
                culture_type=self.culture_type_field.value.strip(),
                operator=self.operator_field.value.strip(),
                date=self.date_field.value.strip() or None,
            )
        except ValueError:
            self.set_status("传代代次必须是整数", error=True)
            return
        except ApiError as exc:
            self.set_status(str(exc), error=True)
            return
        self.set_status(f'下一个编号：{data.get("next_id")}（模板 {data.get("template")}）')

    def download_label(self, _event=None) -> None:
        if not self.state["filename"]:
            self.set_status("还没有生成标签", error=True)
            return
        self._open_url(self.api.label_url(self.state["filename"], download=True))
        self.set_status("已打开标签下载")

    def test_connection(self, _event=None) -> None:
        try:
            info = self.api.health()
        except ApiError as exc:
            self.set_status(f"连接失败：{exc}", error=True)
            return
        self._remember_base_url(self.api.base_url)
        self.set_status(
            f'已连接 v{info.get("version")} · 批次 {info.get("db_batches")} 条'
            f' · 标签 {info.get("label", {}).get("size_mm")} mm'
        )
        self.refresh_batches()

    def refresh_batches(self) -> None:
        try:
            batches = self.api.list_batches(limit=200)
        except ApiError:
            return
        options = [ft.dropdown.Option(key="", text="（无 / 首次传代）")]
        for batch in batches:
            options.append(
                ft.dropdown.Option(
                    key=batch["batch_id"],
                    text=f'{batch["batch_id"]} · P{batch.get("passage")}',
                )
            )
        current = self.parent_dd.value
        self.batches_by_id = {batch["batch_id"]: batch for batch in batches}
        self.parent_dd.options = options
        self.tree_dd.options = list(options)
        if self.tree_dd.value not in [option.key for option in options]:
            self.tree_dd.value = ""
        if current not in [option.key for option in options]:
            self.parent_dd.value = ""
        self.page.update()
        if self.parent_dd.value:
            self.on_parent_change()


def main(page) -> None:
    SplitMateApp(page)


if __name__ == "__main__":
    run_app(main)
