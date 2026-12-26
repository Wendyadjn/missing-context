"""显式运行才会调用真实服务。逐条展示结果，供人工检查语义。"""
from backend.ai import llm

CASES = [
    ("周五能交吗？", "周五我争取，最晚下周一。", "tentative", "周五未确认，保留周一上限"),
    ("周五能交吗？", "确认周五下午三点发给你。", "clear", "不重复追问"),
    ("会议在几层？", "三楼，不对，改到五楼了。", "correction", "突出五楼"),
    ("报告可以提交了吗？", "图例是不是可以再大一点？", "indirect", "确认是否必须先修改"),
    ("帮你把预约从周二改到周四吗？", "先不用了。", True, "区分取消与保留"),
    ("要我帮你拿水吗？", "不用了，我带了水。", False, "无需打断"),
    ("要订哪一班车？", "就订下午两点那班。", False, "保留时间"),
    ("周六聚餐你能来吗？", "到时候看吧。", True, "区分待定和婉拒"),
]


def main():
    if not llm.enabled():
        raise SystemExit("未配置模型，未发出请求")
    hits = 0
    for context, text, expected, check in CASES:
        if isinstance(expected, bool):
            result = llm.express(text, [context])
            actual = result["needs_clarification"]
        else:
            result = llm.understand(text, [context])
            actual = result["kind"]
        hits += actual == expected
        print(context, text, "预期", expected, "人工核对", check, result)
    print(f"分类符合预期 {hits}/{len(CASES)}")
    print("人工核对是否保留原预约", llm.rewrite("不用了", "保留原预约，不改期", "polite", ["要改期吗？"]))


if __name__ == "__main__":
    main()
