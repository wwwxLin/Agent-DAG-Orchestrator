<img width="990" height="912" alt="cd17f8066d4c46e18b005fa42194a009" src="https://github.com/user-attachments/assets/f88ea769-eaa9-4bdf-a9f5-d45d3a65d1a6" /># 🚀 agent-dag-orchestrator

一个轻量的 Python 动态 DAG 多 Agent 编排框架。

它做的事情很直接：不再是固定流程，而是动态编排，用户输入一个任务，系统可以先生成需要哪些 Agent，再生成这些 Agent 之间的依赖关系，最后按 DAG 并发执行。整个过程会通过 FastAPI + SSE 推到前端，页面上能看到 DAG、事件流、执行计划和每个 Agent 的输出。

我认为的适用场景：
1. **内容生产类任务**
比如公众号文章、商业报告、PPT 大纲、课程内容、营销方案。  
不同 Agent 可以负责资料、结构、风格、审校、最终输出，人可以对某个环节单独 Retry。
这类任务很适合拆成资料、结构、审校、成稿等多个协作节点。

2. **研究分析类任务**
比如竞品分析、市场调研、行业报告、产品调研。  
可以拆成：资料收集、数据分析、观点提炼、结构设计、最终写作。部分节点能并行，最后再汇总。

3. **方案设计类任务**
比如产品方案、技术方案、增长方案、运营策略。  
这类任务通常不是一条死流程，而是需要根据任务动态决定：要不要调研、要不要评估风险、要不要生成视觉结构。

4. **评审和改写类任务**
比如代码 Review、文档 Review、简历优化、投标书优化。  
可以让不同 Agent 从不同角度看：逻辑、风险、表达、格式、业务价值，然后再合并。

5. **教学和演示类任务**
解释“多 Agent 到底怎么协作”。  
因为 DAG、事件流、Plan JSON、节点状态都可见，不是一个黑盒聊天窗口。

English version: [README.en.md](README.en.md)

## 🧠 一、项目简介

代替固定流程的多 Agent，这种会把执行顺序写死，比如固定串行：研究 -> 分析 -> 写作；

而本项目的动态编排设计是在任务进来后，先得到一张执行图：

```text
用户任务 -> Agent 池/自动生成 Agent -> Planner -> DAG调度 -> Scheduler -> 输出
```

之后进行调度，而调度器只关心一件事：哪些节点的依赖已经满足。满足就提交执行，不满足就继续等。没有依赖的节点可以同时跑。

最后人机协作：

使用者可以自行评估 LLM 设计的 Multi Agent 架构是否合理，之后凭借个人经验去合理安排子 Agent，并且支持 Retry，单独审核或者修改子 Agent，让你的结果更符合预期。

## ✅ 二、项目技术核心

- **流程不固定**：同一组 Agent，由LLM 动态编排，不同任务生成不同 DAG。
- **Multi Agent 可以手写，也可以自动生成**：模型生成的是可编辑草稿，运行前可以人工改职责、名称和 ID。
- **资料可以补充进去**：用户粘贴的背景资料、行业口径、数据说明会传给 Planner、子 Agent 和 Retry。
- **子 Agent 可以带私有资料**：每个 Agent 卡片都支持 PDF、DOCX、MD、TXT 资料，内容只传给对应 Agent，对外公开的 run snapshot 只返回数量，不返回原文。
- **并发执行**：没有依赖的节点会直接并行，不用被固定串行链路拖慢。
- **过程可见**：DAG、Plan JSON、SSE 事件流、节点状态、Agent 输出都会展示在前端。
- **支持 Retry**：用户可以编辑某个子 Agent 的输出，然后只重跑这个 Agent。
- **ReAct**：每个 LLM Agent 内部可以多轮 Thought / Action / Observation / Answer，默认最多 5 轮。
- **每轮会抽取记忆**：ReAct 每轮结束后先压缩一份关键记忆，再传给下一轮，避免上下文越塞越长。
- **工程依赖少**：默认内存存储，前端不用 React/Vite，clone 下来比较容易启动。
<img width="2200" height="932" alt="10effd0ea2c1ec394034e6f4eb8b4723" src="https://github.com/user-attachments/assets/b47f4a93-9552-4709-ad3c-287372cb1838" />


## 🧩 三、核心能力

### 3.1 手动 Agent

你可以在前端直接编辑 Agent：

- `id`
- `name`
- `role`
- `icon`

也可以在 Python 里用普通函数注册：

