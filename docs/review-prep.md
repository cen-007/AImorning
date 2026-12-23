# AImorning v1.2 独立评估预备包（坦诚版 · 不粉饰）

> **用途**：供用户新开独立对话，请第三方视角对本项目做冷酷、无偏见的架构与落地审查。  
> **原则**：只陈述客观事实与未解决的真实隐患，不替现有设计辩护，鼓励评审者直接指出哪些该砍、哪些该改、哪些必须先实测。

---

## 1. 当前项目真实状态（截至 2026-12-23）

### 已经真正落盘且经过离线单测的部分（M0 骨架）
- **配置层**：`config/settings.yaml`、`config/sources.yaml`（16 主源 + 3 备选源，**全部 `enabled: false`**）、`config/keywords.yaml`。
- **基础设施源码**：
  - `src/aimorning/cli.py` / `__main__.py`（`run --stage` / `collect` / `rebuild-state` / `trace`）
  - `src/aimorning/models.py`（含 `DigestReport.to_dict()` / `from_dict()` 强契约序列化）
  - `src/aimorning/event_store.py`（按月分片 JSONL 事件流、损坏行容错、派生状态投影重建、`trace` 查询）
  - `src/aimorning/keywords.py`（`+` 加权 / `!` 排除 / `track` 追踪规则）
  - `src/aimorning/normalize.py`、`state.py`、`envfile.py`、`logging_setup.py`
  - `src/aimorning/pipeline.py`（**注意：仅为入口占位，尚未接入任何真实采集/LLM/发信逻辑**）
- **模板与 CI/CD 骨架**：
  - 邮件模板（`templates/email.html.j2`）与独立网页主题（`templates/site/{base,post,index,topics,feed.xml,style.css,admin.html}`）已拆分解耦；
  - 三轨 GitHub Actions（`.github/workflows/{ci,daily,probe-sources}.yml`）已写好，**但从未在 GitHub Actions 真实跑过**；
- **测试**：`tests/test_m0_skeleton.py` 全部离线通过（含 XSS 转义、邮件 <100KB 体积门禁、JSONL 坏行容错、状态重建）。

### 尚未实现、完全处于“纸面设计”状态的部分（关键盲区）
- **0 行真实网络抓取代码**（`adapters.py` / `collect.py` 未实现）；
- **0 行正文抽取与 GitHub README 补全代码**（`enrich.py` 未实现）；
- **0 行 LLM 打分、聚类、写作与单编单审代码**（`llm.py` / `rank.py` / `summarize.py` / `critic.py` 未实现）；
- **0 行真实渲染落盘与发信/补发代码**（`render.py` / `deliver.py` 未实现）；
- **0 次真实联网实测**：至今没有跑出哪怕 1 份真实早报样刊，也没有在 GitHub Actions 环境实测过任何 1 个信源、DeepSeek API、QQ SMTP 或 PushPlus。

---

## 2. 必须直面的 7 个真实短板与风险（请新评审重点拷打）

### 风险 1：是否存在明显的“架构膨胀 / 过度设计反弹”？
- v1.0 最初冻结的定位是“极简薄脚本、克制范围、先跑通看样刊”。
- 经过两轮强化，目前在**第一份真实早报还没生成出来之前**，已经叠加了：三轨 CI/CD、Append-Only JSONL 事件溯源、90 天冷热分层、主备信源池 + 熔断半开 + 停更检测、Enrich 二段正文补全、单编单审 Two-Pass Critic、热点追踪 `topics.html`、反向 RSS `feed.xml`、个人关键词规则、`admin.html` 静态配置台。
- **拷打问题**：对一个“单人每天看 15 分钟早报”的个人项目来说，这套架构是不是已经超前于业务验证？哪些功能属于“现在做会拖慢 3 倍开发速度，实际应该推迟到上线跑满 14 天后再加（v1.3/v2）”？

### 风险 2：全链路零真实网络与模型实测（纸上谈兵风险）
- 虽然二轮调研查了公开资料，但以下核心假设**全部未实测**：
  1. `config/sources.yaml` 中 16 个主源 + 3 个备选源在 **GitHub Actions（Azure IP）** 上究竟有多少会吃 403/Cloudflare/超时；
  2. DeepSeek `deepseek-flash` 一次性吞下 60–80 条候选做全局打分 + 聚类，真实输出的 JSON 稳定性、中文摘要风格与成本究竟如何；
  3. `trafilatura` 在云机房 IP 下对 MIT Tech Review / Ars Technica / The Verge / Nature 等站点的正文抽取真实成功率（是否大量撞付费墙或反爬导致退化回短摘要）；
  4. QQ 邮箱 SMTP 在 GitHub Actions 上连续发送带 20 个英文外链 HTML 邮件的真实进垃圾箱概率。

