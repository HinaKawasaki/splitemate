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

import asyncio
import datetime
import os
import re
import sys
import time
import urllib.parse
import webbrowser

import flet as ft

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backend_discovery  # noqa: E402
import client_settings  # noqa: E402
import i18n  # noqa: E402
from i18n import get_language, t  # noqa: E402

i18n.init_from_env()
from api_client import ApiError, SplitMateApi  # noqa: E402

SERVER_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"
)
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
try:
    from transfection_plan_page import render_sheet as render_transfection_sheet
except Exception:  # noqa: BLE001 - 独立部署客户端时允许缺少服务端渲染器
    render_transfection_sheet = None
try:
    from transfection_card import render as render_transfection_card
except Exception:  # noqa: BLE001
    render_transfection_card = None

DEFAULT_BASE_URL = os.environ.get("SPLITEMATE_API", "http://127.0.0.1:8010")

# 静态资源（目前只有中文字体）。网页端 CanvasKit 不自带中文字形，
# 不显式注册就会显示成方块。
ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
UI_FONT_FAMILY = "SplitMateCJK"
UI_FONT_FILE = "fonts/NotoSansCJK-Subset.otf"
# Noto Sans CJK 不带 ⁶、µ 这类拉丁符号，单独注册一份拉丁字体作为 fallback。
# 只把这个字体作为 fallback，不改变中文主字体，避免英文/单位出现空白字形。
UI_LATIN_FONT_FAMILY = "SplitMateLatin"
UI_LATIN_FONT_FILE = "fonts/NotoSansLatin-Regular.ttf"

# 高级设置里可编辑的工艺键（与 server/app.py 的 EDITABLE_CONFIG_KEYS 对应）
CONFIG_FIELDS = (
    [("seeding.c2.1", "周一 C2"), ("seeding.c2.2", "周二 C2"), ("seeding.c2.3", "周三 C2"),
     ("seeding.c2.4", "周四 C2"), ("seeding.c2.5", "周五 C2"), ("seeding.c2.6", "周六 C2"),
     ("seeding.c2.7", "周日 C2"), ("seeding.c2.default", "默认 C2")]
    + [("qc.rd.normal", "RD 正常上限"), ("qc.rd.warn", "RD 警告上限"),
       ("qc.cv.normal", "CV 正常上限"), ("qc.cv.warn", "CV 警告上限"),
       ("qc.ci.halfwidth", "统计复核 CI 半宽")]
    + [("batch.id_template", "批次编号模板"), ("batch.default_type", "默认培养类型")]
    + [("transfection.vessel_label", "转染容器/板型"),
       ("transfection.dna_ug_per_vessel", "转染每孔 DNA (µg)"),
       ("transfection.dna_stock_ug_per_ul", "DNA 母液 (µg/µL)"),
       ("transfection.pei_stock_mg_per_ml", "PEI 母液 (mg/mL)"),
       ("transfection.pei_dna_mass_ratio", "PEI:DNA 质量比"),
       ("transfection.complex_volume_ml", "每孔复合物体积 (mL)"),
       ("transfection.complex_volume_mode", "复合物体积口径 (final/per_tube)"),
       ("transfection.dna_diluent_share_percent", "DNA 管稀释液比例 (%)"),
       ("transfection.min_pipette_volume_ul", "移液下限 (µL)"),
       ("transfection.overage_percent", "转染损耗余量 (%)")]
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

# 「生成标签并记录」被连点时，同一笔数据在这个秒数内只记一次。
# 禁用按钮拦不住已经排队的第二次点击，只能按数据去重。
RECORD_DEDUPE_SECONDS = 2.0

# 响应式断点：低于这个宽度（手机、竖屏平板）把左侧栏折成顶部一行导航，
# 并让「结果 / 标签预览」从左右并列改成上下堆叠。
# 取 900 而不是 760：手机横屏常见 844，仍按窄屏处理更宽松。
NARROW_BREAKPOINT = 900
WORKBENCH_BREAKPOINT = 1260
WIDE_NAV_WIDTH = 208
RESULT_COLUMN_WIDTH = 420
FORM_MAX_WIDTH = 960
# 页面 padding 12×2 + 内容区 padding 12×2，窄屏可用宽度 = 视口 - 48
PAGE_CHROME_WIDTH = 48

# 全局视觉 token。页面背景、卡片边框、主要/次要文字和强调色集中在这里，
# 新增页面不要再随手写 #FAFAFA 之类的颜色。
APP_BG = "#F5F7FA"
SURFACE = "#FFFFFF"
SURFACE_MUTED = "#F9FAFB"
BORDER = "#E4E7EC"
BORDER_STRONG = "#D0D5DD"
TEXT = "#101828"
TEXT_SECONDARY = "#475467"
TEXT_MUTED = "#667085"
PRIMARY = "#0F766E"
PRIMARY_HOVER = "#115E59"
PRIMARY_DARK = "#0B4F4A"
PRIMARY_SOFT = "#E6F4F1"
PRIMARY_CONTRAST = "#FFFFFF"
SUCCESS = "#067647"
WARNING = "#B54708"
WARNING_BG = "#FFF7E6"
ERROR = "#B42318"
ERROR_BG = "#FEF3F2"


def _state_style(**kwargs):
    """构造带状态的 ButtonStyle；旧版 Flet 没有就返回 None。"""
    if not hasattr(ft, "ButtonStyle") or not hasattr(ft, "ControlState"):
        return None
    return ft.ButtonStyle(**kwargs)


def _base_text_style(**kwargs):
    """统一字体，并给 ⁶、µ 等 CJK 字体缺字形的符号接上拉丁 fallback。"""
    style = {"font_family": UI_FONT_FAMILY, "font_family_fallback": [UI_LATIN_FONT_FAMILY]}
    style.update(kwargs)
    return ft.TextStyle(**style)


def _rounded(radius: int = 10):
    return ft.RoundedRectangleBorder(radius=radius)


def make_button(label: str, on_click=None, visible: bool = True):
    """flet 0.2x 用 ElevatedButton(text=)，1.x 用 Button(content=)。"""
    if hasattr(ft, "ElevatedButton"):
        return ft.ElevatedButton(text=label, on_click=on_click, visible=visible)
    return ft.Button(content=label, on_click=on_click, visible=visible)


def set_button_label(button, text: str) -> None:
    """跨 Flet 版本改按钮文案：0.2x 用 text，1.x 用 content。"""
    for name in ("text", "content"):
        if hasattr(button, name):
            try:
                setattr(button, name, text)
            except Exception:  # noqa: BLE001
                continue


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


def pad_hv(horizontal: int = 0, vertical: int = 0):
    """0.2x 是 ft.padding.symmetric，1.x 是 ft.Padding.symmetric；都没有就退成数字。"""
    for holder in (getattr(ft, "padding", None), getattr(ft, "Padding", None)):
        factory = getattr(holder, "symmetric", None)
        if callable(factory):
            try:
                return factory(horizontal=horizontal, vertical=vertical)
            except Exception:  # noqa: BLE001
                continue
    return vertical or None


def make_primary_button(label: str, on_click=None, visible: bool = True, icon=None):
    """主操作：唯一的高对比按钮。"""
    if hasattr(ft, "FilledButton"):
        return ft.FilledButton(
            content=label,
            icon=icon,
            on_click=on_click,
            visible=visible,
            height=44,
            style=_state_style(
                bgcolor={
                    ft.ControlState.DEFAULT: PRIMARY,
                    ft.ControlState.HOVERED: PRIMARY_HOVER,
                    ft.ControlState.DISABLED: "#A7CFCB",
                },
                color={
                    ft.ControlState.DEFAULT: PRIMARY_CONTRAST,
                    ft.ControlState.DISABLED: "#FFFFFF",
                },
                elevation=0,
                padding=pad_hv(horizontal=18, vertical=12),
                shape=_rounded(10),
                text_style=_base_text_style(weight=ft.FontWeight.W_600),
            ),
        )
    return make_button(label, on_click=on_click, visible=visible)


def make_tonal_button(label: str, on_click=None, visible: bool = True, icon=None):
    """次操作：有底色但不抢主按钮。"""
    if hasattr(ft, "FilledTonalButton"):
        return ft.FilledTonalButton(
            content=label,
            icon=icon,
            on_click=on_click,
            visible=visible,
            height=44,
            style=_state_style(
                bgcolor={
                    ft.ControlState.DEFAULT: "#EEF4F8",
                    ft.ControlState.HOVERED: "#E1ECF3",
                    ft.ControlState.DISABLED: "#F2F4F7",
                },
                color={
                    ft.ControlState.DEFAULT: TEXT,
                    ft.ControlState.DISABLED: "#98A2B3",
                },
                elevation=0,
                padding=pad_hv(horizontal=16, vertical=12),
                shape=_rounded(10),
                text_style=_base_text_style(),
            ),
        )
    return make_button(label, on_click=on_click, visible=visible)


def make_ghost_button(label: str, on_click=None, visible: bool = True, icon=None):
    """文字型次操作。"""
    if hasattr(ft, "TextButton"):
        return ft.TextButton(
            content=label,
            icon=icon,
            on_click=on_click,
            visible=visible,
            height=44,
            style=_state_style(
                color={
                    ft.ControlState.DEFAULT: PRIMARY,
                    ft.ControlState.HOVERED: PRIMARY_HOVER,
                    ft.ControlState.DISABLED: "#98A2B3",
                },
                overlay_color=PRIMARY_SOFT,
                padding=pad_hv(horizontal=12, vertical=10),
                shape=_rounded(10),
                text_style=_base_text_style(),
            ),
        )
    return make_button(label, on_click=on_click, visible=visible)


def make_nav_button(label: str, icon, on_click=None):
    """宽屏侧栏 / 窄屏导航共用：选中态由 disabled 状态承载（见 switch_view）。"""
    return ft.TextButton(
        content=label,
        icon=icon,
        on_click=on_click,
        height=44,
        style=_state_style(
            color={
                ft.ControlState.DEFAULT: TEXT_SECONDARY,
                ft.ControlState.HOVERED: TEXT,
                ft.ControlState.DISABLED: PRIMARY_DARK,
            },
            bgcolor={
                ft.ControlState.DEFAULT: "transparent",
                ft.ControlState.HOVERED: "#F2F4F7",
                ft.ControlState.DISABLED: PRIMARY_SOFT,
            },
            icon_color={
                ft.ControlState.DEFAULT: TEXT_MUTED,
                ft.ControlState.HOVERED: TEXT,
                ft.ControlState.DISABLED: PRIMARY,
            },
            elevation=0,
            overlay_color="transparent",
            padding=pad_hv(horizontal=12, vertical=10),
            shape=_rounded(10),
            text_style=_base_text_style(),
        ),
    )


def make_tab_button(label: str, on_click=None):
    """「普通传代 / 生长实验 / …」的紧凑分段页签。"""
    return ft.TextButton(
        content=label,
        on_click=on_click,
        height=38,
        style=_state_style(
            color={
                ft.ControlState.DEFAULT: TEXT_SECONDARY,
                ft.ControlState.HOVERED: TEXT,
                ft.ControlState.DISABLED: PRIMARY_DARK,
            },
            bgcolor={
                ft.ControlState.DEFAULT: "transparent",
                ft.ControlState.HOVERED: "#FFFFFF",
                ft.ControlState.DISABLED: "#FFFFFF",
            },
            elevation=0,
            overlay_color="transparent",
            padding=pad_hv(horizontal=16, vertical=8),
            shape=_rounded(8),
            text_style=_base_text_style(),
        ),
    )


def fmt_number(value) -> str:
    """数字的紧凑显示：0.39 / 6.35 / 72，避免 0.39000000000000001 这种。"""
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.4g}"
    except (TypeError, ValueError):
        return str(value)


def has_display() -> bool:
    """Windows / macOS 视为有桌面；Linux 看 DISPLAY 或 WAYLAND_DISPLAY。"""
    if sys.platform.startswith("win") or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def is_web_mode() -> bool:
    """是否以浏览器方式运行。

    与 run_app() 的判断保持一致：显式 SPLITEMATE_WEB=1，或者根本没图形界面
    （服务端跑 flet 时必然如此）。网页版是多人共用一个进程，
    所以「后端地址」这类偏好只能按会话存，不能写到进程所属用户的家目录。
    """
    return bool(os.environ.get("SPLITEMATE_WEB")) or not has_display()


def show_dialog(page, dialog) -> None:
    """弹窗的跨版本封装：1.x 用 page.show_dialog，0.2x 用 page.dialog + open。"""
    opener = getattr(page, "show_dialog", None)
    if callable(opener):
        try:
            opener(dialog)
            return
        except RuntimeError:
            return  # 已经开着，别重复弹
        except Exception as exc:  # noqa: BLE001 - 老版本没有这个方法
            print(f"[splitmate] page.show_dialog 不可用，退回旧写法：{exc}", file=sys.stderr)
    try:
        page.dialog = dialog
        dialog.open = True
        page.update()
    except Exception as exc:  # noqa: BLE001
        print(f"[splitmate] 打开对话框失败：{exc}", file=sys.stderr)


def close_dialog(page) -> None:
    """关掉最上层弹窗；没有弹窗时静默返回。"""
    closer = getattr(page, "pop_dialog", None)
    if callable(closer):
        try:
            closer()
            return
        except Exception:  # noqa: BLE001
            pass
    dialog = getattr(page, "dialog", None)
    if dialog is not None:
        safe_set(dialog, "open", False)
    try:
        page.update()
    except Exception:  # noqa: BLE001
        pass


