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
    "工作台": "Workspace",
    "细胞培养工作台": "Cell culture workspace",
    "批次与目标": "Batch & target",
    "分装与培养": "Split & culture",
    "记录信息": "Record info",
    "选批次、填计数，计算配方并生成标签。结果会显示在右侧。": (
        "Pick a batch, enter counts, calculate and generate the label. "
        "Results appear on the right."
    ),
    "等待计算结果": "Waiting for calculation",
    "暂无标签": "No label yet",
    "填好左侧的批次和计数后，点击「计算配方」，这里会显示 QC 结论和传代配方。": (
        "Fill in the batch and counts on the left, then click Calculate to see "
        "QC and the passage recipe here."
    ),
    "生成标签并记录后，这里会显示 20 × 10 mm 标签预览和下载地址。": (
        "Generate a label and record to see the 20 × 10 mm preview and download URL here."
    ),
    "批次谱系": "Lineage",
    "高级设置": "Settings",
    "⚙ 设置": "⚙ Settings",
    "返回传代": "Back",
    "SplitMate": "SplitMate",
    # 传代输入
    "父批次（先选这个，会自动带出细胞系与代次）": "Parent batch (pick first — fills cell line & passage)",
    "父批次": "Parent batch",
    "先选这个，会自动带出细胞系与代次": (
        "Pick this first; cell line and passage fill automatically"
    ),
    "先选父批次，系统会自动带出细胞系与代次；首次传代可留空。": (
        "Pick a parent batch to fill cell line and passage; leave blank for a first passage."
    ),
    "细胞系": "Cell line",
    "传代代次": "Passage no.",
    "操作日期": "Date",
    "目标体积 V2 (mL)": "Target volume V2 (mL)",
    "计数结果（空格或逗号分隔，单位 10⁶ cells/mL）": "Counts (space/comma separated, ×10⁶ cells/mL)",
    "计数结果（×10⁶ cells/mL）": "Counts (×10⁶ cells/mL)",
    "空格或逗号分隔，例如 2.50 2.60 2.45": (
        "Separate with spaces or commas, e.g. 2.50 2.60 2.45"
    ),
    "空格或逗号分隔，系统按 RD / CV 判定这次计数是否可用。": (
        "Separate with spaces or commas; RD / CV are checked automatically."
    ),
    "目标密度 C2": "Target density C2",
    "目标密度 C2（留空则用工艺表）": "Target density C2 (blank = protocol)",
    "配比文本": "Mix text",
    "留空自动生成": "Blank = auto-generate",
    "配比文本（留空自动生成）": "Mix text (blank = auto)",
    "添加物": "Additive",
    "培养类型（填进编号的 {type}）": "Culture type (fills {type})",
    "填进编号的 {type}": "Fills {type} in the batch ID",
    "默认按单瓶计算；需要一次分装多瓶时勾选下方选项。": (
        "Single bottle by default; tick the option below to split into several bottles."
    ),
    "这些信息会写进批次记录；备注和操作人可留空。": (
        "These fields are saved with the batch; operator and note are optional."
    ),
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
    "已保存 ": "Saved ",
    " 条测量（": " measurements (",
    "已创建": "created",
    "终体积 ": "Final volume ",
    "质粒：": "Plasmids: ",
    "错误：": "Error: ",
    "密度 ": "Density ",
    "活率 ": "Viability ",
    "直径 ": "Diameter ",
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
    "项目": "Projects",
    "计数": "Counts",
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
    # 新增 Flet 页面（项目/计数/方案/密度/过程）与边界文案
    "方案": "Plans",
    "标签": "Label",
    "已连接": "Connected",
    "批次": "Batch",
    "（无 / 首次传代）": "(none / first passage)",
    "（首次传代）": "(first passage)",
    "（无，首次传代）": "(none, first passage)",
    "（选择待复核会话）": "(select review session)",
    "（不绑定批次）": "(no batch)",
    "1–3 个实验组": "1–3 experiment groups",
    "A4 操作表（Flet 打印）": "A4 sheet (Flet print)",
    "DNA 稀释液占比 %": "DNA diluent share %",
    "PEI 母液 mg/mL": "PEI stock (mg/mL)",
    "保存复测结果": "Save recount result",
    "保存当前条件的过程读数": "Save process readings for this condition",
    "保存计数并重算": "Save count & recalculate",
    "保存项目": "Save project",
    "刷新方案列表": "Refresh plans",
    "刷新计数列表": "Refresh counts",
    "刷新项目列表": "Refresh projects",
    "原始计数（空格/逗号分隔，10⁶ cells/mL）": "Raw counts (space/comma separated, ×10⁶ cells/mL)",
    "取消": "Cancel",
    "可用悬液 mL（可选）": "Available stock (mL, optional)",
    "可用细胞悬液 mL": "Available cell stock (mL)",
    "固定 SOP": "Fixed SOP",
    "固定 SOP（写入方案备注）": "Fixed SOP (written to plan note)",
    "培养基批号": "Media lot",
    "基础计数": "Basic counts",
    "复合物体积 mL": "Complex volume (mL)",
    "复测密度": "Recount density",
    "多次测量": "Repeated measurements",
    "如 2.45 2.50 2.40 2.48": "e.g. 2.45 2.50 2.40 2.48",
    "孔板": "Plate",
    "实测密度 ×10⁶ cells/mL": "Measured density (×10⁶ cells/mL)",
    "实测密度（可后填）": "Measured density (optional later)",
    "实验日期": "Experiment date",
    "实验设计宽表 CSV（可粘贴或选择文件）": "Design CSV (paste or choose file)",
    "实验设计（宽表 CSV）": "Experimental design (wide CSV)",
    "容器名称": "Vessel name",
    "容器类型": "Vessel type",
    "密度": "Density",
    "密度容差 ×10⁶ cells/mL": "Density tolerance (×10⁶ cells/mL)",
    "密度容差": "Density tolerance",
    "导入 CSV 并创建方案": "Import CSV & create plan",
    "导入日期": "Import date",
    "导入生长测量": "Import growth measurement",
    "导入过程测量": "Import process measurement",
    "导出 CSV": "Export CSV",
    "导出 XLSX": "Export XLSX",
    "带入传代表单": "Use in passage form",
    "当前有目标密度需要操作或等待复测；请在下方确认/填写。": "Some target densities need action or recount; confirm/enter below.",
    "录入计数后，按目标密度显示稀释/浓缩、确认与复测。": "After a count, dilution/concentration, confirmation and recount are shown per target density.",
    "打开方案": "Open plan",
    "批次前缀": "Batch prefix",
    "批次号数量": "Number of batch IDs",
    "搜索目标：模块 / 项目 / 操作": "Search targets: module / project / action",
    "摇床": "Shaker",
    "收获天数": "Harvest days",
    "新建/导入方案": "New / import plan",
    "新建转染方案": "New transfection plan",
    "新建项目": "New project",
    "方案列表、新建导入、计数/密度、过程与操作表均在 Flet 中。": "Plan list, new/import, count/density, process and sheet are all in Flet.",
    "方案名称（可留空）": "Plan name (optional)",
    "方案备注": "Plan note",
    "方案没有条件": "Plan has no conditions",
    "方案级默认参数（CSV 中可逐条件覆盖）": "Plan-level defaults (per-condition override in CSV)",
    "替换条件并重算": "Replace conditions & recalculate",
    "替换条件（高级）": "Replace conditions (advanced)",
    "最小移液 µL": "Min pipette (µL)",
    "最近基础计数": "Recent basic counts",
    "条件与配方": "Conditions & recipes",
    "来源批次": "Source batch",
    "来源批次（可选）": "Source batch (optional)",
    "查看": "View",
    "查看项目": "View project",
    "样品名（可选）": "Sample name (optional)",
    "样本次序号（可空）": "Sample no. (optional)",
    "母液 µg/µL": "Stock (µg/µL)",
    "每条件管数": "Vessels per condition",
    "每管宿主培养基 mL": "Host medium per vessel (mL)",
    "每管悬液 mL": "Suspension per vessel (mL)",
    "没有匹配的操作": "No matching actions",
    "活率 %": "Viability %",
    "活率 %（可选）": "Viability % (optional)",
    "测量日期": "Measurement date",
    "添加一次测量": "Add measurement",
    "添加质粒": "Add plasmid",
    "状态": "Status",
    "生成该组方案": "Generate plan for this group",
    "生物反应管": "Bioreactor tube",
    "目的基因": "Target gene",
    "直径 µm": "Diameter µm",
    "直径 µm（可选）": "Diameter µm (optional)",
    "确认已执行并记录": "Confirm executed & log",
    "移除": "Remove",
    "细胞代次（可选）": "Cell passage (optional)",
    "细胞系（可选）": "Cell line (optional)",
    "细胞系（必填）": "Cell line (required)",
    "编辑": "Edit",
    "编辑项目": "Edit project",
    "补料比例（总体积）": "Feed ratio (of total volume)",
    "计划日期": "Planned date",
    "计数日期": "Count date",
    "计数时间（可选）": "Count time (optional)",
    "计数结果": "Count result",
    "计算并保存基础计数": "Calculate & save basic count",
    "记录备注": "Record note",
    "质粒名称": "Plasmid name",
    "质粒组分（1..N）": "Plasmids (1..N)",
    "质量比": "Mass ratio",
    "转染前密度调整": "Pre-transfection density adjustment",
    "转染实验方案": "Transfection plans",
    "转染实验方案（Flet）": "Transfection plans (Flet)",
    "转染方案": "Transfection plans",
    "转染日期": "Transfection date",
    "过程追踪": "Process tracking",
    "过量 %": "Overage %",
    "返回方案": "Back to plan",
    "返回方案列表": "Back to plans",
    "返回项目列表": "Back to projects",
    "还没有多次测量": "No repeated measurements yet",
    "还没有转染实验方案": "No transfection plans yet",
    "还没有项目": "No projects yet",
    "选择 CSV 文件": "Choose CSV file",
    "选择条件": "Select condition",
    "选择条件 CSV 文件": "Choose condition CSV",
    "选择设计 CSV 文件": "Choose design CSV",
    "重新导入条件 CSV（替换现有条件）": "Re-import condition CSV (replace conditions)",
    "长表 CSV（一行一个条件-质粒组合）": "Long CSV (one condition-plasmid per row)",
    "长表：一行一个条件-质粒组合；同一 condition_id 的多行表示共转染。": "Long format: one condition-plasmid per row; multiple rows with the same condition_id are co-transfected.",
    "阶段": "Stage",
    "项目名称": "Project name",
    "项目备注": "Project note",
    "项目级 1..N 质粒列表；质量比自动归一，宽表总 DNA 按比例拆分。": "Project-level 1..N plasmids; ratios are normalized and total DNA is split by ratio.",
    # 谱系 / 复核 / 过程字段
    "活跃": "Active",
    "已用尽": "Consumed",
    "已遗弃": "Discarded",
    "污染": "Contaminated",
    "死亡": "Dead",
    "已冻存": "Frozen",
    "标记": "Mark",
    "选一个批次作为根节点，向下展开后代。绿色=在养，蓝色=冻存，灰色=已用尽/已遗弃/污染/死亡。": (
        "Pick a batch as the root and expand its descendants. "
        "Green=active, blue=frozen, gray=consumed/discarded/contaminated/dead."
    ),
    "【当前】": "Current: ",
    "【来源】": "Origin: ",
    "【后代】": "Descendants: ",
    "【后代】（暂无）": "Descendants: (none)",
    "读取待复核数据失败：": "Failed to load pending data: ",
    "暂无待复核数据：Warning/Error 的计数会暂存在这里": (
        "No pending data: Warning/Error counts are stored here temporarily"
    ),
    "请先选择一个待复核会话": "Select a review session first",
    "统计失败：": "Analysis failed: ",
    "记录失败：": "Record failed: ",
    "统计复核没有写入记录": "Statistical review was not recorded",
    "次": "times",
    "D1 密度": "D1 density",
    "D1 活率 %": "D1 viability %",
    "D1 直径 µm": "D1 diameter µm",
    "D1 时间": "D1 time",
    "D3-5 密度": "D3-5 density",
    "D3-5 活率 %": "D3-5 viability %",
    "D3-5 直径 µm": "D3-5 diameter µm",
    "D3-5 时间": "D3-5 time",
    "收获密度": "Harvest density",
    "收获活率 %": "Harvest viability %",
    "收获直径 µm": "Harvest diameter µm",
    "收获时间": "Harvest time",
    "收获": "Harvest",
    "表达量 mg/L": "Titer mg/L",
    "纯度 %": "Purity %",
    "补料体积 mL": "Feed volume mL",
    # 谱系详情 / 复核明细
    "批次 ": "Batch ",
    "创建 ": "Created ",
    "　备注 ": "  Note ",
    "最近动作 ": "Latest action ",
    "（这条批次没有关联的传代计算记录）": "(no passage record for this batch)",
    "计数 ": "Counts ",
    "　平均 ": "  Mean ",
    "判定 ": "Verdict ",
    "目标 C2=": "Target C2=",
    "　目标体积 V2=": "  Target volume V2=",
    "原液 V1=": "Stock V1=",
    "　补加培养基 ": "  Medium added ",
    "条件 ": "Condition ",
    "标签 ": "Label ",
    "标签文件 ": "Label file ",
    "均值=": "mean=",
    "原始计数: ": "Raw counts: ",
    "已累计 ": "Accumulated ",
    " 次，可点击「跨实验统计」": " times; click Statistical review",
    " 次，还需 ": " times; need ",
    " 次": " times",
    "统计复核通过": "Statistical review passed",
    "统计复核有警告": "Statistical review has warnings",
    "统计复核不可用": "Statistical review unavailable",
    "（合并 ": " (merged ",
    " 次尝试，n=": " attempts, n=",
    "合并均值 ": "Merged mean ",
    "95% CI：样本太少，无法计算": "95% CI: too few samples to compute",
    "相对半宽 ": "Relative half-width ",
    "（上限 ": " (limit ",
    "相对半宽：无法计算": "Relative half-width: cannot compute",
    "　离散度：": "  dispersion: ",
    "未命名": "Unnamed",
    "　补加培养基=": "  medium=",
    "按合并均值：V1=": "Using merged mean: V1=",
    "结论：仍不可用，请继续计数、重数，或明确选择强制记录": "Conclusion: still unusable; continue counting or choose force record",
    "已算出合并结果，可确认后生成标签并记录": "Merged result computed; confirm to label and record",
    "合并结果仍不可用，不能按统计复核记录": "Merged result still unusable; cannot record as statistical review",
    "已展开 ": "Rendered ",
    " 个批次": " batches",
    "第 ": "Bottle ",
    " 瓶（": " (",
    "）：": "): ",
    # 设置页配置名与提示
    "如 2.50 2.60 2.45": "e.g. 2.50 2.60 2.45",
    "如 HEK293": "e.g. HEK293",
    "如 6 孔板": "e.g. 6-well plate",
    "如 1e6": "e.g. 1e6",
    "如 2 = 1:2": "e.g. 2 = 1:2",
    "节点编号, 细胞密度, DNA用量, mDNA:mPEI": "Condition ID, density, DNA dose, mDNA:mPEI",
    "扩增 / 转染": "Expansion / Transfection",
    "转染容器/板型": "Transfection vessel/format",
    "转染每孔 DNA (µg)": "DNA per vessel (µg)",
    "DNA 母液 (µg/µL)": "DNA stock (µg/µL)",
    "PEI 母液 (mg/mL)": "PEI stock (mg/mL)",
    "每孔复合物体积 (mL)": "Complex volume per vessel (mL)",
    "复合物体积口径 (final/per_tube)": "Complex volume mode (final/per_tube)",
    "DNA 管稀释液比例 (%)": "DNA tube diluent share (%)",
    "移液下限 (µL)": "Min pipette (µL)",
    "转染损耗余量 (%)": "Transfection overage (%)",
    "改动从「生效日期」起用于计算；更早日期的记录仍按当时配置。": (
        "Changes apply from the effective date; earlier records keep their historical configuration."
    ),
    "暂无预览": "No preview",
    "已读取 ": "Loaded ",
    " 生效的配置": " effective configuration",
    "已保存，从 ": "Saved, effective from ",
    " 起生效": " onward",
    # 生长实验详情
    " 瓶": " vessels",
    "还没有生长实验": "No growth experiments yet",
    "请选择一个生长实验": "Select a growth experiment",
    "读取生长实验详情失败：": "Failed to load growth experiment details: ",
    "读取详情失败：": "Failed to load details: ",
    "开始 ": "Started ",
    "计划 ": "Planned ",
    " 天": " days",
    "还没有瓶，先添加": "No vessels yet; add one first",
    "还没有测量记录": "No measurements yet",
    "均值 ": "Mean ",
    "（暂无可用批次）": "(no available batches)",
    "绘图接口待接入（见 docs/growth-plot-interface.md）": "Plot endpoint not connected (see docs/growth-plot-interface.md)",
    "已请求曲线（纵轴：": "Curve requested (axis: ",
    # 新 Flet 页面动态片段
    "项目 #": "Project #",
    "方案 #": "Plan #",
    "细胞系 ": "Cell line ",
    " 组": " groups",
    " 方案": " plans",
    "已执行": "Executed",
    "未执行": "Not executed",
    "已记录": "Recorded",
    "待执行": "Pending",
    "待计数": "Pending count",
    " 条件": " conditions",
    " 质粒行 · ": " plasmid rows · ",
    "已保存为转染记录": "Saved as transfection record",
    " 质粒行": " plasmid rows",
    "第": "Group ",
    "组": "",
    "细胞系：": "Cell line: ",
    "操作人：": "Operator: ",
    "容器：": "Vessel: ",
    "每管悬液 ": "Suspension/vessel ",
    " mL · 密度容差 ±": " mL · Density tolerance ±",
    "质量比 ": "Mass ratio ",
    "宽表设计 ": "Design ",
    " 个条件 · 备注：": " conditions · Note: ",
    " 个": "",
    " · 代次 ": " · Passage ",
    " · 培养基 ": " · Media ",
    " · 摇床 ": " · Shaker ",
    " 条件 · ": " conditions · ",
    "项目 ": "Project ",
    "转染过程追踪 · 方案 #": "Process tracking · Plan #",
    " 条多次测量": " repeated measurements",
    "当前 ": "Current ",
    "目标 ": "Target ",
    " · 容差 ±": " · Tolerance ±",
    "密度调整日志（": "Density adjustment log (",
    " 条）": ")",
    "基础计数 #": "Basic count #",
    " 已保存": " saved",
    "已从基础计数 #": "From basic count #",
    " 带出计数值": " count applied",
    " 没有原始计数": " has no raw counts",
    " · 目标 ": " · Target ",
    " · 原 ": " · from ",
    " · 复测 ": " · recount ",
    "条件 ": "Condition ",
    "错误 ": "Errors ",
    "悬液缺口 ": "Stock shortfall ",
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
    # 新增 Flet 页面的状态消息
    "读取项目失败：": "Failed to load projects: ",
    "读取项目表单默认值失败：": "Failed to load project form defaults: ",
    "读取项目编辑表单失败：": "Failed to load project edit form: ",
    "保存项目失败：": "Failed to save project: ",
    "生成方案失败：": "Failed to generate plan: ",
    "读取转染方案失败：": "Failed to load transfection plans: ",
    "读取方案默认值失败：": "Failed to load plan defaults: ",
    "创建转染方案失败：": "Failed to create transfection plan: ",
    "读取方案失败：": "Failed to load plan: ",
    "保存计数失败：": "Failed to save count: ",
    "确认密度操作失败：": "Failed to confirm density action: ",
    "保存复测失败：": "Failed to save recount: ",
    "保存为转染记录失败：": "Failed to save transfection record: ",
    "重新导入条件失败：": "Failed to re-import conditions: ",
    "读取过程追踪失败：": "Failed to load process tracking: ",
    "保存过程读数失败：": "Failed to save process readings: ",
    "添加测量失败：": "Failed to add measurement: ",
    "删除测量失败：": "Failed to delete measurement: ",
    "读取基础计数失败：": "Failed to load basic counts: ",
    "保存基础计数失败：": "Failed to save basic count: ",
    "导入生长测量失败：": "Failed to import growth measurement: ",
    "导入过程测量失败：": "Failed to import process measurement: ",
    "文件选择失败：": "File selection failed: ",
    "读取文件失败：": "Failed to read file: ",
    "CSV 不是 UTF-8 文本：": "CSV is not UTF-8: ",
    "CSV 文件为空": "CSV file is empty",
    "已生成方案 #": "Generated plan #",
    "已保存计数并重算": "Count saved and recalculated",
    "已确认密度操作，请复测": "Density action confirmed; recount next",
    "复测密度已保存": "Recount saved",
    "已替换条件并重算": "Conditions replaced and recalculated",
    "过程读数已保存": "Process readings saved",
    "测量已保存": "Measurement saved",
    "测量已删除": "Measurement deleted",
    "当前客户端缺少 A4 渲染器": "A4 renderer unavailable in this client",
    "方案不存在": "Plan not found",
    "没有可保存的计数内容": "Nothing to save",
    "请选择来源批次": "Select a source batch",
    "请粘贴长表 CSV": "Paste long-form CSV",
    "已保存为转染记录 #": "Saved as transfection record #",
    "当前 Flet 版本不支持文件选择，请直接粘贴 CSV": "This Flet version cannot select files; paste CSV instead",
    "CSV 文件为空": "CSV file is empty",
    "复测密度必须是数字": "Recount density must be a number",
    "已载入设计 CSV 文件": "Design CSV loaded",
    "已载入条件 CSV 文件": "Condition CSV loaded",
    "已载入新方案条件 CSV 文件": "New-plan condition CSV loaded",
    # 生长实验状态
    "读取生长实验失败：": "Failed to load growth experiments: ",
    "新建生长实验失败：": "Failed to create growth experiment: ",
    "添加瓶失败：": "Failed to add vessel: ",
    "保存测量失败：": "Failed to save measurement: ",
    "更新生长实验状态失败：": "Failed to update growth experiment status: ",
    "请填写实验名称、细胞系和开始时间": "Enter experiment name, cell line and start time",
    "计划天数必须是整数": "Planned days must be an integer",
    "请先选择生长实验": "Select a growth experiment first",
    "请选择要加入的瓶/批次": "Select a vessel/batch to add",
    "请至少填写一瓶的计数值": "Enter counts for at least one vessel",
    "已添加瓶：": "Vessel added: ",
    "生长实验状态已改为 ": "Growth experiment status changed to ",
    # 批次谱系 / 传代提醒
    "传代提醒": "Passage reminders",
    "批次谱系图": "Lineage graph",
    "今日没有待传代批次": "No batches due today",
    "有批次到达工艺表中的传代日时，会在这里列出。": (
        "Batches reaching a scheduled passage day are listed here."
    ),
    "按工艺表中的 C2 星期推算传代日。": (
        "Passage days are derived from the configured C2 weekday schedule."
    ),
    "未配置传代日：请在高级设置里填写 C2 星期。": (
        "No passage days configured: set C2 weekdays in Settings."
    ),
    "读取传代提醒失败：": "Failed to load passage reminders: ",
    "读取批次失败：": "Failed to load batch: ",
    "当前操作批次：未选择": "Selected batch: none",
    "当前操作批次：": "Selected batch: ",
    "传代日：": "Passage days: ",
    "批待传代": "due",
    "今日": "Today",
    "已超期 ": "Overdue ",
    "已培养 ": "In culture ",
    " 天": " d",
    "传代日 ": "Passage date ",
    "V 去传代": "V - Passage",
    "X 标记": "X - Mark",
    "标记批次 ": "Mark batch ",
    "选择新的批次状态：": "Choose a new batch status:",
    "已带入父批次 ": "Parent batch loaded: ",
    "周一": "Mon",
    "周二": "Tue",
    "周三": "Wed",
    "周四": "Thu",
    "周五": "Fri",
    "周六": "Sat",
    "周日": "Sun",
    # 基础计数 / 紧凑字段
    "原始计数（×10⁶ cells/mL）": "Raw counts (×10⁶ cells/mL)",
    "空格或逗号分隔，例如 2.45 2.50 2.40 2.48": (
        "Separate with spaces or commas, e.g. 2.45 2.50 2.40 2.48"
    ),
    "活率 %": "Viability %",
    "直径 µm": "Diameter µm",
    "计划天数": "Planned days",
    "细胞代次": "Cell passage",
    "样本次序号": "Sample no.",

    "平均密度 ": "Mean density ",
    "目标体积 V2=": "Target volume V2=",
    "补加培养基 ": "Medium added ",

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
