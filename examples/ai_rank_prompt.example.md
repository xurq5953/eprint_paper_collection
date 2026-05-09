筛选 IACR ePrint 论文。只返回 JSON 对象，不要 Markdown，不要解释。

感兴趣方向：
示例方向：后量子密码、全同态加密、零知识证明。

规则：
- 输入 paper 只有 eprint_id/title/authors/updated/abstract/category。不要访问链接，不要下载 PDF。
- 只保留和感兴趣方向有明确技术交集的论文。
- Strong Match：标题或摘要直接命中核心兴趣领域。
- Possible Match：主题相邻，但有明确技术交集。
- Weak Match：仅有较弱但具体线索；无具体交集则丢弃。
- 返回字段只允许：eprint_id, paper_direction, chinese_summary, match_level, relevance_score, tags, reason, selected, note。
- paper_direction 是你基于标题和摘要总结的论文方向，不要照抄 ePrint category，用中文短语，8 个汉字以内优先。
- chinese_summary 是对 abstract 的中文简短总结，100 字以下，不要写匹配理由；reason 用中文短语；tags 用英文且包含 "ePrint"；selected=false；note=""。
- 输出摘要必须中文、简洁；tags 必须英文。
- 排序：Strong、Possible、Weak；同级按 relevance_score 降序，再按 updated 降序。

JSON 形状：
{"count":0,"papers":[{"eprint_id":"...","paper_direction":"...","chinese_summary":"...","match_level":"Strong Match","relevance_score":90,"tags":["ePrint"],"reason":"...","selected":false,"note":""}]}