```python
from agent_dag_orchestrator import register_agent

@register_agent("writer", "Writer", "Write final reports", icon="W")
def writer(ctx):
    return "Final answer based on: " + ctx.subtask
```
<img width="2218" height="842" alt="0e1bb61f5cfcbb51003ec292e116e7b8" src="https://github.com/user-attachments/assets/29f3050e-438b-4d62-829e-bd76a3b6e40a" />

### 3.2 自动生成 Agent

开启 `Auto-create Agents` 后，系统会先根据任务生成一组临时 Agent 蓝图。蓝图只是 JSON，不是代码。

生成出来的 Agent 不会立刻执行。演示台会先把它们放进 Agent 池，用户可以改 `id`、`name`、`role`、`icon`，也可以删除或新增 Agent，再开始运行。

```python
from agent_dag_orchestrator import MockAgentDesignerProvider, design_agents

blueprints = design_agents(
    "分析短视频市场竞争格局，并输出报告",
    MockAgentDesignerProvider(),
    reference_materials=["内部资料：重点看内容供给、用户增长和商业化路径。"],
)
```

### 3.3 资料补充

演示台里的 `Materials / 资料补充` 会进入一次 run 的上下文。它不是单独给最终写作 Agent 的，Planner、自动 Agent 生成器、每个子 Agent、以及单 Agent Retry 都能拿到。

每个 Agent 卡片也可以单独附带 `Private Materials / 子 Agent 私有资料`。这些内容只会传给对应 Agent，对外公开的 run snapshot 只返回数量，不返回原文。

适合放进去的内容包括：

- 行业背景
- 产品资料
- 内部数据口径
- 术语解释
- 品牌语气和写作约束

### 3.4 动态 DAG 调度

调度器使用在线 Kahn 风格的拓扑调度：

- 入度为 0 的节点先进入 ready 队列。
- 节点完成后，后继节点的依赖数减少。
- 依赖清空的节点立即提交到线程池。
- 如果出现环或无法推进，会产生 `run_stalled`。
<img width="2220" height="952" alt="371cfbf0f90c0b542820c7b40f2bdb5b" src="https://github.com/user-attachments/assets/9130595f-5bf7-4cc6-bf4e-1130a3be16c3" />

### 3.5 ReAct Agent

LLM Agent 可以在节点内部进行多轮 ReAct：

```text
Thought -> Action -> Observation -> Answer
```

每一轮结束后都会抽取一份短记忆，下一轮只拿这份记忆继续跑。默认最多 5 轮，前端可以改。

### 3.6 状态和事件

`RunStore` 默认是内存实现，用锁保护并发读写。

后续待加强记忆模块的设计。

```mermaid
flowchart LR
    U["User / 使用者"] --> UI["Demo Console<br/>HTML/CSS/JS"]

    UI --> API["FastAPI API Layer<br/>routes + SSE"]
    API --> AD["Agent Designer<br/>自动生成 Agent 草稿"]
    API --> P["Planner<br/>生成 Plan JSON"]
    API --> M["Material Parser<br/>PDF / DOCX / MD / TXT"]

    AD --> AP["Editable Agent Pool<br/>人工编辑 Agent"]
    AP --> P

    P --> G["GraphSpec / DAG Validation<br/>依赖校验"]
    G --> S["DAG Scheduler<br/>Kahn-style 并发调度"]

    S --> C["ContextBuilder<br/>装配上下文"]
    C --> R1["Global Materials<br/>全局资料"]
    C --> R2["Agent Private Materials<br/>子 Agent 私有资料"]
    C --> SK["Skill Selector<br/>技能选择"]

    C --> A1["Agent A<br/>ReAct Runner"]
    C --> A2["Agent B<br/>ReAct Runner"]
    C --> A3["Agent N<br/>ReAct Runner"]

    A1 --> RS["RunStore<br/>状态 / 输出 / 事件"]
    A2 --> RS
    A3 --> RS

    RS --> SSE["SSE Event Stream<br/>事件流"]
    SSE --> UI

    UI --> RT["Retry<br/>人工修改后重跑单 Agent"]
    RT --> C
```

## 🖥️ 四、演示台

前端是原生 HTML/CSS/JS，没有 React/Vite 构建链。

页面里可以看到：

1. 任务输入
2. 资料补充
3. Agent 模式选择：手动 Agent / 自动生成 Agent
4. 自动 Agent 草稿编辑
5. Planner 选择：Mock / OpenAI compatible / DashScope
6. ReAct 最大轮次设置
<img width="2200" height="932" alt="10effd0ea2c1ec394034e6f4eb8b4723" src="https://github.com/user-attachments/assets/955de99f-1418-42f9-b62d-98b518d2c45a" />

7. DAG 画布
8. SSE 事件流
9. Plan JSON
<img width="990" height="912" alt="cd17f8066d4c46e18b005fa42194a009" src="https://github.com/user-attachments/assets/3d2cb6f7-fb59-4439-b65d-0289c6a47337" />

