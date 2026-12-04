# 贵金属与美国宏观经济监测

看板覆盖四项贵金属现货、两项美联储政策和四项美国宏观指标。使用 Python 3.10+ 标准库进行采集，HTML、CSS 与 JavaScript 展示结果。数据获取在后端进行。网页每分钟读一次同源快照，手动刷新也只读快照。

## 本地启动

适用于有 IANA 时区数据库的 Linux、macOS 和 WSL。首次联网运行采集器，然后在另一个终端启动静态服务。

```bash
python3 -m monitor.collector --watch
```

```bash
python3 -m http.server 3000 --bind 127.0.0.1 --directory site
```

打开 [本地看板](http://127.0.0.1:3000/)。源码包附有一份真实初始快照，首次联网检查失败时仍可打开网页查看。单次刷新使用 `python3 -m monitor.collector`。默认快照是 `site/data/snapshot.json`，命令行 `--snapshot` 或进程环境变量 `MONITOR_SNAPSHOT` 可指定采集输出。站点仍固定读取自己目录中的 `data/snapshot.json`。本机使用一个采集进程。

## GitHub Free 部署

使用个人 **GitHub Free 公开仓库**、标准 `ubuntu-latest` 运行器及 GitHub Pages 默认域名。采集在 GitHub Actions 内运行，关掉网页或本地电脑后仍按计划触发。

1. 创建独立的空公开仓库，并让用于推送的账号或 GitHub App 获得该仓库写权限。解压源码后将项目内容提交到其 `main` 分支，包括隐藏的 `.github/`。
2. 仓库中打开 **Settings → Pages**，将 Source 设为 **GitHub Actions**。组织级策略如限制工作流或 Pages，需由所有者放行。
3. 在 **Actions → Collect and publish monitor** 中运行一次 **Run workflow**。等待采集、部署两项任务完成，从部署结果打开站点并访问 `data/snapshot.json` 验证快照。
4. 核对下一次计划运行及新快照。若 GitHub 因仓库长期不活跃而停掉定时工作流，仓库所有者可在 Actions 中重新启用。

已有仓库和权限时，可在解压后的项目目录以普通 Git 推送。以下命令针对新建的空仓库。

```bash
git init -b main
git add .
git commit -m "Build precious metals and US macro monitor"
git remote add origin https://github.com/OWNER/REPOSITORY.git
git push -u origin main
```

工作流日志列出各指标的核验时间和来源时间，并打印待发布快照的 SHA256。公开快照的 automation_finished_at 和 automation_trigger 记录实际 GitHub 运行状态，不替代指标源更新时间。Pages 尚未启用时仍会采集并生成短期构建产物。工作流只在公开仓库的 `main` 运行。默认每 10 分钟触发，工作日美东常见发布窗口加密，源站另有独立节流与退避。发布站点的上一份快照供下次采集恢复。默认分支每个 UTC 日最多保存一份恢复快照。GitHub 自动令牌仅在 Actions 内使用，数据源无需密钥。GitHub 时钟调度可能延迟或跳过，公开仓库 60 天无活动时可能禁用定时任务。项目使用的 Actions 运行器、存储设计和 Pages 域名可在 GitHub Free 下运行，站点无需域名购买、付费数据库、付费 API、信用卡或试用套餐。 [Actions 计费](https://docs.github.com/en/actions/concepts/billing-and-usage) · [GitHub 定时机制](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) · [Pages 限额](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)

## 指标来源及限制

完整的十项逐项清单在网页底部的「数据来源与运行成本」中，也可运行后直接打开 `sources.html`。

- **XAU/USD 与 XAG/USD** 采用 Standard Bullion 免费批发现货 15 分钟采样及同源 UTC 日收盘，价格为美元／金衡盎司。主源允许署名展示，匿名上限为每 IP 每分钟 120 次，无需账户或 API 密钥。现货价格与采样时刻原样显示，涨跌分别为采样价减同源前收以及差额除以前收。周末沿用最近有效样本，其它长时间停更显示可能过期。主源无法获取且无明确源站访问限制时，回退到 Gold API，黄金另有 XAUS 备用，备用只显示价格。 [Standard Bullion 数据与条款](https://standardbullion.com/market-data) · [Gold API 文档](https://gold-api.com/docs)
- **中国市场现货黄金与白银** 卡片分别提供上海金、上海银官方基准价查询。两项使用人民币/克与人民币/千克，均有交易日早盘及午盘基准。上金所、华通铂银、上海有色网及其他候选的免费自动展示权限尚未核实，卡片保留无报价状态及官方查询入口。 [上海金基准价](https://www.sge.com.cn/sjzx/jzj) · [上海银基准价](https://www.sge.com.cn/sjzx/shyjzj) · [上金所行情产品服务](https://www.sge.com.cn/sjzx/rzxxs/1000000010)
- **目标利率与下次 FOMC** 以美联储实施公告、会议日历和 FRED 目标上下限序列交叉核验。当前目标区间是政策利率口径。决议钟点由官方月历确认，未发布时使用美联储公布的常规发布时间并标为预计。 [美联储货币政策 RSS](https://www.federalreserve.gov/feeds/press_monetary.xml) · [FRED 原始 CSV](https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFEDTARL,DFEDTARU) · [会议日历](https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm)
- **非农就业与 CPI** 的原始统计来自美国劳工统计局。GitHub 执行器访问 BLS 网页时收到 HTTP 403，云端改用独立公开的圣路易斯联储 FRED，以 `PAYEMS` 计算季调总非农月差，以 `CPIAUCNS` 计算未季调整体同比，并以 `CPIAUCSL` 计算季调环比。FRED 日历提供美国中部时间，系统保留已核实的 BLS 参考月与日期。未能匹配的参考月标为待核验。FRED 数据同步可能晚于 BLS 正式公布。默认本地模式保留 BLS 新闻稿、官方表格及日历采集。2026 年 10 月整体 CPI 同比在新闻稿、BLS 公共数据库及 FRED 同一官方序列中均为缺值。 [FRED 数据](https://fred.stlouisfed.org/graph/fredgraph.csv?id=PAYEMS,CPIAUCSL,CPIAUCNS) · [非农日历](https://fred.stlouisfed.org/releases/calendar?rid=50) · [CPI 日历](https://fred.stlouisfed.org/releases/calendar?rid=10) · [BLS CPI 新闻稿](https://www.bls.gov/news.release/cpi.nr0.htm)


网页使用 `Asia/Shanghai` 和 `America/New_York` 转换时区。快照独立保存 `source_updated_at`（官方或供应商提供的更新时间）、`published_at`（正式公布时刻）、`fetched_at`（成功获取时间）、`checked_at`（最近尝试时间）、`scheduled_at`（计划公布时刻）。源更新时间缺失时保留空值。成功检查但数据未更新时，原始时间不变。失败时原子保留有效缓存，并给出错误状态和退避后的重试时间。遇到访问限制时按源站限制退避。

## 验收

```bash
python3 -m unittest discover -s tests -v
node --check site/app.js   # 可选，只检查 JS 语法
```

已通过真实源端点检查、10 卡片快照、美国夏令时与冬令时、跨年日历、源回退与 429 保留缓存、正常周末自动状态、CPI 缺报以及 Chromium 桌面／移动端显示检查。浏览器检查覆盖手动读取缓存、快照读取失败保留最近成功页面、逾时继续显示待公布和十项来源清单。GitHub 生产运行需在已授权仓库完成首次实际部署和下一次定时触发验收。