### 风险 3：`templates/site/admin.html` 的真实可用性与安全妥协
- 为了零服务器且不引入第三方 JS YAML 库，`admin.html` 目前直接用 `<textarea>` 编辑原始 YAML 文本，**并不是可视化开关/下拉表单**（易写错缩进导致 YAML 语法错误，虽然后续 `ci.yml` 会拦截，但体验并不丝滑）。
- 更深层矛盾：如果为了体验在 `admin.html` 里引入浏览器端 YAML 解析库来做表单，写入时会**丢失 YAML 里的所有注释**，且引入外部 CDN/JS 依赖；而把 Fine-Grained PAT 长期存在浏览器 `localStorage` 里，在浏览器插件或公共页面 XSS 风险下并非绝对安全。
- **拷打问题**：直接用 GitHub 网页版自带编辑器（甚至 GitHub Mobile）改 `config/*.yaml` 本身已经零开发、零 PAT 泄露风险，自建 `admin.html` 到底值不值得维护？

### 风险 4：Git-Ops 两阶段提交的竞态与每日双 Commit 噪音
- 为实现“先部署 Pages 零 404，再发邮件”，`daily.yml` 拆成了两个写仓库的 job：
  - `generate_and_archive` 提交一次（`archive/` + `events/` + `state/`）；
  - `deliver` 发信后再提交一次（`events/` + `state/`）。
- **暴露的问题**：
  1. 每天产生 **2 次自动化 commit**（一年 730 条 commit，仓库提交历史较噪）；
  2. 如果 `deliver` 已经成功发出邮件，但随后的 `git push` 恰好失败（网络抖动或并发推送冲突），依然存在“邮件已发、但 `delivery.succeeded` 事件未推回仓库”的理论窗口。

### 风险 5：热点追踪（`topics.json`）跨天串联的脆弱性
- 当前 `event_store.py` 靠 `event_cluster` 字符串完全相等来把不同天的新闻串成热点时间线。
- **现实痛点**：今天 LLM 给一条新闻起名 `deepseek-v4-preview`，三天后对后续新闻很可能起名 `deepseek-v4-open-weights`——字符串不同，热点追踪就会**彻底断链**！
- 要想真正串起来，必须在 `rank` 阶段把“近 7 天活跃 `topic_id` + 标题清单”作为上下文注入 Prompt，让 LLM 优先复用既有 `topic_id`（目前该机制尚未写入 `prompts/score.md` 与 `rank` 契约）。

### 风险 6：公开仓库 + 事件溯源的隐私与体积权衡
- `AImorning` 是 **public 仓库**：
  - `config/keywords.yaml` 里的个人关注/排除词、`events/**/*.jsonl` 里的运行失败细节、被淘汰候选、审校修正日志，都会**全网公开可见**；
  - 随着运行时间增长，虽然做了 90 天热数据扫描设计，但“年底压缩归档为 `.jsonl.gz`”的定时清理机制目前只写在方案里，尚未落成代码。

### 风险 7：国内网络访问 GitHub Pages 的现实体验
- PushPlus 补发方案已定为“1 条速览 + 目录 + GitHub Pages 链接”，而 `admin.html` 也托管在 GitHub Pages。
- 在用户“不想时刻挂梯子”的前提条件下，国内手机直连 `cen-007.github.io` 存在偶发慢或打不开的风险。若不额外挂 Cloudflare Pages 镜像，PushPlus 补发卡片里的“点开看全文”在关键时刻可能卡壳。

---

## 3. 核心文档快速索引（供新评审直接按顺序阅读）

1. [README.md](../README.md) — 项目全貌与当前状态
2. [docs/v1-spec.md](v1-spec.md) — 需求与规格基线
3. [decisions/2026-12-23-v1.1二轮对齐.md](../decisions/2026-12-23-v1.1二轮对齐.md) — 两轮演变与取舍记录
4. [config/sources.yaml](../config/sources.yaml) & [config/settings.yaml](../config/settings.yaml) — 当前实际配置
5. [src/aimorning/event_store.py](../src/aimorning/event_store.py) & [.github/workflows/daily.yml](../.github/workflows/daily.yml) — 核心复杂度所在

---

## 4. 供新开对话直接粘贴的独立评审指令

```text
请你作为一名冷酷、务实、绝不客套的独立资深架构师，审查 E:\project\AImorning 这个项目。
先读 docs/review-prep.md，再结合 README.md、docs/v1-spec.md、decisions/、config/、src/aimorning/ 和 .github/workflows/ 做全面体检。

不要迎合现有设计，直接回答我 4 个问题：
1. 这个项目目前有没有明显的过度设计或架构膨胀？如果有，请直接点名列出“应该立刻砍掉或推迟到上线后再做的模块”。
2. 在一行真实采集/LLM/发信代码还没跑过之前，最致命的 3 个现实风险是什么？应该用什么最小代价优先证伪？
3. 针对事件溯源、热点追踪、三轨 CI/CD、admin.html 和国内免梯子访问这 5 件事，给出你的取舍建议（留/改/砍）。
4. 给我一份“先最小验证、再渐进加固”的真实可执行开工顺序。
```
