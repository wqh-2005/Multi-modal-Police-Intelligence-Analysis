"""唯一的提示词模板。

三种方法（direct / text_rag / graph_rag）共用同一套任务要求与输出格式，
只有 ``context`` 不同。**修改本文件会同时影响三组回答，必须先沟通。**

输出被强制为三行，是为了让 ``answerer.py`` 能把自由文本解析成可评分的
``predicted_category`` 与 ``cited_evidence_ids``。
"""
from __future__ import annotations

import argparse
import re

from experiments.KEO.configs import config

_TEMPLATE = """你是反诈研判助手。请阅读案情，完成三件事：判断诈骗类型、指出证据、提出应对措施。

【诈骗类型（必须从下列选项中选一个，原样输出）】
{categories}

【输出格式（严格照此三行，不要额外说明）】
类型判定：<上面 11 类中的一个>
证据说明：<用到的资料编号，如 E001、E003；没有资料就写“无”>
应对措施：<1. … 2. … 3. …>

【案情】
{question}

【参考资料】
{context}
"""

# 可选的附加规则：只在 KEO_PROMPT_VARIANT=strict 时追加。
# 目的：检索证据与案情矛盾时不让证据反向带偏判断。
# 三方法共用同一模板，因此启用后必须三方法同批重跑，保证公平。
_STRICT_RULE = """
【判断优先级】
请以【案情】中的事实为主要依据；【参考资料】仅用于印证。
若参考资料与案情在关键事实上矛盾（例如受害人是否真的购买商品、是否收到返利、是否接到自称客服的电话），
以案情为准，不要因为参考资料而改变判断；此时证据说明写“无”。
"""

# 类别判别要点：只在 KEO_PROMPT_VARIANT=defs 时替换掉纯类名清单。
# 依据是 1000 题实测的混淆方向（虚假购物/投资理财/电商客服三者互混、虚假征信与贷款互混）。
_CLASS_NOTES = {
    "刷单返利类": "以“做任务/刷单/点赞返利”为名，先小额返利获取信任，再要求大额充值后不返",
    "冒充电商物流客服类": "对方自称电商或物流客服，以订单异常、理赔、退款、取消会员为由，索要验证码或要求转账",
    "虚假网络投资理财类": "以投资、理财、炒股、虚拟币高回报为诱饵，在平台充值后无法提现",
    "虚假贷款类": "以低息贷款、提升额度为名，放款前先收手续费、保证金、解冻费",
    "虚假征信类": "以征信有污点、需清理征信、注销校园贷/网贷记录为由，要求转账或先贷款再转出",
    "虚假购物服务类": "受害人作为买家购买商品或服务，付款后不发货、不提供服务，或被诱导私下交易；"
                       "没有投资回报承诺，也不是接到客服电话",
    "冒充公检法及政府机关类": "对方自称公安、检察院、法院或政府部门，以涉嫌洗钱、通缉、案件调查施压",
    "冒充领导熟人类": "对方冒充领导、同事、亲友，以急需用钱、帮忙转账、代付为由",
    "网络游戏产品虚假交易类": "围绕游戏账号、装备、点卡、代练的虚假交易",
    "网络婚恋、交友类": "以婚恋交友建立关系，之后诱导投资、借款或转账",
    "其它类": "不属于以上任何一类",
}

_TIE_BREAK = """
【易混类的裁决顺序】
1. 受害人是在“买东西/买服务”且付款后没收到货或服务 → 虚假购物服务类。
2. 对方主动自称客服，且提到订单、理赔、退款、会员 → 冒充电商物流客服类。
3. 出现“投资、收益、平台充值、无法提现”等回报承诺 → 虚假网络投资理财类。
4. 出现“刷单、任务、返利”且需要先垫付 → 刷单返利类。
5. “征信、注销校园贷、清理记录”是行为核心 → 虚假征信类；若核心只是“放款前先交钱” → 虚假贷款类。
6. 以上均不成立再考虑其它类。
"""

# 解析用正则，供 answerer.py 使用
CATEGORY_LINE = re.compile(r"类型判定\s*[：:]\s*(.+)")
CITE_LINE = re.compile(r"证据说明\s*[：:]\s*(.+)")
CITE_ID = re.compile(r"E\d{3,}")


def build_prompt(question: str, context: str) -> str:
    """拼装提示词；context 为空时给出明确的「无资料」说明。

    设置环境变量 ``KEO_PROMPT_VARIANT=strict`` 时追加冲突处理规则，
    默认不加，保证既有结果可复现。
    """
    import os

    variant = os.getenv("KEO_PROMPT_VARIANT", "").strip().lower()
    if variant == "defs":
        categories = "\n".join(
            f"{index}. {name}：{_CLASS_NOTES.get(name, '')}"
            for index, name in enumerate(config.CATEGORIES, start=1)
        )
    else:
        categories = "\n".join(
            f"{index}. {name}" for index, name in enumerate(config.CATEGORIES, start=1)
        )
    rendered = _TEMPLATE.format(
        categories=categories,
        question=(question or "").strip(),
        context=(context or "").strip() or "（无参考资料，请仅依据案情判断）",
    )
    if variant == "defs":
        rendered = rendered.replace("【案情】", _TIE_BREAK.strip() + "\n\n【案情】", 1)
    elif variant == "strict":
        rendered = rendered.replace("【参考资料】", _STRICT_RULE.strip() + "\n\n【参考资料】", 1)
    return rendered


def main() -> int:
    parser = argparse.ArgumentParser(description="查看提示词渲染结果")
    parser.add_argument("--with-context", action="store_true", help="带上下文的版本")
    args = parser.parse_args()

    question = "对方称刷单可以赚钱，并要求下载应用充值。请判断诈骗类型、指出证据并提出应对措施。"
    context = (
        "[E001] 案例case_000002中，对方要求受害人下载刷单APP并转账。\n"
        "[E002] 案例case_000005中，刷单返利需先充值再提现。"
    ) if args.with_context else ""

    rendered = build_prompt(question, context)
    print("=" * 70)
    print(rendered)
    print("=" * 70)
    print(f"提示词长度 {len(rendered)} 字，类别 {len(config.CATEGORIES)} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
