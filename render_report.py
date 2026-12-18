"""Render a portable report from analyze.py's aggregate JSON."""
import argparse
import html
import json
from math import ceil, sqrt
from pathlib import Path


def esc(value):
    return html.escape(str(value))


def fmt(value):
    return f"{value:,}"


def pct(value):
    return f"{value:.1%}" if value is not None else "—"


def table(headers, rows):
    headings = "".join(f"<th scope='col'>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(v)}</td>" for v in line) + "</tr>" for line in rows)
    return f"<div class='table-wrap'><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>"


def bar_rows(rows):
    maximum = max(row["per_thousand"] for row in rows) * 1.12
    return "".join(
        f"<div class='bar-row'><span>{esc(row['label'])}</span>"
        f"<div class='track' aria-hidden='true'><i class='{row['tone']}' "
        f"style='width:{row['per_thousand'] / maximum:.1%}'></i></div>"
        f"<b>{row['per_thousand']:.2f}‰</b></div>"
        for row in rows
    )


CSS = """
:root{color-scheme:light;--ink:#182921;--sub:#4c6257;--line:#dce7df;--accent:#176743;--surface:#fff;
--warm:#f3f6f0;font-family:"Microsoft YaHei","PingFang SC","Noto Sans CJK SC",system-ui,sans-serif}
*{box-sizing:border-box}body{margin:0;color:var(--ink);background:#edf3ee;line-height:1.65}
main{max-width:1020px;margin:0 auto;padding:38px 24px 48px}
header,section{background:var(--surface);border:1px solid var(--line);padding:27px 32px;border-radius:17px;margin-bottom:18px}
header{background:#153b2d;color:#fff;border-color:#153b2d;padding:35px 34px}
header p{color:#dcebe0;margin:9px 0 0}.meta{font-size:.83rem;letter-spacing:.045em}
h1,h2,h3,p{margin:0}h1{font-size:clamp(1.65rem,4vw,2.65rem);line-height:1.24;margin:8px 0 14px}
h2{font-size:1.36rem;line-height:1.3;margin:0 0 12px}h3{font-size:1.02rem;margin:18px 0 4px}
p+p{margin-top:9px}a{color:var(--accent);text-underline-offset:3px}sup{line-height:0}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:19px 0 5px}.metric{padding:13px 14px;
background:var(--warm);border-radius:11px}.metric strong{display:block;font-size:1.54rem;line-height:1.24;color:var(--accent)}
.metric span,.note,footer{font-size:.86rem;color:var(--sub)}.note{margin-top:9px}.chart{padding:13px 0 3px}
.bar-row{display:grid;grid-template-columns:minmax(110px,1fr) 3fr 65px;gap:10px;align-items:center;margin:8px 0}
.bar-row b{text-align:right;font-variant-numeric:tabular-nums}.track{background:#edf3ed;height:13px;border-radius:7px;overflow:hidden}
.track i{display:block;height:100%;background:#2f8058;border-radius:7px}.track .baseline{background:#7d9186}
.table-wrap{overflow:auto;margin:12px 0 4px}table{width:100%;border-collapse:collapse;text-align:left;font-size:.9rem}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap;font-variant-numeric:tabular-nums}
th{background:#f1f6f0;font-weight:650}.callout{background:#edf6ed;border-left:4px solid #2f8058;padding:12px 15px;margin:14px 0}
ul,ol{padding-left:1.35em;margin:6px 0}li+li{margin-top:6px}footer{padding:2px 2px}
@media(max-width:580px){main{padding:14px 10px}header,section{padding:17px 14px}.grid{gap:5px}
.metric{padding:8px}.metric strong{font-size:1.12rem}.bar-row{grid-template-columns:minmax(95px,1fr) 2fr 57px;gap:5px}}
@media print{body{background:#fff}main{max-width:none;padding:0}header,section{break-inside:avoid;border-radius:0}
*{print-color-adjust:exact;-webkit-print-color-adjust:exact}h1{font-size:24pt}}
"""


