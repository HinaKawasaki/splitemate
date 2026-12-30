"""极简国际化：以中文原文为 key，按语言查表。

为什么用中文当 key：
    * 中文界面是默认语言，查不到时原样返回，天然不会退化成空白
    * 不需要给每句话编号，加一句中文就自动能用
    * 英文缺翻译时只是英文界面里混着中文，不会崩
"""
from __future__ import annotations

import os

LANGUAGES = ("zh", "en")

_current = "zh"


def get_language() -> str:
    return _current


def set_language(lang: str) -> str:
    global _current
    lang = str(lang or "").strip().lower()
    if lang not in LANGUAGES:
        lang = "zh"
    _current = lang
    return _current


def init_from_env() -> str:
    return set_language(os.environ.get("SPLITEMATE_LANG", "zh"))


EN: dict[str, str] = {
    "服务端地址": "Server address",
    "测试连接": "Test",
    "应用地址": "Apply",
    "就绪": "Ready",
    # 后端连接
    "检测中": "Checking…",
    "后端已连接": "Backend connected",
    "后端未连接 · 点击设置": "Backend offline · click to set",
    "点击设置后端地址": "Click to set the backend address",
    "设置后端地址": "Set backend address",
    "后端连接": "Backend connection",
    "浏览器地址（可选，标签图片用，留空=同上）": (
        "Browser address (optional, for label images; blank = same)"
    ),
    "手机访问时填局域网 IP": "Use the LAN IP when browsing from a phone",
    "网页版的 Python 跑在服务端，自动探测不到时请在这里手动指定。": (
        "In web mode Python runs on the server; if auto-detection fails, "
        "set the address here."
    ),
    "点「扫描局域网」自动找，或直接填地址后点「应用并保存」。": (
        "Click Scan LAN to auto-detect, or type an address and Apply."
    ),
    "扫描局域网": "Scan LAN",
    "探测结果": "Probe results",
    "用这个": "Use this",
    "关闭": "Close",
    "应用并保存": "Apply",
    "正在测试…": "Testing…",
    "请先填写服务端地址": "Enter the server address first",
    "请先填写服务端地址，或点「扫描局域网」自动找": (
        "Enter the server address first, or click Scan LAN"
    ),
    "没有扫描到后端：请手填跑服务端那台机器的地址。": (
        "No backend found: type the address of the machine running the server."
    ),
    "如 CELL_LINE_X": "e.g. CELL_LINE_X",
    "留空=按工艺表": "blank = protocol",
    "如 30.4+19.6": "e.g. 30.4+19.6",
    "YYYY-MM-DD": "YYYY-MM-DD",
    # 导航与标题
    "传代计算": "Passage",
    "批次谱系": "Lineage",
    "高级设置": "Settings",
    "⚙ 设置": "⚙ Settings",
    "返回传代": "Back",
    "SplitMate": "SplitMate",
    # 传代输入
    "父批次（先选这个，会自动带出细胞系与代次）": "Parent batch (pick first — fills cell line & passage)",
    "细胞系": "Cell line",
    "传代代次": "Passage no.",
    "操作日期": "Date",
    "目标体积 V2 (mL)": "Target volume V2 (mL)",
    "计数结果（空格或逗号分隔，单位 10⁶ cells/mL）": "Counts (space/comma separated, ×10⁶ cells/mL)",
    "目标密度 C2（留空则用工艺表）": "Target density C2 (blank = protocol)",
    "配比文本（留空自动生成）": "Mix text (blank = auto)",
    "添加物": "Additive",
    "培养类型（填进编号的 {type}）": "Culture type (fills {type})",
    "操作人": "Operator",
    "备注": "Note",
    "计算配方": "Calculate",
    "预览批次号": "Preview batch ID",
    "生成标签并记录": "Generate label & record",
    "传代后把父批次标记为「已用尽」": "Mark parent as CONSUMED after passage",
    "仍要记录（强制）": "Record anyway (force)",
    # 结果区
    "结果": "Result",
    "标签预览": "Label preview",
    "下载 / 打印标签": "Download / print label",
    "标签地址（可复制到浏览器打印）": "Label URL (copy to browser to print)",
    "可靠度校验通过": "QC passed",
    "可靠度校验通过（有警告）": "QC passed with warnings",
    "可靠度校验未通过 · 请先复核计数": "QC failed — please re-check the counts",
    # 密度规划
    "密度规划": "Density planner",
    "根据对数生长期密度范围、下次取样期望密度和间隔，推算本次建议的目标接种密度 C2。": (
        "Estimate the target seeding density C2 from the log-phase range, "
        "the expected density at next sampling, and the time until then."
    ),
    "细胞用途": "Use case",
    "对数期密度下限（×10⁶/mL）": "Log-phase low (×10⁶/mL)",
    "对数期密度上限（×10⁶/mL）": "Log-phase high (×10⁶/mL)",
    "下次取样期望密度（×10⁶/mL）": "Expected density at next sampling (×10⁶/mL)",
    "距下次取样": "Until next sampling",
    "单位": "Unit",
    "小时": "hours",
    "天": "days",
    "倍增时间 Td（小时，可选）": "Doubling time Td (h, optional)",
    "本次实测密度（可选）": "Measured density now (optional)",
    "目标体积 V2（可选，mL）": "Target volume V2 (optional, mL)",
    "计算目标密度": "Calculate target density",
    "填入传代 C2": "Fill passage C2",
    "算法待接入": "Algorithm not connected",
    "算法由服务端 server/density.py 提供；未接入时这里显示「算法待接入」，输入校验与接口已经可用。": (
        "The algorithm lives in server/density.py. Until it is implemented, "
        "this page shows “algorithm not connected”; validation and the API already work."
    ),
    # 转染 DNA/PEI
    "转染用量": "Transfection",
    "按当前 SOP 计算每孔与总量的 DNA、PEI 和稀释液体积；计算本身不写入记录，需要时在下方显式保存。默认值来自工艺设置。": (
        "Calculate DNA, PEI and diluent volumes per vessel and in total "
        "according to the current SOP. Calculation itself writes nothing; "
        "use the explicit save section below to record it. Defaults come from "
        "protocol settings."
    ),
    "容器/板型": "Vessel/format",
    "孔/皿数量": "Number of wells/dishes",
    "每孔细胞数（可选）": "Cells per well (optional)",
    "每孔 DNA（µg）": "DNA per well (µg)",
    "DNA 母液（µg/µL）": "DNA stock (µg/µL)",
    "PEI 母液（mg/mL）": "PEI stock (mg/mL)",
    "PEI:DNA 质量比": "PEI:DNA mass ratio",
    "每孔复合物体积（mL）": "Complex volume per well (mL)",
    "损耗余量（%）": "Overage (%)",
    "计算用量": "Calculate amounts",
    "重新载入默认值": "Reload defaults",
    "复合物体积已包含 DNA/PEI 本身体积；PEI:DNA 是质量比，例如 2 表示每 1 µg DNA 配 2 µg PEI。": (
        "Complex volume includes the DNA and PEI volumes themselves. "
        "PEI:DNA is a mass ratio; 2 means 2 µg PEI per 1 µg DNA."
    ),
    "转染 DNA/PEI 默认参数": "Transfection DNA/PEI defaults",
    "复合物体积已包含 DNA/PEI 本身体积；这些是转染计算器的预填值。": (
        "Complex volume includes the DNA and PEI volumes themselves. "
        "These values prefill the transfection calculator."
    ),
    "每孔用量": "Per-vessel amounts",
    "母液体积": "Stock volume",
    "稀释液": "Diluent",
    "复合物体积": "Complex volume",
    "每孔细胞数": "Cells per well",
    "每 10⁶ cells DNA": "DNA per 10⁶ cells",
    "总量": "Total",
    "复合物": "Complex mixture",
    "建议配制": "Prepare",
    "含": "with",
    "余量": "overage",
    "相当于": "for",
    "只计算，未写入记录": "Calculated only; nothing recorded",
    "已保存为转染记录": "Saved as transfection record",
    "已载入转染默认参数": "Transfection defaults loaded",
    "已算出转染用量（只计算，未写入记录）": (
        "Transfection amounts calculated (not recorded)"
    ),
    "板型预设": "Plate preset",
    "（自定义）": "(custom)",
    "复合物体积口径": "Complex-volume convention",
    "最终总体积（含 DNA/PEI）": "Final total volume (incl. DNA/PEI)",
    "每管各加的稀释液": "Diluent added to each tube",
    "每管最终体积（含母液）": "Final volume per tube (with stock)",
    "DNA 管稀释液比例（%）": "DNA-tube diluent share (%)",
    "移液下限（µL）": "Min pipette volume (µL)",
    "一板多组（可选）": "Multiple groups on one plate (optional)",
    "添加分组": "Add group",
    "清除分组": "Clear groups",
    "分组留空时使用上方输入；每组可单独填孔数、每孔 DNA 与每孔复合物体积。": (
        "Blank group fields inherit the inputs above; each group can set its own "
        "well count, DNA per well and complex volume per well."
    ),
    "组名": "Group",
    "孔数": "Wells",
    "删除": "Remove",
    "每管稀释液": "Diluent per tube",
    "最终总体积": "Final total volume",
    "最终体积": "Final volume",
    "DNA 管": "DNA tube",
    "PEI 管": "PEI tube",
    "DNA 管体积": "DNA tube volume",
    "PEI 管体积": "PEI tube volume",
    "各组总计": "All groups",
    "各组按自己的配方单独配制；总量只用于核对。": (
        "Each group is prepared separately; totals are for checking only."
    ),
    "「最终总体积」已包含 DNA/PEI 本身体积；「每管稀释液」是 DNA 管与 PEI 管各加的稀释液；「每管最终体积」是两管各自达到的最终体积（含母液）。PEI:DNA 是质量比，例如 2 表示每 1 µg DNA 配 2 µg PEI。": (
        "“Final total volume” includes the DNA/PEI volumes themselves; "
        "“diluent per tube” is added to each tube; “final volume per tube” "
        "is the final volume of each tube including stock. PEI:DNA is a mass "
        "ratio; 2 means 2 µg PEI per 1 µg DNA."
    ),
    "这些是转染计算器的预填值；复合物体积口径填 final、per_tube 或 per_tube_final。": (
        "These prefill the transfection calculator; the complex-volume convention "
        "is final, per_tube or per_tube_final."
    ),
    "来源细胞批次": "Source cell batch",
    "（选择来源批次）": "(choose source batch)",
    "DNA 批号（可选）": "DNA lot (optional)",
    "PEI 批号（可选）": "PEI lot (optional)",
    "转染备注（可选）": "Transfection note (optional)",
    "转染后建立新批次（写入谱系）": (
        "Create a new batch after transfection (records lineage)"
    ),
    "保存本次转染（写入记录与谱系）": "Save this transfection (record & lineage)",
    "保存为转染记录": "Save as transfection record",
    "刷新转染记录": "Refresh transfection records",
    "最近转染记录": "Recent transfection records",
    "暂无转染记录": "No transfection records yet",
    "来源": "Source",
    "请先选择来源细胞批次": "Choose a source cell batch first",
    "读取转染记录失败：": "Failed to load transfection records: ",
    "保存转染记录失败：": "Failed to save transfection record: ",
    "正在保存转染记录…": "Saving transfection record…",
    "选择转染记录": "Transfection record",
    "（选择转染记录）": "(choose transfection record)",
    "分组": "Group",
    "转染效率（%，重复孔用逗号/空格分隔）": (
        "Transfection efficiency (%, replicates by comma/space)"
    ),
    "存活率（%，重复孔同上）": "Viability (%, replicates same)",
    "转染后小时数": "Hours after transfection",
    "测量方法": "Measurement method",
    "测量备注": "Measurement note",
    "转染效率与存活率": "Efficiency and viability",
    "转染实验方案（新页面）": "Transfection plans (new page)",
    "CHO 项目（新页面）": "CHO projects (new page)",
    "保存效率/存活率": "Save efficiency/viability",
    "打开操作卡": "Open work card",
    "DNA 管标签": "DNA tube label",
    "PEI 管标签": "PEI tube label",
    "暂无效率/存活率读数": "No efficiency/viability readings yet",
    "正常": "Normal",
    "警告": "Warning",
    "未通过": "Failed",
    "组": "Group",
    "效率": "Efficiency",
    "存活率": "Viability",
    "请先选择转染记录": "Choose a transfection record first",
    "请选择分组": "Choose a group",
    "转染效率与存活率至少填一项": (
        "Enter efficiency or viability (at least one)"
    ),
    "正在保存效率/存活率…": "Saving efficiency/viability…",
    "分组无效": "Invalid group",
    # 谱系
    "选一个批次作为根节点，向下展开后代。绿色=在养，蓝色=冻存，灰色=已用尽/已遗弃/污染/死亡。": (
        "Pick a batch as the root and expand its descendants. "
        "Green = active, blue = frozen, grey = consumed/discarded/contaminated/dead."
    ),
    "选择批次查看谱系": "Batch to expand",
    "展开谱系": "Expand",
    "刷新批次": "Reload",
    "显示层数": "Depth",
    "状态备注（可选）": "Status note (optional)",
    "单击树上的节点，查看那次传代的原始数据": "Click a node to see the record of that passage",
    "该次传代的记录": "Passage record",
    "来源：": "Upstream: ",
    # 状态
    "活跃": "Active",
    "已用尽": "Consumed",
    "已遗弃": "Discarded",
    "污染": "Contaminated",
    "死亡": "Dead",
    "已冻存": "Frozen",
    # 设置页
    "接种密度 C2（×10⁶ cells/mL）。留空表示该天沿用「默认」值。": (
        "Seeding density C2 (×10⁶ cells/mL). Leave blank to fall back to the default."
    ),
    "可靠度校验阈值（相对偏差 RD / 变异系数 CV）": "QC thresholds (RD / CV)",
    "批次编号": "Batch numbering",
    "可用占位符：{type} {cell_line} {passage} {date} {yy} {mm} {dd} {seq:02d} {operator}": (
        "Placeholders: {type} {cell_line} {passage} {date} {yy} {mm} {dd} {seq:02d} {operator}"
    ),
    "改动从「生效日期」起用于计算；更早日期的记录仍按当时配置。": (
        "Changes apply from the effective date; earlier records keep their snapshotted values."
    ),
    "保存设置": "Save",
    "重新加载": "Reload",
    "生效日期": "Effective date",
    "生效预览": "Effective preview",
    "暂无预览": "No preview",
    "数据复核": "Data review",
    "细胞操作": "Cell operations",
    "普通传代": "Passage",
    "生长实验": "Growth experiment",
    "标记完成": "Mark completed",
    "重新打开": "Reopen",
    "一次分装多瓶": "Split into multiple bottles",
    "添加一瓶": "Add a bottle",
    "条件/瓶标签": "Condition / bottle",
    "目标密度 C2（可空）": "Target density C2 (optional)",
    "配比(可空)": "Mix formula (optional)",
    "培养类型": "Culture type",
    "删除": "Remove",
    "下载标签": "Download label",
    "刷新实验": "Refresh experiments",
    "新建生长实验": "New growth experiment",
    "实验名称": "Experiment name",
    "开始时间": "Start time",
    "计划天数（可空）": "Planned days (optional)",
    "选择生长实验": "Pick a growth experiment",
    "瓶 / 分组": "Bottles / groups",
    "选择瓶/批次": "Pick a bottle/batch",
    "（暂无批次）": "(no batches)",
    "组别/条件": "Group / condition",
    "添加瓶": "Add bottle",
    "记录本次测量（同一天可以多次）": "Record measurements (multiple per day allowed)",
    "测量时间": "Measurement time",
    "本次备注": "Note",
    "保存本次测量": "Save measurements",
    "生长曲线": "Growth curve",
    "忽略未通过数据（Warning/Error）": "Ignore failed data (Warning/Error)",
    "纵轴": "Y axis",
    "线性": "Linear",
    "对数": "Log",
    "刷新曲线": "Refresh curve",
    "曲线图片加载失败；请检查绘图接口或刷新重试": (
        "Curve image failed to load; check the plot endpoint or retry"
    ),
    "选择待复核会话": "Pick a review session",
    "（先刷新）": "(refresh first)",
    "刷新": "Refresh",
    "跨实验统计": "Pool attempts",
    "用合并均值生成标签并记录": "Use pooled mean to label and record",
    "统计复核 CI 半宽": "CI half-width",
    "这里列出 /tmp 中同一父批次、同一计数日期暂存的 Warning/Error 尝试。累计 3 次后可跨实验统计；不会为了通过而删除其中任何一条。": (
        "Warning/Error attempts for the same parent batch and count date are "
        "temporarily stored in /tmp. After three attempts you can pool them; "
        "attempts are never dropped just to make the check pass."
    ),
    "周一 C2": "Mon C2",
    "周二 C2": "Tue C2",
    "周三 C2": "Wed C2",
    "周四 C2": "Thu C2",
    "周五 C2": "Fri C2",
    "周六 C2": "Sat C2",
    "周日 C2": "Sun C2",
    "默认 C2": "Default C2",
    "RD 正常上限": "RD normal max",
    "RD 警告上限": "RD warn max",
    "CV 正常上限": "CV normal max",
    "CV 警告上限": "CV warn max",
    "批次编号模板": "Batch ID template",
    "默认培养类型": "Default culture type",
    "标签图片加载失败：点右上角胶囊，把「浏览器地址」填成局域网 IP": (
        "Label image failed to load: open the status pill and set a LAN IP "
        "as the browser address"
    ),
    # 通用
    "使用解释器：": "Interpreter: ",
    "浏览器模式：": "Web mode: ",
}