def run_app(target) -> None:
    """flet 1.x 用 ft.run，0.2x 用 ft.app。

    两个坑：
      * 没有图形界面时 flet 会自动切到 web 模式，并且把端口硬编码成 8000；
        这台机器的 8000 被 Zotero WebDAV 占着，所以这里显式指定端口。
      * SPLITEMATE_WEB=1 可强制浏览器模式（手机也能访问）。
    """
    want_web = is_web_mode()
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
    def __init__(
        self,
        page,
        api: SplitMateApi | None = None,
        discover_backends: bool = True,
    ) -> None:
        self.page = page
        self.local = client_settings.load()
        self.is_web = is_web_mode()
        self.discover_backends = discover_backends
        base, browser_base = self._resolve_initial_base()
        self.api = api or SplitMateApi(base, browser_base_url=browser_base)
        self.api.set_connection_listener(self._on_api_reachability)
        self.state: dict = {"filename": None, "last_batch": None, "density_result": None}
        self.batches_by_id: dict = {}
        self.scan_hits: list = []
        # 对话框里的控件按需创建（见 _build_connection_controls），先占位
        self.conn_field = None
        self.conn_browser_field = None
        self.conn_status = None
        self.conn_results = None
        self._build_controls()
        self._build_layout()
        self._install_connection_logging()
        self.bootstrap_connection()

    def _install_connection_logging(self) -> None:
        """把网页端的连接 / 断线 / 重连记进 journald。

        用户反馈：偶尔点按钮没反应、刷新一下才好，而服务端日志一切正常。
        出错会走 logger.error，但「连接掉了又重连」原来是静默的，排查时看不到。
        这里顺手记下客户端 IP 和浏览器 UA，下次再出现能直接对上时间线。
        """

        def note(kind: str) -> None:
            print(
                f"[splitmate] {kind} · {time.strftime('%Y-%m-%d %H:%M:%S')}"
                f" · ip={getattr(self.page, 'client_ip', '') or '-'}"
                f" · ua={(getattr(self.page, 'client_user_agent', '') or '-')[:160]}",
                file=sys.stderr,
                flush=True,
            )

        safe_set(self.page, "on_connect", lambda e: note("reconnect"))
        safe_set(self.page, "on_disconnect", lambda e: note("disconnect"))

    # ---------------- 后端地址来源 ----------------

    def _session_store(self):
        """当前浏览器会话的存储；桌面版/没有会话时返回 None。"""
        try:
            session = getattr(self.page, "session", None)
            return getattr(session, "store", None)
        except Exception:  # noqa: BLE001 - 会话已销毁时属性访问就会抛
            return None

    def _session_remembered(self) -> tuple[str, str]:
        store = self._session_store()
        if store is None:
            return ("", "")
        try:
            return (
                str(store.get("base_url") or "").strip(),
                str(store.get("browser_base_url") or "").strip(),
            )
        except Exception:  # noqa: BLE001
            return ("", "")

    def _query_base(self) -> str:
        """支持用 ?api=http://x:8010 指定后端，方便直接发链接给同事。"""
        query = getattr(self.page, "query", None)
        if query is None:
            return ""
        try:
            return str(query.get("api") or "").strip()
        except (KeyError, AttributeError, TypeError, ValueError):
            return ""

    def _env_base(self) -> str:
        return str(os.environ.get("SPLITEMATE_API") or "").strip()

    def _resolve_initial_base(self) -> tuple[str, str]:
        """初始地址优先级：本会话手设的 > URL 参数 ?api= > 环境变量 > 桌面配置 > 内置默认。

        网页版不读桌面配置（那是服务端进程所属用户的家目录，不是访问者的）。
        """
        if not self.is_web:
            saved = (
                str(self.local.get("base_url") or "").strip(),
                str(self.local.get("browser_base_url") or "").strip(),
            )
        else:
            saved = ("", "")

        for base, browser in (
            self._session_remembered(),
            (self._query_base(), ""),
            (self._env_base(), os.environ.get("SPLITEMATE_BROWSER_API", "").strip()),
            saved,
        ):
            if base:
                return (base, browser)
        return (DEFAULT_BASE_URL, os.environ.get("SPLITEMATE_BROWSER_API", "").strip())

    def _candidate_urls(self) -> list[str]:
        """自动探测用的候选地址：已知的在前，局域网网卡在后。"""
        extra = [
            self.api.base_url,
            self._session_remembered()[0],
            self._query_base(),
            self._env_base(),
        ]
        candidates = backend_discovery.build_candidates([item for item in extra if item])
        browser_base = self.api.browser_base_url
        if browser_base and browser_base not in candidates:
            candidates.append(browser_base)
        return candidates

    # ---------------- 控件 ----------------

    def _build_controls(self) -> None:
        # 顶栏的「后端状态」胶囊：任何时候点它都能改后端地址。
        # 这解决了网页版自动探测不到后端时「整个界面无处可点」的死局。
        self.conn_pill = ft.Container(
            content=ft.Text("● " + t("检测中"), size=12, color="#616161"),
            bgcolor="#F2F4F7",
            border=ft.Border.all(1, BORDER),
            padding=pad_hv(horizontal=10, vertical=5),
            border_radius=20,
            on_click=self.open_connection_dialog,
        )
        safe_set(self.conn_pill, "tooltip", t("点击设置后端地址"))

        # 连不上时横在内容区顶部的红色提示条
        self.conn_banner = ft.Container(
            content=ft.Text("", size=12),
            padding=10,
            border_radius=8,
            bgcolor="#FFEBEE",
            visible=False,
        )
        self.status_text = ft.Text(
            value="就绪",
            size=12,
            color=TEXT_MUTED,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )

        self.cell_line_field = ft.TextField(
            label=t("细胞系"), value="", width=180, hint_text="如 CELL_LINE_X"
        )
        self.passage_field = ft.TextField(label=t("传代代次"), value="1", width=110)
        self.date_field = ft.TextField(
            label=t("操作日期"), value=datetime.date.today().isoformat(), width=150, hint_text="YYYY-MM-DD"
        )
        self.volume_field = ft.TextField(label=t("目标体积 V2 (mL)"), value="50", width=170)
        self.counts_field = ft.TextField(
            label=t("计数结果（×10⁶ cells/mL）"),
            value="",
            multiline=True,
            min_lines=1,
            max_lines=3,
            width=520,
            hint_text=t("如 2.50 2.60 2.45"),
            helper=ft.Text(
                t("空格或逗号分隔，例如 2.50 2.60 2.45"),
                size=11,
                color=TEXT_MUTED,
            ),
            helper_max_lines=2,
        )
        self.multi_bottle_check = ft.Checkbox(
            label=t("一次分装多瓶"), value=False, on_change=self.toggle_multi_bottle
        )
        self.bottle_rows: list = []
        self.bottles_column = ft.Column([], spacing=6)
        self.add_bottle_button = make_button(
            t("添加一瓶"), on_click=self.add_bottle_row, visible=False
        )
        self.density_field = ft.TextField(
            label=t("目标密度 C2"), value="", width=260, hint_text=t("留空=按工艺表")
        )
        self.operator_field = ft.TextField(label=t("操作人"), value="", width=150)
        self.note_field = ft.TextField(label=t("备注"), value="", width=250)
        self.mix_field = ft.TextField(
            label=t("配比文本"), value="", width=260, hint_text=t("留空自动生成")
        )
        self.additive_field = ft.TextField(label=t("添加物"), value="", width=180)
        self.culture_type_field = ft.TextField(
            label=t("培养类型"), value="", width=220, hint_text=t("填进编号的 {type}")
        )

        # 「密度规划」视图：细胞用途 → 目标密度。
        # 算法在服务端 server/density.py，这里只负责收参数、展示结果、填入 C2。
        self.plan_cell_line_field = ft.TextField(
            label=t("细胞系"), value="", width=160, hint_text=t("如 HEK293")
        )
        self.plan_use_case_field = ft.TextField(
            label=t("细胞用途"), value="扩增", width=150, hint_text=t("扩增 / 转染")
        )
        self.plan_low_field = ft.TextField(
            label=t("对数期密度下限（×10⁶/mL）"), value="", width=230
        )
        self.plan_high_field = ft.TextField(
            label=t("对数期密度上限（×10⁶/mL）"), value="", width=230
        )
        self.plan_expected_field = ft.TextField(
            label=t("下次取样期望密度（×10⁶/mL）"), value="", width=250
        )
        self.plan_interval_field = ft.TextField(
            label=t("距下次取样"), value="72", width=120
        )
        self.plan_interval_unit = ft.Dropdown(
            label=t("单位"),
            width=100,
            value="小时",
            options=[
                ft.dropdown.Option(key="小时", text=t("小时")),
                ft.dropdown.Option(key="天", text=t("天")),
            ],
        )
        self.plan_td_field = ft.TextField(
            label=t("倍增时间 Td（小时，可选）"), value="", width=210
        )
        self.plan_current_field = ft.TextField(
            label=t("本次实测密度（可选）"), value="", width=190
        )
        self.plan_volume_field = ft.TextField(
            label=t("目标体积 V2（可选，mL）"), value="", width=200
        )
        self.plan_apply_button = make_button(
            t("填入传代 C2"), on_click=self.apply_plan_density, visible=False
        )
        self.plan_result_column = ft.Column(
            spacing=4, scroll=ft.ScrollMode.AUTO, height=220
        )

        # 「转染用量」视图：DNA/PEI 计算（server/transfection.py）。
        # 默认值来自工艺设置；计算只算不写，不生成标签。
        self.tx_vessel_field = ft.TextField(
            label=t("容器/板型"), value="", width=170, hint_text=t("如 6 孔板")
        )
        self.tx_vessels_field = ft.TextField(
            label=t("孔/皿数量"), value="1", width=110
        )
        self.tx_cells_field = ft.TextField(
            label=t("每孔细胞数（可选）"), value="", width=190, hint_text=t("如 1e6")
        )
        self.tx_dna_ug_field = ft.TextField(
            label=t("每孔 DNA（µg）"), value="", width=160
        )
        self.tx_dna_stock_field = ft.TextField(
            label=t("DNA 母液（µg/µL）"), value="", width=170
        )
        self.tx_pei_stock_field = ft.TextField(
            label=t("PEI 母液（mg/mL）"), value="", width=170
        )
        self.tx_ratio_field = ft.TextField(
            label=t("PEI:DNA 质量比"), value="", width=170, hint_text=t("如 2 = 1:2")
        )
        self.tx_complex_field = ft.TextField(
            label=t("每孔复合物体积（mL）"), value="", width=190
        )
        self.tx_overage_field = ft.TextField(
            label=t("损耗余量（%）"), value="", width=140
        )
        self.tx_preset_dd = ft.Dropdown(
            label=t("板型预设"),
            width=200,
            value="",
            options=[ft.dropdown.Option(key="", text=t("（自定义）"))],
        )
        bind_change(self.tx_preset_dd, self.on_tx_preset_change)
        self.tx_presets: list = []
        self.tx_mode_dd = ft.Dropdown(
            label=t("复合物体积口径"),
            width=260,
            value="final",
            options=[
                ft.dropdown.Option(
                    key="final", text=t("最终总体积（含 DNA/PEI）")
                ),
                ft.dropdown.Option(key="per_tube", text=t("每管各加的稀释液")),
                ft.dropdown.Option(
                    key="per_tube_final", text=t("每管最终体积（含母液）")
                ),
            ],
        )
        self.tx_share_field = ft.TextField(
            label=t("DNA 管稀释液比例（%）"), value="50", width=210
        )
        self.tx_min_pipette_field = ft.TextField(
            label=t("移液下限（µL）"), value="1", width=160
        )
        self.tx_groups_column = ft.Column(spacing=4)
        self.tx_groups: list = []
        self.tx_batch_dd = ft.Dropdown(
            label=t("来源细胞批次"),
            width=340,
            value="",
            options=[ft.dropdown.Option(key="", text=t("（先刷新）"))],
        )
        self.tx_dna_lot_field = ft.TextField(
            label=t("DNA 批号（可选）"), value="", width=170
        )
        self.tx_pei_lot_field = ft.TextField(
            label=t("PEI 批号（可选）"), value="", width=170
        )
        self.tx_operator_field = ft.TextField(
            label=t("操作人"), value="", width=130
        )
        self.tx_note_field = ft.TextField(
            label=t("转染备注（可选）"), value="", width=260
        )
        self.tx_create_output = ft.Checkbox(
            label=t("转染后建立新批次（写入谱系）"), value=True
        )
        self.tx_runs_column = ft.Column(
            spacing=4, scroll=ft.ScrollMode.AUTO, height=140
        )
        self.tx_run_dd = ft.Dropdown(
            label=t("选择转染记录"),
            width=320,
            value="",
            options=[ft.dropdown.Option(key="", text=t("（先刷新）"))],
        )
        bind_change(self.tx_run_dd, self.on_tx_run_change)
        self.tx_measure_group_dd = ft.Dropdown(
            label=t("分组"),
            width=160,
            value="",
            options=[ft.dropdown.Option(key="", text="-")],
        )
        self.tx_eff_field = ft.TextField(
            label=t("转染效率（%，重复孔用逗号/空格分隔）"),
            value="",
            width=330,
        )
        self.tx_via_field = ft.TextField(
            label=t("存活率（%，重复孔同上）"), value="", width=280
        )
        self.tx_hours_field = ft.TextField(
            label=t("转染后小时数"), value="", width=140
        )
        self.tx_method_field = ft.TextField(
            label=t("测量方法"), value="", width=160
        )
        self.tx_measure_note_field = ft.TextField(
            label=t("测量备注"), value="", width=220
        )
        self.tx_measure_operator_field = ft.TextField(
            label=t("操作人"), value="", width=120
        )
        self.tx_measurements_column = ft.Column(
            spacing=4, scroll=ft.ScrollMode.AUTO, height=150
        )
        self.tx_current_run = None
        self.tx_measuring = False
        self._last_tx_measure = None
        self.tx_recording = False
        self._last_tx_record = None
        self.tx_result_column = ft.Column(
            spacing=4, scroll=ft.ScrollMode.AUTO, height=300
        )
        self.tx_defaults_loaded = False

        self.parent_dd = ft.Dropdown(
            label=t("父批次"),
            width=360,
            hint_text=t("先选这个，会自动带出细胞系与代次"),
            options=[ft.dropdown.Option(key="", text=t("（无 / 首次传代）"))],
            value="",
        )
        bind_change(self.parent_dd, self.on_parent_change)

        # 校验结果横条：通过=绿，有警告=橙，未通过=红
        self.verdict_banner = ft.Container(
            content=ft.Text("", size=12),
            padding=10,
            border_radius=10,
            visible=False,
        )
        self.close_parent_check = ft.Checkbox(
            label=t("传代后把父批次标记为「已用尽」"), value=True
        )
        self.tree_dd = ft.Dropdown(
            label=t("选择批次查看谱系"),
            width=360,
            options=[ft.dropdown.Option(key="", text=t("（先刷新）"))],
            value="",
        )
        self.settings_fields = {
            key: ft.TextField(label=t(label), width=180, text_size=13)
            for key, label in CONFIG_FIELDS
        }
        self.effective_date_field = ft.TextField(
            label=t("生效日期"), value=datetime.date.today().isoformat(), width=150
        )
        self.settings_operator_field = ft.TextField(label=t("操作人"), value="", width=150)
        self.config_preview_text = ft.Text(value="", size=12, selectable=True)

        # 「数据复核」视图：/tmp 里的未通过尝试 + 跨实验统计
        self.review_sessions: list = []
        self.review_dd = ft.Dropdown(
            label=t("选择待复核会话"),
            width=460,
            options=[ft.dropdown.Option(key="", text=t("（先刷新）"))],
            value="",
        )
        bind_change(self.review_dd, self.on_review_session_change)
        self.review_detail = ft.Text(value="", size=11, selectable=True, width=620)
        self.review_status = ft.Text(value="", size=12)
        self.review_analysis_text = ft.Text(value="", size=12, selectable=True, width=620)
        self.review_analyze_button = make_button(
            t("跨实验统计"), on_click=self.do_review_analysis
        )
        self.review_record_button = make_button(
            t("用合并均值生成标签并记录"), on_click=self.do_review_record
        )
        self.review_analyze_button.disabled = True
        self.review_record_button.disabled = True

        # 「生长实验」视图
        self.growth_experiments: list = []
        self.growth_detail: dict = {}
        self.growth_measurement_fields: dict = {}
        self.growth_plot_available = False
        self.growth_name_field = ft.TextField(label=t("实验名称"), width=220)
        self.growth_cell_line_field = ft.TextField(
            label=t("细胞系"), value="", width=160, hint_text=t("如 CELL_LINE_X")
        )
        self.growth_started_field = ft.TextField(
            label=t("开始时间"), value=datetime.datetime.now().isoformat(timespec="seconds"),
            width=200, hint_text="YYYY-MM-DDTHH:MM:SS",
        )
        self.growth_planned_field = ft.TextField(label=t("计划天数"), width=110)
        self.growth_note_field = ft.TextField(label=t("备注"), width=240)
        self.growth_experiment_dd = ft.Dropdown(
            label=t("选择生长实验"),
            width=460,
            options=[ft.dropdown.Option(key="", text=t("（先刷新）"))],
            value="",
        )
        bind_change(self.growth_experiment_dd, self.load_growth_experiment)
        self.growth_info_text = ft.Text(value="", size=12, selectable=True, width=620)
        self.growth_arms_text = ft.Text(value="", size=11, selectable=True, width=620)
        self.growth_batch_dd = ft.Dropdown(
            label=t("选择瓶/批次"),
            width=360,
            options=[ft.dropdown.Option(key="", text=t("（暂无批次）"))],
            value="",
        )
        self.growth_condition_field = ft.TextField(label=t("组别/条件"), width=160)
        self.growth_arm_note_field = ft.TextField(label=t("备注"), width=200)
        self.growth_measure_time_field = ft.TextField(
            label=t("测量时间"),
            value=datetime.datetime.now().isoformat(timespec="seconds"),
            width=210,
            hint_text="YYYY-MM-DDTHH:MM:SS",
        )
        self.growth_measure_operator_field = ft.TextField(label=t("操作人"), width=140)
        self.growth_measure_note_field = ft.TextField(label=t("本次备注"), width=220)
        self.growth_measure_rows_column = ft.Column([], spacing=4)
        self.growth_measurements_text = ft.Text(value="", size=11, selectable=True, width=620)
        self.growth_create_button = make_button(
            t("新建生长实验"), on_click=self.create_growth_experiment
        )
        self.growth_add_arm_button = make_button(
            t("添加瓶"), on_click=self.add_growth_arm
        )
        self.growth_record_button = make_button(
            t("保存本次测量"), on_click=self.record_growth_measurement
        )
        self.growth_status_button = make_button(
            t("标记完成"), on_click=self.toggle_growth_status
        )
        self.growth_plot_ignore_check = ft.Checkbox(
            label=t("忽略未通过数据（Warning/Error）"),
            value=False,
            on_change=self._on_growth_plot_option_change,
        )
        self.growth_plot_scale_dd = ft.Dropdown(
            label=t("纵轴"),
            width=110,
            value="linear",
            options=[
                ft.dropdown.Option(key="linear", text=t("线性")),
                ft.dropdown.Option(key="log", text=t("对数")),
            ],
        )
        bind_change(self.growth_plot_scale_dd, self._on_growth_plot_option_change)
        self.growth_plot_status = ft.Text(value="", size=12)
        self.growth_plot_image = ft.Image(src="", width=620, visible=False)
        safe_set(
            self.growth_plot_image,
            "error_content",
            ft.Text(t("曲线图片加载失败；请检查绘图接口或刷新重试"), size=11, color=COLORS.RED),
        )

        self.tree_detail = ft.Text(
            value="单击树上的节点，查看那次传代的原始数据", size=11, selectable=True
        )
        self.tree_selected_batch = ""
        self.tree_root_batch = ""
        self.tree_nodes: dict = {}
        self.tree_node_cards: dict = {}
        self.tree_due_batches: list = []
        self.tree_passage_weekdays: list[int] = []
        self.tree_selected_text = ft.Text(
            value=t("当前操作批次：未选择"), size=12, color=TEXT_SECONDARY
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
        self.result_column = ft.Column(spacing=8)
        self.label_image = ft.Image(src="", width=340, visible=False)
        # 图片是浏览器去后端取的（跨源）：地址填错或服务端没带 CORS 头时，
        # 原来只会留一块空白，看起来跟「没生成」一模一样。给一块可读的提示。
        safe_set(
            self.label_image,
            "error_content",
            ft.Text(
                t("标签图片加载失败：点右上角胶囊，把「浏览器地址」填成局域网 IP"),
                size=11,
                color=COLORS.RED,
            ),
        )
        self.label_url_field = ft.TextField(
            label=t("标签地址（可复制到浏览器打印）"), value="", read_only=True, width=360, text_size=11
        )
        self.output_label_rows = ft.Column([], spacing=4)
        self.force_button = make_ghost_button(
            t("仍要记录（强制）"), on_click=lambda e: self.do_record(force=True), visible=False
        )
        self.record_button = make_primary_button(
            t("生成标签并记录"),
            on_click=lambda e: self.do_record(),
            icon=ft.Icons.CHECK_CIRCLE_OUTLINE,
        )

        # 按钮下方的即时反馈。顶部状态栏在页首，手机上点按钮时早就滚出屏幕了：
        # 点完屏幕一动不动，用户就会说「按钮没反应」，其实记录已经写进去了。
        self.action_status = ft.Container(
            content=ft.Text("", size=12),
            padding=pad_hv(horizontal=12, vertical=9),
            border_radius=10,
            bgcolor="#ECEFF1",
            visible=False,
        )
        self._recording = False
        self._last_record = None

    # ---------------- 基础计数 ----------------

    def _count_controls(self):
        self.bc_raw_field = ft.TextField(
            label=t("原始计数（×10⁶ cells/mL）"),
            value="",
            multiline=True,
            min_lines=1,
            max_lines=2,
            width=360,
            hint_text=t("如 2.45 2.50 2.40 2.48"),
            helper=ft.Text(
                t("空格或逗号分隔，例如 2.45 2.50 2.40 2.48"),
                size=11,
                color=TEXT_MUTED,
            ),
            helper_max_lines=2,
        )
        self.bc_date_field = ft.TextField(
            label=t("计数日期"), value=datetime.date.today().isoformat(), width=140
        )
        self.bc_batch_dd = ft.Dropdown(
            label=t("来源批次（可选）"),
            options=[ft.dropdown.Option(key="", text=t("（不绑定批次）"))],
            width=260,
        )
        bind_change(self.bc_batch_dd, self._on_bc_batch_change)
        self.bc_cell_line_field = ft.TextField(
            label=t("细胞系（可选）"), value="", width=160
        )
        self.bc_sample_field = ft.TextField(
            label=t("样品名（可选）"), value="", width=200
        )
        self.bc_viability_field = ft.TextField(
            label=t("活率 %"), value="", width=130
        )
        self.bc_diameter_field = ft.TextField(
            label=t("直径 µm"), value="", width=130
        )
        self.bc_operator_field = ft.TextField(label=t("操作人"), value="", width=140)
        self.bc_note_field = ft.TextField(label=t("备注"), value="", width=220)
        self.bc_create_button = make_button(
            t("计算并保存基础计数"), on_click=self.create_basic_count
        )
        self.bc_refresh_button = make_button(
            t("刷新计数列表"), on_click=self.load_basic_counts
        )
        self.bc_counts_dd = ft.Dropdown(
            label=t("最近基础计数"),
            options=[],
            width=420,
        )
        bind_change(self.bc_counts_dd, self._on_bc_count_change)
        self.bc_summary = ft.Text("", selectable=True, size=12)
        self.bc_import_date_field = ft.TextField(
            label=t("导入日期"), value=datetime.date.today().isoformat(), width=140
        )
        self.bc_target_search = ft.TextField(
            label=t("搜索目标：模块 / 项目 / 操作"),
            value="",
            width=400,
            on_change=self.filter_bc_targets,
        )
        self.bc_target_column = ft.Column([], spacing=4)
        self.bc_targets = []
        self.bc_current_count = None
        self.bc_counts_loaded = False
        return [
            ft.Text(t("基础计数"), size=16, weight="bold"),
            ft.Text(
                t("先计数保存；再搜索目标操作。常规传代会直接带出到传代表单，"
                  "生长实验/转染过程会直接写入测量。"),
                size=12,
            ),
            ft.Row(
                [
                    self.bc_raw_field,
                    self.bc_date_field,
                    self.bc_batch_dd,
                    self.bc_cell_line_field,
                ],
                spacing=8,
                wrap=True,
            ),
            ft.Row(
                [
                    self.bc_sample_field,
                    self.bc_viability_field,
                    self.bc_diameter_field,
                    self.bc_operator_field,
                    self.bc_note_field,
                ],
                spacing=8,
                wrap=True,
            ),
            ft.Row([self.bc_create_button, self.bc_refresh_button], spacing=8),
            ft.Divider(height=8),
            ft.Row([self.bc_counts_dd, self.bc_import_date_field], spacing=8, wrap=True),
            self.bc_summary,
            self.bc_target_search,
            self.bc_target_column,
        ]

    def _on_bc_batch_change(self, _event=None) -> None:
        batch_id = str(self.bc_batch_dd.value or "").strip()
        batch = self.batches_by_id.get(batch_id) or {}
        if batch.get("cell_line"):
            self.bc_cell_line_field.value = str(batch.get("cell_line"))
            self.page.update()

    def load_basic_counts(self, _event=None) -> None:
        try:
            counts = self.api.list_basic_counts(100)
        except ApiError as exc:
            self.set_status(f"读取基础计数失败：{exc}", error=True)
            return
        self.bc_counts = counts
        if not self.batches_by_id:
            self.refresh_batches()
        self.bc_batch_dd.options = [
            ft.dropdown.Option(key="", text=t("（不绑定批次）"))
        ] + [
            ft.dropdown.Option(
                key=batch_id,
                text=f'{batch_id} · {batch.get("cell_line")} · P{batch.get("passage")}',
            )
            for batch_id, batch in self.batches_by_id.items()
        ]
        current_value = str(self.bc_counts_dd.value or "")
        self.bc_counts_dd.options = [
            ft.dropdown.Option(
                key=str(count["count_id"]),
                text=(
                    f'#{count["count_id"]} · '
                    f'{count.get("sample_name") or count.get("batch_id") or "-"} · '
                    f'{count.get("avg_density"):.3g} ×10⁶/mL'
                ),
            )
            for count in counts
        ]
        keys = [str(count["count_id"]) for count in counts]
        self.bc_counts_dd.value = current_value if current_value in keys else ""
        self.bc_counts_loaded = True
        self.page.update()

    def _on_bc_count_change(self, _event=None) -> None:
        value = str(self.bc_counts_dd.value or "").strip()
        if value:
            self.load_basic_count(int(value))

    def load_basic_count(self, count_id: int) -> None:
        try:
            data = self.api.get_basic_count_targets(count_id)
        except ApiError as exc:
            self.set_status(f"读取基础计数失败：{exc}", error=True)
            return
        self.bc_current_count = data.get("count") or {}
        self.bc_targets = data.get("targets") or []
        count = self.bc_current_count
        self.bc_summary.value = (
            f'#{count.get("count_id")} · {count.get("sample_name") or "-"} · '
            f'{count.get("avg_density"):.3g} ×10⁶/mL · '
            f'{count.get("verdict") or "-"} · {count.get("measured_at") or "-"}'
        )
        if count.get("measured_at"):
            self.bc_import_date_field.value = str(count.get("measured_at"))
        self._render_bc_targets()
        self.page.update()

    def filter_bc_targets(self, _event=None) -> None:
        self._render_bc_targets()
        self.page.update()

    def _render_bc_targets(self) -> None:
        query = str(self.bc_target_search.value or "").strip().lower()
        controls = []
        for target in self.bc_targets or []:
            path = self._target_path_label(str(target.get("path") or ""))
            if query and query not in path.lower():
                continue
            kind = target.get("kind")
            if kind == "passage":
                button = make_button(
                    t("带入传代表单"),
                    on_click=lambda e, c=self.bc_current_count: self._apply_basic_count_to_passage(c),
                )
                action = button
            elif kind == "growth":
                action = make_button(
                    t("导入生长测量"),
                    on_click=lambda e, item=target: self.import_bc_growth(item),
                )
            else:
                action = make_button(
                    t("导入过程测量"),
                    on_click=lambda e, item=target: self.import_bc_process(item),
                )
            controls.append(
                ft.Column(
                    [ft.Text(path, size=12, selectable=True), action],
                    spacing=4,
                )
            )
            controls.append(ft.Divider(height=4))
        if not controls:
            controls.append(ft.Text(t("没有匹配的操作"), size=12))
        self.bc_target_column.controls = controls

    @staticmethod
    def _target_path_label(path: str) -> str:
        """把服务端目标路径的固定中文前缀翻成英文，保留用户数据。"""
        if get_language() != "en":
            return path
        labels = {
            "细胞操作": "Cell operations",
            "常规传代": "Passage",
            "本次传代": "This passage",
            "生长实验": "Growth experiment",
            "转染项目": "Transfection project",
            "收获": "Harvest",
        }
        parts = []
        for part in path.split(" / "):
            part = labels.get(part.strip(), part)
            part = re.sub(r"^第(\d+)组$", r"Group \1", part)
            parts.append(part)
        return " / ".join(parts)

    def create_basic_count(self, _event=None) -> None:
        try:
            counts = SplitMateApi.parse_counts(self.bc_raw_field.value)
        except ValueError as exc:
            self.set_status(f"计数有误：{exc}", error=True)
            return
        try:
            data = self.api.create_basic_count(
                raw_counts=counts,
                measured_at=(self.bc_date_field.value or "").strip(),
                batch_id=(self.bc_batch_dd.value or "").strip(),
                cell_line=(self.bc_cell_line_field.value or "").strip(),
                sample_name=(self.bc_sample_field.value or "").strip(),
                viability=(self.bc_viability_field.value or "").strip() or None,
                diameter=(self.bc_diameter_field.value or "").strip() or None,
                operator=(self.bc_operator_field.value or "").strip(),
                note=(self.bc_note_field.value or "").strip(),
            )
        except ApiError as exc:
            self.set_status(f"保存基础计数失败：{exc}", error=True)
            return
        count = data.get("count") or {}
        self.load_basic_counts()
        self.bc_counts_dd.value = str(count.get("count_id") or "")
        self.load_basic_count(int(count.get("count_id")))
        self.bc_raw_field.value = ""
        self.set_status(
            f'{t("基础计数 #")}{count.get("count_id")}{t(" 已保存")}'
        )
        self.page.update()

    def import_bc_growth(self, target: dict) -> None:
        count = self.bc_current_count or {}
        if not count.get("count_id"):
            self.set_status("请先选择基础计数", error=True)
            return
        try:
            self.api.import_basic_count_growth(
                int(count["count_id"]),
                experiment_id=int(target["experiment_id"]),
                arm_id=int(target["arm_id"]),
                measured_at=(self.bc_import_date_field.value or "").strip(),
            )
        except (ApiError, KeyError, TypeError, ValueError) as exc:
            self.set_status(f"导入生长测量失败：{exc}", error=True)
            return
        self.set_status("已导入生长实验测量")

    def import_bc_process(self, target: dict) -> None:
        count = self.bc_current_count or {}
        if not count.get("count_id"):
            self.set_status("请先选择基础计数", error=True)
            return
        try:
            self.api.import_basic_count_process(
                int(count["count_id"]),
                plan_id=int(target["plan_id"]),
                condition_id=str(target["condition_id"]),
                stage=str(target["stage"]),
                measured_at=(self.bc_import_date_field.value or "").strip(),
            )
        except (ApiError, KeyError, TypeError, ValueError) as exc:
            self.set_status(f"导入过程测量失败：{exc}", error=True)
            return
        self.set_status("已导入转染过程测量")

    def _apply_basic_count_to_passage(self, count: dict) -> None:
        if not count:
            return
        raw_counts = count.get("raw_counts") or []
        if not raw_counts:
            return
        self.counts_field.value = " ".join(
            f"{float(value):g}" for value in raw_counts
        )
        batch_id = str(count.get("batch_id") or "").strip()
        if batch_id and batch_id in getattr(self, "batches_by_id", {}):
            self.parent_dd.value = batch_id
            self.on_parent_change()
        self.date_field.value = str(
            count.get("measured_at") or self.date_field.value or ""
        )
        if not str(self.operator_field.value or "").strip() and count.get("operator"):
            self.operator_field.value = str(count.get("operator"))
        if not str(self.note_field.value or "").strip():
            self.note_field.value = (
                f'{t("基础计数 #")}{count.get("count_id")}'
            )
        self.switch_view("passage")
        self.set_status(
            f'{t("已从基础计数 #")}{count.get("count_id")}{t(" 带出计数值")}'
        )

    # ---------------- 项目列表 / 详情 ----------------

    def _project_controls(self):
        self.project_list_column = ft.Column([], spacing=6)
        self.project_detail_column = ft.Column([], spacing=6)
        self.project_refresh_button = make_button(
            t("刷新项目列表"), on_click=self.load_projects
        )
        self.project_new_button = make_button(
            t("新建项目"),
            on_click=self.open_project_new_form,
        )
        self.project_list_view = ft.Column(
            [
                ft.Text(t("项目"), size=16, weight="bold"),
                ft.Text(
                    t("项目列表、新建/编辑、详情、方案/过程/密度均在 Flet 中；"
                      "CSV 设计可粘贴或选择文件。"),
                    size=12,
                ),
                ft.Row(
                    [self.project_refresh_button, self.project_new_button],
                    spacing=8,
                    wrap=True,
                ),
                self.project_list_column,
            ],
            spacing=6,
        )
        self.project_detail_view = ft.Column(
            [self.project_detail_column], spacing=6
        )
        self.project_detail_view.visible = False
        self.project_form_view = ft.Column(
            self._project_form_controls(), spacing=6
        )
        self.project_form_view.visible = False
        self.project_current = None
        self.projects_loaded = False
        return [
            self.project_list_view,
            self.project_detail_view,
            self.project_form_view,
        ]

    def load_projects(self, _event=None) -> None:
        try:
            projects = self.api.list_projects(200)
        except ApiError as exc:
            self.set_status(f"读取项目失败：{exc}", error=True)
            return
        self.projects = projects
        controls = []
        for project in projects:
            project_id = int(project["project_id"])
            executed = int(project.get("executed_plan_count") or 0)
            buttons = [
                make_button(
                    t("查看"),
                    on_click=lambda e, pid=project_id: self.show_project_detail(pid),
                )
            ]
            if not executed:
                buttons.append(
                    make_button(
                        t("编辑"),
                        on_click=lambda e, pid=project_id: self.open_project_edit_form(
                            pid
                        ),
                    )
                )
            controls.append(
                ft.Column(
                    [
                        ft.Text(
                            f'#{project_id} · {project.get("name")}',
                            weight="bold",
                        ),
                        ft.Text(
                            f'{t("细胞系 ")}{project.get("cell_line")} · '
                            f'{int(project.get("group_count") or 0)}{t(" 组")} · '
                            f'{int(project.get("plan_count") or 0)}{t(" 方案")} · '
                            f'{t("已执行") if executed else t("未执行")}',
                            size=12,
                        ),
                        ft.Row(buttons, spacing=6, wrap=True),
                    ],
                    spacing=3,
                )
            )
            controls.append(ft.Divider(height=4))
        if not controls:
            controls.append(ft.Text(t("还没有项目"), size=12))
        self.project_list_column.controls = controls
        self.project_list_view.visible = True
        self.project_detail_view.visible = False
        self.project_form_view.visible = False
        self.projects_loaded = True
        self.page.update()

    def show_project_list(self, _event=None) -> None:
        self.load_projects()

    def open_project_detail(self, project_id: int) -> None:
        self.switch_view("projects")
        self.show_project_detail(project_id)

    def show_project_detail(self, project_id: int) -> None:
        try:
            data = self.api.get_project(project_id)
        except ApiError as exc:
            self.set_status(f"读取项目失败：{exc}", error=True)
            return
        self.project_current = data
        self._render_project_detail(data)
        self.project_list_view.visible = False
        self.project_detail_view.visible = True
        self.project_form_view.visible = False
        self.page.update()

    def _render_project_detail(self, data: dict) -> None:
        project = data.get("project") or {}
        project_id = int(project.get("project_id") or 0)
        groups = data.get("groups") or []
        plans = data.get("plans") or []
        design_rows = data.get("design_rows") or []
        controls = [
            ft.Text(
                f'{t("项目 #")}{project_id} · {project.get("name")}',
                size=18,
                weight="bold",
            ),
            ft.Row(
                [
                    make_button(
                        t("返回项目列表"), on_click=self.show_project_list
                    ),
                    make_button(
                        t("转染方案"),
                        on_click=lambda e: self.switch_view("plans"),
                    ),
                ],
                spacing=6,
                wrap=True,
            ),
            ft.Text(
                f'{t("细胞系：")}{project.get("cell_line") or "-"} · '
                f'{t("操作人：")}{project.get("operator") or "-"}',
                size=12,
            ),
            ft.Text(
                f'{t("容器：")}{project.get("vessel_label") or "-"} · '
                f'{t("每管悬液 ")}{project.get("seeded_volume_ml")} mL · '
                f'{t("密度容差")} ±{project.get("density_tolerance")} ×10⁶ cells/mL',
                size=12,
            ),
            ft.Text(t("质粒组分（1..N）"), weight="bold"),
        ]
        for item in project.get("plasmids") or []:
            controls.append(
                ft.Text(
                    f'  {item.get("name")} · {item.get("target") or "-"} · '
                    f'{item.get("dna_stock_ug_per_ul")} µg/µL · '
                    f'{t("质量比 ")}{item.get("mass_ratio")}',
                    size=12,
                )
            )
        if data.get("editable"):
            controls.append(
                ft.Row(
                    [
                        make_button(
                            t("编辑项目"),
                            on_click=lambda e: self.open_project_edit_form(
                                project_id
                            ),
                        )
                    ]
                )
            )
        controls.append(
            ft.Text(
                f'{t("宽表设计 ")}{len(design_rows)}'
                f'{t(" 个条件 · 备注：")}{project.get("note") or "-"}',
                size=12,
            )
        )
        plans_by_group: dict[int, list] = {}
        for plan in plans:
            if plan.get("group_id") is not None:
                plans_by_group.setdefault(int(plan["group_id"]), []).append(plan)
        controls.append(ft.Divider(height=6))
        for group in groups:
            group_id = int(group["group_id"])
            group_plans = plans_by_group.get(group_id, [])
            group_controls = [
                ft.Text(
                    f'{t("第")}{int(group.get("group_no") or 0)}{t("组")} · '
                    f'{group.get("status") or "-"} · '
                    f'{group.get("planned_date") or "-"}',
                    weight="bold",
                ),
                ft.Text(
                    f'{t("批次 ")}{len(group.get("batch_ids") or [])}'
                    f'{t(" 个")}{t(" · 代次 ")}{group.get("cell_passage") or "-"}'
                    f'{t(" · 培养基 ")}{group.get("media_lot") or "-"}'
                    f'{t(" · 摇床 ")}{group.get("shaker") or "-"}',
                    size=12,
                ),
            ]
            if group_plans:
                for plan in group_plans:
                    plan_id = int(plan["plan_id"])
                    group_controls.append(
                        ft.Row(
                            [
                                ft.Text(
                                    f'{t("方案 #")}{plan_id} · '
                                    f'{plan.get("condition_count")}'
                                    f'{t(" 条件 · ")}'
                                    f'{t("已执行") if plan.get("run_id") else t("待执行")}',
                                    size=12,
                                ),
                                make_button(
                                    t("打开方案"),
                                    on_click=lambda e, pid=plan_id: self.show_plan_detail(
                                        pid
                                    ),
                                ),
                            ],
                            spacing=6,
                            wrap=True,
                        )
                    )
            else:
                group_controls.append(
                    make_button(
                        t("生成该组方案"),
                        on_click=lambda e, gid=group_id: self.generate_project_plan(
                            project_id, gid
                        ),
                    )
                )
            controls.append(ft.Column(group_controls, spacing=3))
            controls.append(ft.Divider(height=4))
        self.project_detail_column.controls = controls

    def generate_project_plan(self, project_id: int, group_id: int) -> None:
        try:
            data = self.api.create_project_group_plan(project_id, group_id)
        except ApiError as exc:
            self.set_status(f"生成方案失败：{exc}", error=True)
            return
        self.set_status(f'已生成方案 #{data.get("plan_id")}')
        self.show_project_detail(project_id)

    def _project_form_controls(self):
        self.pf_title = ft.Text(t("新建项目"), size=16, weight="bold")
        self.pf_name = ft.TextField(label=t("项目名称"), width=260)
        self.pf_cell_line = ft.TextField(label=t("细胞系"), width=160)
        self.pf_operator = ft.TextField(label=t("操作人"), width=140)
        self.pf_note = ft.TextField(label=t("项目备注"), width=420)
        self.pf_vessel_type = ft.Dropdown(
            label=t("容器类型"),
            width=160,
            value="plate",
            options=[
                ft.dropdown.Option(key="plate", text=t("孔板")),
                ft.dropdown.Option(key="tube", text=t("生物反应管")),
            ],
        )
        self.pf_vessel_label = ft.TextField(label=t("容器名称"), width=160)
        self.pf_seeded = ft.TextField(label=t("每管悬液 mL"), width=130)
        self.pf_medium = ft.TextField(label=t("每管宿主培养基 mL"), width=170)
        self.pf_vessels = ft.TextField(label=t("每条件管数"), width=120)
        self.pf_complex = ft.TextField(label=t("复合物体积 mL"), width=150)
        self.pf_mode = ft.Dropdown(
            label=t("复合物体积口径"),
            width=260,
            value="final",
            options=[
                ft.dropdown.Option(
                    key="per_tube_final", text=t("每管最终体积（含母液）")
                ),
                ft.dropdown.Option(key="final", text=t("最终总体积")),
                ft.dropdown.Option(key="per_tube", text=t("每管各加的稀释液")),
            ],
        )
        self.pf_pei = ft.TextField(label=t("PEI 母液 mg/mL"), width=150)
        self.pf_feed = ft.TextField(label=t("补料比例（总体积）"), width=160)
        self.pf_harvest = ft.TextField(label=t("收获天数"), width=120)
        self.pf_tolerance = ft.TextField(
            label=t("密度容差 ×10⁶ cells/mL"), width=200
        )
        self.pf_fixed_sop = ft.TextField(
            label=t("固定 SOP（写入方案备注）"), multiline=True, min_lines=2, width=620
        )
        self.pf_design_file_button = make_button(
            t("选择设计 CSV 文件"),
            on_click=lambda e: self.pick_csv_file("project_design"),
        )
        self.pf_plasmid_column = ft.Column([], spacing=4)
        self.pf_plasmid_rows = []
        self.pf_add_plasmid_button = make_button(
            t("添加质粒"), on_click=self.add_pf_plasmid
        )
        self.pf_design_csv = ft.TextField(
            label=t("实验设计宽表 CSV（可粘贴或选择文件）"),
            multiline=True,
            min_lines=4,
            max_lines=8,
            width=720,
            hint_text="节点编号, 细胞密度, DNA用量, mDNA:mPEI",
        )
        self.pf_groups = []
        group_columns = []
        for group_no in (1, 2, 3):
            date = ft.TextField(label=t("计划日期"), width=140)
            prefix = ft.TextField(label=t("批次前缀"), width=200)
            count = ft.TextField(label=t("批次号数量"), width=110)
            passage = ft.TextField(label=t("细胞代次"), width=150)
            media = ft.TextField(label=t("培养基批号"), width=170)
            shaker = ft.TextField(label=t("摇床"), width=150)
            status = ft.Dropdown(
                label=t("状态"),
                width=150,
                value="ACTIVE" if group_no == 1 else "PLANNED",
                options=[
                    ft.dropdown.Option(key="ACTIVE", text="ACTIVE"),
                    ft.dropdown.Option(key="PLANNED", text="PLANNED"),
                    ft.dropdown.Option(key="COMPLETED", text="COMPLETED"),
                ],
            )
            self.pf_groups.append(
                {
                    "date": date,
                    "prefix": prefix,
                    "count": count,
                    "passage": passage,
                    "media": media,
                    "shaker": shaker,
                    "status": status,
                }
            )
            group_columns.append(
                ft.Column(
                    [
                        ft.Text(t(f"第 {group_no} 组"), weight="bold"),
                        ft.Row(
                            [date, prefix, count, passage, media, shaker, status],
                            spacing=6,
                            wrap=True,
                        ),
                    ],
                    spacing=4,
                )
            )
        self.pf_save_button = make_button(
            t("保存项目"), on_click=self.save_project_form
        )
        self.pf_cancel_button = make_button(
            t("取消"), on_click=self.show_project_list
        )
        return [
            self.pf_title,
            ft.Text(
                t("项目级 1..N 质粒列表；质量比自动归一，宽表总 DNA 按比例拆分。"),
                size=12,
            ),
            ft.Row(
                [self.pf_name, self.pf_cell_line, self.pf_operator],
                spacing=8,
                wrap=True,
            ),
            ft.Row([self.pf_note], spacing=8, wrap=True),
            ft.Row(
                [
                    self.pf_vessel_type,
                    self.pf_vessel_label,
                    self.pf_seeded,
                    self.pf_medium,
                    self.pf_vessels,
                ],
                spacing=8,
                wrap=True,
            ),
            ft.Row(
                [self.pf_complex, self.pf_mode, self.pf_pei],
                spacing=8,
                wrap=True,
            ),
            ft.Row(
                [self.pf_feed, self.pf_harvest, self.pf_tolerance],
                spacing=8,
                wrap=True,
            ),
            ft.Divider(height=8),
            ft.Text(t("质粒组分（1..N）"), weight="bold"),
            self.pf_plasmid_column,
            self.pf_add_plasmid_button,
            ft.Text(t("固定 SOP"), weight="bold"),
            self.pf_fixed_sop,
            ft.Text(t("实验设计（宽表 CSV）"), weight="bold"),
            self.pf_design_csv,
            self.pf_design_file_button,
            ft.Text(t("1–3 个实验组"), weight="bold"),
            *group_columns,
            ft.Row(
                [self.pf_save_button, self.pf_cancel_button],
                spacing=8,
                wrap=True,
            ),
        ]

    def add_pf_plasmid(
        self,
        _event=None,
        *,
        name: str = "",
        target: str = "",
        stock="1.0",
        ratio="1",
    ) -> None:
        name_field = ft.TextField(label=t("质粒名称"), width=180, value=str(name or ""))
        target_field = ft.TextField(label=t("目的基因"), width=180, value=str(target or ""))
        stock_field = ft.TextField(
            label=t("母液 µg/µL"), width=130, value=str(stock or "1.0")
        )
        ratio_field = ft.TextField(
            label=t("质量比"), width=110, value=str(ratio or "1")
        )
        row_controls = ft.Row(
            [name_field, target_field, stock_field, ratio_field],
            spacing=4,
            wrap=True,
        )
        row = {
            "controls": row_controls,
            "name": name_field,
            "target": target_field,
            "stock": stock_field,
            "ratio": ratio_field,
        }
        remove_button = make_button(
            t("移除"), on_click=lambda e, item=row: self.remove_pf_plasmid(item)
        )
        row_controls.controls.append(remove_button)
        self.pf_plasmid_rows.append(row)
        self.pf_plasmid_column.controls = [
            item["controls"] for item in self.pf_plasmid_rows
        ]
        if self.page is not None:
            self.page.update()

    def remove_pf_plasmid(self, row: dict) -> None:
        self.pf_plasmid_rows = [
            item for item in self.pf_plasmid_rows if item is not row
        ]
        self.pf_plasmid_column.controls = [
            item["controls"] for item in self.pf_plasmid_rows
        ]
        self.page.update()

    @staticmethod
    def _form_value(form: dict, key: str) -> str:
        value = form.get(key)
        return "" if value is None else str(value)

    def _fill_project_form(self, form: dict) -> None:
        for control, key in (
            (self.pf_name, "name"),
            (self.pf_cell_line, "cell_line"),
            (self.pf_operator, "operator"),
            (self.pf_note, "note"),
            (self.pf_vessel_label, "vessel_label"),
            (self.pf_seeded, "seeded_volume_ml"),
            (self.pf_medium, "medium_volume_ml"),
            (self.pf_vessels, "vessels_per_condition"),
            (self.pf_complex, "complex_volume_ml"),
            (self.pf_pei, "pei_stock_mg_per_ml"),
            (self.pf_feed, "feed_ratio"),
            (self.pf_harvest, "harvest_days"),
            (self.pf_tolerance, "density_tolerance"),
            (self.pf_fixed_sop, "fixed_sop"),
            (self.pf_design_csv, "design_csv"),
        ):
            control.value = self._form_value(form, key)
        self.pf_vessel_type.value = str(form.get("vessel_type") or "plate")
        self.pf_mode.value = str(form.get("complex_volume_mode") or "final")
        self.pf_plasmid_rows = []
        self.pf_plasmid_column.controls = []
        plasmids = form.get("plasmids") or []
        if not plasmids:
            for prefix in ("a", "b"):
                name = str(form.get(f"plasmid_{prefix}_name") or "").strip()
                if not name:
                    continue
                plasmids.append(
                    {
                        "name": name,
                        "target": form.get(f"plasmid_{prefix}_target") or "",
                        "dna_stock_ug_per_ul": form.get(
                            f"dna_stock_{prefix}_ug_per_ul"
                        )
                        or "1.0",
                        "mass_ratio": form.get(f"dna_mass_ratio_{prefix}") or "1",
                    }
                )
        for item in plasmids:
            self.add_pf_plasmid(
                name=item.get("name") or "",
                target=item.get("target") or "",
                stock=item.get("dna_stock_ug_per_ul") or "1.0",
                ratio=item.get("mass_ratio") or "1",
            )
        for index, group in enumerate(self.pf_groups, start=1):
            group["date"].value = self._form_value(form, f"group_{index}_date")
            group["prefix"].value = self._form_value(form, f"group_{index}_prefix")
            group["count"].value = self._form_value(form, f"group_{index}_count")
            group["passage"].value = self._form_value(form, f"group_{index}_passage")
            group["media"].value = self._form_value(form, f"group_{index}_media_lot")
            group["shaker"].value = self._form_value(form, f"group_{index}_shaker")
            group["status"].value = (
                self._form_value(form, f"group_{index}_status")
                or ("ACTIVE" if index == 1 else "PLANNED")
            )

    def open_project_new_form(self, _event=None) -> None:
        try:
            form = self.api.get_project_form_defaults()
        except ApiError as exc:
            self.set_status(f"读取项目表单默认值失败：{exc}", error=True)
            return
        self.pf_project_id = None
        self.pf_title.value = t("新建项目")
        self._fill_project_form(form)
        self.project_list_view.visible = False
        self.project_detail_view.visible = False
        self.project_form_view.visible = True
        self.page.update()

    def open_project_edit_form(self, project_id: int) -> None:
        try:
            form = self.api.get_project_edit_form(project_id)
        except ApiError as exc:
            self.set_status(f"读取项目编辑表单失败：{exc}", error=True)
            return
        self.pf_project_id = int(project_id)
        self.pf_title.value = t(f"编辑项目 #{project_id}")
        self._fill_project_form(form)
        self.project_list_view.visible = False
        self.project_detail_view.visible = False
        self.project_form_view.visible = True
        self.page.update()

    def save_project_form(self, _event=None) -> None:
        payload = {
            "name": self.pf_name.value or "",
            "cell_line": self.pf_cell_line.value or "",
            "operator": self.pf_operator.value or "",
            "note": self.pf_note.value or "",
            "vessel_type": self.pf_vessel_type.value or "plate",
            "vessel_label": self.pf_vessel_label.value or "",
            "seeded_volume_ml": self.pf_seeded.value or "",
            "medium_volume_ml": self.pf_medium.value or "",
            "vessels_per_condition": self.pf_vessels.value or "",
            "complex_volume_ml": self.pf_complex.value or "",
            "complex_volume_mode": self.pf_mode.value or "final",
            "pei_stock_mg_per_ml": self.pf_pei.value or "",
            "feed_ratio": self.pf_feed.value or "",
            "harvest_days": self.pf_harvest.value or "",
            "density_tolerance": self.pf_tolerance.value or "0.1",
            "fixed_sop": self.pf_fixed_sop.value or "",
            "design_csv": self.pf_design_csv.value or "",
            "plasmids": [
                {
                    "name": row["name"].value or "",
                    "target": row["target"].value or "",
                    "dna_stock_ug_per_ul": row["stock"].value or "1.0",
                    "mass_ratio": row["ratio"].value or "1",
                }
                for row in self.pf_plasmid_rows
            ],
        }
        for index, group in enumerate(self.pf_groups, start=1):
            payload[f"group_{index}_date"] = group["date"].value or ""
            payload[f"group_{index}_prefix"] = group["prefix"].value or ""
            payload[f"group_{index}_count"] = group["count"].value or ""
            payload[f"group_{index}_passage"] = group["passage"].value or ""
            payload[f"group_{index}_media_lot"] = group["media"].value or ""
            payload[f"group_{index}_shaker"] = group["shaker"].value or ""
            payload[f"group_{index}_status"] = group["status"].value or "PLANNED"
        try:
            if self.pf_project_id is None:
                data = self.api.create_project(payload)
            else:
                data = self.api.update_project(self.pf_project_id, payload)
        except ApiError as exc:
            self.set_status(f"保存项目失败：{exc}", error=True)
            return
        project_id = int(data.get("project_id") or self.pf_project_id or 0)
        self.set_status(
            f'{t("项目 #")}{project_id}{t(" 已保存")}'
        )
        self.show_project_detail(project_id)

    # ---------------- 转染方案列表 ----------------

    def _plan_list_controls(self):
        self.plan_list_column = ft.Column([], spacing=6)
        self.plan_refresh_button = make_button(
            t("刷新方案列表"), on_click=self.load_transfection_plans
        )
        self.plan_import_button = make_button(
            t("新建/导入方案"),
            on_click=self.show_plan_new_form,
        )
        return [
            ft.Text(t("转染实验方案"), size=16, weight="bold"),
            ft.Text(
                t("方案列表、新建导入、计数/密度、过程与操作表均在 Flet 中。"),
                size=12,
            ),
            ft.Row(
                [self.plan_refresh_button, self.plan_import_button],
                spacing=8,
                wrap=True,
            ),
            self.plan_list_column,
        ]

    def load_transfection_plans(self, _event=None) -> None:
        try:
            plans = self.api.list_transfection_plans(200)
        except ApiError as exc:
            self.set_status(f"读取转染方案失败：{exc}", error=True)
            return
        self.plans = plans
        controls = []
        for plan in plans:
            plan_id = int(plan["plan_id"])
            measured = plan.get("measured_density")
            density_text = (
                f"{float(measured):g} ×10⁶/mL"
                if measured is not None
                else t("待计数")
            )
            controls.append(
                ft.Column(
                    [
                        ft.Text(
                            f'#{plan_id} · {plan.get("name")}',
                            weight="bold",
                        ),
                        ft.Text(
                            f'{plan.get("planned_at")} · '
                            f'{plan.get("cell_line")} · '
                            f'{int(plan.get("condition_count") or 0)}{t(" 条件 · ")}'
                            f'{int(plan.get("plasmid_count") or 0)}{t(" 质粒行 · ")}'
                            f'{density_text} · '
                            f'{t("已记录") if plan.get("run_id") else t("待执行")}',
                            size=12,
                        ),
                        ft.Row(
                            [
                                make_button(
                                    t("打开方案"),
                                    on_click=lambda e, pid=plan_id: self.show_plan_detail(
                                        pid
                                    ),
                                )
                            ],
                            spacing=6,
                            wrap=True,
                        ),
                    ],
                    spacing=3,
                )
            )
            controls.append(ft.Divider(height=4))
        if not controls:
            controls.append(ft.Text(t("还没有转染实验方案"), size=12))
        self.plan_list_column.controls = controls
        self.page.update()

    def _plan_new_controls(self):
        self.pn_name = ft.TextField(label=t("方案名称（可留空）"), width=280)
        self.pn_date = ft.TextField(
            label=t("实验日期"), value=datetime.date.today().isoformat(), width=140
        )
        self.pn_cell_line = ft.TextField(label=t("细胞系（必填）"), width=180)
        self.pn_operator = ft.TextField(label=t("操作人"), width=140)
        self.pn_measured = ft.TextField(label=t("实测密度（可后填）"), width=170)
        self.pn_measured_at = ft.TextField(label=t("计数时间（可选）"), width=200)
        self.pn_stock = ft.TextField(label=t("可用悬液 mL（可选）"), width=170)
        self.pn_note = ft.TextField(label=t("方案备注"), width=420)
        self.pn_pei_stock = ft.TextField(label=t("PEI 母液 mg/mL"), width=160)
        self.pn_pei_ratio = ft.TextField(label=t("PEI:DNA 质量比"), width=150)
        self.pn_mode = ft.Dropdown(
            label=t("复合物体积口径"),
            width=240,
            value="final",
            options=[
                ft.dropdown.Option(
                    key="per_tube_final", text=t("每管最终体积（含母液）")
                ),
                ft.dropdown.Option(key="final", text=t("最终总体积")),
                ft.dropdown.Option(key="per_tube", text=t("每管各加的稀释液")),
            ],
        )
        self.pn_diluent = ft.TextField(label=t("DNA 稀释液占比 %"), width=160)
        self.pn_overage = ft.TextField(label=t("过量 %"), width=130)
        self.pn_min_pipette = ft.TextField(label=t("最小移液 µL"), width=140)
        self.pn_csv_text = ft.TextField(
            label=t("长表 CSV（一行一个条件-质粒组合）"),
            multiline=True,
            min_lines=5,
            max_lines=10,
            width=760,
            hint_text="condition_id, target_density_x1e6_per_ml, ...",
        )
        self.pn_save_button = make_button(
            t("导入 CSV 并创建方案"), on_click=self.create_plan_form
        )
        self.pn_cancel_button = make_button(
            t("取消"), on_click=lambda e: self.switch_view("plans")
        )
        return [
            ft.Text(t("新建转染方案"), size=18, weight="bold"),
            ft.Text(
                t("长表：一行一个条件-质粒组合；同一 condition_id 的多行表示共转染。"),
                size=12,
            ),
            ft.Row(
                [self.pn_name, self.pn_date, self.pn_cell_line, self.pn_operator],
                spacing=8,
                wrap=True,
            ),
            ft.Row(
                [self.pn_measured, self.pn_measured_at, self.pn_stock],
                spacing=8,
                wrap=True,
            ),
            ft.Row([self.pn_note], spacing=8, wrap=True),
            ft.Text(t("方案级默认参数（CSV 中可逐条件覆盖）"), weight="bold"),
            ft.Row(
                [self.pn_pei_stock, self.pn_pei_ratio, self.pn_mode],
                spacing=8,
                wrap=True,
            ),
            ft.Row(
                [self.pn_diluent, self.pn_overage, self.pn_min_pipette],
                spacing=8,
                wrap=True,
            ),
            self.pn_csv_text,
            ft.Row(
                [
                    make_button(
                        t("选择条件 CSV 文件"),
                        on_click=lambda e: self.pick_csv_file("plan_new_csv"),
                    ),
                    self.pn_save_button,
                    self.pn_cancel_button,
                ],
                spacing=8,
                wrap=True,
            ),
        ]

    def show_plan_new_form(self, _event=None) -> None:
        try:
            data = self.api.transfection_defaults()
        except ApiError as exc:
            self.set_status(f"读取方案默认值失败：{exc}", error=True)
            return
        defaults = data.get("defaults") or {}
        self.pn_name.value = ""
        self.pn_date.value = datetime.date.today().isoformat()
        self.pn_cell_line.value = ""
        self.pn_operator.value = ""
        self.pn_measured.value = ""
        self.pn_measured_at.value = ""
        self.pn_stock.value = ""
        self.pn_note.value = ""
        self.pn_pei_stock.value = str(
            defaults.get("pei_stock_mg_per_ml", "1.0")
        )
        self.pn_pei_ratio.value = str(
            defaults.get("pei_dna_mass_ratio", "2.0")
        )
        self.pn_mode.value = str(
            defaults.get("complex_volume_mode", "final")
        )
        self.pn_diluent.value = str(
            defaults.get("dna_diluent_share_percent", "50")
        )
        self.pn_overage.value = str(defaults.get("overage_percent", "0"))
        self.pn_min_pipette.value = str(
            defaults.get("min_pipette_volume_ul", "1.0")
        )
        self.pn_csv_text.value = ""
        self.switch_view("plannew")

    def create_plan_form(self, _event=None) -> None:
        payload = {}
        for key, field in (
            ("name", self.pn_name),
            ("planned_at", self.pn_date),
            ("cell_line", self.pn_cell_line),
            ("operator", self.pn_operator),
            ("note", self.pn_note),
            ("measured_density", self.pn_measured),
            ("measured_at", self.pn_measured_at),
            ("stock_volume_ml", self.pn_stock),
            ("pei_stock_mg_per_ml", self.pn_pei_stock),
            ("pei_dna_mass_ratio", self.pn_pei_ratio),
            ("complex_volume_mode", self.pn_mode.value or "final"),
            ("dna_diluent_share_percent", self.pn_diluent),
            ("overage_percent", self.pn_overage),
            ("min_pipette_volume_ul", self.pn_min_pipette),
        ):
            value = (
                field.value
                if isinstance(field, ft.TextField)
                else field
            )
            value = str(value or "").strip()
            if value:
                payload[key] = value
        payload["csv_text"] = self.pn_csv_text.value or ""
        try:
            data = self.api.create_transfection_plan(payload)
        except ApiError as exc:
            self.set_status(f"创建转染方案失败：{exc}", error=True)
            return
        plan_id = int(data.get("plan_id") or 0)
        self.set_status(f'{t("方案 #")}{plan_id} {t("已创建")}')
        self.show_plan_detail(plan_id)

    # ---------------- 转染方案详情 / 计数 / 密度 ----------------

    def show_plan_detail(self, plan_id: int) -> None:
        try:
            plan = self.api.get_transfection_plan(plan_id).get("plan") or {}
            density = self.api.get_plan_density(plan_id)
        except ApiError as exc:
            self.set_status(f"读取转染方案失败：{exc}", error=True)
            return
        self.current_plan_id = int(plan_id)
        self.plan_detail_data = {"plan": plan, "density": density}
        self._render_plan_detail(plan, density)
        self.switch_view("plandetail")

    @staticmethod
    def _plan_warning_text(warning: str) -> str:
        if get_language() != "en":
            return warning
        text = str(warning or "")
        if text.startswith("尚未录入计数结果，所有条件按目标密度暂算"):
            return "No count entered; all conditions are provisional at target density"
        match = re.match(
            r"细胞悬液需求 ([\d.]+) mL 超过可用量 ([\d.]+) mL（缺 ([\d.]+) mL）",
            text,
        )
        if match:
            need, available, short = match.groups()
            return (
                f"Cell stock demand {need} mL exceeds available {available} mL "
                f"(short {short} mL)"
            )
        if text.startswith("条件 "):
            return "Condition " + text[len("条件 "):]
        return text

    @staticmethod
    def _density_group_text(group: dict) -> str:
        if get_language() != "en":
            return str(group.get("description") or "")
        action = group.get("action")
        target = float(group.get("target_density") or 0)
        current = group.get("current_density")
        tolerance = float(group.get("tolerance") or 0)
        working = float(group.get("working_volume_ml") or 0)
        if action == "ready":
            return (
                f"Current {float(current or 0):g} vs target {target:g} "
                f"within ±{tolerance:g}; no action needed."
            )
        if action == "awaiting_recount":
            return "Action confirmed; awaiting recount."
        if action == "count_missing" or current is None:
            return "No count entered yet."
        if action == "dilute":
            return (
                f"Take stock {float(group.get('stock_volume_ml') or 0):g} mL, "
                f"add medium {float(group.get('medium_volume_ml') or 0):g} mL "
                f"to reach target {target:g} (working volume {working:g} mL)."
            )
        if action == "concentrate":
            return (
                f"Take stock {float(group.get('stock_volume_ml') or 0):g} mL, "
                f"centrifuge, remove supernatant "
                f"{float(group.get('supernatant_removed_ml') or 0):g} mL, "
                f"resuspend in {float(group.get('medium_volume_ml') or 0):g} mL "
                f"medium to reach target {target:g} (working volume {working:g} mL)."
            )
        return "-"

    def _render_plan_detail(self, plan: dict, density: dict) -> None:
        plan_id = int(plan["plan_id"])
        project = plan.get("project") or {}
        group = plan.get("group") or {}
        recorded = bool(plan.get("run_id"))
        totals = plan.get("totals") or {}
        groups = density.get("groups") or []
        logs = density.get("logs") or []
        actions = [
            make_button(t("返回方案列表"), on_click=lambda e: self.switch_view("plans")),
        ]
        if plan.get("project_id"):
            actions.append(
                make_button(
                    t("查看项目"),
                    on_click=lambda e, pid=int(plan["project_id"]): self.open_project_detail(pid),
                )
            )
        actions.extend(
            [
                make_button(
                    t("A4 操作表（Flet 打印）"),
                    on_click=lambda e, pid=plan_id: self.open_plan_sheet(pid),
                ),
                make_button(
                    t("过程追踪"),
                    on_click=lambda e, pid=plan_id: self.show_process(pid),
                ),
                make_button(
                    t("导出 CSV"),
                    on_click=lambda e: self._open_url(
                        self.api.transfection_plan_export_url(plan_id, "csv")
                    ),
                ),
                make_button(
                    t("导出 XLSX"),
                    on_click=lambda e: self._open_url(
                        self.api.transfection_plan_export_url(plan_id, "xlsx")
                    ),
                ),
            ]
        )
        controls = [
            ft.Text(
                f'{t("方案 #")}{plan_id} · {plan.get("name")}',
                size=18,
                weight="bold",
            ),
            ft.Row(actions, spacing=6, wrap=True),
            ft.Text(
                f'{plan.get("planned_at")} · {plan.get("cell_line")} · '
                f'{t("已保存为转染记录") if recorded else t("待执行")} · '
                f'{t("项目 ")}{project.get("name") or "-"} · '
                f'{t("第")}{int(group.get("group_no") or 0)}{t("组")}',
                size=12,
            ),
            ft.Text(
                f'{t("条件 ")}{len(plan.get("conditions") or [])} · '
                f'{t("错误 ")}{int(totals.get("error_count") or 0)} · '
                f'{t("悬液缺口 ")}'
                f'{float(totals.get("stock_volume_shortfall_ml") or 0):g} mL',
                size=12,
            ),
        ]
        for warning in plan.get("warnings") or []:
            controls.append(
                ft.Text(
                    f"⚠ {self._plan_warning_text(warning)}",
                    color=COLORS.RED,
                    size=12,
                )
            )
        if not recorded:
            self.pd_measured_field = ft.TextField(
                label=t("实测密度 ×10⁶ cells/mL"),
                value=(
                    ""
                    if plan.get("measured_density") is None
                    else f'{float(plan.get("measured_density")):g}'
                ),
                width=220,
            )
            self.pd_measured_at = ft.TextField(
                label=t("计数日期"), value=str(plan.get("measured_at") or ""), width=150
            )
            self.pd_stock_volume = ft.TextField(
                label=t("可用细胞悬液 mL"),
                value=(
                    ""
                    if plan.get("stock_volume_ml") is None
                    else f'{float(plan.get("stock_volume_ml")):g}'
                ),
                width=170,
            )
            self.pd_note = ft.TextField(
                label=t("备注"), value=str(plan.get("note") or ""), width=360
            )
            self.pd_save_count_button = make_button(
                t("保存计数并重算"), on_click=self.save_plan_count
            )
            controls.append(
                ft.Column(
                    [
                        ft.Text(t("计数结果"), weight="bold"),
                        ft.Row(
                            [
                                self.pd_measured_field,
                                self.pd_measured_at,
                                self.pd_stock_volume,
                            ],
                            spacing=6,
                            wrap=True,
                        ),
                        ft.Row(
                            [self.pd_note, self.pd_save_count_button],
                            spacing=6,
                            wrap=True,
                        ),
                    ],
                    spacing=4,
                )
            )
            batch_options = [
                ft.dropdown.Option(key="", text=t("（选择来源批次）"))
            ] + [
                ft.dropdown.Option(
                    key=batch_id,
                    text=f'{batch_id} · {batch.get("cell_line")} · P{batch.get("passage")}',
                )
                for batch_id, batch in getattr(self, "batches_by_id", {}).items()
            ]
            self.pd_run_batch_dd = ft.Dropdown(
                label=t("来源批次"), width=360, options=batch_options, value=""
            )
            self.pd_run_date = ft.TextField(
                label=t("转染日期"),
                value=str(plan.get("planned_at") or ""),
                width=140,
            )
            self.pd_run_operator = ft.TextField(
                label=t("操作人"), value=str(plan.get("operator") or ""), width=140
            )
            self.pd_run_note = ft.TextField(
                label=t("记录备注"), value=str(plan.get("note") or ""), width=320
            )
            controls.append(
                ft.Column(
                    [
                        ft.Text(t("保存为转染记录"), weight="bold"),
                        ft.Row(
                            [self.pd_run_batch_dd, self.pd_run_date],
                            spacing=6,
                            wrap=True,
                        ),
                        ft.Row(
                            [
                                self.pd_run_operator,
                                self.pd_run_note,
                                make_button(
                                    t("保存为转染记录"),
                                    on_click=self.save_plan_as_run,
                                ),
                            ],
                            spacing=6,
                            wrap=True,
                        ),
                    ],
                    spacing=4,
                )
            )
        controls.append(ft.Divider(height=8))
        controls.append(ft.Text(t("转染前密度调整"), weight="bold"))
        if plan.get("measured_density") is None:
            controls.append(
                ft.Text(t("录入计数后，按目标密度显示稀释/浓缩、确认与复测。"), size=12)
            )
        self.pd_recount_fields = {}
        if groups:
            if any(
                group.get("status") in ("NEEDS_ACTION", "AWAITING_RECOUNT")
                for group in groups
            ):
                controls.append(
                    ft.Text(
                        t("当前有目标密度需要操作或等待复测；请在下方确认/填写。"),
                        color=COLORS.RED,
                        size=12,
                    )
                )
            for group in groups:
                target = float(group["target_density"])
                action = group.get("action")
                group_controls = [
                    ft.Text(
                        f'{t("目标 ")}{target:g} ×10⁶ cells/mL · '
                        f'{t("当前 ")}'
                        f'{float(group.get("current_density") or 0):g} · '
                        f'{t(" · 容差 ±")}'
                        f'{float(group.get("tolerance") or 0):g} · '
                        f'{group.get("status")}',
                        size=12,
                    ),
                    ft.Text(self._density_group_text(group), size=12),
                ]
                if action in ("dilute", "concentrate"):
                    group_controls.append(
                        make_button(
                            t("确认已执行并记录"),
                            on_click=lambda e, value=target: self.confirm_plan_density_action(
                                value
                            ),
                        )
                    )
                elif group.get("status") == "AWAITING_RECOUNT":
                    result_field = ft.TextField(
                        label=t("复测密度"), width=160, key=f"pd_recount_{target:g}"
                    )
                    self.pd_recount_fields[target] = result_field
                    group_controls.append(
                        ft.Row(
                            [
                                result_field,
                                make_button(
                                    t("保存复测结果"),
                                    on_click=lambda e, value=target, field=result_field: self.recount_plan_density_action(
                                        value, field
                                    ),
                                ),
                            ],
                            spacing=6,
                            wrap=True,
                        )
                    )
                controls.append(
                    ft.Column(group_controls, spacing=3)
                )
                controls.append(ft.Divider(height=3))
        controls.append(ft.Divider(height=8))
        controls.append(ft.Text(t("条件与配方"), weight="bold"))
        for condition in plan.get("conditions") or []:
            calc = condition.get("calculation") or {}
            plasmid_names = " + ".join(
                str(item.get("name") or "")
                for item in condition.get("plasmids") or []
            )
            line = (
                f'{condition.get("condition_label") or condition.get("condition_id")} · '
                f'{t("批次 ")}{condition.get("batch_id") or "-"} · '
                f'{t("目标 ")}{float(condition.get("target_density") or 0):g} · '
                f'{calc.get("adjustment") or "-"} · '
                f'DNA {float(calc.get("dna_ug_per_well_total") or 0):g} µg · '
                f'PEI {float(calc.get("pei_ug_per_well") or 0):g} µg · '
                f'{t("终体积 ")}'
                f'{float(calc.get("final_volume_ul_per_well") or 0):g} µL'
            )
            controls.append(ft.Text(line, size=12, selectable=True))
            if plasmid_names:
                controls.append(ft.Text(f'  {t("质粒：")}{plasmid_names}', size=11))
            if calc.get("error"):
                controls.append(
                    ft.Text(
                        f'  {t("错误：")}{calc.get("error")}',
                        color=COLORS.RED,
                        size=11,
                    )
                )
        controls.append(ft.Divider(height=8))
        controls.append(
            ft.Text(
                f'{t("密度调整日志（")}{len(logs)}{t(" 条）")}',
                weight="bold",
            )
        )
        for log in logs[-20:]:
            controls.append(
                ft.Text(
                    f'{log.get("created_at")}{t(" · 目标 ")}'
                    f'{float(log.get("target_density") or 0):g} · '
                    f'{log.get("action")}{t(" · 原 ")}'
                    f'{log.get("from_density")}{t(" · 复测 ")}'
                    f'{log.get("result_density") or "-"}',
                    size=11,
                )
            )
        if not recorded:
            self.pd_csv_field = ft.TextField(
                label=t("重新导入条件 CSV（替换现有条件）"),
                multiline=True,
                min_lines=3,
                max_lines=6,
                width=720,
            )
            controls.append(
                ft.Column(
                    [
                        ft.Text(t("替换条件（高级）"), weight="bold"),
                        self.pd_csv_field,
                        ft.Row(
                            [
                                make_button(
                                    t("替换条件并重算"),
                                    on_click=self.reimport_plan_conditions,
                                ),
                                make_button(
                                    t("选择条件 CSV 文件"),
                                    on_click=lambda e: self.pick_csv_file("plan_csv"),
                                ),
                            ]
                        ),
                    ],
                    spacing=4,
                )
            )
        self.plan_detail_view.controls = controls
        self.page.update()

    def open_plan_sheet(self, plan_id: int) -> None:
        if render_transfection_sheet is None:
            self.set_status("当前客户端缺少 A4 渲染器", error=True)
            return
        try:
            data = self.api.get_transfection_plan(plan_id)
        except ApiError as exc:
            self.set_status(f"读取方案失败：{exc}", error=True)
            return
        plan = data.get("plan") or {}
        if not plan:
            self.set_status("方案不存在", error=True)
            return
        html = render_transfection_sheet(plan)
        html = html.replace(
            f'href="/transfection/plans/{int(plan_id)}"',
            'href="javascript:window.close()"',
        )
        url = "data:text/html;charset=utf-8," + urllib.parse.quote(html)
        self._open_url(url)

    def save_plan_count(self, _event=None) -> None:
        plan_id = getattr(self, "current_plan_id", None)
        if not plan_id:
            return
        payload = {}
        for key, field in (
            ("measured_density", self.pd_measured_field),
            ("measured_at", self.pd_measured_at),
            ("stock_volume_ml", self.pd_stock_volume),
            ("note", self.pd_note),
        ):
            value = str(field.value or "").strip()
            if value:
                payload[key] = value
        if not payload:
            self.set_status("没有可保存的计数内容", error=True)
            return
        try:
            self.api.update_transfection_plan(int(plan_id), payload)
        except ApiError as exc:
            self.set_status(f"保存计数失败：{exc}", error=True)
            return
        self.set_status("已保存计数并重算")
        self.show_plan_detail(int(plan_id))

    def confirm_plan_density_action(self, target: float) -> None:
        plan_id = getattr(self, "current_plan_id", None)
        if not plan_id:
            return
        try:
            self.api.confirm_plan_density(int(plan_id), float(target))
        except ApiError as exc:
            self.set_status(f"确认密度操作失败：{exc}", error=True)
            return
        self.set_status("已确认密度操作，请复测")
        self.show_plan_detail(int(plan_id))

    def recount_plan_density_action(self, target: float, field) -> None:
        plan_id = getattr(self, "current_plan_id", None)
        if not plan_id:
            return
        try:
            result = float(str(field.value or "").strip())
        except ValueError:
            self.set_status("复测密度必须是数字", error=True)
            return
        try:
            self.api.recount_plan_density(int(plan_id), float(target), result)
        except ApiError as exc:
            self.set_status(f"保存复测失败：{exc}", error=True)
            return
        self.set_status("复测密度已保存")
        self.show_plan_detail(int(plan_id))

    def save_plan_as_run(self, _event=None) -> None:
        plan_id = getattr(self, "current_plan_id", None)
        if not plan_id:
            return
        batch_id = str(getattr(self, "pd_run_batch_dd", None).value or "").strip()
        if not batch_id:
            self.set_status("请选择来源批次", error=True)
            return
        payload = {
            "batch_id": batch_id,
            "date": self.pd_run_date.value or "",
            "operator": self.pd_run_operator.value or "",
            "note": self.pd_run_note.value or "",
        }
        try:
            data = self.api.commit_transfection_plan(int(plan_id), payload)
        except ApiError as exc:
            self.set_status(f"保存为转染记录失败：{exc}", error=True)
            return
        self.set_status(
            f'已保存为转染记录 #{data.get("run_id") or data.get("action_id") or "-"}'
        )
        self.show_plan_detail(int(plan_id))

    def reimport_plan_conditions(self, _event=None) -> None:
        plan_id = getattr(self, "current_plan_id", None)
        if not plan_id:
            return
        csv_text = str(getattr(self, "pd_csv_field", None).value or "").strip()
        if not csv_text:
            self.set_status("请粘贴长表 CSV", error=True)
            return
        try:
            self.api.update_transfection_plan(
                int(plan_id), {"csv_text": csv_text}
            )
        except ApiError as exc:
            self.set_status(f"重新导入条件失败：{exc}", error=True)
            return
        self.set_status("已替换条件并重算")
        self.show_plan_detail(int(plan_id))

    # ---------------- 转染过程追踪 ----------------

    PROCESS_FIELD_LABELS = {
        "d1_density": "D1 密度",
        "d1_viability": "D1 活率 %",
        "d1_diameter": "D1 直径 µm",
        "d1_at": "D1 时间",
        "d35_density": "D3-5 密度",
        "d35_viability": "D3-5 活率 %",
        "d35_diameter": "D3-5 直径 µm",
        "d35_at": "D3-5 时间",
        "harvest_density": "收获密度",
        "harvest_viability": "收获活率 %",
        "harvest_diameter": "收获直径 µm",
        "harvest_at": "收获时间",
        "titer_mg_per_l": "表达量 mg/L",
        "purity_percent": "纯度 %",
        "feed_volume_ml": "补料体积 mL",
        "note": "备注",
    }

    def show_process(self, plan_id: int, selected=None) -> None:
        try:
            data = self.api.get_plan_process(plan_id)
        except ApiError as exc:
            self.set_status(f"读取过程追踪失败：{exc}", error=True)
            return
        self.process_plan_id = int(plan_id)
        self.process_data = data
        conditions = data.get("plan", {}).get("conditions") or []
        condition_ids = [
            str(item.get("condition_id") or "") for item in conditions
        ]
        selected = str(selected or "")
        if selected not in condition_ids:
            selected = condition_ids[0] if condition_ids else ""
        self.process_selected = selected
        self._render_process_view(data, selected)
        self.switch_view("process")

    def on_process_condition_change(self, _event=None) -> None:
        selected = str(self.pr_condition_dd.value or "")
        self.process_selected = selected
        self._render_process_view(self.process_data, selected)
        self.page.update()

    def _render_process_view(self, data: dict, selected: str) -> None:
        plan = data.get("plan") or {}
        plan_id = int(plan.get("plan_id") or self.process_plan_id)
        conditions = plan.get("conditions") or []
        rows_by_condition = {
            str(row.get("condition_id") or ""): row
            for row in data.get("process_rows") or []
        }
        condition = next(
            (
                item
                for item in conditions
                if str(item.get("condition_id") or "") == selected
            ),
            None,
        )
        row = rows_by_condition.get(selected, {})
        controls = [
            ft.Text(
                f'{t("转染过程追踪 · 方案 #")}{plan_id}',
                size=18,
                weight="bold",
            ),
            ft.Row(
                [
                    make_button(
                        t("返回方案"),
                        on_click=lambda e: self.show_plan_detail(plan_id),
                    )
                ],
                spacing=6,
            ),
            ft.Text(
                f'{plan.get("name")} · {plan.get("cell_line")} · '
                f'{len(conditions)}{t(" 条件 · ")}'
                f'{int(data.get("measurement_count") or 0)}'
                f'{t(" 条多次测量")}',
                size=12,
            ),
        ]
        if not conditions:
            controls.append(ft.Text(t("方案没有条件"), size=12))
            self.process_view.controls = controls
            return
        self.pr_condition_dd = ft.Dropdown(
            label=t("选择条件"),
            width=560,
            value=selected,
            options=[
                ft.dropdown.Option(
                    key=str(item.get("condition_id") or ""),
                    text=(
                        f'{item.get("label") or item.get("condition_id")} · '
                        f'{item.get("condition_id")} · '
                        f'{t("批次 ")}{item.get("batch_id") or "-"}'
                    ),
                )
                for item in conditions
            ],
        )
        bind_change(self.pr_condition_dd, self.on_process_condition_change)
        controls.append(self.pr_condition_dd)
        if condition is None:
            self.process_view.controls = controls
            return
        self.pr_fields = {}
        group_defs = [
            ("D1", ("d1_density", "d1_viability", "d1_diameter", "d1_at")),
            (
                "D3-5",
                ("d35_density", "d35_viability", "d35_diameter", "d35_at"),
            ),
            (
                "收获",
                (
                    "harvest_density",
                    "harvest_viability",
                    "harvest_diameter",
                    "harvest_at",
                ),
            ),
            (
                "汇总",
                ("titer_mg_per_l", "purity_percent", "feed_volume_ml", "note"),
            ),
        ]
        for title, fields in group_defs:
            field_controls = []
            for field in fields:
                field_control = ft.TextField(
                    label=t(self.PROCESS_FIELD_LABELS.get(field, field)),
                    value=(
                        ""
                        if row.get(field) is None
                        else str(row.get(field))
                    ),
                    width=150 if field != "note" else 360,
                )
                self.pr_fields[field] = field_control
                field_controls.append(field_control)
            controls.append(ft.Text(t(title), weight="bold"))
            controls.append(ft.Row(field_controls, spacing=6, wrap=True))
        controls.append(
            make_button(
                t("保存当前条件的过程读数"),
                on_click=self.save_process_condition,
            )
        )
        controls.append(ft.Divider(height=8))
        controls.append(ft.Text(t("多次测量"), weight="bold"))
        stages = data.get("stages") or ["D1", "D3-5", "HARVEST"]
        stage_labels = data.get("stage_labels") or {}
        self.pr_stage_dd = ft.Dropdown(
            label=t("阶段"),
            width=150,
            value="D1",
            options=[
                ft.dropdown.Option(
                    key=str(stage),
                    text=t(str(stage_labels.get(str(stage), stage))),
                )
                for stage in stages
            ],
        )
        self.pr_date = ft.TextField(
            label=t("测量日期"),
            value=datetime.date.today().isoformat(),
            width=140,
        )
        self.pr_density = ft.TextField(label=t("密度"), width=120)
        self.pr_viability = ft.TextField(label=t("活率 %"), width=120)
        self.pr_diameter = ft.TextField(label=t("直径 µm"), width=120)
        self.pr_sample_no = ft.TextField(label=t("样本次序号"), width=150)
        self.pr_operator = ft.TextField(label=t("操作人"), width=140)
        self.pr_note = ft.TextField(label=t("备注"), width=260)
        controls.append(
            ft.Row(
                [
                    self.pr_stage_dd,
                    self.pr_date,
                    self.pr_density,
                    self.pr_viability,
                    self.pr_diameter,
                    self.pr_sample_no,
                    self.pr_operator,
                ],
                spacing=6,
                wrap=True,
            )
        )
        controls.append(
            ft.Row(
                [
                    self.pr_note,
                    make_button(
                        t("添加一次测量"),
                        on_click=self.add_process_measurement,
                    ),
                ],
                spacing=6,
                wrap=True,
            )
        )
        measurements = data.get("measurements") or []
        if not measurements:
            controls.append(ft.Text(t("还没有多次测量"), size=12))
        else:
            for measurement in measurements:
                controls.append(
                    ft.Row(
                        [
                            ft.Text(
                                f'#{measurement.get("measurement_id")} · '
                                f'{measurement.get("condition_id")} · '
                                f'{t(str(stage_labels.get(str(measurement.get("stage")), measurement.get("stage"))))} · '
                                f'{measurement.get("measured_at")} · '
                                f'{t("密度 ")}{measurement.get("density")} · '
                                f'{t("活率 ")}{measurement.get("viability")} · '
                                f'{t("直径 ")}{measurement.get("diameter")}',
                                size=11,
                                selectable=True,
                            ),
                            make_button(
                                t("删除"),
                                on_click=lambda e, mid=int(
                                    measurement.get("measurement_id") or 0
                                ): self.delete_process_measurement(mid),
                            ),
                        ],
                        spacing=6,
                        wrap=True,
                    )
                )
        self.process_view.controls = controls

    def save_process_condition(self, _event=None) -> None:
        if not getattr(self, "process_selected", ""):
            return
        payload = {"condition_id": self.process_selected}
        for field, control in (self.pr_fields or {}).items():
            payload[field] = control.value or ""
        try:
            self.api.save_plan_process(self.process_plan_id, payload)
        except ApiError as exc:
            self.set_status(f"保存过程读数失败：{exc}", error=True)
            return
        self.set_status("过程读数已保存")
        self.show_process(self.process_plan_id, self.process_selected)

    def add_process_measurement(self, _event=None) -> None:
        if not getattr(self, "process_selected", ""):
            return
        payload = {
            "condition_id": self.process_selected,
            "stage": self.pr_stage_dd.value or "D1",
            "measured_at": self.pr_date.value or "",
            "density": self.pr_density.value or "",
            "viability": self.pr_viability.value or "",
            "diameter": self.pr_diameter.value or "",
            "sample_no": self.pr_sample_no.value or "",
            "note": self.pr_note.value or "",
            "operator": self.pr_operator.value or "",
        }
        try:
            self.api.add_plan_measurement(self.process_plan_id, payload)
        except ApiError as exc:
            self.set_status(f"添加测量失败：{exc}", error=True)
            return
        self.set_status("测量已保存")
        self.show_process(self.process_plan_id, self.process_selected)

    def delete_process_measurement(self, measurement_id: int) -> None:
        if not measurement_id:
            return
        try:
            self.api.delete_plan_measurement(self.process_plan_id, measurement_id)
        except ApiError as exc:
            self.set_status(f"删除测量失败：{exc}", error=True)
            return
        self.set_status("测量已删除")
        self.show_process(self.process_plan_id, self.process_selected)

    # ---------------- CSV 文件选择 ----------------

    def _ensure_csv_picker(self) -> None:
        if getattr(self, "csv_file_picker", None) is not None:
            return
        picker = ft.FilePicker()
        services = getattr(self.page, "services", None)
        if services is not None:
            services.append(picker)
        else:
            overlay = getattr(self.page, "overlay", None)
            if overlay is not None:
                overlay.append(picker)
        self.csv_file_picker = picker
        self.page.update()

    def pick_csv_file(self, target: str) -> None:
        self._ensure_csv_picker()
        runner = getattr(self.page, "run_task", None)
        if not callable(runner):
            self.set_status("当前 Flet 版本不支持文件选择，请直接粘贴 CSV", error=True)
            return
        picker = self.csv_file_picker

        async def _pick() -> None:
            try:
                files = await picker.pick_files(
                    dialog_title=t("选择 CSV 文件"),
                    file_type=ft.FilePickerFileType.CUSTOM,
                    allowed_extensions=["csv", "txt"],
                    with_data=True,
                )
            except Exception as exc:  # noqa: BLE001
                self.set_status(f"文件选择失败：{exc}", error=True)
                return
            if not files:
                return
            file = files[0]
            data = getattr(file, "bytes", None)
            if data is None:
                path = getattr(file, "path", None)
                if path:
                    try:
                        with open(path, "rb") as handle:
                            data = handle.read()
                    except OSError as exc:
                        self.set_status(f"读取文件失败：{exc}", error=True)
                        return
            if not data:
                self.set_status("CSV 文件为空", error=True)
                return
            try:
                text = bytes(data).decode("utf-8-sig")
            except (TypeError, UnicodeDecodeError) as exc:
                self.set_status(f"CSV 不是 UTF-8 文本：{exc}", error=True)
                return
            self._apply_csv_file(target, text)

        runner(_pick)

    def _apply_csv_file(self, target: str, text: str) -> None:
        if target == "project_design":
            self.pf_design_csv.value = text
            self.set_status("已载入设计 CSV 文件")
        elif target == "plan_csv":
            self.pd_csv_field.value = text
            self.set_status("已载入条件 CSV 文件")
        elif target == "plan_new_csv":
            self.pn_csv_text.value = text
            self.set_status("已载入新方案条件 CSV 文件")
        else:
            return
        self.page.update()

    # ---------------- 视觉基础 ----------------

    def _apply_theme(self) -> None:
        """全局主题：统一字体、颜色、输入框和按钮，后续页面自动跟随。"""
        if not (
            os.path.exists(os.path.join(ASSETS_DIR, UI_FONT_FILE))
            and os.path.exists(os.path.join(ASSETS_DIR, UI_LATIN_FONT_FILE))
        ):
            return
        safe_set(
            self.page,
            "fonts",
            {
                UI_FONT_FAMILY: UI_FONT_FILE,
                UI_LATIN_FONT_FAMILY: UI_LATIN_FONT_FILE,
            },
        )
        safe_set(self.page, "theme_mode", ft.ThemeMode.LIGHT)

        style_names = (
            "body_large",
            "body_medium",
            "body_small",
            "display_large",
            "display_medium",
            "display_small",
            "headline_large",
            "headline_medium",
            "headline_small",
            "label_large",
            "label_medium",
            "label_small",
            "title_large",
            "title_medium",
            "title_small",
        )
        try:
            text_theme = ft.TextTheme(
                **{name: _base_text_style() for name in style_names}
            )
            self.page.theme = ft.Theme(
                use_material3=True,
                font_family=UI_FONT_FAMILY,
                visual_density=ft.VisualDensity.COMPACT,
                color_scheme=ft.ColorScheme(
                    primary=PRIMARY,
                    on_primary=PRIMARY_CONTRAST,
                    primary_container=PRIMARY_SOFT,
                    on_primary_container=PRIMARY_DARK,
                    surface=SURFACE,
                    on_surface=TEXT,
                    on_surface_variant=TEXT_SECONDARY,
                    outline=BORDER_STRONG,
                    outline_variant=BORDER,
                    error=ERROR,
                    on_error="#FFFFFF",
                ),
                scaffold_bgcolor=APP_BG,
                card_bgcolor=SURFACE,
                divider_color=BORDER,
                text_theme=text_theme,
                primary_text_theme=text_theme,
                input_decoration_theme=ft.InputDecorationTheme(
                    border=ft.OutlineInputBorder(
                        side=ft.BorderSide(1, BORDER),
                        border_radius=10,
                    ),
                    label_style=_base_text_style(color=TEXT_SECONDARY, size=14),
                    floating_label_style=_base_text_style(color=PRIMARY, size=14),
                    hint_style=_base_text_style(color=TEXT_MUTED, size=12),
                    helper_style=_base_text_style(color=TEXT_MUTED, size=11),
                    error_style=_base_text_style(color=ERROR, size=11),
                    content_padding=pad_hv(horizontal=12, vertical=10),
                    dense=True,
                ),
                button_theme=ft.ButtonTheme(
                    style=ft.ButtonStyle(
                        elevation=0,
                        shape=_rounded(10),
                        text_style=_base_text_style(),
                    )
                ),
                text_button_theme=ft.TextButtonTheme(
                    style=ft.ButtonStyle(
                        shape=_rounded(8),
                        text_style=_base_text_style(),
                    )
                ),
            )
        except Exception as exc:  # noqa: BLE001 - 主题 API 跨版本可能有差异
            print(f"[splitmate] 主题初始化失败，退回基础主题：{exc}", file=sys.stderr)
            try:
                self.page.theme = ft.Theme(font_family=UI_FONT_FAMILY)
            except Exception:  # noqa: BLE001
                pass

    def _section_card(self, step: str, title: str, subtitle: str, controls: list):
        """表单分区卡片。step 只是视觉编号，不参与业务逻辑。"""
        return ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Container(
                                content=ft.Text(
                                    step, size=11, weight="bold", color=PRIMARY
                                ),
                                width=30,
                                height=30,
                                alignment=ft.Alignment.CENTER,
                                bgcolor=PRIMARY_SOFT,
                                border_radius=9,
                            ),
                            ft.Column(
                                [
                                    ft.Text(title, size=15, weight="bold", color=TEXT),
                                    ft.Text(subtitle, size=12, color=TEXT_MUTED),
                                ],
                                spacing=1,
                                expand=True,
                            ),
                        ],
                        spacing=12,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Divider(height=1, color=BORDER),
                    *controls,
                ],
                spacing=14,
            ),
            padding=20,
            bgcolor=SURFACE,
            border=ft.Border.all(1, BORDER),
            border_radius=16,
        )

    def _panel_title(self, icon, label: str):
        return ft.Row(
            [
                ft.Container(
                    content=ft.Icon(icon, size=16, color=PRIMARY),
                    width=30,
                    height=30,
                    alignment=ft.Alignment.CENTER,
                    bgcolor=PRIMARY_SOFT,
                    border_radius=9,
                ),
                ft.Text(label, size=15, weight="bold", color=TEXT),
            ],
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def _panel_card(self, icon, title: str, controls: list):
        return ft.Container(
            content=ft.Column(
                [
                    self._panel_title(icon, title),
                    ft.Divider(height=1, color=BORDER),
                    *controls,
                ],
                spacing=14,
            ),
            padding=20,
            bgcolor=SURFACE,
            border=ft.Border.all(1, BORDER),
            border_radius=16,
        )

    def _empty_state(self, icon, title: str, hint: str):
        return ft.Container(
            content=ft.Column(
                [
                    ft.Icon(icon, size=28, color="#98A2B3"),
                    ft.Text(title, size=13, weight="bold", color=TEXT_SECONDARY),
                    ft.Text(
                        hint,
                        size=12,
                        color=TEXT_MUTED,
                        text_align=ft.TextAlign.CENTER,
                    ),
                ],
                spacing=6,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            alignment=ft.Alignment.CENTER,
            padding=ft.Padding.symmetric(horizontal=18, vertical=26),
            bgcolor=SURFACE_MUTED,
            border=ft.Border.all(1, "#EEF0F3"),
            border_radius=12,
        )

    def _build_layout(self) -> None:
        self._apply_theme()

        safe_set(self.page, "title", "SplitMate")
        safe_set(self.page, "padding", 0)
        safe_set(self.page, "scroll", ft.ScrollMode.AUTO)
        safe_set(self.page, "bgcolor", APP_BG)

        # 两套导航共用同一份状态：宽屏用左侧栏，窄屏（手机）把它折成内容上方的一行按钮。
        # 一个 Flet 控件只能挂在一个父控件里，所以这里建两份、状态同步（见 switch_view）。
        self.nav_buttons: dict = {}
        self.nav_mobile_buttons: dict = {}
        nav_column = ft.Column(spacing=2)
        mobile_nav_row = ft.Row(
            [], spacing=4, wrap=True, margin=ft.Margin.symmetric(horizontal=16, vertical=8)
        )
        for key, label, icon in (
            ("cellops", "细胞操作", ft.Icons.BIOTECH_OUTLINED),
            ("tree", "批次谱系", ft.Icons.ACCOUNT_TREE_OUTLINED),
            ("counts", "计数", ft.Icons.CALCULATE_OUTLINED),
            ("projects", "项目", ft.Icons.FOLDER_OPEN_OUTLINED),
            ("plans", "方案", ft.Icons.DESCRIPTION_OUTLINED),
        ):
            if key == "cellops":
                handler = lambda e: self.switch_view(self.current_subview or "passage")
            else:
                handler = lambda e, k=key: self.switch_view(k)
            button = make_nav_button(t(label), icon, on_click=handler)
            self.nav_buttons[key] = button
            nav_column.controls.append(button)

            mirror = make_nav_button(t(label), icon, on_click=handler)
            self.nav_mobile_buttons[key] = mirror
            mobile_nav_row.controls.append(mirror)

        self.current_subview = "passage"
        self.subview_buttons: dict = {}
        for key, label in (
            ("passage", "普通传代"),
            ("growth", "生长实验"),
            ("density", "密度规划"),
            ("transfection", "转染用量"),
        ):
            self.subview_buttons[key] = make_tab_button(
                t(label), on_click=(lambda e, k=key: self.switch_view(k))
            )
        self.subviews = {
            "passage": ft.Column(self._passage_controls(), spacing=8),
            "growth": ft.Column(self._growth_controls(), spacing=8),
            "density": ft.Column(self._density_controls(), spacing=8),
            "transfection": ft.Column(self._transfection_controls(), spacing=8),
        }
        self.cellops_content = ft.Container(content=self.subviews["passage"])
        self.cellops_tabs = ft.Row(
            list(self.subview_buttons.values()), spacing=4, wrap=True
        )
        self.cellops_tabs_host = ft.Container(
            content=self.cellops_tabs,
            padding=4,
            bgcolor="#EDF1F5",
            border_radius=12,
        )
        self.plan_detail_view = ft.Column([], spacing=8)
        self.plan_new_view = ft.Column(self._plan_new_controls(), spacing=8)
        self.process_view = ft.Column([], spacing=8)

        self.views = {
            "cellops": ft.Column(
                [self.cellops_tabs_host, self.cellops_content], spacing=16
            ),
            "tree": ft.Column(self._tree_controls(), spacing=12),
            "counts": ft.Column(self._count_controls(), spacing=12),
            "projects": ft.Column(self._project_controls(), spacing=12),
            "plans": ft.Column(self._plan_list_controls(), spacing=12),
            "plandetail": self.plan_detail_view,
            "plannew": self.plan_new_view,
            "process": self.process_view,
            "settings": ft.Column(self._settings_controls(), spacing=12),
            "review": ft.Column(self._review_controls(), spacing=12),
        }
        self.content = ft.Container(
            content=self.views["cellops"],
            expand=True,
            padding=ft.Padding.symmetric(horizontal=24, vertical=24),
        )
        self.current_view = "passage"
        self.nav_buttons["cellops"].disabled = True
        self.nav_mobile_buttons["cellops"].disabled = True
        self.subview_buttons["passage"].disabled = True

        self.nav_box = ft.Container(
            content=ft.Column(
                [
                    ft.Text(t("工作台"), size=11, weight="bold", color=TEXT_MUTED),
                    ft.Container(height=6),
                    nav_column,
                ],
                spacing=2,
            ),
            width=WIDE_NAV_WIDTH - 20,
            bgcolor=SURFACE,
            margin=ft.Margin.only(left=10, right=10, top=16, bottom=16),
            padding=ft.Padding.symmetric(horizontal=12, vertical=18),
            border=ft.Border.all(1, BORDER),
            border_radius=16,
        )
        # 窄屏时显示的一行导航（默认隐藏，_apply_layout 按宽度切换）
        self.nav_mobile = mobile_nav_row
        self.nav_mobile.visible = False

        language_button = make_ghost_button(
            "EN" if i18n.get_language() == "zh" else "中文",
            on_click=self.toggle_language,
        )
        self.topbar = ft.Container(
            content=ft.Row(
                [
                    ft.Row(
                        [
                            ft.Container(
                                content=ft.Icon(
                                    ft.Icons.SCIENCE_OUTLINED, size=18, color=PRIMARY
                                ),
                                width=34,
                                height=34,
                                alignment=ft.Alignment.CENTER,
                                bgcolor=PRIMARY_SOFT,
                                border_radius=10,
                            ),
                            ft.Column(
                                [
                                    ft.Text(
                                        "SplitMate",
                                        size=18,
                                        weight="bold",
                                        color=TEXT,
                                    ),
                                    ft.Text(
                                        t("细胞培养工作台"),
                                        size=10,
                                        color=TEXT_MUTED,
                                    ),
                                ],
                                spacing=0,
                            ),
                        ],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Container(
                        content=self.status_text,
                        expand=True,
                        alignment=ft.Alignment.CENTER_LEFT,
                    ),
                    self.conn_pill,
                    language_button,
                    ft.IconButton(
                        icon=ft.Icons.FACT_CHECK_OUTLINED,
                        tooltip=t("数据复核"),
                        icon_color=TEXT_SECONDARY,
                        on_click=self.open_review,
                    ),
                    ft.IconButton(
                        icon=ft.Icons.SETTINGS_OUTLINED,
                        tooltip=t("高级设置"),
                        icon_color=TEXT_SECONDARY,
                        on_click=self.open_settings,
                    ),
                ],
                spacing=6,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=ft.Padding.symmetric(horizontal=20, vertical=12),
            bgcolor=SURFACE,
        )

        self.page.add(
            self.topbar,
            ft.Divider(height=1, thickness=1, color=BORDER),
            self.conn_banner,
            self.nav_mobile,
            ft.Row(
                [self.nav_box, self.content],
                expand=True,
                spacing=0,
                vertical_alignment=ft.CrossAxisAlignment.START,
            ),
        )

        # 记住控件设计时的宽度，窄屏按可用宽度收缩，宽屏再还原
        self.is_narrow: bool | None = None
        self.is_workbench_narrow: bool | None = None
        self._last_layout_width = 0.0
        self._collect_width_prefs()
        self._last_viewport_height = 0.0
        safe_set(self.page, "on_resize", self._on_page_resize)
        self._apply_layout(
            getattr(self.page, "width", None), getattr(self.page, "height", None)
        )

    # ---------------- 响应式布局 ----------------

    def _collect_width_prefs(self) -> None:
        """收集控件自带的固定宽度。

        手机屏只有 300~400 逻辑像素，而「计数结果」输入框设计了 520 px，
        不收缩就会整块溢出、看不清内容。这里把宽度记下来，窄屏统一取 min。
        """

        self._width_prefs: dict = {}

        def visit(control) -> None:
            if control is None:
                return
            width = getattr(control, "width", None)
            if isinstance(width, (int, float)) and width > 0:
                self._width_prefs[id(control)] = (control, float(width))
            for attr in ("controls", "content"):
                child = getattr(control, attr, None)
                if isinstance(child, (list, tuple)):
                    for item in child:
                        visit(item)
                elif child is not None:
                    visit(child)

        for view in self.views.values():
            visit(view)
        for view in self.subviews.values():
            visit(view)
        # 传代工作台的内容在第一次 _apply_layout 之前还没有挂到 passage_workbench，
        # 这里单独收一遍，否则计数框的 520px 宽度不会被记录，手机上就缩不下来。
        for view in (
            getattr(self, "passage_form", None),
            getattr(self, "results_section", None),
        ):
            visit(view)
        visit(self.nav_box)

    def _on_page_resize(self, event) -> None:
        """浏览器窗口缩放 / 手机横竖屏切换时重排。"""
        width = getattr(event, "width", None) or getattr(self.page, "width", None)
        height = getattr(event, "height", None) or getattr(self.page, "height", None)
        try:
            self._apply_layout(width, height)
        except Exception as exc:  # noqa: BLE001 - 排版失败不应该把整个界面打断
            print(f"[layout] 重排失败：{exc}", file=sys.stderr)

    def _apply_layout(self, width=None, height=None) -> None:
        """按视口宽度切换布局。

        宽屏：左侧导航栏，内容区是「表单 + 结果/标签」并排的工作台。
        窄屏：导航折成顶部一行，表单和结果上下堆叠，输入框收缩到屏宽。
        """
        try:
            width = float(width if width is not None else getattr(self.page, "width", 0) or 0)
        except (TypeError, ValueError):
            width = 0.0
        if width <= 0:
            width = self._last_layout_width or 1200.0

        narrow = width < NARROW_BREAKPOINT
        workbench_narrow = width < WORKBENCH_BREAKPOINT
        nav_changed = narrow != self.is_narrow
        self.is_narrow = narrow
        self.is_workbench_narrow = workbench_narrow
        self._last_layout_width = width
        try:
            viewport_height = float(
                height if height is not None else getattr(self.page, "height", 0) or 0
            )
        except (TypeError, ValueError):
            viewport_height = 0.0
        if viewport_height > 0:
            self._last_viewport_height = viewport_height

        # 导航是悬浮卡片，随页面滚动一起移出视野，避免留下空白侧栏。
        self.nav_box.height = None

        # 侧栏可见时内容区要扣掉导航宽度；侧栏折成顶部导航时只扣页面边距。
        avail = max(
            240.0,
            width - PAGE_CHROME_WIDTH - (0 if narrow else WIDE_NAV_WIDTH),
        )

        if nav_changed:
            self.nav_box.visible = not narrow
            self.nav_mobile.visible = narrow
            self.topbar.padding = ft.Padding.symmetric(
                horizontal=12 if narrow else 20, vertical=12
            )
            self.topbar.content.spacing = 4 if narrow else 6
            active_top = (
                "cellops"
                if self.current_view in self.subviews
                else (self.current_view if self.current_view in self.nav_buttons else None)
            )
            for key in self.nav_buttons:
                disabled = key == active_top
                self.nav_buttons[key].disabled = disabled
                self.nav_mobile_buttons[key].disabled = disabled
            for key, button in self.subview_buttons.items():
                button.disabled = key == self.current_subview

        for control, preferred in self._width_prefs.values():
            control.width = min(preferred, avail) if narrow else preferred

        # 传代工作台：宽屏并排，窄屏堆叠。结果列宽固定，表单吃掉剩余空间。
        if workbench_narrow:
            self.passage_form.width = avail
            self.results_section.width = avail
            self.passage_workbench.controls = [self.passage_form, self.results_section]
        else:
            form_width = max(
                560.0,
                min(FORM_MAX_WIDTH, avail - RESULT_COLUMN_WIDTH - 24.0),
            )
            self.passage_form.width = form_width
            self.results_section.width = RESULT_COLUMN_WIDTH
            self.passage_workbench.controls = [
                ft.Row(
                    [self.passage_form, self.results_section],
                    spacing=24,
                    alignment=ft.MainAxisAlignment.START,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                )
            ]

        # 谱系页：宽屏左侧记录、右侧谱系图；提醒放在图右侧的空白区。
        if getattr(self, "tree_workbench", None) is not None:
            if workbench_narrow:
                inner = max(240.0, avail - 40.0)
                self.tree_left_column.width = avail
                self.tree_record_card.width = avail
                self.tree_graph_panel.width = avail
                self.tree_graph_container.width = inner
                self.tree_graph_container.height = 380
                self.tree_reminder_panel.width = inner
                self.tree_graph_body.controls = [
                    self.tree_graph_container,
                    self.tree_reminder_panel,
                ]
                self.tree_workbench.controls = [
                    self.tree_left_column,
                    self.tree_graph_panel,
                ]
            else:
                side_width = max(300.0, min(360.0, avail * 0.25))
                self.tree_left_column.width = side_width
                self.tree_record_card.width = side_width
                graph_panel_width = max(320.0, avail - side_width - 24.0)
                self.tree_graph_panel.width = graph_panel_width
                inner = max(280.0, graph_panel_width - 40.0)
                reminder_width = 300.0
                self.tree_reminder_panel.width = reminder_width
                self.tree_graph_container.width = max(
                    240.0, inner - reminder_width - 16.0
                )
                self.tree_graph_container.height = 520
                self.tree_graph_body.controls = [
                    ft.Row(
                        [self.tree_graph_container, self.tree_reminder_panel],
                        spacing=16,
                        alignment=ft.MainAxisAlignment.START,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                    )
                ]
                self.tree_workbench.controls = [
                    ft.Row(
                        [self.tree_left_column, self.tree_graph_panel],
                        spacing=24,
                        alignment=ft.MainAxisAlignment.START,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                    )
                ]

        self.result_panel.width = self.results_section.width
        self.label_panel.width = self.results_section.width
        self.label_image.width = min(340.0, self.results_section.width - 40.0)
        self.label_url_field.width = max(160.0, self.results_section.width - 40.0)
        self.result_column.height = None

        if workbench_narrow:
            # 手机/窄屏下卡片内边距是 20×2，输入框跟着卡片内宽走，避免横向溢出。
            form_inner = max(200.0, avail - 40.0)
            for field in (
                self.parent_dd,
                self.cell_line_field,
                self.passage_field,
                self.date_field,
                self.volume_field,
                self.counts_field,
                self.density_field,
                self.mix_field,
                self.additive_field,
                self.culture_type_field,
                self.operator_field,
                self.note_field,
            ):
                field.width = form_inner

        if narrow:
            self.plan_result_column.height = None
            self.tx_result_column.height = None
        else:
            self.plan_result_column.height = 220
            self.tx_result_column.height = 300

        if os.environ.get("SPLITEMATE_DEBUG_LAYOUT"):
            print(
                f"[layout] {time.strftime('%H:%M:%S')} w={width:.0f} "
                f"page.width={getattr(self.page, 'width', None)} "
                f"narrow={narrow} workbench_narrow={workbench_narrow}",
                flush=True,
            )
        self.page.update()

    def _passage_controls(self) -> list:
        """传代计算视图：左侧分区表单，右侧独立的结果与标签栏。"""
        self.single_bottle_row = ft.Row(
            [self.density_field, self.mix_field, self.additive_field, self.culture_type_field],
            wrap=True,
            spacing=12,
        )

        source_card = self._section_card(
            "01",
            t("批次与目标"),
            t("先选父批次，系统会自动带出细胞系与代次；首次传代可留空。"),
            [
                ft.Row([self.parent_dd], wrap=True),
                ft.Row(
                    [
                        self.cell_line_field,
                        self.passage_field,
                        self.date_field,
                        self.volume_field,
                    ],
                    wrap=True,
                    spacing=12,
                ),
            ],
        )
        count_card = self._section_card(
            "02",
            t("计数"),
            t("空格或逗号分隔，系统按 RD / CV 判定这次计数是否可用。"),
            [ft.Row([self.counts_field], wrap=True)],
        )
        bottle_card = self._section_card(
            "03",
            t("分装与培养"),
            t("默认按单瓶计算；需要一次分装多瓶时勾选下方选项。"),
            [
                ft.Row(
                    [self.multi_bottle_check, self.add_bottle_button],
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self.single_bottle_row,
                self.bottles_column,
            ],
        )
        record_card = self._section_card(
            "04",
            t("记录信息"),
            t("这些信息会写进批次记录；备注和操作人可留空。"),
            [
                ft.Row([self.operator_field, self.note_field], wrap=True, spacing=12),
                self.close_parent_check,
            ],
        )

        action_row = ft.Row(
            [
                self.record_button,
                make_tonal_button(
                    t("计算配方"),
                    on_click=self.do_calc,
                    icon=ft.Icons.CALCULATE_OUTLINED,
                ),
                make_ghost_button(t("预览批次号"), on_click=self.preview_batch_id),
                self.force_button,
            ],
            wrap=True,
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        self.passage_form = ft.Container(
            content=ft.Column(
                [
                    source_card,
                    count_card,
                    bottle_card,
                    record_card,
                    action_row,
                    self.action_status,
                ],
                spacing=16,
            ),
            width=FORM_MAX_WIDTH,
        )
        header = ft.Column(
            [
                ft.Text(t("传代计算"), size=26, weight="bold", color=TEXT),
                ft.Text(
                    t("选批次、填计数，计算配方并生成标签。结果会显示在右侧。"),
                    size=13,
                    color=TEXT_MUTED,
                ),
            ],
            spacing=4,
        )

        self._results_section()
        self.passage_workbench = ft.Column([], spacing=16)
        return [header, self.passage_workbench]

    def _results_section(self):
        """「结果 + 标签预览」右侧栏；宽屏同屏展示，窄屏堆到表单下方。"""
        self.result_empty = self._empty_state(
            ft.Icons.INSIGHTS_OUTLINED,
            t("等待计算结果"),
            t("填好左侧的批次和计数后，点击「计算配方」，这里会显示 QC 结论和传代配方。"),
        )
        self.result_panel = self._panel_card(
            ft.Icons.QUERY_STATS,
            t("结果"),
            [self.verdict_banner, self.result_empty, self.result_column],
        )

        self.label_empty = self._empty_state(
            ft.Icons.LABEL_OUTLINE,
            t("暂无标签"),
            t("生成标签并记录后，这里会显示 20 × 10 mm 标签预览和下载地址。"),
        )
        self.download_label_button = make_tonal_button(
            t("下载 / 打印标签"),
            on_click=self.download_label,
            icon=ft.Icons.PRINT_OUTLINED,
        )
        self.download_label_button.disabled = True
        self.label_url_field.visible = False
        self.label_panel = self._panel_card(
            ft.Icons.LABEL_OUTLINE,
            t("标签预览"),
            [
                self.label_empty,
                self.label_image,
                self.download_label_button,
                self.label_url_field,
                self.output_label_rows,
            ],
        )
        self.results_section = ft.Column(
            [self.result_panel, self.label_panel], spacing=14
        )
        return self.results_section

    def _density_controls(self) -> list:
        """密度规划视图：细胞用途 → 目标接种密度（算法在服务端）。"""
        return [
            ft.Row(
                [
                    ft.Text(t("密度规划"), size=16, weight="bold"),
                    ft.Container(expand=True),
                    make_button(t("返回传代"), on_click=lambda e: self.switch_view("passage")),
                ],
                wrap=True,
            ),
            ft.Text(
                t(
                    "根据对数生长期密度范围、下次取样期望密度和间隔，"
                    "推算本次建议的目标接种密度 C2。"
                ),
                size=11,
            ),
            ft.Row(
                [
                    self.plan_cell_line_field,
                    self.plan_use_case_field,
                    ft.TextButton("扩增", on_click=lambda e: self._set_use_case("扩增")),
                    ft.TextButton("转染", on_click=lambda e: self._set_use_case("转染")),
                ],
                wrap=True,
            ),
            ft.Row(
                [self.plan_low_field, self.plan_high_field, self.plan_expected_field],
                wrap=True,
            ),
            ft.Row(
                [
                    self.plan_interval_field,
                    self.plan_interval_unit,
                    self.plan_td_field,
                    self.plan_current_field,
                    self.plan_volume_field,
                ],
                wrap=True,
            ),
            ft.Row(
                [
                    make_button(t("计算目标密度"), on_click=self.do_density_plan),
                    self.plan_apply_button,
                ],
                wrap=True,
            ),
            ft.Container(
                content=self.plan_result_column,
                padding=12,
                border_radius=10,
                bgcolor="#FAFAFA",
                height=260,
            ),
            ft.Text(
                t(
                    "算法由服务端 server/density.py 提供；未接入时这里显示「算法待接入」，"
                    "输入校验与接口已经可用。"
                ),
                size=10,
            ),
        ]

    def _transfection_controls(self) -> list:
        """DNA/PEI 转染用量视图：输入 SOP 参数，返回每孔与总量配方。"""
        return [
            ft.Row(
                [
                    ft.Text(t("转染用量"), size=16, weight="bold"),
                    ft.Container(expand=True),
                    make_button(
                        t("转染实验方案（Flet）"),
                        on_click=lambda e: self.switch_view("plans"),
                    ),
                    make_button(t("返回传代"), on_click=lambda e: self.switch_view("passage")),
                ]
            ),
            ft.Text(
                t(
                    "按当前 SOP 计算每孔与总量的 DNA、PEI 和稀释液体积；"
                    "计算本身不写入记录，需要时在下方显式保存。默认值来自工艺设置。"
                ),
                size=11,
            ),
            ft.Row(
                [
                    self.tx_preset_dd,
                    self.tx_vessel_field,
                    self.tx_vessels_field,
                    self.tx_cells_field,
                ],
                wrap=True,
            ),
            ft.Row(
                [self.tx_dna_ug_field, self.tx_dna_stock_field, self.tx_pei_stock_field],
                wrap=True,
            ),
            ft.Row(
                [self.tx_ratio_field, self.tx_complex_field, self.tx_mode_dd],
                wrap=True,
            ),
            ft.Row(
                [
                    self.tx_share_field,
                    self.tx_min_pipette_field,
                    self.tx_overage_field,
                ],
                wrap=True,
            ),
            ft.Row(
                [
                    ft.Text(t("一板多组（可选）"), size=12, weight="bold"),
                    make_button(t("添加分组"), on_click=self.add_tx_group),
                    make_button(t("清除分组"), on_click=self.clear_tx_groups),
                ],
                wrap=True,
            ),
            self.tx_groups_column,
            ft.Text(
                t(
                    "分组留空时使用上方输入；每组可单独填孔数、每孔 DNA 与每孔复合物体积。"
                ),
                size=10,
            ),
            ft.Row(
                [
                    make_button(t("计算用量"), on_click=self.do_transfection_calc),
                    make_button(
                        t("重新载入默认值"),
                        on_click=lambda e: self.load_transfection_defaults(force=True),
                    ),
                ],
                wrap=True,
            ),
            ft.Container(
                content=self.tx_result_column,
                padding=12,
                border_radius=10,
                bgcolor="#FAFAFA",
            ),
            ft.Divider(height=8),
            ft.Text(t("保存本次转染（写入记录与谱系）"), size=13, weight="bold"),
            ft.Row(
                [
                    self.tx_batch_dd,
                    self.tx_dna_lot_field,
                    self.tx_pei_lot_field,
                    self.tx_operator_field,
                ],
                wrap=True,
            ),
            ft.Row(
                [
                    self.tx_note_field,
                    self.tx_create_output,
                ],
                wrap=True,
            ),
            ft.Row(
                [
                    make_button(t("保存为转染记录"), on_click=self.do_transfection_record),
                    make_button(
                        t("刷新转染记录"),
                        on_click=lambda e: self.load_transfection_runs(),
                    ),
                ],
                wrap=True,
            ),
            ft.Text(t("最近转染记录"), size=11, weight="bold"),
            ft.Container(
                content=self.tx_runs_column,
                padding=8,
                border_radius=8,
                bgcolor="#FAFAFA",
            ),
            ft.Divider(height=8),
            ft.Text(t("转染效率与存活率"), size=13, weight="bold"),
            ft.Row(
                [self.tx_run_dd, self.tx_measure_group_dd],
                wrap=True,
            ),
            ft.Row(
                [self.tx_eff_field, self.tx_via_field, self.tx_hours_field],
                wrap=True,
            ),
            ft.Row(
                [
                    self.tx_method_field,
                    self.tx_measure_operator_field,
                    self.tx_measure_note_field,
                ],
                wrap=True,
            ),
            ft.Row(
                [
                    make_button(t("保存效率/存活率"), on_click=self.do_transfection_measure),
                    make_button(t("打开操作卡"), on_click=self.open_transfection_card),
                    make_button(
                        t("DNA 管标签"),
                        on_click=lambda e: self.open_transfection_tube_label("dna"),
                    ),
                    make_button(
                        t("PEI 管标签"),
                        on_click=lambda e: self.open_transfection_tube_label("pei"),
                    ),
                ],
                wrap=True,
            ),
            ft.Container(
                content=self.tx_measurements_column,
                padding=8,
                border_radius=8,
                bgcolor="#FAFAFA",
            ),
            ft.Text(
                t(
                    "「最终总体积」已包含 DNA/PEI 本身体积；「每管稀释液」是 "
                    "DNA 管与 PEI 管各加的稀释液；「每管最终体积」是两管各自"
                    "达到的最终体积（含母液）。PEI:DNA 是质量比，"
                    "例如 2 表示每 1 µg DNA 配 2 µg PEI。"
                ),
                size=10,
            ),
        ]

    def _tree_controls(self) -> list:
        """批次谱系：左侧传代提醒/当前记录，右侧谱系图。"""
        status_buttons = ft.Row(
            [
                make_button(
                    f'{t("标记")}{t(label)}',
                    on_click=(lambda e, s=key: self.set_batch_status(s)),
                )
                for key, label in STATUS_LABELS.items()
            ],
            wrap=True,
        )

        self.tree_reminder_schedule = ft.Text(
            t("按工艺表中的 C2 星期推算传代日。"), size=11, color=TEXT_MUTED
        )
        self.tree_reminder_empty = self._empty_state(
            ft.Icons.NOTIFICATIONS_NONE,
            t("今日没有待传代批次"),
            t("有批次到达工艺表中的传代日时，会在这里列出。"),
        )
        self.tree_reminder_list = ft.Column([], spacing=8)
        self.tree_reminder_list.visible = False
        self.tree_reminder_panel = ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Icon(
                                ft.Icons.NOTIFICATIONS_ACTIVE_OUTLINED,
                                size=16,
                                color=PRIMARY,
                            ),
                            ft.Text(t("传代提醒"), size=14, weight="bold", color=TEXT),
                        ],
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.tree_reminder_schedule,
                    self.tree_reminder_empty,
                    self.tree_reminder_list,
                ],
                spacing=10,
            ),
            padding=14,
            bgcolor=SURFACE_MUTED,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
        )

        self.tree_record_card = self._panel_card(
            ft.Icons.RECEIPT_LONG_OUTLINED,
            t("该次传代的记录"),
            [self.tree_detail],
        )
        self.tree_left_column = ft.Column([self.tree_record_card], spacing=14)

        self.tree_graph_container = ft.Container(
            content=self.tree_graph,
            padding=12,
            border_radius=12,
            bgcolor=SURFACE_MUTED,
            height=520,
        )
        self.tree_graph_body = ft.Column([], spacing=16)
        self.tree_graph_panel = self._panel_card(
            ft.Icons.ACCOUNT_TREE_OUTLINED,
            t("批次谱系图"),
            [self.tree_graph_body],
        )
        self.tree_workbench = ft.Column([], spacing=16)

        controls_card = ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [
                            self.tree_dd,
                            self.depth_dd,
                            make_button(t("刷新批次"), on_click=self.refresh_batches),
                            make_button(t("展开谱系"), on_click=self.view_tree),
                        ],
                        wrap=True,
                        spacing=10,
                    ),
                    ft.Row(
                        [self.status_note, self.tree_selected_text],
                        wrap=True,
                        spacing=12,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    status_buttons,
                ],
                spacing=10,
            ),
            padding=16,
            bgcolor=SURFACE,
            border=ft.Border.all(1, BORDER),
            border_radius=16,
        )

        return [
            ft.Column(
                [
                    ft.Text(t("批次谱系"), size=26, weight="bold", color=TEXT),
                    ft.Text(
                        t(
                            "选一个批次作为根节点，向下展开后代。"
                            "绿色=在养，蓝色=冻存，灰色=已用尽/已遗弃/污染/死亡。"
                        ),
                        size=13,
                        color=TEXT_MUTED,
                    ),
                ],
                spacing=4,
            ),
            controls_card,
            self.tree_workbench,
        ]

    def _settings_controls(self) -> list:
        """高级设置视图：C2、QC 阈值、编号体系。"""
        weekday_fields = [self.settings_fields[f"seeding.c2.{index}"] for index in range(1, 8)]
        qc_fields = [
            self.settings_fields["qc.rd.normal"],
            self.settings_fields["qc.rd.warn"],
            self.settings_fields["qc.cv.normal"],
            self.settings_fields["qc.cv.warn"],
            self.settings_fields["qc.ci.halfwidth"],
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
            ft.Text(t("转染 DNA/PEI 默认参数"), size=11),
            ft.Row(
                [
                    self.settings_fields["transfection.vessel_label"],
                    self.settings_fields["transfection.dna_ug_per_vessel"],
                    self.settings_fields["transfection.dna_stock_ug_per_ul"],
                    self.settings_fields["transfection.pei_stock_mg_per_ml"],
                    self.settings_fields["transfection.pei_dna_mass_ratio"],
                    self.settings_fields["transfection.complex_volume_ml"],
                    self.settings_fields["transfection.complex_volume_mode"],
                    self.settings_fields["transfection.dna_diluent_share_percent"],
                    self.settings_fields["transfection.min_pipette_volume_ul"],
                    self.settings_fields["transfection.overage_percent"],
                ],
                wrap=True,
            ),
            ft.Text(
                t(
                    "这些是转染计算器的预填值；复合物体积口径填 final、per_tube 或 per_tube_final。"
                ),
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
            ft.Text(t("生效预览"), size=12, weight="bold"),
            self.config_preview_text,
            ft.Text(
                t("改动从「生效日期」起用于计算；更早日期的记录仍按当时配置。"),
                size=10,
            ),
        ]

    def _review_controls(self) -> list:
        """「数据复核」视图：临时暂存的 Warning/Error 尝试与跨实验统计。"""
        return [
            ft.Row(
                [
                    ft.Text(t("数据复核"), size=16, weight="bold"),
                    ft.Container(expand=True),
                    make_button(t("返回传代"), on_click=lambda e: self.switch_view("passage")),
                ]
            ),
            ft.Text(
                t(
                    "这里列出 /tmp 中同一父批次、同一计数日期暂存的 Warning/Error 尝试。"
                    "累计 3 次后可跨实验统计；不会为了通过而删除其中任何一条。"
                ),
                size=11,
            ),
            ft.Row(
                [
                    self.review_dd,
                    make_button(t("刷新"), on_click=self.load_pending),
                ],
                wrap=True,
            ),
            self.review_status,
            self.review_detail,
            ft.Row(
                [self.review_analyze_button, self.review_record_button], wrap=True
            ),
            self.review_analysis_text,
        ]

    def _growth_controls(self) -> list:
        """「生长实验」二级视图。"""
        return [
            ft.Row(
                [
                    ft.Text(t("生长实验"), size=16, weight="bold"),
                    ft.Container(expand=True),
                    self.growth_status_button,
                    make_button(t("刷新实验"), on_click=self.load_growth_experiments),
                ]
            ),
            ft.Text(t("新建生长实验"), size=12, weight="bold"),
            ft.Row(
                [
                    self.growth_name_field,
                    self.growth_cell_line_field,
                    self.growth_started_field,
                    self.growth_planned_field,
                    self.growth_note_field,
                ],
                wrap=True,
            ),
            ft.Row([self.growth_create_button], wrap=True),
            ft.Divider(height=8),
            ft.Row([self.growth_experiment_dd], wrap=True),
            self.growth_info_text,
            ft.Divider(height=8),
            ft.Text(t("瓶 / 分组"), size=12, weight="bold"),
            self.growth_arms_text,
            ft.Row(
                [
                    self.growth_batch_dd,
                    self.growth_condition_field,
                    self.growth_arm_note_field,
                    self.growth_add_arm_button,
                ],
                wrap=True,
            ),
            ft.Divider(height=8),
            ft.Text(t("记录本次测量（同一天可以多次）"), size=12, weight="bold"),
            ft.Row(
                [
                    self.growth_measure_time_field,
                    self.growth_measure_operator_field,
                    self.growth_measure_note_field,
                ],
                wrap=True,
            ),
            self.growth_measure_rows_column,
            ft.Row([self.growth_record_button], wrap=True),
            self.growth_measurements_text,
            ft.Divider(height=8),
            ft.Text(t("生长曲线"), size=12, weight="bold"),
            ft.Row(
                [
                    self.growth_plot_ignore_check,
                    self.growth_plot_scale_dd,
                    make_button(t("刷新曲线"), on_click=self._refresh_growth_plot),
                ],
                wrap=True,
            ),
            self.growth_plot_status,
            self.growth_plot_image,
        ]

    def open_settings(self, _event=None) -> None:
        self.load_settings()
        self.switch_view("settings")

    def load_settings(self, _event=None, on_date: str | None = None) -> None:
        try:
            data = self.api.get_config(on_date)
        except ApiError as exc:
            self.set_status(f"读取设置失败：{exc}", error=True)
            return
        config = data.get("config") or {}
        for key, field in self.settings_fields.items():
            field.value = str(config.get(key, "") or "")
        self._render_config_preview(data.get("preview"))
        self.page.update()
        self.set_status(
            f'{t("已读取 ")}{data.get("date")}{t(" 生效的配置")}'
        )

    def _render_config_preview(self, preview: dict | None) -> None:
        """把服务端返回的生效预览显示在设置视图里。"""
        if not preview:
            self.config_preview_text.value = t("暂无预览")
            return
        if get_language() == "en":
            try:
                on_date = datetime.date.fromisoformat(str(preview.get("date")))
                weekday = on_date.strftime("%a")
            except ValueError:
                weekday = "-"
            label = preview.get("label") or {}
            c2 = preview.get("c2")
            self.config_preview_text.value = (
                f"Next passage {preview.get('date') or '-'} ({weekday}) uses "
                f"C2={fmt_number(c2)} ×10⁶ cells/mL; "
                f"label {fmt_number(label.get('width_mm'))}×"
                f"{fmt_number(label.get('height_mm'))} mm @ "
                f"{label.get('dpi') or '-'} dpi"
            )
            return
        self.config_preview_text.value = str(
            preview.get("text") or preview.get("warning") or t("暂无预览")
        )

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
        self.load_settings(on_date=data.get("effective_from"))
        self.set_status(
            f'{t("已保存，从 ")}{data.get("effective_from")}{t(" 起生效")}'
        )

    # ---------------- 数据复核 ----------------

    def open_review(self, _event=None) -> None:
        self.load_pending()
        self.switch_view("review")

    def load_pending(self, _event=None) -> None:
        try:
            sessions = self.api.list_pending()
        except ApiError as exc:
            message = f'{t("读取待复核数据失败：")}{exc}'
            self.review_status.value = message
            self.set_status(message, error=True)
            return
        self.review_sessions = sessions
        current = (self.review_dd.value or "").strip()
        options = [ft.dropdown.Option(key="", text=t("（选择待复核会话）"))]
        for session in sessions:
            batch = session.get("batch_id") or t("（首次传代）")
            text = (
                f'{batch} · {session.get("count_date")} · '
                f'{session.get("attempt_count")} {t("次")}'
            )
            options.append(ft.dropdown.Option(key=session.get("session_key"), text=text))
        self.review_dd.options = options
        keys = {session.get("session_key") for session in sessions}
        if current in keys:
            self.review_dd.value = current
        elif sessions:
            self.review_dd.value = sessions[0].get("session_key")
        else:
            self.review_dd.value = ""
        self.review_record_button.disabled = True
        self.review_analysis_text.value = ""
        if not sessions:
            self.review_status.value = (
                t("暂无待复核数据：Warning/Error 的计数会暂存在这里")
            )
            self.review_detail.value = ""
            self.review_analyze_button.disabled = True
        else:
            self._render_review_session()
        self.page.update()

    def on_review_session_change(self, _event=None) -> None:
        self._render_review_session()
        self.page.update()

    def _render_review_session(self) -> None:
        key = (self.review_dd.value or "").strip()
        session = next(
            (item for item in self.review_sessions if item.get("session_key") == key),
            None,
        )
        self.review_record_button.disabled = True
        self.review_analysis_text.value = ""
        if not session:
            self.review_detail.value = ""
            self.review_status.value = ""
            self.review_analyze_button.disabled = True
            return

        lines = []
        for index, attempt in enumerate(session.get("attempts") or [], 1):
            metrics = attempt.get("metrics") or {}
            level = str(attempt.get("level") or "").upper()
            lines.append(
                f'{index}. {attempt.get("stored_at") or "-"} · {level}'
                f' · n={metrics.get("n")}'
                f' · {t("均值=")}{fmt_number(metrics.get("avg"))}'
                f' · RD={fmt_number(metrics.get("rd"))}'
                f' · CV={fmt_number(metrics.get("cv"))}'
            )
            raw = attempt.get("raw_counts") or []
            lines.append(
                "   "
                + t("原始计数: ")
                + ", ".join(fmt_number(value) for value in raw)
            )
        self.review_detail.value = "\n".join(lines)

        count = int(session.get("attempt_count") or 0)
        minimum = int(session.get("min_attempts") or 3)
        ready = bool(session.get("review_ready")) and count >= minimum
        self.review_analyze_button.disabled = not ready
        if ready:
            self.review_status.value = (
                f'{t("已累计 ")}{count}{t(" 次，可点击「跨实验统计」")}'
            )
        else:
            self.review_status.value = (
                f'{t("已累计 ")}{count}{t(" 次，还需 ")}'
                f'{max(0, minimum - count)}{t(" 次")}'
            )

    def do_review_analysis(self, _event=None) -> None:
        key = (self.review_dd.value or "").strip()
        if not key:
            self.review_status.value = t("请先选择一个待复核会话")
            return
        try:
            data = self.api.analyze_pending(key)
        except ApiError as exc:
            message = f'{t("统计失败：")}{exc}'
            self.review_status.value = message
            self.set_status(message, error=True)
            return
        self.state["review_analysis"] = data
        self._render_review_analysis(data)
        self.page.update()

    def _render_review_analysis(self, data: dict) -> None:
        review = data.get("statistical_review") or {}
        ci = review.get("ci") or {}
        metrics = review.get("metrics") or {}
        dispersion = review.get("dispersion") or {}
        level = review.get("level")
        title = {
            "normal": t("统计复核通过"),
            "warning": t("统计复核有警告"),
            "error": t("统计复核不可用"),
        }.get(level, str(level or "-"))
        relative = ci.get("relative_half_width")
        limit = review.get("ci_halfwidth")
        lines = [
            f'{title}{t("（合并 ")}{data.get("attempt_count")}'
            f'{t(" 次尝试，n=")}{ci.get("n")})',
            f'{t("合并均值 ")}{fmt_number(metrics.get("avg"))} ×10⁶ cells/mL',
            (
                f'95% CI {fmt_number(ci.get("ci_low"))} ~ {fmt_number(ci.get("ci_high"))}'
                if ci.get("ci_low") is not None
                else t("95% CI：样本太少，无法计算")
            ),
            (
                f'{t("相对半宽 ")}{fmt_number(float(relative) * 100)}%'
                f'{t("（上限 ")}{fmt_number(float(limit) * 100)}%)'
                if relative is not None and limit is not None
                else t("相对半宽：无法计算")
            ),
            (
                f'RD={fmt_number(metrics.get("rd"))}　CV={fmt_number(metrics.get("cv"))}'
                f'{t("　离散度：")}{dispersion.get("level") or "-"}'
                f'（{dispersion.get("message") or "-"}）'
            ),
        ]
        bottles = data.get("bottles") or []
        recipe = data.get("recipe") or {}
        if bottles:
            for index, bottle in enumerate(bottles, 1):
                bottle_recipe = bottle.get("recipe") or {}
                lines.append(
                    f'{t("第 ")}{index}{t(" 瓶（")}'
                    f'{bottle.get("condition") or t("未命名")}{t("）：")}'
                    f'C2={fmt_number(bottle_recipe.get("c2"))}'
                    f'　V1={fmt_number(bottle_recipe.get("v1"))} mL'
                    f'{t("　补加培养基=")}'
                    f'{fmt_number(bottle_recipe.get("medium"))} mL'
                )
        elif recipe:
            lines.append(
                f'{t("按合并均值：V1=")}{fmt_number(recipe.get("v1"))} mL'
                f'{t("　补加培养基=")}{fmt_number(recipe.get("medium"))} mL'
            )
        if level == "error":
            lines.append(
                t("结论：仍不可用，请继续计数、重数，或明确选择强制记录")
            )
        self.review_analysis_text.value = "\n".join(lines)
        can_record = bool(data.get("can_record"))
        self.review_record_button.disabled = not can_record
        self.review_status.value = (
            t("已算出合并结果，可确认后生成标签并记录")
            if can_record
            else t("合并结果仍不可用，不能按统计复核记录")
        )

    def do_review_record(self, _event=None) -> None:
        key = (self.review_dd.value or "").strip()
        if not key:
            self.review_status.value = t("请先选择一个待复核会话")
            return
        try:
            data = self.api.record_statistical_review(key)
        except ApiError as exc:
            message = f'{t("记录失败：")}{exc}'
            self.review_status.value = message
            self.set_status(message, error=True)
            return
        if not data.get("recorded"):
            self.review_status.value = t("统计复核没有写入记录")
            self.set_status("统计复核没有写入记录", error=True)
            return
        self.state["last_batch"] = data.get("batch_id")
        self.render(data)
        self.refresh_batches()
        self.load_pending()
        self.switch_view("passage")
        self.set_action_status(
            f'已记录：批次 {data.get("batch_id")}（统计复核）', "ok"
        )
        self.set_status(f'已记录（统计复核），批次 {data.get("batch_id")}')
        self._scroll_to_results()

    # ---------------- 生长实验 ----------------

    def load_growth_experiments(self, _event=None) -> None:
        try:
            experiments = self.api.list_growth_experiments()
        except ApiError as exc:
            self.set_status(f"读取生长实验失败：{exc}", error=True)
            self.growth_plot_status.value = f"读取生长实验失败：{exc}"
            return
        self.growth_experiments = experiments
        current = (self.growth_experiment_dd.value or "").strip()
        options = [ft.dropdown.Option(key="", text="（选择实验）")]
        for experiment in experiments:
            options.append(
                ft.dropdown.Option(
                    key=str(experiment.get("experiment_id")),
                    text=(
                        f'#{experiment.get("experiment_id")} · '
                        f'{experiment.get("name")} · '
                        f'{experiment.get("cell_line")} · '
                        f'{experiment.get("arm_count", 0)}{t(" 瓶")}'
                    ),
                )
            )
        self.growth_experiment_dd.options = options
        keys = {str(item.get("experiment_id")) for item in experiments}
        if current in keys:
            self.growth_experiment_dd.value = current
        elif experiments:
            self.growth_experiment_dd.value = str(experiments[0].get("experiment_id"))
        else:
            self.growth_experiment_dd.value = ""
        if self.growth_experiment_dd.value:
            self.load_growth_experiment()
        else:
            self.growth_detail = {}
            self.growth_info_text.value = t("还没有生长实验")
            self.growth_arms_text.value = ""
            self.growth_measure_rows_column.controls.clear()
            self.growth_measurements_text.value = ""
            self.growth_plot_image.visible = False
            self.growth_plot_status.value = ""
            self.growth_status_button.disabled = True
        self.page.update()

    def _update_growth_batch_options(self, arms: list) -> None:
        used = {arm.get("batch_id") for arm in arms}
        options = []
        for batch in self.batches_by_id.values():
            batch_id = batch.get("batch_id")
            if not batch_id or batch_id in used:
                continue
            options.append(
                ft.dropdown.Option(
                    key=batch_id,
                    text=f'{batch_id} · P{batch.get("passage")} · {batch.get("cell_line")}',
                )
            )
        if not options:
            options = [ft.dropdown.Option(key="", text=t("（暂无可用批次）"))]
        self.growth_batch_dd.options = options
        valid = {option.key for option in options}
        if self.growth_batch_dd.value not in valid:
            self.growth_batch_dd.value = options[0].key if options[0].key else ""

    def load_growth_experiment(self, _event=None) -> None:
        key = (self.growth_experiment_dd.value or "").strip()
        if not key:
            self.growth_info_text.value = t("请选择一个生长实验")
            self.growth_arms_text.value = ""
            self.growth_measure_rows_column.controls.clear()
            self.growth_measurements_text.value = ""
            self.growth_plot_image.visible = False
            self.growth_plot_status.value = ""
            self.growth_status_button.disabled = True
            self.page.update()
            return
        if not self.batches_by_id:
            self.refresh_batches()
        try:
            data = self.api.get_growth_experiment(int(key))
        except ApiError as exc:
            self.set_status(f'{t("读取生长实验详情失败：")}{exc}', error=True)
            self.growth_plot_status.value = f'{t("读取详情失败：")}{exc}'
            return
        self.growth_detail = data
        experiment = data.get("experiment") or {}
        arms = data.get("arms") or []
        measurements = data.get("measurements") or []
        self.growth_info_text.value = (
            f'{experiment.get("name")} · {experiment.get("cell_line")} · '
            f'{t("开始 ")}{experiment.get("started_at")} · '
            f'{experiment.get("status")} · '
            f'{t("计划 ")}{experiment.get("planned_days") or "-"}{t(" 天")}'
        )
        status = str(experiment.get("status") or "ACTIVE").upper()
        set_button_label(
            self.growth_status_button,
            t("重新打开") if status != "ACTIVE" else t("标记完成"),
        )
        self.growth_status_button.disabled = False
        arm_lines = []
        for arm in arms:
            arm_lines.append(
                f'#{arm.get("arm_id")} · '
                f'{arm.get("condition") or t("未命名")} · '
                f'{t("批次 ")}{arm.get("batch_id")} · '
                f'{arm.get("measurement_count", 0)}{t(" 次")}'
            )
        self.growth_arms_text.value = "\n".join(arm_lines) or t("还没有瓶，先添加")
        self._update_growth_batch_options(arms)

        self.growth_measure_rows_column.controls.clear()
        self.growth_measurement_fields = {}
        for arm in arms:
            field = ft.TextField(
                label=(
                    f'#{arm.get("arm_id")} {arm.get("condition") or t("未命名")}'
                    f' · {arm.get("batch_id")}'
                ),
                width=320,
            )
            self.growth_measurement_fields[arm.get("arm_id")] = field
            self.growth_measure_rows_column.controls.append(ft.Row([field], wrap=True))

        measurement_lines = []
        for item in reversed(measurements[-30:]):
            measurement_lines.append(
                f'{item.get("measured_at")} · #{item.get("arm_id")} '
                f'{item.get("condition") or t("未命名")} · '
                f'{t("均值 ")}{fmt_number(item.get("avg_density"))} · '
                f'{item.get("verdict")}'
            )
        self.growth_measurements_text.value = "\n".join(
            measurement_lines
        ) or t("还没有测量记录")

        self.growth_plot_available = bool(data.get("plot_available"))
        if self.growth_plot_available:
            self._refresh_growth_plot()
        else:
            self.growth_plot_image.visible = False
            self.growth_plot_status.value = t(
                "绘图接口待接入（见 docs/growth-plot-interface.md）"
            )
        self.page.update()

    def create_growth_experiment(self, _event=None) -> None:
        name = (self.growth_name_field.value or "").strip()
        cell_line = (self.growth_cell_line_field.value or "").strip()
        started_at = (self.growth_started_field.value or "").strip()
        if not name or not cell_line or not started_at:
            self.set_status("请填写实验名称、细胞系和开始时间", error=True)
            return
        planned_text = (self.growth_planned_field.value or "").strip()
        planned_days = None
        if planned_text:
            try:
                planned_days = int(planned_text)
            except ValueError:
                self.set_status("计划天数必须是整数", error=True)
                return
        try:
            data = self.api.create_growth_experiment(
                name=name,
                cell_line=cell_line,
                started_at=started_at,
                planned_days=planned_days,
                note=(self.growth_note_field.value or "").strip(),
            )
        except ApiError as exc:
            self.set_status(f"新建生长实验失败：{exc}", error=True)
            return
        experiment = data.get("experiment") or {}
        self.set_status(
            f'已新建生长实验 #{experiment.get("experiment_id")}：{experiment.get("name")}'
        )
        selected = str(experiment.get("experiment_id") or "")
        self.load_growth_experiments()
        if selected:
            self.growth_experiment_dd.value = selected
            self.load_growth_experiment()

    def add_growth_arm(self, _event=None) -> None:
        key = (self.growth_experiment_dd.value or "").strip()
        batch_id = (self.growth_batch_dd.value or "").strip()
        if not key:
            self.set_status("请先选择生长实验", error=True)
            return
        if not batch_id:
            self.set_status("请选择要加入的瓶/批次", error=True)
            return
        try:
            self.api.add_growth_arm(
                int(key),
                batch_id=batch_id,
                condition=(self.growth_condition_field.value or "").strip(),
                note=(self.growth_arm_note_field.value or "").strip(),
            )
        except ApiError as exc:
            self.set_status(f"添加瓶失败：{exc}", error=True)
            return
        self.growth_condition_field.value = ""
        self.growth_arm_note_field.value = ""
        self.set_status(f"已添加瓶：{batch_id}")
        self.load_growth_experiment()

    def record_growth_measurement(self, _event=None) -> None:
        key = (self.growth_experiment_dd.value or "").strip()
        if not key:
            self.set_status("请先选择生长实验", error=True)
            return
        measurements = []
        for arm_id, field in self.growth_measurement_fields.items():
            text = (field.value or "").strip()
            if not text:
                continue
            try:
                counts = SplitMateApi.parse_counts(text)
            except ValueError as exc:
                self.set_status(f'#{arm_id} 的计数有误：{exc}', error=True)
                return
            measurements.append({"arm_id": int(arm_id), "raw_counts": counts})
        if not measurements:
            self.set_status("请至少填写一瓶的计数值", error=True)
            return
        try:
            data = self.api.record_growth_measurements(
                int(key),
                measured_at=(self.growth_measure_time_field.value or "").strip(),
                operator=(self.growth_measure_operator_field.value or "").strip(),
                note=(self.growth_measure_note_field.value or "").strip(),
                measurements=measurements,
            )
        except ApiError as exc:
            self.set_status(f"保存测量失败：{exc}", error=True)
            return
        results = data.get("measurements") or []
        counts = {}
        for item in results:
            counts[item.get("verdict")] = counts.get(item.get("verdict"), 0) + 1
        separator = ", " if get_language() == "en" else "，"
        summary = separator.join(f"{key}={value}" for key, value in counts.items())
        self.set_status(
            f'{t("已保存 ")}{len(results)}{t(" 条测量（")}{summary})',
            warning=True,
        )
        for field in self.growth_measurement_fields.values():
            field.value = ""
        self.load_growth_experiment()

    def _on_growth_plot_option_change(self, _event=None) -> None:
        if self.growth_plot_available:
            self._refresh_growth_plot()

    def toggle_growth_status(self, _event=None) -> None:
        key = (self.growth_experiment_dd.value or "").strip()
        if not key:
            return
        experiment = self.growth_detail.get("experiment") or {}
        current = str(experiment.get("status") or "ACTIVE").upper()
        new_status = "COMPLETED" if current == "ACTIVE" else "ACTIVE"
        try:
            self.api.update_growth_experiment(int(key), status=new_status)
        except ApiError as exc:
            self.set_status(f"更新生长实验状态失败：{exc}", error=True)
            return
        self.set_status(f"生长实验状态已改为 {new_status}")
        self.load_growth_experiment()

    def _refresh_growth_plot(self, _event=None) -> None:
        key = (self.growth_experiment_dd.value or "").strip()
        if not key:
            return
        if not self.growth_plot_available:
            self.growth_plot_status.value = t(
                "绘图接口待接入（见 docs/growth-plot-interface.md）"
            )
            self.growth_plot_image.visible = False
            self.page.update()
            return
        ignore = bool(self.growth_plot_ignore_check.value)
        scale = self.growth_plot_scale_dd.value or "linear"
        url = self.api.growth_plot_url(
            int(key),
            scale=scale,
            include_warning=not ignore,
            include_error=not ignore,
        )
        self.growth_plot_image.src = f"{url}&t={int(time.time())}"
        self.growth_plot_image.visible = True
        self.growth_plot_status.value = f'{t("已请求曲线（纵轴：")}{scale})'
        self.page.update()

    def toggle_language(self, _event=None) -> None:
        """中英切换：重建整个界面（未保存的输入会丢）。"""
        i18n.set_language("en" if i18n.get_language() == "zh" else "zh")
        self.page.controls.clear()
        self.state = {"filename": None, "last_batch": None, "density_result": None}
        self._build_controls()
        self._build_layout()
        self.test_connection()

    def switch_view(self, name: str) -> None:
        if name == "density":
            self._prefill_density_form()
        if name in self.subviews:
            self.current_subview = name
            self.cellops_content.content = self.subviews[name]
            for key, button in self.subview_buttons.items():
                button.disabled = key == name
            active_top = "cellops"
            target = self.views["cellops"]
        elif name in self.views:
            active_top = name if name in self.nav_buttons else None
            target = self.views[name]
        else:
            return
        self.content.content = target
        for key, button in self.nav_buttons.items():
            button.disabled = key == active_top
        for key, button in self.nav_mobile_buttons.items():
            button.disabled = key == active_top
        self.current_view = name
        self.page.update()
        if name == "growth":
            self.load_growth_experiments()
        if name == "counts":
            self.load_basic_counts()
        if name == "projects":
            self.load_projects()
        if name == "plans":
            self.load_transfection_plans()
        if name == "tree":
            self.load_passage_reminders()
            if not self.tree_dd.value:
                candidates = [
                    option.key for option in self.tree_dd.options if option.key
                ]
                if candidates:
                    parent_ids = {
                        str(batch.get("parent_batch_id"))
                        for batch in self.batches_by_id.values()
                        if batch.get("parent_batch_id")
                    }
                    # 新批次往往是叶子；优先落到一个有子代的批次，谱系页一打开就有内容。
                    self.tree_dd.value = next(
                        (key for key in candidates if key in parent_ids),
                        candidates[0],
                    )
            if self.tree_dd.value and not self.tree_rendered_ids:
                self.view_tree(silent=True)
        if name == "transfection":
            if not self.tx_defaults_loaded:
                self.load_transfection_defaults()
            self.load_transfection_runs()

    def _prefill_density_form(self) -> None:
        """从传代页带过来细胞系和体积，少填两个框；用户已经填过的不覆盖。"""
        if not (self.plan_cell_line_field.value or "").strip():
            self.plan_cell_line_field.value = (self.cell_line_field.value or "").strip()
        if not (self.plan_volume_field.value or "").strip():
            self.plan_volume_field.value = (self.volume_field.value or "").strip()

    def _set_use_case(self, value: str) -> None:
        self.plan_use_case_field.value = value
        self.page.update()

    # ---------------- 工具 ----------------

    def set_status(self, message: str, error: bool = False, warning: bool = False) -> None:
        self.status_text.value = i18n.t_dynamic(message)
        if error:
            color = COLORS.RED
        elif warning:
            color = COLORS.ORANGE
        else:
            color = COLORS.GREEN
        self.status_text.color = color
        self.page.update()

    def set_action_status(self, message: str = "", kind: str = "info") -> None:
        """在「生成标签并记录」按钮下方给一句即时反馈。

        顶部的状态栏在页首：手机上一屏放不下整个表单，用户滚到按钮这里时
        状态栏早就不在视野里了。点了按钮如果原地没有任何变化，看起来就是
        「没反应」——所以把「正在生成 / 已记录 / 失败原因」写在按钮下方。
        """
        palette = {
            "ok": ("#E8F5E9", "#1B5E20"),
            "error": ("#FFEBEE", "#B71C1C"),
            "warning": ("#FFF3E0", "#E65100"),
            "info": ("#ECEFF1", "#37474F"),
        }
        bg, fg = palette.get(kind, palette["info"])
        self.action_status.bgcolor = bg
        self.action_status.content.value = i18n.t_dynamic(message) if message else ""
        self.action_status.content.color = fg
        self.action_status.visible = bool(message)

    def _set_recording(self, busy: bool) -> None:
        """记录期间禁用按钮：既防连点记两条，也让用户看到「正在做事」。"""
        self._recording = busy
        try:
            self.record_button.disabled = busy
        except Exception:  # noqa: BLE001 - 按钮属性跨版本可能不同
            pass

    def _scroll_to_results(self, delay: float = 0.35) -> None:
        """窄屏上把「结果 / 标签预览」滚进视野。

        手机屏只有一屏高，结果区落在按钮下方一屏之外：点了按钮画面完全不动，
        用户只能说「没反应」，而记录其实已经写进去了（刷新之后才看得到）。
        宽屏不会触发，避免桌面端平白滚动一下。
        """
        if not (
            getattr(self, "is_workbench_narrow", False)
            or getattr(self, "is_narrow", False)
        ):
            return
        runner = getattr(self.page, "run_task", None)
        scroll_to = getattr(self.page, "scroll_to", None)
        if not callable(runner) or not callable(scroll_to):
            return

        async def _go() -> None:
            # 等这一帧把新内容布局完，否则滚动的还是旧高度，停在半路
            await asyncio.sleep(delay)
            # 滚两次：第一次先让「结果 / 标签」进视野；标签图是浏览器异步加载的，
            # 图撑开高度后页面会再长一截，第二次补滚到新的底部。
            for pause in (0.0, 0.9):
                if pause:
                    await asyncio.sleep(pause)
                try:
                    await scroll_to(offset=-1, duration=300)  # -1：滚到页面最底
                except Exception:  # noqa: BLE001 - 滚动失败不该影响已经生成的结果
                    return

        try:
            runner(_go)
        except Exception:  # noqa: BLE001 - 页面已关闭 / 老版本没有 run_task
            pass

    def run_in_background(self, handler) -> None:
        """后台跑一段逻辑，别把界面卡住。

        Flet 网页版首屏如果被网络超时堵住，用户看到的就是一片空白，
        这正是「扫描不到后端」最难受的地方，所以探测一律放后台。
        没有真 page（测试用的 MockPage）或 run_thread 不支持时同步执行。
        """
        runner = getattr(self.page, "run_thread", None)
        if callable(runner):
            try:
                runner(handler)
                return
            except Exception:  # noqa: BLE001 - 老版本 / 假 page：退回同步
                pass
        handler()

    # ---------------- 后端连接 ----------------

    def _sync_connection_ui(self, reachable: bool | None) -> None:
        """按连通性刷新顶栏胶囊与红色横幅。"""
        if reachable is True:
            label, bg, fg = "后端已连接", "#E8F5E9", "#1B5E20"
        elif reachable is False:
            label, bg, fg = "后端未连接 · 点击设置", "#FFEBEE", "#B71C1C"
        else:
            label, bg, fg = "检测中", "#F0F0F0", "#616161"

        pill = getattr(self, "conn_pill", None)
        if pill is not None:
            pill.bgcolor = bg
            pill.border = ft.Border.all(1, "#D7EBDC" if reachable else "#E4E7EC")
            pill.content = ft.Text("● " + t(label), size=12, color=fg)

        banner = getattr(self, "conn_banner", None)
        if banner is not None:
            banner.visible = reachable is False
            if reachable is False:
                # 同样避开 wrap + expand 的组合，用 SPACE_BETWEEN 撑开
                banner.content = ft.Row(
                    [
                        ft.Text(
                            f'后端未连接：{self.api.base_url}　请确认服务端已启动，'
                            "或换一个可达的地址。",
                            size=12,
                            color="#B71C1C",
                        ),
                        ft.TextButton(
                            t("设置后端地址"), on_click=self.open_connection_dialog
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
        try:
            self.page.update()
        except Exception:  # noqa: BLE001 - 页面已关闭/在非 UI 线程
            pass

    def _on_api_reachability(self, reachable: bool) -> None:
        """api_client 发现连不上（或恢复）时回调，不需要每个接口各自判断。"""
        try:
            self._sync_connection_ui(reachable)
        except Exception:  # noqa: BLE001 - 回调不能影响业务请求
            pass

    def bootstrap_connection(self) -> None:
        """启动时的连接策略：先试当前地址 → 不行就在后台自动探测 → 再不行交给用户。"""
        try:
            info = self.api.health()
        except ApiError:
            if not getattr(self, "discover_backends", True):
                self._sync_connection_ui(False)
                self.set_status(
                    "没有扫描到后端服务：请点右上角状态胶囊手动填写地址", error=True
                )
                return
            self._sync_connection_ui(None)
            self.set_status("正在自动探测后端…")
            self.run_in_background(self._auto_discover)
            return
        self._after_connected(info)

    def _auto_discover(self) -> None:
        hits = backend_discovery.discover(self._candidate_urls(), timeout=0.7)
        if not hits:
            self._sync_connection_ui(False)
            self.set_status(
                "没有扫描到后端服务：请点右上角状态胶囊手动填写地址", error=True
            )
            return

        self.scan_hits = hits
        url, info = hits[0]
        self._switch_api(url)
        self._remember_base_url(url, browser_base="")
        extra = f"（共发现 {len(hits)} 个，可在「后端连接」里切换）" if len(hits) > 1 else ""
        self._after_connected(info)
        self.set_status(f"已自动找到后端 {url}{extra}")

    def _after_connected(self, info: dict) -> None:
        self._sync_connection_ui(True)
        size_mm = (info.get("label") or {}).get("size_mm")
        if isinstance(size_mm, (list, tuple)) and len(size_mm) >= 2:
            label_size = f"{size_mm[0]:g} × {size_mm[1]:g} mm"
        else:
            label_size = f"{size_mm} mm"
        self.set_status(
            f'{t("已连接")} v{info.get("version")} · '
            f'{t("批次")} {info.get("db_batches")} · '
            f'{t("标签")} {label_size}'
        )
        self.refresh_batches()

    def _switch_api(self, base_url: str, browser_base: str = "") -> None:
        self.api = SplitMateApi(base_url, browser_base_url=browser_base)
        self.api.set_connection_listener(self._on_api_reachability)

    def apply_base_url(self, _event=None, url: str | None = None, browser_url: str | None = None) -> None:
        """应用用户手填的地址（「应用并保存」按钮 / 扫描结果里的「用这个」）。

        先切过去再验证：用户既然点应用了，说明他就是要这个地址；
        验证结果只影响提示与横幅，不悄悄改回旧值。
        """
        if url is None:
            raw = str(getattr(self.conn_field, "value", "") or "")
            raw_browser = str(getattr(self.conn_browser_field, "value", "") or "")
        else:
            raw, raw_browser = url, str(browser_url or "")

        try:
            base = backend_discovery.normalize_base_url(raw)
            browser_base = (
                backend_discovery.normalize_base_url(raw_browser)
                if raw_browser.strip()
                else ""
            )
        except ValueError as exc:
            self._dialog_status(f"地址格式不对：{exc}", error=True)
            return
        if not base:
            self._dialog_status("请先填写服务端地址，或点「扫描局域网」自动找", error=True)
            return

        self._switch_api(base, browser_base)
        self._remember_base_url(base, browser_base)
        if self.conn_field is not None:
            self.conn_field.value = base
            self.conn_browser_field.value = browser_base

        try:
            info = self.api.health()
        except ApiError as exc:
            self._sync_connection_ui(False)
            self._dialog_status(f"地址已切换，但连不上：{exc}", error=True)
            self.set_status(f"连接失败：{exc}", error=True)
            return

        self._after_connected(info)
        self._dialog_status(f"连接成功：{base}", error=False)
        close_dialog(self.page)
        self.set_status(f'已连接 {base} · v{info.get("version")}')

    def open_connection_dialog(self, _event=None) -> None:
        """「后端连接」对话框：手填地址 / 扫描局域网 / 测试 / 应用。"""
        self._build_connection_controls()
        dialog = ft.AlertDialog(
            title=ft.Text(t("后端连接")),
            content=self.conn_panel,
            actions=[
                ft.TextButton(t("关闭"), on_click=lambda e: close_dialog(self.page)),
                make_button(t("应用并保存"), on_click=self.apply_base_url),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )
        show_dialog(self.page, dialog)

    def _build_connection_controls(self) -> None:
        """每次打开都重建：flet 的弹窗关掉后不能直接复用同一个实例。"""
        current = self.api.base_url
        browser = self.api.browser_base_url if self.api.browser_base_url != current else ""
        self.conn_field = ft.TextField(
            label=t("服务端地址"),
            value=current,
            width=440,
            text_size=13,
            hint_text="http://192.168.1.5:8010",
        )
        self.conn_browser_field = ft.TextField(
            label=t("浏览器地址（可选，标签图片用，留空=同上）"),
            value=browser,
            width=440,
            text_size=13,
            hint_text=t("手机访问时填局域网 IP"),
        )
        self.conn_status = ft.Text("", size=12)
        self.conn_results = ft.Column(spacing=4)
        self.conn_results.controls = (
            self._result_rows(self.scan_hits)
            if self.scan_hits
            else [
                ft.Text(
                    t("点「扫描局域网」自动找，或直接填地址后点「应用并保存」。"),
                    size=11,
                )
            ]
        )

        self.conn_panel = ft.Column(
            [
                ft.Text(
                    t("网页版的 Python 跑在服务端，自动探测不到时请在这里手动指定。"),
                    size=11,
                ),
                self.conn_field,
                self.conn_browser_field,
                ft.Row(
                    [
                        make_button(t("测试连接"), on_click=self.test_dialog_address),
                        make_button(t("扫描局域网"), on_click=self.scan_backends),
                    ],
                    spacing=8,
                ),
                self.conn_status,
                ft.Text(t("探测结果"), size=12, weight="bold"),
                self.conn_results,
            ],
            width=470,
            spacing=8,
        )
        # 关键：Column 默认 mainAxisSize.max，放进 AlertDialog 会把弹窗撑满整屏。
        # tight=True 让它按内容高度收缩（老版本没有这个属性就跳过）。
        safe_set(self.conn_panel, "tight", True)

    def _scan_row(self, url: str, info: dict):
        return ft.Row(
            [
                ft.Text(f'{url} · v{info.get("version")}', size=12),
                ft.Container(expand=True),
                ft.TextButton(
                    t("用这个"),
                    on_click=lambda e, u=url: self.apply_base_url(url=u),
                ),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def _result_rows(self, hits: list, limit: int = 8) -> list:
        """把探测结果转成可点的行；列表太长会撑破弹窗，所以截断并注明。"""
        rows = [self._scan_row(url, info) for url, info in hits[:limit]]
        if len(hits) > limit:
            rows.append(ft.Text(f"… 另有 {len(hits) - limit} 个地址未显示", size=11))
        return rows

    def _dialog_status(self, message: str, error: bool = False) -> None:
        if self.conn_status is not None:
            self.conn_status.value = i18n.t_dynamic(message)
            self.conn_status.color = COLORS.RED if error else COLORS.GREEN
        try:
            self.page.update()
        except Exception:  # noqa: BLE001
            pass

    def test_dialog_address(self, _event=None) -> None:
        """只测不切：验证输入框里的地址能不能用。"""
        raw = str(getattr(self.conn_field, "value", "") or "")
        try:
            base = backend_discovery.normalize_base_url(raw)
        except ValueError as exc:
            self._dialog_status(f"地址格式不对：{exc}", error=True)
            return
        if not base:
            self._dialog_status("请先填写服务端地址", error=True)
            return
        self._dialog_status("正在测试…")
        info = backend_discovery.probe(base, timeout=self.api.health_timeout)
        if not info:
            self._dialog_status(f"连不上 {base}：检查地址、端口和防火墙", error=True)
            return
        self._dialog_status(
            f'可用：v{info.get("version")} · 批次 {info.get("db_batches")} 条', error=False
        )

    def scan_backends(self, _event=None) -> None:
        self._dialog_status("正在扫描局域网…")
        self.run_in_background(self._do_scan)

    def _do_scan(self) -> None:
        hits = backend_discovery.discover(self._candidate_urls(), timeout=0.7)
        self.scan_hits = hits
        results = getattr(self, "conn_results", None)
        if results is not None:
            results.controls = (
                self._result_rows(hits)
                if hits
                else [
                    ft.Text(
                        t("没有扫描到后端：请手填跑服务端那台机器的地址。"),
                        size=11,
                    )
                ]
            )
        self._dialog_status(
            f"发现 {len(hits)} 个可用后端" if hits else "没有发现可用后端",
            error=not hits,
        )

    def _remember_base_url(self, url: str, browser_base: str = "") -> None:
        """记住地址，下次启动不用重填。

        分两种存法：
          * 网页版：多人共用一个进程，只能存进当前浏览器会话（page.session.store），
            否则会把 A 的地址覆盖给 B；
          * 桌面版 / APK：写本地 JSON 文件，持久化到下次启动。
        """
        store = self._session_store()
        if store is not None:
            try:
                store.set("base_url", url)
                store.set("browser_base_url", browser_base or "")
            except Exception:  # noqa: BLE001 - 会话已销毁
                pass
        if self.is_web:
            return
        self.local["base_url"] = url
        self.local["browser_base_url"] = browser_base or ""
        if not client_settings.save(self.local):
            # 写不进去不影响使用，只是下次要重填
            pass


    def _open_url(self, url: str) -> None:
        launcher = getattr(self.page, "launch_url", None)
        if callable(launcher):
            launcher(url)
            return
        # flet 1.x 移除了 page.launch_url；网页版必须走 UrlLauncher 服务，
        # 否则 webbrowser.open 会在服务器上执行，浏览器端完全没有反应。
        runner = getattr(self.page, "run_task", None)
        url_launcher = getattr(ft, "UrlLauncher", None)
        if callable(runner) and url_launcher is not None:
            async def _launch() -> None:
                try:
                    await url_launcher().launch_url(
                        url, web_only_window_name="_blank"
                    )
                except Exception as exc:  # noqa: BLE001
                    self.set_status(
                        f"无法打开页面，请手动复制地址：{url}（{exc}）",
                        error=True,
                    )

            try:
                runner(_launch)
                return
            except Exception:  # noqa: BLE001 - 页面已关闭 / 任务调度失败时继续兜底
                pass
        try:
            webbrowser.open(url)
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"无法打开浏览器，请手动复制标签地址：{exc}", error=True)

    # ---------------- 渲染 ----------------

    def render(self, data: dict) -> None:
        self.result_column.controls.clear()
        self.output_label_rows.controls.clear()
        self.result_empty.visible = False

        reliability = data.get("reliability") or {}
        metrics = reliability.get("metrics") or {}
        recipe = data.get("recipe") or {}

        statistical_review = data.get("statistical_review")
        self._update_verdict_banner(reliability, metrics, statistical_review)
        self.result_column.controls.append(
            ft.Text(
                f'平均密度 {metrics.get("avg")} ×10⁶ cells/mL'
                f'（n={metrics.get("n")}，RD={metrics.get("rd")}，CV={metrics.get("cv")}）'
            )
        )
        bottles = data.get("bottles") or []
        if bottles:
            for index, bottle in enumerate(bottles, 1):
                bottle_recipe = bottle.get("recipe") or {}
                condition = bottle.get("condition") or "未命名"
                self.result_column.controls.append(
                    ft.Text(
                        f'第 {index} 瓶（{condition}）：'
                        f'C2={bottle_recipe.get("c2")} ×10⁶ cells/mL　'
                        f'V2={bottle_recipe.get("v2")} mL　'
                        f'V1={bottle_recipe.get("v1")} mL　'
                        f'补加培养基={bottle_recipe.get("medium")} mL'
                    )
                )
                self.result_column.controls.append(
                    ft.Text(
                        f'  配比 {bottle_recipe.get("mix_type")}={bottle_recipe.get("v2")}'
                        + (
                            "" if bottle_recipe.get("feasible") else "　⚠ 配方无解"
                        )
                    )
                )
        else:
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

        pending = data.get("pending")
        if pending:
            self.result_column.controls.append(
                ft.Text(
                    f'已暂存待复核（累计 {pending.get("count")} 次，'
                    f'可在「数据复核」里统计）',
                    color=COLORS.ORANGE,
                )
            )

        outputs = data.get("outputs") or []
        if outputs:
            for output in outputs:
                self.result_column.controls.append(
                    ft.Text(
                        f'批次 {output.get("batch_id")}'
                        f'（{output.get("condition") or "未命名"}）'
                    )
                )
            self.result_column.controls.append(
                ft.Text(f'动作 #{data.get("action_id")}，共 {len(outputs)} 瓶', weight="bold")
            )
        elif data.get("batch_id"):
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
            self.label_url_field.visible = True
            self.download_label_button.disabled = False
            self.label_empty.visible = False
            # 加时间戳绕过图片缓存
            self.label_image.src = f"{url}?t={int(time.time())}"
            self.label_image.visible = True
        else:
            self.label_image.visible = False
            self.label_url_field.visible = False
            self.download_label_button.disabled = True
            self.label_empty.visible = True
        if len(outputs) > 1:
            for output in outputs:
                label_info = output.get("label") or {}
                filename = label_info.get("filename")
                if not filename:
                    continue
                self.output_label_rows.controls.append(
                    ft.Row(
                        [
                            ft.Text(
                                f'{output.get("batch_id")} '
                                f'（{output.get("condition") or "未命名"}）',
                                size=11,
                            ),
                            make_button(
                                t("下载标签"),
                                on_click=lambda e, f=filename: self._open_url(
                                    self.api.label_url(f, download=True)
                                ),
                            ),
                        ],
                        wrap=True,
                    )
                )
        self.page.update()

    def _update_verdict_banner(
        self, reliability: dict, metrics: dict, statistical_review: dict | None = None
    ) -> None:
        """把可靠度判定放大成一条醒目的横条，避免结果里的一行字被忽略。"""
        if statistical_review:
            level = str(statistical_review.get("level") or "warning")
            review_metrics = statistical_review.get("metrics") or {}
            ci = statistical_review.get("ci") or {}
            palette = {
                "normal": ("#E8F5E9", "#1B5E20", "统计复核通过"),
                "warning": ("#FFF3E0", "#E65100", "统计复核有警告"),
                "error": ("#FFEBEE", "#B71C1C", "统计复核不可用"),
            }
            bg, fg, head = palette.get(level, palette["warning"])
            relative = ci.get("relative_half_width")
            self.verdict_banner.bgcolor = bg
            self.verdict_banner.content = ft.Column(
                [
                    ft.Text(
                        f'{head}（合并 {statistical_review.get("attempt_count", "-")} 次）',
                        color=fg,
                        weight="bold",
                    ),
                    ft.Text(
                        f'n={review_metrics.get("n")}'
                        f'　均值={fmt_number(review_metrics.get("avg"))}'
                        f'　RD={fmt_number(review_metrics.get("rd"))}'
                        f'　CV={fmt_number(review_metrics.get("cv"))}'
                        f'　CI相对半宽='
                        f'{fmt_number(float(relative) * 100) if relative is not None else "-"}%'
                        f'（≤{fmt_number(float(statistical_review.get("ci_halfwidth", 0)) * 100)}%）',
                        color=fg,
                        size=12,
                    ),
                ],
                spacing=2,
            )
            self.verdict_banner.visible = True
            return

        ok = bool(reliability.get("ok"))
        message = str(reliability.get("message") or "")
        warningish = message.strip().lower().startswith("warning")

        if not ok:
            bg, fg, head = "#FFEBEE", "#B71C1C", "可靠度校验未通过 · 请先复核计数"
        elif warningish:
            bg, fg, head = "#FFF3E0", "#E65100", "可靠度校验有警告 · 可直接强制记录，或暂存待复核"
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

    def toggle_multi_bottle(self, _event=None) -> None:
        """单瓶 / 多瓶分装模式切换。"""
        multi = bool(self.multi_bottle_check.value)
        self.volume_field.visible = not multi
        self.single_bottle_row.visible = not multi
        self.add_bottle_button.visible = multi
        self.bottles_column.visible = multi
        if multi and not self.bottle_rows:
            self.add_bottle_row()
        self.page.update()

    def _new_bottle_row(self) -> dict:
        condition = ft.TextField(label=t("条件/瓶标签"), width=150)
        volume = ft.TextField(label=t("目标体积 V2 (mL)"), width=130, value="50")
        density = ft.TextField(label=t("目标密度 C2"), width=140)
        mix = ft.TextField(label=t("配比(可空)"), width=120)
        additive = ft.TextField(label=t("添加物"), width=120)
        culture = ft.TextField(label=t("培养类型"), width=120)
        note = ft.TextField(label=t("备注"), width=160)
        row = {
            "condition": condition,
            "volume": volume,
            "density": density,
            "mix": mix,
            "additive": additive,
            "culture_type": culture,
            "note": note,
        }
        remove = make_button(
            t("删除"), on_click=lambda e, item=row: self.remove_bottle_row(item)
        )
        row["row"] = ft.Row(
            [condition, volume, density, mix, additive, culture, note, remove], wrap=True
        )
        return row

    def add_bottle_row(self, _event=None) -> None:
        if not self.multi_bottle_check.value:
            return
        row = self._new_bottle_row()
        self.bottle_rows.append(row)
        self.bottles_column.controls.append(row["row"])
        self.page.update()

    def remove_bottle_row(self, row: dict) -> None:
        if row in self.bottle_rows:
            self.bottle_rows.remove(row)
            try:
                self.bottles_column.controls.remove(row["row"])
            except ValueError:
                pass
        self.page.update()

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
            multi = bool(self.multi_bottle_check.value)
            volume = None if multi else float(self.volume_field.value)
        except ValueError as exc:
            raise ValueError(f"输入有误：{exc}") from exc

        payload: dict = {
            "raw_counts": counts,
            "date": self.date_field.value.strip() or None,
        }
        if multi:
            bottles = []
            for index, row in enumerate(self.bottle_rows, 1):
                volume_text = (row["volume"].value or "").strip()
                if not volume_text:
                    raise ValueError(f"第 {index} 瓶缺少目标体积")
                try:
                    bottle_volume = float(volume_text)
                except ValueError:
                    raise ValueError(f"第 {index} 瓶目标体积必须是数字") from None
                bottle = {
                    "condition": (row["condition"].value or "").strip(),
                    "target_volume_ml": bottle_volume,
                    "mix_type": (row["mix"].value or "").strip(),
                    "additive": (row["additive"].value or "").strip(),
                    "culture_type": (row["culture_type"].value or "").strip(),
                    "note": (row["note"].value or "").strip(),
                }
                density_text = (row["density"].value or "").strip()
                if density_text:
                    try:
                        bottle["target_density"] = float(density_text)
                    except ValueError:
                        raise ValueError(f"第 {index} 瓶目标密度必须是数字") from None
                bottles.append(bottle)
            if not bottles:
                raise ValueError("请至少添加一瓶")
            payload["bottles"] = bottles
        else:
            payload["target_volume_ml"] = volume
            payload["additive"] = self.additive_field.value.strip()
            payload["culture_type"] = self.culture_type_field.value.strip()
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
            self.set_action_status(str(exc), "error")
            self.set_status(str(exc), error=True)
            return
        try:
            data = self.api.passage_calc(**payload)
        except ApiError as exc:
            self.set_action_status(f"计算失败：{exc}", "error")
            self.set_status(str(exc), error=True)
            return
        self.force_button.visible = False
        self.render(data)
        self.set_action_status("已计算，尚未写入记录", "info")
        self.set_status("已计算，尚未写入记录")
        self._scroll_to_results()

    def do_record(self, force: bool = False) -> None:
        if self._recording:
            return  # 正在请求中，别重入
        try:
            payload = self.collect(require_meta=True)
        except ValueError as exc:
            self.set_action_status(str(exc), "error")
            self.set_status(str(exc), error=True)
            return

        # 连点两下会排成两个事件：第一个跑完、按钮解锁之后第二个才轮到，
        # 光靠禁用按钮拦不住，所以按「同样的一笔」在 2 秒内去重。
        key = repr(sorted(payload.items()))
        if (
            self._last_record is not None
            and time.monotonic() - self._last_record[0] < RECORD_DEDUPE_SECONDS
            and self._last_record[1] == key
        ):
            return

        # 先把「正在生成」和禁用状态推给浏览器，再发请求：
        # 请求是阻塞的，晚一步用户就会觉得按钮按下去没反应。
        self._set_recording(True)
        self.set_action_status("正在生成标签…", "info")
        self.page.update()
        try:
            data = self.api.create_passage(**payload, force=force)
        except ApiError as exc:
            self._set_recording(False)
            self.set_action_status(f"生成失败：{exc}", "error")
            self.set_status(str(exc), error=True)
            return
        except Exception:  # noqa: BLE001 - 意外异常也要把按钮解锁再抛
            self._set_recording(False)
            self.page.update()
            raise
        self._set_recording(False)

        self.render(data)
        if data.get("recorded"):
            self._last_record = (time.monotonic(), key)
            self.force_button.visible = False
            self.state["last_batch"] = data.get("batch_id")
            self.set_action_status(f'已记录：批次 {data.get("batch_id")}', "ok")
            self.set_status(f'已记录，批次 {data.get("batch_id")}')
            self.refresh_batches()
            self._scroll_to_results()
        else:
            self.force_button.visible = True
            pending = data.get("pending") or {}
            if pending:
                message = (
                    f'未写入记录，已暂存待复核（累计 {pending.get("count")} 次）'
                    "；可在「数据复核」里跨实验统计"
                )
                self.set_action_status(message, "warning")
                self.set_status(message, warning=True)
            else:
                self.set_action_status("未写入记录，可修正数据或强制记录", "warning")
                self.set_status("未写入记录，可修正数据或强制记录", error=True)
            self.page.update()

    # ---------------- 密度规划 ----------------

    def _density_payload(self) -> dict:
        """收集并做基础校验；单位统一成小时，服务端还会再校验一次。"""

        def read(field, label: str, optional: bool = False):
            text = (field.value or "").strip()
            if not text:
                if optional:
                    return None
                raise ValueError(f"请填写{label}")
            try:
                number = float(text)
            except ValueError:
                raise ValueError(f"{label}必须是数字") from None
            if number <= 0:
                raise ValueError(f"{label}必须大于 0")
            return number

        low = read(self.plan_low_field, "对数期密度下限")
        high = read(self.plan_high_field, "对数期密度上限")
        if high <= low:
            raise ValueError("对数期密度上限必须大于下限")
        expected = read(self.plan_expected_field, "下次取样期望密度")
        interval = read(self.plan_interval_field, "距下次取样")
        unit = (self.plan_interval_unit.value or "小时").strip()
        hours = interval if unit == "小时" else interval * 24
        return {
            "cell_line": (self.plan_cell_line_field.value or "").strip(),
            "use_case": (self.plan_use_case_field.value or "").strip(),
            "log_phase_low": low,
            "log_phase_high": high,
            "expected_density": expected,
            "hours_until_sampling": hours,
            "current_density": read(
                self.plan_current_field, "本次实测密度", optional=True
            ),
            "target_volume_ml": read(
                self.plan_volume_field, "目标体积", optional=True
            ),
            "doubling_time_h": read(self.plan_td_field, "倍增时间", optional=True),
        }

    def do_density_plan(self, _event=None) -> None:
        try:
            payload = self._density_payload()
        except ValueError as exc:
            self.set_status(str(exc), error=True)
            return
        try:
            data = self.api.plan_density(**payload)
        except ApiError as exc:
            if exc.status == 501 or (exc.payload or {}).get("algorithm_ready") is False:
                self._render_density_stub(exc)
                self.set_status("算法待接入：输入已校验通过", warning=True)
                return
            self.set_status(f"计算失败：{exc}", error=True)
            return

        self.state["density_result"] = data
        self._render_density_result(data)
        self.set_status("已算出建议目标密度，可填入传代计算")

    def _render_density_stub(self, exc: ApiError) -> None:
        """算法未接入时，把「已校验的输入」显示出来，证明链路是通的。"""
        payload = exc.payload or {}
        inputs = payload.get("inputs") or {}
        self.plan_result_column.controls.clear()
        self.plan_result_column.controls.append(
            ft.Text(t("算法待接入"), weight="bold", color=COLORS.ORANGE)
        )
        self.plan_result_column.controls.append(ft.Text(str(exc), size=12))
        self.plan_result_column.controls.append(
            ft.Text(
                f'输入已校验：对数期 {fmt_number(inputs.get("log_phase_low"))}–'
                f'{fmt_number(inputs.get("log_phase_high"))} ×10⁶ cells/mL，'
                f'期望 {fmt_number(inputs.get("expected_density"))}，'
                f'间隔 {fmt_number(inputs.get("hours_until_sampling"))} h',
                size=11,
            )
        )
        for warning in payload.get("warnings") or []:
            self.plan_result_column.controls.append(
                ft.Text(f"⚠ {warning}", size=11, color=COLORS.ORANGE)
            )
        self.plan_apply_button.visible = False
        self.page.update()

    def _render_density_result(self, data: dict) -> None:
        self.plan_result_column.controls.clear()
        target = data.get("target_density")
        self.plan_result_column.controls.append(
            ft.Text(
                f'建议目标密度 C2 = {fmt_number(target)} ×10⁶ cells/mL',
                weight="bold",
                size=14,
            )
        )
        rows = [
            ("扩增倍数", "fold", ""),
            ("预计下次取样密度", "predicted_density", " ×10⁶ cells/mL"),
            ("分裂次数", "divisions", ""),
            ("split ratio", "split_ratio", ""),
            ("原液 V1", "v1", " mL"),
            ("补加培养基", "medium", " mL"),
        ]
        for label, key, suffix in rows:
            if data.get(key) is None:
                continue
            self.plan_result_column.controls.append(
                ft.Text(f'{label}：{fmt_number(data.get(key))}{suffix}')
            )
        if data.get("feasible") is False:
            self.plan_result_column.controls.append(
                ft.Text("⚠ 该配方无解：V1 超过目标体积", color=COLORS.RED)
            )
        for warning in data.get("warnings") or []:
            self.plan_result_column.controls.append(
                ft.Text(f"⚠ {warning}", color=COLORS.ORANGE)
            )
        if data.get("explain"):
            self.plan_result_column.controls.append(
                ft.Text(str(data["explain"]), size=11, italic=True)
            )
        self.plan_apply_button.visible = target is not None
        self.page.update()

    def apply_plan_density(self, _event=None) -> None:
        """把计算结果填进传代页的 C2 输入框；只影响本次，不写工艺表。"""
        result = self.state.get("density_result") or {}
        target = result.get("target_density")
        if target is None:
            self.set_status("还没有可用的目标密度，请先计算", error=True)
            return
        text = fmt_number(target)
        self.density_field.value = text
        self.switch_view("passage")
        self.set_status(f"已把目标密度 C2={text} 填入传代计算")

    # ---------------- 转染 DNA/PEI 用量 ----------------

    def on_tx_preset_change(self, _event=None) -> None:
        """选中板型预设后，把板型、每孔 DNA 与复合物体积填进表单。"""
        preset_id = (self.tx_preset_dd.value or "").strip()
        if not preset_id:
            return
        preset = next(
            (item for item in self.tx_presets if item.get("id") == preset_id), None
        )
        if preset is None:
            self.set_status(f"未知的板型预设：{preset_id}", error=True)
            return
        if preset.get("vessel_label") is not None:
            self.tx_vessel_field.value = str(preset["vessel_label"])
        for key, field in (
            ("dna_ug_per_vessel", self.tx_dna_ug_field),
            ("complex_volume_ml", self.tx_complex_field),
        ):
            if preset.get(key) is not None:
                field.value = fmt_number(preset[key])
        name = preset.get("name") or preset_id
        self.set_status(
            f"已按预设「{name}」填入板型、每孔 DNA 与复合物体积；其余参数沿用 SOP"
        )
        self.page.update()

    def add_tx_group(
        self,
        _event=None,
        label: str = "",
        vessels: str = "",
        dna_ug_per_vessel: str = "",
        complex_volume_ml: str = "",
    ) -> None:
        """添加一组一板多组的输入行；留空的字段沿用上方输入。"""
        index = len(self.tx_groups) + 1
        fields = {
            "label": ft.TextField(
                label=t("组名"), value=label or f"组 {index}", width=120, text_size=12
            ),
            "vessels": ft.TextField(
                label=t("孔数"), value=vessels, width=90, text_size=12
            ),
            "dna_ug_per_vessel": ft.TextField(
                label=t("每孔 DNA（µg）"),
                value=dna_ug_per_vessel,
                width=140,
                text_size=12,
            ),
            "complex_volume_ml": ft.TextField(
                label=t("每孔复合物体积（mL）"),
                value=complex_volume_ml,
                width=180,
                text_size=12,
            ),
        }
        entry = {"fields": fields}

        def remove(_event, entry=entry) -> None:
            if entry in self.tx_groups:
                self.tx_groups.remove(entry)
                self.tx_groups_column.controls.remove(entry["row"])
                self.page.update()

        row = ft.Row(
            [
                fields["label"],
                fields["vessels"],
                fields["dna_ug_per_vessel"],
                fields["complex_volume_ml"],
                make_button(t("删除"), on_click=remove),
            ],
            wrap=True,
        )
        entry["row"] = row
        self.tx_groups.append(entry)
        self.tx_groups_column.controls.append(row)
        self.page.update()

    def clear_tx_groups(self, _event=None) -> None:
        """清空一板多组的输入行。"""
        self.tx_groups.clear()
        self.tx_groups_column.controls.clear()
        self.page.update()

    def load_transfection_defaults(self, _event=None, force: bool = False) -> None:
        """载入当前生效的 SOP 默认值；默认不覆盖用户已经改过的字段。"""
        try:
            data = self.api.transfection_defaults()
        except ApiError as exc:
            self.set_status(f"读取转染默认值失败：{exc}", error=True)
            return
        defaults = data.get("defaults") or {}
        fields = {
            "vessel_label": self.tx_vessel_field,
            "dna_ug_per_vessel": self.tx_dna_ug_field,
            "dna_stock_ug_per_ul": self.tx_dna_stock_field,
            "pei_stock_mg_per_ml": self.tx_pei_stock_field,
            "pei_dna_mass_ratio": self.tx_ratio_field,
            "complex_volume_ml": self.tx_complex_field,
            "complex_volume_mode": self.tx_mode_dd,
            "dna_diluent_share_percent": self.tx_share_field,
            "min_pipette_volume_ul": self.tx_min_pipette_field,
            "overage_percent": self.tx_overage_field,
        }
        for key, field in fields.items():
            value = defaults.get(key)
            if value is None:
                continue
            if not force and (field.value or "").strip():
                continue
            field.value = value if isinstance(value, str) else fmt_number(value)
        self.tx_presets = data.get("presets") or []
        self.tx_preset_dd.options = [
            ft.dropdown.Option(key="", text=t("（自定义）"))
        ] + [
            ft.dropdown.Option(
                key=str(preset.get("id")),
                text=str(preset.get("name") or preset.get("id")),
            )
            for preset in self.tx_presets
            if preset.get("id")
        ]
        self.tx_preset_dd.value = ""
        self.tx_defaults_loaded = True
        if not force:
            self.set_status("已载入转染默认参数")
        self.page.update()

    def _transfection_payload(self) -> dict:
        def text(field) -> str:
            return (field.value or "").strip()

        payload = {
            "vessel_label": text(self.tx_vessel_field),
            "vessels": text(self.tx_vessels_field),
            "cells_per_vessel": text(self.tx_cells_field),
            "dna_ug_per_vessel": text(self.tx_dna_ug_field),
            "dna_stock_ug_per_ul": text(self.tx_dna_stock_field),
            "pei_stock_mg_per_ml": text(self.tx_pei_stock_field),
            "pei_dna_mass_ratio": text(self.tx_ratio_field),
            "complex_volume_ml": text(self.tx_complex_field),
            "complex_volume_mode": self.tx_mode_dd.value or "final",
            "dna_diluent_share_percent": text(self.tx_share_field),
            "min_pipette_volume_ul": text(self.tx_min_pipette_field),
            "overage_percent": text(self.tx_overage_field),
        }
        groups = []
        for entry in self.tx_groups:
            fields = entry.get("fields") or {}
            group = {"label": (fields["label"].value or "").strip()}
            for key in ("vessels", "dna_ug_per_vessel", "complex_volume_ml"):
                value = (fields[key].value or "").strip()
                if value:
                    group[key] = value
            groups.append(group)
        if groups:
            payload["groups"] = groups
        return payload

    def do_transfection_calc(self, _event=None) -> None:
        try:
            data = self.api.transfection_calc(**self._transfection_payload())
        except ApiError as exc:
            self.tx_result_column.controls.clear()
            self.tx_result_column.controls.append(
                ft.Text(f"计算失败：{exc}", size=12, color=COLORS.RED, selectable=True)
            )
            self.set_status(f"计算失败：{exc}", error=True)
            self.page.update()
            return
        self._render_transfection_result(data)
        self.set_status("已算出转染用量（只计算，未写入记录）")

    def load_transfection_runs(self, _event=None) -> None:
        """读取最近转染记录，显示摘要；不改变当前输入。"""
        try:
            runs = self.api.list_transfection_runs(limit=10)
        except ApiError as exc:
            self.tx_runs_column.controls.clear()
            self.tx_runs_column.controls.append(
                ft.Text(
                    f"读取转染记录失败：{exc}",
                    size=11,
                    color=COLORS.RED,
                    selectable=True,
                )
            )
            self.page.update()
            return
        self.tx_runs_column.controls.clear()
        run_options = [ft.dropdown.Option(key="", text=t("（选择转染记录）"))] + [
            ft.dropdown.Option(
                key=str(run.get("run_id")),
                text=(
                    f'#{run.get("run_id")} · {run.get("performed_at")} · '
                    f'{run.get("vessel_label") or "-"}'
                ),
            )
            for run in runs
        ]
        self.tx_run_dd.options = run_options
        if not runs:
            self.tx_runs_column.controls.append(ft.Text(t("暂无转染记录"), size=11))
            self.tx_run_dd.value = ""
            self.tx_current_run = None
            self.tx_measure_group_dd.options = [
                ft.dropdown.Option(key="", text="-")
            ]
            self.tx_measure_group_dd.value = ""
            self.tx_measurements_column.controls.clear()
            self.page.update()
            return
        for run in runs:
            groups = run.get("groups") or []
            parts = []
            for group in groups:
                inputs = group.get("inputs") or {}
                label = str(group.get("label") or "").strip() or "组"
                parts.append(
                    f'{label}:{fmt_number(inputs.get("vessels"))} 孔×'
                    f'{fmt_number(inputs.get("dna_ug_per_vessel"))} µg'
                )
            line = (
                f'#{run.get("run_id")} · {run.get("performed_at")} · '
                f'{run.get("vessel_label") or "-"} · {len(groups)} 组'
            )
            if run.get("output_batch_id"):
                line += (
                    f' · {run.get("batch_id")} → {run.get("output_batch_id")}'
                )
            else:
                line += f' · {t("来源")} {run.get("batch_id")}'
            self.tx_runs_column.controls.append(
                ft.Text(line, size=11, selectable=True)
            )
            details = []
            if parts:
                details.append("；".join(parts))
            if run.get("operator"):
                details.append(f'{t("操作人")} {run.get("operator")}')
            if run.get("dna_lot"):
                details.append(f'DNA {run.get("dna_lot")}')
            if run.get("pei_lot"):
                details.append(f'PEI {run.get("pei_lot")}')
            if run.get("note"):
                details.append(str(run.get("note")))
            if details:
                self.tx_runs_column.controls.append(
                    ft.Text("　".join(details), size=10, selectable=True)
                )
        if (self.tx_run_dd.value or "").strip() not in [
            option.key for option in run_options
        ]:
            self.tx_run_dd.value = str(runs[0].get("run_id"))
        self.page.update()
        if self.tx_run_dd.value:
            self.on_tx_run_change()

    def on_tx_run_change(self, _event=None) -> None:
        """选中一条转染记录后，刷新分组与效率/存活率读数。"""
        run_id_text = (self.tx_run_dd.value or "").strip()
        if not run_id_text:
            self.tx_current_run = None
            self.tx_measure_group_dd.options = [
                ft.dropdown.Option(key="", text="-")
            ]
            self.tx_measure_group_dd.value = ""
            self.tx_measurements_column.controls.clear()
            self.page.update()
            return
        try:
            run = self.api.get_transfection_run(int(run_id_text))
        except (ApiError, ValueError) as exc:
            self.set_status(f"读取转染记录失败：{exc}", error=True)
            return
        self.tx_current_run = run
        groups = run.get("groups") or []
        group_options = [
            ft.dropdown.Option(
                key=str(group.get("group_id")),
                text=str(group.get("label") or f"组 {index}"),
            )
            for index, group in enumerate(groups, 1)
            if group.get("group_id") is not None
        ]
        self.tx_measure_group_dd.options = group_options or [
            ft.dropdown.Option(key="", text="-")
        ]
        keys = [option.key for option in self.tx_measure_group_dd.options]
        if (self.tx_measure_group_dd.value or "") not in keys:
            self.tx_measure_group_dd.value = keys[0] if keys else ""
        self.render_tx_measurements(run.get("measurements") or [])
        self.page.update()

    def render_tx_measurements(self, measurements: list) -> None:
        """把一次转染的效率/存活率读数写进结果列。"""
        self.tx_measurements_column.controls.clear()
        verdict_map = {
            "NORMAL": t("正常"),
            "WARNING": t("警告"),
            "ERROR": t("未通过"),
        }
        if not measurements:
            self.tx_measurements_column.controls.append(
                ft.Text(t("暂无效率/存活率读数"), size=11)
            )
            return
        for item in measurements:
            parts = [str(item.get("measured_at") or "-")]
            if item.get("hours_after") is not None:
                parts.append(f'{fmt_number(item.get("hours_after"))} h')
            if item.get("group_label"):
                parts.append(f'{t("组")} {item.get("group_label")}')
            if item.get("efficiency_values"):
                verdict = verdict_map.get(
                    str(item.get("efficiency_verdict") or ""),
                    str(item.get("efficiency_verdict") or ""),
                )
                parts.append(
                    f'{t("效率")} {fmt_number(item.get("efficiency_avg"))}%'
                    f'（n={len(item.get("efficiency_values") or [])}'
                    + (f"，{verdict}" if verdict else "")
                    + "）"
                )
            if item.get("viability_values"):
                verdict = verdict_map.get(
                    str(item.get("viability_verdict") or ""),
                    str(item.get("viability_verdict") or ""),
                )
                parts.append(
                    f'{t("存活率")} {fmt_number(item.get("viability_avg"))}%'
                    f'（n={len(item.get("viability_values") or [])}'
                    + (f"，{verdict}" if verdict else "")
                    + "）"
                )
            self.tx_measurements_column.controls.append(
                ft.Text(" · ".join(parts), size=11, selectable=True)
            )
            details = []
            if item.get("efficiency_rd") is not None:
                details.append(f'效率 RD={fmt_number(item.get("efficiency_rd"))}')
            if item.get("efficiency_cv") is not None:
                details.append(f'效率 CV={fmt_number(item.get("efficiency_cv"))}')
            if item.get("viability_rd") is not None:
                details.append(f'存活率 RD={fmt_number(item.get("viability_rd"))}')
            if item.get("viability_cv") is not None:
                details.append(f'存活率 CV={fmt_number(item.get("viability_cv"))}')
            if item.get("method"):
                details.append(f'{t("测量方法")} {item.get("method")}')
            if item.get("operator"):
                details.append(f'{t("操作人")} {item.get("operator")}')
            if item.get("note"):
                details.append(str(item.get("note")))
            if details:
                self.tx_measurements_column.controls.append(
                    ft.Text("　".join(details), size=10, selectable=True)
                )

    def do_transfection_measure(self, _event=None) -> None:
        """保存一次效率/存活率读数（可带重复孔）。"""
        if self.tx_measuring:
            return
        run = self.tx_current_run or {}
        if not run.get("run_id"):
            self.set_status("请先选择转染记录", error=True)
            return
        group_id = (self.tx_measure_group_dd.value or "").strip()
        if not group_id:
            self.set_status("请选择分组", error=True)
            return
        efficiency = (self.tx_eff_field.value or "").strip()
        viability = (self.tx_via_field.value or "").strip()
        if not efficiency and not viability:
            self.set_status("转染效率与存活率至少填一项", error=True)
            return
        payload = {
            "group_id": group_id,
            "efficiency_values": efficiency,
            "viability_values": viability,
            "hours_after": (self.tx_hours_field.value or "").strip(),
            "method": (self.tx_method_field.value or "").strip(),
            "note": (self.tx_measure_note_field.value or "").strip(),
            "operator": (self.tx_measure_operator_field.value or "").strip(),
        }
        key = repr(sorted(payload.items()))
        if (
            self._last_tx_measure is not None
            and time.monotonic() - self._last_tx_measure[0] < RECORD_DEDUPE_SECONDS
            and self._last_tx_measure[1] == key
        ):
            return
        self.tx_measuring = True
        self.set_status("正在保存效率/存活率…")
        self.page.update()
        try:
            data = self.api.record_transfection_measurement(
                int(run["run_id"]), **payload
            )
        except ApiError as exc:
            self.tx_measuring = False
            self.set_status(f"保存读数失败：{exc}", error=True)
            return
        except Exception:  # noqa: BLE001 - 意外异常也要解锁
            self.tx_measuring = False
            self.page.update()
            raise
        self.tx_measuring = False
        self._last_tx_measure = (time.monotonic(), key)
        self.tx_eff_field.value = ""
        self.tx_via_field.value = ""
        self.on_tx_run_change()
        measurement = data.get("measurement") or {}
        self.set_status(
            f'已保存读数：{measurement.get("group_label") or group_id}'
        )

    def _current_tx_run_id(self):
        value = (self.tx_run_dd.value or "").strip()
        if value:
            try:
                return int(value)
            except ValueError:
                pass
        run = self.tx_current_run or {}
        if run.get("run_id") is not None:
            try:
                return int(run["run_id"])
            except (TypeError, ValueError):
                return None
        return None

    def open_transfection_card(self, _event=None) -> None:
        """在浏览器打开当前记录的可打印操作卡。"""
        run_id = self._current_tx_run_id()
        if run_id is None:
            self.set_status("请先选择转染记录", error=True)
            return
        if render_transfection_card is None:
            self.set_status("当前客户端缺少操作卡渲染器", error=True)
            return
        try:
            run = self.api.get_transfection_run(run_id)
        except ApiError as exc:
            self.set_status(f"读取转染记录失败：{exc}", error=True)
            return
        if not run:
            self.set_status("转染记录不存在", error=True)
            return
        html = render_transfection_card(run)
        url = "data:text/html;charset=utf-8," + urllib.parse.quote(html)
        self._open_url(url)

    def open_transfection_plans(self, _event=None) -> None:
        """在新页面打开转染实验方案（批量导入/计数/操作指导表）。"""
        self._open_url(self.api.transfection_plans_url())

    def open_projects(self, _event=None) -> None:
        """在新页面打开项目列表（新建项目/实验组/批次号）。"""
        self._open_url(self.api.projects_url())

    def open_counts(self, _event=None) -> None:
        """在新页面打开基础计数（计数后搜索导入具体操作）。"""
        self._open_url(self.api.counts_url())

    def apply_query_count(self, _event=None) -> None:
        """网页 URL 带 count_id&target=passage 时，把基础计数带进传代表单。"""
        query = getattr(self.page, "query", None)
        if query is None:
            return
        try:
            values = query.to_dict if hasattr(query, "to_dict") else query
        except Exception:  # noqa: BLE001 - Flet 版本/路由变化
            return
        if not hasattr(values, "get"):
            return
        if str(values.get("target") or "") != "passage":
            return
        try:
            count_id = int(str(values.get("count_id") or ""))
        except ValueError:
            return
        try:
            data = self.api.get_basic_count(count_id)
            count = data.get("count") or {}
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"基础计数导入失败：{exc}", error=True)
            return
        if not (count.get("raw_counts") or []):
            self.set_status(
                f'{t("基础计数 #")}{count_id}{t(" 没有原始计数")}',
                error=True,
            )
            return
        self._apply_basic_count_to_passage(count)

    def open_transfection_tube_label(self, tube: str) -> None:
        """下载当前分组 DNA/PEI 管的 BMP 标签。"""
        run_id = self._current_tx_run_id()
        if run_id is None:
            self.set_status("请先选择转染记录", error=True)
            return
        group_id = (self.tx_measure_group_dd.value or "").strip()
        if not group_id:
            self.set_status("请选择分组", error=True)
            return
        try:
            group_number = int(group_id)
        except ValueError:
            self.set_status("分组无效", error=True)
            return
        self._open_url(
            self.api.transfection_tube_label_url(run_id, group_number, tube)
        )

    def do_transfection_record(self, _event=None) -> None:
        """把当前配方显式保存为转染记录（计算本身仍然不写库）。"""
        if self.tx_recording:
            return
        batch_id = (self.tx_batch_dd.value or "").strip()
        if not batch_id:
            self.set_status("请先选择来源细胞批次", error=True)
            return
        payload = self._transfection_payload()
        payload.update(
            {
                "batch_id": batch_id,
                "dna_lot": (self.tx_dna_lot_field.value or "").strip(),
                "pei_lot": (self.tx_pei_lot_field.value or "").strip(),
                "operator": (self.tx_operator_field.value or "").strip(),
                "note": (self.tx_note_field.value or "").strip(),
                "create_output": bool(self.tx_create_output.value),
            }
        )
        key = repr(sorted(payload.items()))
        if (
            self._last_tx_record is not None
            and time.monotonic() - self._last_tx_record[0] < RECORD_DEDUPE_SECONDS
            and self._last_tx_record[1] == key
        ):
            return
        self.tx_recording = True
        self.set_status("正在保存转染记录…")
        self.page.update()
        try:
            data = self.api.transfection_record(**payload)
        except ApiError as exc:
            self.tx_recording = False
            self.set_status(f"保存转染记录失败：{exc}", error=True)
            return
        except Exception:  # noqa: BLE001 - 意外异常也要解锁
            self.tx_recording = False
            self.page.update()
            raise
        self.tx_recording = False
        self._last_tx_record = (time.monotonic(), key)

        result = data.get("result") or {}
        if result:
            self._render_transfection_result(result, saved=True)
        run = data.get("run") or {}
        if run.get("run_id") is not None:
            self.tx_run_dd.value = str(run["run_id"])
        self.load_transfection_runs()
        self.refresh_batches()
        message = f'已保存转染记录 #{run.get("run_id")}'
        if run.get("output_batch_id"):
            message += f'，输出批次 {run.get("output_batch_id")}'
        self.set_status(message)

    def _render_transfection_result(self, data: dict, saved: bool = False) -> None:
        self.tx_result_column.controls.clear()
        groups = data.get("groups") or []
        if groups:
            for group in groups:
                self._render_tx_recipe(group, title=str(group.get("label") or ""))
            aggregate = data.get("aggregate") or {}
            requested = aggregate.get("requested") or {}
            self._tx_add(t("各组总计"), weight="bold", size=13)
            self._tx_add(
                f'DNA：{fmt_number(requested.get("dna_ug"))} µg / '
                f'{fmt_number(requested.get("dna_volume_ul"))} µL'
            )
            self._tx_add(
                f'PEI：{fmt_number(requested.get("pei_ug"))} µg / '
                f'{fmt_number(requested.get("pei_volume_ul"))} µL'
            )
            self._tx_add(
                f'{t("复合物")}：{fmt_number(requested.get("complex_volume_ml"))} mL'
            )
            self._tx_add(
                f'{t("稀释液")}：{fmt_number(requested.get("diluent_volume_ul"))} µL'
            )
            self._tx_add(
                f'{t("最终体积")}：{fmt_number(requested.get("final_volume_ul"))} µL'
            )
            self._tx_add(
                t("各组按自己的配方单独配制；总量只用于核对。"), size=10
            )
        else:
            self._render_tx_recipe(data)
        self._tx_add(
            t("已保存为转染记录") if saved else t("只计算，未写入记录"),
            size=10,
            italic=True,
        )
        self.page.update()

    def _tx_add(self, value: str, **kwargs) -> None:
        kwargs.setdefault("selectable", True)
        self.tx_result_column.controls.append(ft.Text(value, **kwargs))

    def _render_tx_recipe(self, data: dict, title: str = "") -> None:
        """渲染一组配方：每孔、总量、建议配制与双管分液。"""
        add = self._tx_add
        per = data.get("per_vessel") or {}
        requested = data.get("requested") or {}
        prepared = data.get("prepared") or {}
        inputs = data.get("inputs") or {}
        mode = inputs.get("complex_volume_mode") or "final"
        volume_label = (
            t("每管稀释液") if mode == "per_tube" else t("复合物体积")
        )

        label = str(inputs.get("vessel_label") or "").strip()
        heading_parts = [title] if title else []
        heading_parts.append(t("每孔用量"))
        if label:
            heading_parts.append(label)
        add(" · ".join(heading_parts), weight="bold", size=14)
        add(
            f'DNA：{fmt_number(per.get("dna_ug"))} µg'
            f'（{t("母液体积")} {fmt_number(per.get("dna_volume_ul"))} µL）'
        )
        add(
            f'PEI：{fmt_number(per.get("pei_ug"))} µg'
            f'（{t("母液体积")} {fmt_number(per.get("pei_volume_ul"))} µL）'
        )
        add(
            f'{t("稀释液")}：{fmt_number(per.get("diluent_volume_ul"))} µL'
            f'（{t("DNA 管")} {fmt_number(per.get("tube_a_diluent_ul"))} µL + '
            f'{t("PEI 管")} {fmt_number(per.get("tube_b_diluent_ul"))} µL）'
        )
        add(
            f'{volume_label}：{fmt_number(per.get("complex_volume_ml"))} mL'
        )
        add(f'{t("最终体积")}：{fmt_number(per.get("final_volume_ul"))} µL')
        add(
            f'{t("DNA 管体积")}：{fmt_number(per.get("tube_a_volume_ul"))} µL · '
            f'{t("PEI 管体积")}：{fmt_number(per.get("tube_b_volume_ul"))} µL'
        )
        if per.get("cells_per_vessel") is not None:
            add(f'{t("每孔细胞数")}：{fmt_number(per.get("cells_per_vessel"))}')
            add(
                f'{t("每 10⁶ cells DNA")}：'
                f'{fmt_number(per.get("dna_ug_per_million_cells"))} µg'
            )

        add(
            f'{t("总量")}（{fmt_number(requested.get("vessels"))} 孔）',
            weight="bold",
            size=13,
        )
        add(
            f'DNA：{fmt_number(requested.get("dna_ug"))} µg / '
            f'{fmt_number(requested.get("dna_volume_ul"))} µL'
        )
        add(
            f'PEI：{fmt_number(requested.get("pei_ug"))} µg / '
            f'{fmt_number(requested.get("pei_volume_ul"))} µL'
        )
        add(f'{t("复合物")}：{fmt_number(requested.get("complex_volume_ml"))} mL')
        add(
            f'{t("稀释液")}：{fmt_number(requested.get("diluent_volume_ul"))} µL'
            f'（{t("DNA 管")} {fmt_number(requested.get("tube_a_diluent_ul"))} µL + '
            f'{t("PEI 管")} {fmt_number(requested.get("tube_b_diluent_ul"))} µL）'
        )
        add(f'{t("最终体积")}：{fmt_number(requested.get("final_volume_ul"))} µL')

        overage = float(prepared.get("overage_percent") or 0)
        if overage > 0:
            add(
                f'{t("建议配制")}（{t("含")} {fmt_number(overage)}% {t("余量")}，'
                f'{t("相当于")} {fmt_number(prepared.get("vessels"))} 孔）',
                weight="bold",
                size=13,
            )
            add(
                f'DNA：{fmt_number(prepared.get("dna_ug"))} µg / '
                f'{fmt_number(prepared.get("dna_volume_ul"))} µL'
            )
            add(
                f'PEI：{fmt_number(prepared.get("pei_ug"))} µg / '
                f'{fmt_number(prepared.get("pei_volume_ul"))} µL'
            )
            add(
                f'{t("复合物")}：'
                f'{fmt_number(prepared.get("complex_volume_ml"))} mL'
            )
            add(
                f'{t("稀释液")}：'
                f'{fmt_number(prepared.get("diluent_volume_ul"))} µL'
                f'（{t("DNA 管")} {fmt_number(prepared.get("tube_a_diluent_ul"))} µL + '
                f'{t("PEI 管")} {fmt_number(prepared.get("tube_b_diluent_ul"))} µL）'
            )
            add(
                f'{t("最终体积")}：'
                f'{fmt_number(prepared.get("final_volume_ul"))} µL'
            )
            add(
                f'{t("DNA 管体积")}：'
                f'{fmt_number(prepared.get("tube_a_volume_ul"))} µL · '
                f'{t("PEI 管体积")}：'
                f'{fmt_number(prepared.get("tube_b_volume_ul"))} µL'
            )

        for warning in data.get("warnings") or []:
            add(f"⚠ {warning}", size=11, color=COLORS.ORANGE)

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
            status = t(
                labels.get(node.get("status", ""), node.get("status", "?"))
            )
            passage = node.get("passage")
            suffix = f" · P{passage}" if passage is not None else ""
            return f"{batch_id}{suffix} · {status}"

        root = data["root"]
        lines = [f'{t("【当前】")}{describe(root)}']

        chain: list[str] = []
        cursor = root
        for _ in range(50):
            ups = parents.get(cursor) or []
            if not ups:
                break
            cursor = ups[0]
            chain.append(describe(cursor))
        lines.append(
            t("【来源】")
            + (" ← ".join(chain) if chain else t("（无，首次传代）"))
        )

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
            lines.append(t("【后代】") + "\n" + "\n".join(descendants))
        else:
            lines.append(t("【后代】（暂无）"))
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
        selected = batch_id == getattr(self, "tree_selected_batch", "")
        return ft.Container(
            width=self.NODE_W,
            height=self.NODE_H,
            padding=8,
            border_radius=8,
            bgcolor=background,
            border=ft.Border.all(2, PRIMARY) if selected else None,
            on_click=(lambda e, b=batch_id: self.select_tree_batch(b)),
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
        self.tree_nodes = nodes
        self.tree_node_cards = {}
        children: dict[str, list[str]] = {}
        parents: dict[str, list[str]] = {}
        for edge in data.get("edges", []):
            children.setdefault(edge["from"], []).append(edge["to"])
            parents.setdefault(edge["to"], []).append(edge["from"])

        root = data["root"]
        if self.tree_selected_batch not in nodes:
            self.tree_selected_batch = root
        self._update_tree_selected_text()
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
            self.tree_node_cards[batch_id] = card
            layer.controls.append(card)

        # 谱系可能比屏幕宽（手机尤其明显）：包一层横向滚动，左右滑动即可看全，
        # 而不是被右侧裁掉一半。
        self.tree_graph.controls.append(ft.Row([layer], scroll=ft.ScrollMode.AUTO))

    def _update_tree_selected_text(self) -> None:
        batch_id = self.tree_selected_batch or ""
        batch = self.tree_nodes.get(batch_id) or self.batches_by_id.get(batch_id)
        if not batch_id or not batch:
            self.tree_selected_text.value = t("当前操作批次：未选择")
            return
        self.tree_selected_text.value = (
            f'{t("当前操作批次：")}{batch_id} · {batch.get("cell_line") or "-"}'
            f' · P{batch.get("passage")}'
        )

    def select_tree_batch(self, batch_id: str) -> None:
        """选中谱系节点：后续「标记…」按钮作用于这个节点。"""
        if not batch_id:
            return
        self.show_batch_detail(batch_id)

    def load_passage_reminders(self) -> None:
        """读取按工艺表传代日推算出的待传代批次。"""
        if not hasattr(self, "tree_reminder_list"):
            return
        try:
            data = self.api.passages_due()
        except ApiError as exc:
            self.tree_reminder_schedule.value = f'{t("读取传代提醒失败：")}{exc}'
            self.tree_reminder_empty.visible = True
            self.tree_reminder_list.visible = False
            self.page.update()
            return
        self.tree_due_batches = data.get("batches") or []
        self.tree_passage_weekdays = list(data.get("passage_weekdays") or [])
        self._render_due_reminders()
        self.page.update()

    def _render_due_reminders(self) -> None:
        weekdays = self.tree_passage_weekdays or []
        weekday_names = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
        if weekdays:
            names = "、".join(t(weekday_names[index - 1]) for index in weekdays)
            self.tree_reminder_schedule.value = (
                f'{t("传代日：")}{names} · '
                f'{len(self.tree_due_batches)} {t("批待传代")}'
            )
        else:
            self.tree_reminder_schedule.value = t(
                "未配置传代日：请在高级设置里填写 C2 星期。"
            )

        self.tree_reminder_list.controls.clear()
        if not self.tree_due_batches:
            self.tree_reminder_empty.visible = True
            self.tree_reminder_list.visible = False
            return

        self.tree_reminder_empty.visible = False
        self.tree_reminder_list.visible = True
        for item in self.tree_due_batches:
            batch_id = str(item.get("batch_id") or "")
            if not batch_id:
                continue
            overdue = int(item.get("overdue_days") or 0)
            if overdue == 0:
                due_text = t("今日")
                due_color = PRIMARY
                due_bg = PRIMARY_SOFT
            else:
                due_text = f'{t("已超期 ")}{overdue}{t(" 天")}'
                due_color = WARNING
                due_bg = WARNING_BG
            self.tree_reminder_list.controls.append(
                ft.Container(
                    content=ft.Column(
                        [
                            ft.Row(
                                [
                                    ft.Text(
                                        batch_id,
                                        size=13,
                                        weight="bold",
                                        color=TEXT,
                                        selectable=True,
                                        expand=True,
                                    ),
                                    ft.Container(
                                        content=ft.Text(
                                            due_text,
                                            size=10,
                                            weight="bold",
                                            color=due_color,
                                        ),
                                        padding=pad_hv(horizontal=8, vertical=3),
                                        bgcolor=due_bg,
                                        border_radius=20,
                                    ),
                                ],
                                spacing=8,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                            ft.Text(
                                f'{item.get("cell_line") or "-"} · '
                                f'P{item.get("passage")} · '
                                f'{t("已培养 ")}{item.get("age_days", "-")}{t(" 天")}',
                                size=12,
                                color=TEXT_SECONDARY,
                            ),
                            ft.Text(
                                f'{t("传代日 ")}{item.get("due_date") or "-"}',
                                size=11,
                                color=TEXT_MUTED,
                            ),
                            ft.Row(
                                [
                                    make_tonal_button(
                                        t("V 去传代"),
                                        on_click=(
                                            lambda e, b=batch_id: self.jump_to_passage(b)
                                        ),
                                    ),
                                    make_ghost_button(
                                        t("X 标记"),
                                        on_click=(
                                            lambda e, b=batch_id: self.open_batch_status_dialog(b)
                                        ),
                                    ),
                                ],
                                spacing=6,
                                wrap=True,
                            ),
                        ],
                        spacing=6,
                    ),
                    padding=12,
                    bgcolor=SURFACE_MUTED,
                    border=ft.Border.all(1, BORDER),
                    border_radius=12,
                )
            )

    def jump_to_passage(self, batch_id: str) -> None:
        """V：跳到传代页，并像手动选中父批次一样带出细胞系与代次。"""
        if not batch_id:
            return
        self.refresh_batches()
        if batch_id not in self.batches_by_id:
            try:
                data = self.api.get_batch(batch_id)
                batch = data.get("batch") or {}
            except ApiError as exc:
                self.set_status(f'{t("读取批次失败：")}{exc}', error=True)
                return
            if batch:
                self.batches_by_id[batch_id] = batch
                self.parent_dd.options.append(
                    ft.dropdown.Option(
                        key=batch_id,
                        text=f'{batch_id} · P{batch.get("passage")}',
                    )
                )
        self.parent_dd.value = batch_id
        self.on_parent_change()
        self.switch_view("passage")
        self.set_status(f'{t("已带入父批次 ")}{batch_id}')

    def open_batch_status_dialog(self, batch_id: str) -> None:
        """X：在提醒里给批次一个结束状态（耗尽/遗弃/污染/死亡/冻存）。"""
        choices = [
            (key, label)
            for key, label in STATUS_LABELS.items()
            if key != "ACTIVE"
        ]
        buttons = [
            make_button(
                t(label),
                on_click=(
                    lambda e, b=batch_id, s=key: self._mark_reminder_status(b, s)
                ),
            )
            for key, label in choices
        ]
        dialog = ft.AlertDialog(
            title=ft.Text(f'{t("标记批次 ")}{batch_id}'),
            content=ft.Column(
                [
                    ft.Text(t("选择新的批次状态："), size=13, color=TEXT_SECONDARY),
                    ft.Row(buttons, wrap=True, spacing=8),
                ],
                spacing=12,
                tight=True,
            ),
            actions=[
                ft.TextButton(
                    t("关闭"),
                    on_click=lambda e: close_dialog(self.page),
                )
            ],
        )
        show_dialog(self.page, dialog)

    def _mark_reminder_status(self, batch_id: str, status: str) -> None:
        close_dialog(self.page)
        self.mark_batch_status(batch_id, status)

    def show_batch_detail(self, batch_id: str) -> None:
        """点节点：显示该批次的元信息 + 产生它那次传代的完整数据。"""
        if not batch_id:
            return
        self.tree_selected_batch = batch_id
        self._update_tree_selected_text()
        for node_id, card in self.tree_node_cards.items():
            card.border = ft.Border.all(2, PRIMARY) if node_id == batch_id else None
        try:
            data = self.api.get_batch(batch_id)
        except ApiError as exc:
            self.set_status(str(exc), error=True)
            return

        batch = data.get("batch") or {}
        records = data.get("records") or []
        status = str(batch.get("status") or "")
        lines = [
            f'{t("批次 ")}{batch.get("batch_id")} · P{batch.get("passage")} · '
            f'{t(STATUS_LABELS.get(status, status))}',
            f'{t("创建 ")}{str(batch.get("created_at") or "")[:19]}'
            f'{t("　备注 ")}{batch.get("note") or "-"}',
        ]

        actions = data.get("actions") or []
        if actions:
            lines.append(
                f'{t("最近动作 ")}{actions[0].get("type")} · '
                f'{actions[0].get("action_date")} · '
                f'{actions[0].get("operator") or "-"}'
            )

        if not records:
            lines.append(t("（这条批次没有关联的传代计算记录）"))
        for record in records[:3]:
            counts = record.get("raw_counts") or []
            lines.append("─" * 16)
            lines.append(f'{t("计数 ")}{counts}')
            lines.append(
                f'{t("平均密度 ")}{record.get("avg_density"):.3f} ×10⁶ cells/mL'
            )
            lines.append(f'{t("判定 ")}{record.get("verdict")}')
            lines.append(
                f'RD={record.get("rd")}　CV={record.get("cv")}'
            )
            if record.get("check_details"):
                lines.append(str(record.get("check_details")))
            lines.append(
                f'{t("目标 C2=")}{record.get("c2")} ×10⁶ cells/mL'
            )
            lines.append(f'{t("目标体积 V2=")}{record.get("v2")} mL')
            lines.append(f'{t("原液 V1=")}{record.get("v1")} mL')
            lines.append(
                f'{t("补加培养基 ")}{record.get("medium_volume")} mL'
            )
            if record.get("condition"):
                lines.append(f'{t("条件 ")}{record.get("condition")}')
            fields = record.get("label_fields") or {}
            if fields:
                additive = fields.get("additive") or ""
                lines.append(
                    f'{t("标签 ")}{fields.get("mix_type")} = '
                    f'{fields.get("volume")} {additive}'.rstrip()
                )
            if record.get("label_path"):
                lines.append(
                    f'{t("标签文件 ")}'
                    f'{str(record["label_path"]).rsplit("/", 1)[-1]}'
                )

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
        if batch_id != self.tree_root_batch or not self.tree_selected_batch:
            self.tree_selected_batch = batch_id
        self.tree_root_batch = batch_id
        self._render_tree(data)
        if self.current_view != "tree":
            self.switch_view("tree")
        self.show_batch_detail(self.tree_selected_batch)
        if not silent:
            self.set_status(
                f'{t("已展开 ")}{len(self.tree_rendered_ids)}{t(" 个批次")}'
            )

    def set_batch_status(self, status: str) -> None:
        """顶部的状态按钮作用于当前选中的谱系节点。"""
        batch_id = (self.tree_selected_batch or self.tree_dd.value or "").strip()
        self.mark_batch_status(batch_id, status)

    def mark_batch_status(self, batch_id: str, status: str) -> None:
        if not batch_id:
            self.set_status("请先选择批次", error=True)
            return
        try:
            self.api.update_batch_status(batch_id, status, self.status_note.value or None)
        except ApiError as exc:
            self.set_status(str(exc), error=True)
            return
        self.set_status(f'批次 {batch_id} 已标记为 {t(STATUS_LABELS.get(status, status))}')
        self.refresh_batches()
        if self.tree_rendered_ids:
            self.view_tree(silent=True)
        self.load_passage_reminders()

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
            self._sync_connection_ui(False)
            self.set_status(f"连接失败：{exc}", error=True)
            return
        self._remember_base_url(self.api.base_url, self.api.browser_base_url)
        self._after_connected(info)

    def refresh_batches(self) -> None:
        try:
            batches = self.api.list_batches(limit=200)
        except ApiError:
            return
        options = [ft.dropdown.Option(key="", text=t("（无 / 首次传代）"))]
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
        self.tx_batch_dd.options = [
            ft.dropdown.Option(key="", text=t("（选择来源批次）"))
        ] + [option for option in options if option.key]
        if self.tree_dd.value not in [option.key for option in options]:
            self.tree_dd.value = ""
        if current not in [option.key for option in options]:
            self.parent_dd.value = ""
        if self.tx_batch_dd.value not in [
            option.key for option in self.tx_batch_dd.options
        ]:
            self.tx_batch_dd.value = ""
        self.page.update()
        if self.parent_dd.value:
            self.on_parent_change()


def main(page) -> None:
    # 新会话（打开页面 / 会话过期后重连）才走这里；断线重连走 page.on_connect。
    print(
        f"[splitmate] session · {time.strftime('%Y-%m-%d %H:%M:%S')}"
        f" · ip={getattr(page, 'client_ip', '') or '-'}"
        f" · ua={(getattr(page, 'client_user_agent', '') or '-')[:160]}",
        file=sys.stderr,
        flush=True,
    )
    app = SplitMateApp(page)
    app.apply_query_count()


if __name__ == "__main__":
    run_app(main)
