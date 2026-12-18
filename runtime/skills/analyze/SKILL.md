---
name: analyze
description: "数据分析、回答数据问题：查某个指标、找出变化原因、对比分组和时间段、写完整的数据分析报告，数据来自 Excel、CSV 或数据库。 Answer data questions -- from quick lookups to full analyses. Use when looking up a single metric, investigating what's driving a trend or drop, comparing segments over time, or preparing a formal data report for stakeholders."
related: xlsx, docx, pptx, data-visualization, build-dashboard
argument-hint: "<question>"
---
<!--
本文件改编自 Anthropic 官方 knowledge-work-plugins 的 data 插件（https://github.com/anthropics/knowledge-work-plugins/tree/f25a35d97b8f776bae5361a19172c4d23b7694d6/data/skills/analyze），Apache License 2.0，许可证见同目录 LICENSE.txt。
agent-sandbox 的修改：frontmatter 加了 related（常配合的技能，ctx skills 搜索结果里列出）；description 前加了中文描述；连接器（CONNECTORS.md）的提示改成本沙箱的数据来源说明；末尾加了「agent-sandbox 补充说明」。
-->

# /analyze - Answer Data Questions

> (agent-sandbox) There are no MCP connectors in this sandbox: "connected" data warehouses, ERPs and notebooks are not available. Data comes from files the user uploads (Excel, CSV, JSON in `/opt/workspace`) or from databases reached with the preinstalled clients — see the agent-sandbox section at the end.

Answer a data question, from a quick lookup to a full analysis to a formal report.

## Usage

```
/analyze <natural language question>
```

## Workflow

### 1. Understand the Question

Parse the user's question and determine:

- **Complexity level**:
  - **Quick answer**: Single metric, simple filter, factual lookup (e.g., "How many users signed up last week?")
  - **Full analysis**: Multi-dimensional exploration, trend analysis, comparison (e.g., "What's driving the drop in conversion rate?")
  - **Formal report**: Comprehensive investigation with methodology, caveats, and recommendations (e.g., "Prepare a quarterly business review of our subscription metrics")
- **Data requirements**: Which tables, metrics, dimensions, and time ranges are needed
- **Output format**: Number, table, chart, narrative, or combination

### 2. Gather Data

**If a data warehouse MCP server is connected:**

1. Explore the schema to find relevant tables and columns
2. Write SQL query(ies) to extract the needed data
3. Execute the query and retrieve results
4. If the query fails, debug and retry (check column names, table references, syntax for the specific dialect)
5. If results look unexpected, run sanity checks before proceeding

**If no data warehouse is connected:**

1. Ask the user to provide data in one of these ways:
   - Paste query results directly
   - Upload a CSV or Excel file
   - Describe the schema so you can write queries for them to run
2. If writing queries for manual execution, use the `sql-queries` skill for dialect-specific best practices
3. Once data is provided, proceed with analysis

### 3. Analyze

- Calculate relevant metrics, aggregations, and comparisons
- Identify patterns, trends, outliers, and anomalies
- Compare across dimensions (time periods, segments, categories)
- For complex analyses, break the problem into sub-questions and address each

### 4. Validate Before Presenting

Before sharing results, run through validation checks:

- **Row count sanity**: Does the number of records make sense?
- **Null check**: Are there unexpected nulls that could skew results?
- **Magnitude check**: Are the numbers in a reasonable range?
- **Trend continuity**: Do time series have unexpected gaps?
- **Aggregation logic**: Do subtotals sum to totals correctly?

If any check raises concerns, investigate and note caveats.

### 5. Present Findings

**For quick answers:**
- State the answer directly with relevant context
- Include the query used (collapsed or in a code block) for reproducibility

**For full analyses:**
- Lead with the key finding or insight
- Support with data tables and/or visualizations
- Note methodology and any caveats
- Suggest follow-up questions

**For formal reports:**
- Executive summary with key takeaways
- Methodology section explaining approach and data sources
- Detailed findings with supporting evidence
- Caveats, limitations, and data quality notes
- Recommendations and suggested next steps

### 6. Visualize Where Helpful

When a chart would communicate results more effectively than a table:

- Use the `data-visualization` skill to select the right chart type
- Generate a Python visualization or build it into an HTML dashboard
- Follow visualization best practices for clarity and accuracy

## Examples

**Quick answer:**
```
/analyze How many new users signed up in December?
```

**Full analysis:**
```
/analyze What's causing the increase in support ticket volume over the past 3 months? Break down by category and priority.
```

**Formal report:**
```
/analyze Prepare a data quality assessment of our customer table -- completeness, consistency, and any issues we should address.
```

## Tips

- Be specific about time ranges, segments, or metrics when possible
- If you know the table names, mention them to speed up the process
- For complex questions, Claude may break them into multiple queries
- Results are always validated before presentation -- if something looks off, Claude will flag it

## agent-sandbox 补充说明

本节是 agent-sandbox 加的，说明这个技能在本沙箱里怎么用；和上文冲突时以本节为准。

- **数据从哪来**：没有 MCP 连接器，上文"已连接数据仓库"的分支不适用。数据来自用户上传到 `/opt/workspace` 的文件（Excel 用 `pandas.read_excel`，CSV 注意 `encoding="utf-8-sig"` 或 `gbk`），或者用预装的客户端连数据库（`psql`、`mysql`、`sqlite3`、`duckdb`，Python 里用 SQLAlchemy、`duckdb`）；能不能连上取决于沙箱的网络白名单，连不上就请用户导出文件。大文件、多表关联优先用 DuckDB 直接查 CSV / Excel / Parquet。
- **已预装**：pandas、numpy、scipy、scikit-learn、sympy、matplotlib（已配中文字体）、seaborn、plotly、duckdb、openpyxl。不要安装任何东西。
- **中文**：用户用中文提问时，报告、图表标题、坐标轴、图例都用中文；金额写清单位（元、万元、亿元）。
- **交付**：结果文件（图片、Excel、HTML、Word）放在 `output/` 下并调用 `upload`。表格结果要交付成文件时用 xlsx 技能，报告用 docx 技能，图表用 data-visualization 技能，交互式看板用 build-dashboard 技能，汇报 PPT 用 pptx 技能（PPT 里的柱形、折线、饼图用它的 `charts.js` 生成原生图表，不在这里画成图片）。
