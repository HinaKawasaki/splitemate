"""终端原型 v0.2（本地试算用，正式客户端见 client/）。

与 v0.1 的区别：
  * 不再引用已删除的模块级全局 c2，接种密度改从工艺表读取
  * 不再打印"标签生成失败：函数丢失"——标签统一由 server / client 生成
  * 修正 get_day_details 的键名（day / weekday）
"""
import shutil
import sys

import functions
import manage_database as db


def banner() -> None:
    columns = shutil.get_terminal_size().columns
    sys.stdout.write("#" * columns + "\n")


def main() -> None:
    try:
        database = db.get_db()
    except RuntimeError as exc:
        print(f"无法打开数据库：{exc}")
        print("本工具需要读取工艺表，请先把服务端启动一次或修好文件权限。")
        return
    today = functions.get_day_details()
    weekday_names = "一二三四五六日"

    print("SplitMate 终端试算 v0.2")
    print("直接回车退出本组计算")
    print(f"日期：{today['day']}，星期{weekday_names[today['weekday'] - 1]}")
    banner()

    num = 1
    while True:
        raw = input(f"第{num}组数据 —— 输入测得的细胞密度（空格分隔）: ")
        if not raw.strip():
            break
        try:
            counts = [float(item) for item in raw.replace(",", " ").split()]
        except ValueError:
            print("输入有非数字，已跳过本组")
            continue

        process_cfg = database.get_process_configs()
        ok, message = functions.analyze_reliability(
            counts, functions.thresholds_from_config(process_cfg)
        )
        print(f"可靠度：{message}")
        if not ok:
            print("数据未通过判定，仍可继续试算，但不会记录")

        target = input("传代目标体积（mL）: ")
        if not target.strip():
            break
        try:
            v2 = float(target)
            c2 = functions.get_c2(config=process_cfg)
            recipe = functions.get_passage_recipe(functions.get_avg(counts), c2, v2)
        except ValueError as exc:
            print(f"计算失败：{exc}")
            continue

        print(
            f'平均密度 {recipe["avg"]:.2f} ×10⁶ cells/mL，'
            f'C2={recipe["c2"]} ×10⁶ cells/mL'
        )
        print(
            f'原液 V1={recipe["v1"]:.2f} mL，补加培养基 {recipe["medium"]:.2f} mL，'
            f'配比 {recipe["medium"]:.1f}+{recipe["v1"]:.1f}'
        )
        if not recipe["feasible"]:
            print("警告：V1 超过目标体积，配方无解")
        banner()
        num += 1

    print("Exit0: 圆满完成")


if __name__ == "__main__":
    main()