# 运行时状态消息（含变量），按前缀匹配，避免给每个 f-string 编号
PREFIX_EN: dict[str, str] = {
    "已连接": "Connected",
    "连接失败": "Connection failed",
    # 后端连接相关
    "正在自动探测后端": "Auto-detecting backend",
    "已自动找到后端": "Backend found automatically: ",
    "没有扫描到后端服务": "No backend found",
    "正在扫描局域网": "Scanning LAN",
    "没有发现可用后端": "No usable backend found",
    "地址格式不对": "Invalid address",
    "地址已切换，但连不上": "Address applied, but cannot connect",
    "连接成功": "Connected",
    "正在测试": "Testing",
    "连不上": "Cannot reach",
    "可用：": "Available: ",
    "发现 ": "Found ",
    "已计算，尚未写入记录": "Calculated (not recorded yet)",
    "已记录，批次": "Recorded, batch",
    "已记录：批次": "Recorded: batch",
    "正在生成标签": "Generating label",
    "生成失败：": "Failed: ",
    "计算失败：": "Failed: ",
    "读取转染默认值失败：": "Failed to load transfection defaults: ",
    "未写入记录": "Not recorded",
    "下一个编号": "Next ID",
    "已展开": "Rendered",
    "批次": "Batch",
    "已标记为": "marked as",
    "已读取": "Loaded config for",
    "已保存，从": "Saved, effective",
    "已按预设「": "Applied preset “",
    "已保存转染记录": "Saved transfection record",
    "已保存读数：": "Saved measurement: ",
    "读取转染记录失败：": "Failed to load transfection records: ",
    "保存转染记录失败：": "Failed to save transfection record: ",
    "保存读数失败：": "Failed to save measurement: ",
    "保存失败": "Save failed",
    "读取设置失败": "Failed to load settings",
    "请先选择批次": "Pick a batch first",
    "没有填写任何设置项": "Nothing to save",
    "输入有误": "Invalid input",
    "请填写细胞系": "Cell line is required",
    "传代代次必须是整数": "Passage no. must be an integer",
    "还没有生成标签": "No label yet",
    "已打开标签下载": "Opened label download",
    "未通过": "Failed",
    "通过": "Passed",
    "该次传代": "This passage",
    # 密度规划
    "算法待接入：": "Algorithm not connected: ",
    "已算出建议目标密度": "Target density calculated; fill it into the passage form",
    "已把目标密度": "Filled target density",
    "计算失败": "Calculation failed",
    "还没有可用的目标密度": "No target density yet",
    "对数期密度上限必须大于下限": "Log-phase high must be greater than low",
    "请填写": "Please fill in ",
    "必须是数字": " must be a number",
    "必须大于 0": " must be greater than 0",
}


def t(text: str) -> str:
    """翻译静态文案。中文直接返回原文。"""
    if _current == "en":
        return EN.get(text, text)
    return text


def t_dynamic(text: str) -> str:
    """翻译带变量的状态消息：按最长前缀匹配替换开头，其余保持原样。"""
    if _current != "en":
        return text
    if text in EN:
        return EN[text]
    for prefix in sorted(PREFIX_EN, key=len, reverse=True):
        if text.startswith(prefix):
            return PREFIX_EN[prefix] + text[len(prefix):]
    return text