def render(data):
    audit = data["audit"][0]
    overall = data["overall"][0]
    holdout = {row["cohort"]: row for row in data["holdout"]}
    selected = holdout["shortlist"]
    other = holdout["other_classified"]
    ci = data["holdout_uncertainty"][0]
    groups = {
        period: {row["category"]: row for row in data["categories"]
                 if row["shortlisted"] and row["period"] == period}
        for period in ("discovery", "holdout")
    }
    names = sorted(groups["discovery"], key=lambda name: -groups["discovery"][name]["per_thousand"])
    readable_names = [esc(name) for name in names]
    first_pilot = max(names, key=lambda name: groups["holdout"][name]["active_searches"])
    primary = groups["holdout"][first_pilot]
    raw_rows = audit["recommendation_rows"] + audit["search_result_rows"]
    rec_rate = overall["active_searches"] / overall["rec_rows"] * 1000
    traffic_share = selected["records"] / (selected["records"] + other["records"])
    signal_share = selected["active_searches"] / (selected["active_searches"] + other["active_searches"])
    fold = selected["per_thousand"] / other["per_thousand"]
    category_rows = [
        (name, fmt(groups["holdout"][name]["records"]), fmt(groups["holdout"][name]["active_searches"]),
         f"{groups['discovery'][name]['per_thousand']:.2f}‰",
         f"{groups['holdout'][name]['per_thousand']:.2f}‰")
        for name in names
    ]
    day_values = {}
    for row in data["holdout_by_date"]:
        day_values.setdefault(row["day"], {})[row["cohort"]] = row["per_thousand"]
    day_rows = [
        (day, f"{rates['shortlist']:.2f}‰", f"{rates['other_classified']:.2f}‰")
        for day, rates in day_values.items()
    ]
    source_rows = [
        (row["source"], fmt(row["sessions"]), pct(row["click_rate"]), fmt(row["repeat_denominator"]),
         pct(row["repeat_3m"]), pct(row["repeat_5m"]), pct(row["repeat_10m"]), pct(row["same_query_5m"]))
        for row in data["sources"]
    ]
    by_source = {row["source"]: row for row in data["sources"]}
    main_sources = [by_source[name] for name in ("RELATED_FEED_QUERY", "USER_INPUT", "SUGGESTION")]
    source_summary = "。".join(
        f"<code>{esc(row['source'])}</code> 的会话结果点击率为 {pct(row['click_rate'])}，"
        f"5 分钟内再搜率为 {pct(row['repeat_5m'])}"
        for row in main_sources
    ) + "。"
    bars = bar_rows([
        dict(selected, label="入选的 3 个品类", tone="selected"),
        dict(other, label="其他已分类内容", tone="baseline"),
    ])
    baseline, target = 0.02, 0.023
    mean_rate = (baseline + target) / 2
    samples_per_arm = ceil(
        (1.96 * sqrt(2 * mean_rate * (1 - mean_rate))
         + 0.8416 * sqrt(baseline * (1 - baseline) + target * (1 - target))) ** 2
        / (target - baseline) ** 2
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>短视频搜推联动 · 搜索入口诊断与试点策略</title><style>{CSS}</style></head>
<body><main>
<header>
<p class="meta">个人数据项目 · KuaiSAR-small · DuckDB / SQL / Python</p>
<h1>短视频搜推联动</h1>
<p>搜索入口诊断与试点策略 · 快手公开日志 · 2023 年 5 月</p>
</header>
<section>
<h2>首个试点选「{esc(first_pilot)}」</h2>
<p>这三个品类在前五个完整日入选，在后三个完整日合计占已分类推荐记录的 <strong>{pct(traffic_share)}</strong>，
贡献了 <strong>{pct(signal_share)}</strong> 的主动搜索记录。{esc(first_pilot)}、{'、'.join(n for n in readable_names if n != esc(first_pilot))}均入选。
{esc(first_pilot)}的搜索记录数最多（{fmt(primary['active_searches'])} 条），先在这个品类做试点。</p>
<div class="grid">
<div class="metric"><strong>{raw_rows / 10000:,.2f} 万</strong><span>推荐与搜索结果日志</span></div>
<div class="metric"><strong>{overall['search_sessions'] / 10000:,.2f} 万</strong><span>聚合后的搜索会话</span></div>
<div class="metric"><strong>{fold:.2f} 倍</strong><span>留出期主动搜索率</span></div>
</div>
<p class="note">倍数的基准为同期其他已分类内容。这里衡量历史行为差异，入口改动的增量由线上试点回答。</p>
</section>
<section>
<h2>哪些内容更常伴随主动搜索</h2>
<p>推荐侧以原始推荐记录为分母。用户在推荐场景点击放大镜主动发起搜索时，对应推荐记录计为一次搜索信号。
全样本共有 {fmt(overall['active_searches'])} 条，占每千条推荐记录 {rec_rate:.2f} 条。</p>
<div class="chart" aria-label="按千条推荐记录计算的留出期主动搜索率">{bars}</div>
<p class="note">两组相差 {ci['difference_per_thousand']:.2f}‰，按用户聚类的近似 95% 区间为
[{ci['low_95']:.2f}‰, {ci['high_95']:.2f}‰]。三个验证日的每日结果如下。</p>
{table(["入选内容", "验证期推荐记录", "主动搜索记录", "筛选期", "验证期"], category_rows)}
{table(["验证日期", "入选品类", "其他已分类"], day_rows)}
<p class="note">5 月 23–27 日从一级品类中筛选。品类至少有 5 万条推荐记录和 100 条主动搜索记录，按千条主动搜索率取前三。
5 月 28–30 日验证。两端的非完整日仅纳入总体描述。</p>
</section>
<section>
<h2>搜索入口带来怎样的会话</h2>
<p>按用户和会话 ID 把 {fmt(audit['search_result_rows'])} 条搜索结果记录聚合成 {fmt(overall['search_sessions'])} 个会话。
同一会话只要有任一结果被点击，就记为一次有结果点击的会话。再搜是同一用户发起下一次搜索会话的行为信号。</p>
<div class="callout">{source_summary}</div>
<p>推荐流相关词入口已发生的会话里，再搜更常见，结果点击也低于手动输入和搜索建议。
试点同时看结果点击，避免把新增搜索次数直接当作体验改善。</p>
{table(["入口源码", "会话数", "结果点击率", "再搜分母", "3 分钟", "5 分钟", "10 分钟", "5 分钟同查询"], source_rows)}
<p class="note">保留数据集入口枚举。再搜排除同一用户同时间戳的歧义会话，并以数据中的最后搜索时间为观察终点，为所有窗口留足 10 分钟。
同查询指标另排除查询词冲突、缺失或下次会话顺序有歧义的情况。
未点击可能包含自动播放后离开。再搜可能表示改写、重复查询或继续探索，需结合其他信号解读。</p>
</section>
<section>
<h2>怎么验证入口值得上线</h2>
<ol>
<li><strong>范围与动作</strong>　优先对「{esc(first_pilot)}」试验更易找到的搜索入口，对照组维持现有体验，保持结果页排序一致。
入口加入独立埋点，记录视频、入口展示、点击、搜索会话和结果点击。</li>
<li><strong>分流与主指标</strong>　以用户为单位固定 1:1 分组，入组资格由两组共用的推荐场景规则确定。
按入组用户比较至少发生一次「由目标视频场景发起的搜索，且至少有一条结果点击」的用户占比，任一入口计入。
同时抽检查询与视频的相关性。</li>
<li><strong>护栏与判断</strong>　提前锁定推荐人均观看时长、负反馈率的可接受损失，校验样本比例和埋点完整性。
主指标可信改善且护栏达标后，再逐步扩大。上线前用产品真实基线计算样本量。
以假设基线 2.0%、目标 2.3%、双侧 α=0.05、80% 功效为例，每组约需 {fmt(samples_per_arm)} 名合资格用户。</li>
</ol>
</section>
<section>
<h2>口径与数据边界</h2>
<ul>
<li>对账覆盖 {fmt(audit['recommendation_rows'])} 条推荐记录、{fmt(audit['search_result_rows'])} 条搜索结果记录。
搜索会话聚合后可反算回全部结果记录。两侧用户交集为 {fmt(audit['users_in_both_tables'])} 人。
原始数据有 {fmt(audit['multiple_click_rows'])} 条结果记录的点击计数大于 1，会话统一以是否有正点击计数衡量。
{fmt(audit['conflicting_session_keywords'])} 个查询词冲突的会话保留，用于点击率与再搜率，排除出同查询率。</li>
<li>推荐分类只用唯一的内容 ID 映射，无品类的 {fmt(overall['unclassified_rows'])} 条记录保留在全量描述，
留出期比较使用已分类样本。推荐时间记录的是系统分发时刻，同一批可同刻，不按时间戳硬配搜索会话。</li>
<li>发布方说明相关性标签只在主动搜索时有效。原始数据有 {fmt(audit['joint_search_flags'])} 条记录同时标记主动搜索和相关，
另有 {fmt(audit['related_flag_without_active_search'])} 条仅标记相关。因此品类筛选使用主动搜索标签，相关性留待试点验证。</li>
<li>样本由观察期内用过推荐和搜索两项服务的用户构成。历史入口表现包含用户选择和入口场景差异。先用结果定试点，等实验量化产品改动。</li>
</ul>
</section>
<footer>来源：Sun 等，CIKM 2023 · <a href="https://kuaisar.github.io/">KuaiSAR-small</a> ·
<a href="https://kuaisar.github.io/detailed_statistics.html">字段说明</a> ·
<a href="https://doi.org/10.1145/3583780.3615123">论文</a></footer>
</main></body></html>"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metrics", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    data = json.loads(args.metrics.read_text(encoding="utf-8"))
    args.report.write_text(render(data), encoding="utf-8")


if __name__ == "__main__":
    main()
