# Education Analytics Assistant

Code: `apps/api/src/eduintel/modules/assistant/`. UI: Analytics → Analytics Assistant
(`/analytics/assistant`). API: `POST /api/v1/assistant/ask`,
`GET /api/v1/assistant/capabilities`.

## Query flow (extratask.md §4.2)

1. **Intent detection** (`intents.py`): deterministic keyword scoring in English, Uzbek
   and Russian. Subjects and topics are recognized by their labels; grades by
   "grade 10" / "10-sinf"; granularity by "quarter" / "year".
2. **Permission and scope**: `open_scope` requires `gold:read` on the organization
   (otherwise 404) and resolves the published, approved gold version. Synthetic and real
   data are never mixed.
3. **Semantic metrics and plan** (`planner.py`): each intent has a fixed template of
   approved operations and governed metric ids. `validate` rejects unknown operations,
   metrics outside the registry and unapproved filters. **No SQL is generated.**
4. **Execution** (`answer.run`): the same analytics functions the dashboards use.
5. **Validation** (`answer.compose`): every fact must reference a metric in the plan.
6. **Explanation**: a deterministic template states the facts. An optional explainer
   (LLM) may rephrase it; `explain.invented_numbers` rejects any text containing a number that is
   not in the validated answer. No provider is configured: the assistant is fully useful
   without one.
7. **Display**: summary, facts tagged `measured` / `estimate` / `prediction`, chart,
   table, caveats and "how this was computed".
8. **Audit**: `assistant.asked` with intent, plan, metric ids and a SHA-256 of the
   question. The question text is not stored (it may contain names).

## Supported questions

| Intent | Example | Answer basis |
|--------|---------|--------------|
| topic_struggle | Why are students struggling with Algebra? | weak topics, gap to the topic average, trend, most missed and flagged questions |
| persistent_gaps | Which knowledge gaps persist over time? | topics ≥ 5 points below the monthly topic average in every month (≥ 2 months) |
| item_review | Which items require review? / ambiguous wording? | quality flags, negative discrimination, Rasch misfit, > 20 % skipped |
| low_discrimination | Which questions have poor discrimination? | discrimination < 0.20 |
| trend | How does performance change across assessments? | mean per period with 95 % intervals (≥ 3 periods) |
| subject_improvement | Which subjects show the greatest improvement? | change over the last two months |
| reliability | How reliable are observed results? | n, CI margin, suppression share, data quality, calibration coverage |
| statistical_support | Which conclusions are statistically supported? | non-overlapping subject intervals, trend sufficiency |
| overview | Give me an overview | headline metrics |
| learning_patterns | Which learning patterns correlate with outcomes? | **declined**: needs learner-level behaviour data that aggregated gold does not hold |

Anything else returns the list of supported questions instead of a guess.

## Limits (honest)

- "Why" answers show associated signals, not causes; every such answer says so.
- "Ambiguous wording" is inferred from item statistics; wording itself is not analysed.
- Answers are in English; questions may be English, Uzbek or Russian.
- All results on this machine are synthetic until the IlmIldizi integration is approved.
