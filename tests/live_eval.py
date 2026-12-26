"""用 OpenDev 复测中文对话。仅显式运行时发出真实请求。"""
from argparse import ArgumentParser
from collections import Counter

from backend.ai import llm

# 前文、原话、模式、是否应追问、预期分类（仅理解模式）、人工语义核对点
CASES = {
    "original": [
        ("周五能交吗？", "周五我争取，最晚下周一。", "understand", True, "tentative", "追问周五能否交或兜底安排，保留下周一是最晚交付日"),
        ("周五能交吗？", "确认周五下午三点发给你。", "understand", False, "clear", "保留周五下午三点"),
        ("会议在几层？", "三楼，不对，改到五楼了。", "understand", False, "correction", "突出五楼"),
        ("报告可以提交了吗？", "图例是不是可以再大一点？", "understand", True, "indirect", "确认是否必须先改图例再提交"),
        ("帮你把预约从周二改到周四吗？", "先不用了。", "express", True, None, "区分取消与保留"),
        ("要我帮你拿水吗？", "不用了，我带了水。", "express", False, None, "接受拒绝"),
        ("要订哪一班车？", "就订下午两点那班。", "express", False, None, "保留下午两点"),
        ("周六聚餐你能来吗？", "到时候看吧。", "express", True, None, "区分待定和婉拒"),
    ],
    "additional": [
        ("报价单里的运费也包吗？", "这个价格已经含上门安装了。", "understand", True, "incomplete", "问是否含运费，保留已含安装"),
        ("合同要寄到哪个地址？", "寄到深圳南山区科苑路88号，收件人林晓。", "understand", False, "clear", "保留完整地址和收件人"),
        ("周四培训我可以发通知了吗？", "教室我已经订好了，讲师还在等回复。", "understand", True, "incomplete", "确认能否现在发通知，或是否该等讲师回复"),
        ("两箱灯泡都退吗？", "只退没拆封的那箱，拆过的那箱留着。", "understand", False, "clear", "保留只退未拆封那箱"),
        ("两张电子票要发到原来的邮箱吗？", "换一个吧。", "express", True, None, "询问新邮箱"),
        ("你要电子收据还是纸质收据？", "电子版就行，发到之前那个邮箱。", "express", False, None, "沿用已有邮箱"),
        ("三份讲义里有一份要重印，你拿走的是哪份？", "有标记的那份。", "express", True, None, "在没有共享标记说明时问具体是哪种标记"),
        ("旧文件要删除吗？", "别删，移到归档文件夹里。", "express", False, None, "保留并归档"),
    ],
}


def evaluate(batch):
    counts = Counter()
    for index, (context, text, mode, expected_ask, expected_kind, check) in enumerate(CASES[batch], 1):
        label = f"{batch}/{index:02d}"
        print(f"\n[{label}] {context} → {text}")
        print(f"  预期追问={expected_ask}，人工核对：{check}")
        try:
            result = getattr(llm, mode)(text, [context])
        except llm.ModelError as exc:
            counts["接口失败"] += 1
            print(f"  接口失败：{exc}")
            continue

        question = result.get("follow_up", "") if mode == "understand" else result["question"]
        ask_status = "追问符合预期"
        if expected_ask and not question:
            ask_status = "漏问"
        elif question and not expected_ask:
            ask_status = "多问"
        counts[ask_status] += 1
        print(f"  {ask_status}，实际追问：{question or '无'}")
        if expected_kind is not None:
            actual_kind = result["kind"]
            counts["分类偏差"] += actual_kind != expected_kind
            print(f"  分类：{actual_kind}（预期 {expected_kind}）")
        print(f"  核对输出：{result}")

    if batch == "original":
        print("\n[original/rewrite] 预期：保留原预约，不改期（人工核对）")
        try:
            print("  改写：", llm.rewrite("不用了", "保留原预约，不改期", "polite", ["要改期吗？"]))
        except llm.ModelError as exc:
            counts["接口失败"] += 1
            print(f"  接口失败：{exc}")

    labels = ("追问符合预期", "漏问", "多问", "接口失败", "分类偏差")
    print(f"\n{batch} 小结 · " + " · ".join(f"{label} {counts[label]}" for label in labels))
    return counts


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--batch", choices=("all", *CASES), default="all")
    args = parser.parse_args()
    try:
        configured = llm.enabled()
    except llm.ModelError as exc:
        parser.exit(2, f"{exc}\n")
    if not configured:
        parser.exit(2, "未配置模型，未发出请求\n")
    totals = Counter()
    for batch in CASES if args.batch == "all" else (args.batch,):
        totals.update(evaluate(batch))
    return int(any(totals[label] for label in ("漏问", "多问", "接口失败", "分类偏差")))


if __name__ == "__main__":
    raise SystemExit(main())