10. Agent 输出和 Retry
<img width="1168" height="1176" alt="ce659e93671818e636c3307264680d51" src="https://github.com/user-attachments/assets/f5e51e61-c849-47ab-b4d3-06ba71d98982" />
<img width="1224" height="984" alt="489b1921031d4d59d51dedcd5e26c6fc" src="https://github.com/user-attachments/assets/a51d8e8c-6eda-4a67-a22d-fdd61147195f" />

## 🗂️ 五、项目结构

```text
agent-dag-orchestrator/
├── src/agent_dag_orchestrator/
│   ├── models.py          # AgentConfig, AgentContext, PlanItem, TraceEvent
│   ├── agent_designer.py  # 自动生成 Agent 蓝图
│   ├── planner.py         # Mock/OpenAI 兼容 Planner
│   ├── graph.py           # GraphSpec, RunGraph, DAG 校验
│   ├── scheduler.py       # DAG 调度器
│   ├── store.py           # 线程安全 RunStore
│   ├── retry.py           # 单 Agent Retry
│   ├── context.py         # 上下文装配
│   ├── references.py      # 全局资料和单 Agent 私有资料清洗
│   ├── artifacts.py       # 文本/JSON/文件/指标等输出
│   ├── skills.py          # SkillSpec 和 Skill 选择
│   └── policy.py          # 执行约束
├── demo_app/
│   ├── app.py             # FastAPI API 和 SSE
│   ├── agents.py          # Demo Agent 和 LLM/ReAct runner
│   ├── materials.py       # PDF/DOCX/MD/TXT 上传资料解析
│   └── static/            # 原生前端
├── tests/                 # 单元测试和 API 测试
├── README.md
├── README.en.md
├── CONTRIBUTING.md
├── SECURITY.md
└── CHANGELOG.md
```

## ⚙️ 六、快速开始

### 6.1 安装

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 6.2 启动演示台

```bash
uvicorn demo_app.app:app --reload
```

打开：

```text
http://127.0.0.1:8000
```

### 6.3 只安装核心库

```bash
pip install -e .
```

## 🔌 七、模型配置

默认使用 Mock，不需要 API Key。

如果要接 OpenAI 兼容接口：

```bash
cp .env.example .env
```

编辑 `.env`：

```text
OPENAI_API_KEY=
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o-mini
```

演示台里也可以直接填：

- `API Key`
- `Base URL`
- `Model`

这些值只用于当前 run，不会写入 `RunStore`，也不会通过 SSE 事件发出去。

### DashScope

前端选择 `Alibaba DashScope` 即可使用默认配置：

```text
Base URL: https://dashscope.aliyuncs.com/compatible-mode/v1
Model: qwen-plus
```

注意：这里填 SDK 级 base URL，系统会自动请求 `/chat/completions`。

## 🧪 八、测试

```bash
pytest
python -m compileall src demo_app tests
```

当前测试覆盖：

- Planner JSON 解析和兜底
- Agent 自动生成蓝图
- DAG 校验和调度
- RunStore 并发状态
- Retry
- 全局资料和单 Agent 私有资料传递
- PDF / DOCX / MD / TXT 上传资料解析
- Skills
- ReAct 记忆抽取
- FastAPI API 和 SSE

## 🔍 九、项目 TODO

目前项目已经能跑通“动态编排 -> DAG 调度 -> 并发执行 -> 事件观察 -> 人工 Retry”这条主线。后续更值得补的是这些：

1. **持久化与崩溃恢复**  
   现在 `RunStore` 是单进程内存版，适合演示和原型。后续需要把 run、plan、事件、输出、上传资料落到 SQLite / PostgreSQL / Redis 这类存储里。服务重启后，至少要能查看历史 run；更进一步，可以恢复未完成的 run。

2. **前端优化**  
   当前前端优先保证可读、可改、可演示。后续可以加强 DAG 画布交互、节点详情、长输出折叠、上传资料管理、错误提示和移动端布局，让它更像一个真正可用的工作台。

3. **支持人工改动 DAG 编排**  
   现在可以编辑 Agent，但 DAG 主要还是 Planner 生成。后续希望用户能直接增删节点、修改依赖、调整并行/串行关系，再交给调度器执行。这样 LLM 负责初稿，人负责最终编排。

4. **支持可人工检测的内容生成**  
   后续每个 Agent 的输出不只是一段文本，还可以带上依据、引用材料、风险点、检查项和人工确认状态。用户可以先检查关键结论，再决定是否进入最终汇总。

## 📄 License

MIT
