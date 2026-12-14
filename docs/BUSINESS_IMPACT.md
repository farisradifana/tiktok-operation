# Business Impact Report

**Fictional simulation.** Every number below comes from synthetic data generated for this project. Policies, teams,
thresholds and SLAs are invented. Nothing here describes TikTok's operations, data, systems or results. The point of
the report is to show *how* a governance platform would be measured, with numbers that are internally consistent.

Period: last 90 days of the simulation (14 Sep 2026 - 12 Dec 2026), compared with the 90 days before. Source: the
dashboard (`docs/DASHBOARD.md`), whose headline totals are checked against independent SQL in
`tests/test_dashboard.py`.

## 1. Situation

| Signal | Value | Change vs previous 90 days | Reading |
|---|---:|---:|---|
| Violations | 6,101 | +37.7% | violation volume is growing faster than transactions (+23.1%) |
| Misleading description violations | 2,289 | +114% | the main driver of the growth |
| Investigations started | 5,085 | +38.5% | workload follows violations |
| Investigation SLA met | 74.4% | -12.7 pp | below the fictional 85% target |
| Average investigation time | 55.7 h | +36.2% | queues are slowing down |
| Open investigations (backlog) | 367 | | 87 older than 7 days |
| Sellers in review priority P1 | 405 | | 4.0% of 10,000 sellers |
| Enforcement rate | 98.4% | -0.7 pp | confirmed violations almost always lead to an action |
| Appeal rate / reversal on appeal | 28.7% / 23.5% | +3.7 pp / -0.6 pp | about 1 in 4 appealed actions is overturned |

The simulated operation has a capacity problem, not a detection problem: violations rise, investigations take longer,
SLA drops, and a quarter of appealed enforcement is reversed, which points to decision quality under time pressure.

## 2. What the platform changes

| Capability | Before (simulated baseline) | With the platform |
|---|---|---|
| Finding risky sellers | rule thresholds only | rule score + Isolation Forest anomaly + Random Forest probability, one queue P1-P4 |
| Data from 13 file formats | manual spreadsheets, duplicates, bad IDs | one ETL with validation, deduplication, rejected-row audit and a DQ report |
| Investigation context | analyst collects files by hand | agents fetch seller profile, risk components, policies and history through a read-only API |
| Enforcement decisions | analyst decides alone | AI recommends with evidence; a human approves, rejects or modifies; every decision is logged |
| Reporting | weekly manual report | daily, weekly, high-risk, SLA and automation reports from the API and the dashboard |

## 3. Detection quality (measured)

Hold-out test split of 2,000 sellers, 355 of them truly high-risk by the simulation's hidden labels. No model or
threshold saw this split during training (`docs/MODEL_CARD.md`).

| Method | Risky sellers caught | Missed | False alarms | Precision | Recall |
|---|---:|---:|---:|---:|---:|
| Rule score >= high (baseline) | 191 | 164 | 2 | 0.990 | 0.538 |
| Rule score >= medium | 261 | 94 | 33 | 0.888 | 0.735 |
| Random Forest (threshold 0.585) | 308 | 47 | 13 | 0.960 | 0.868 |

Against the strict rule baseline, the model catches **117 more risky sellers (+61%)** and cuts misses from 164 to
47, at the cost of 11 more false alarms. Against the looser rule threshold it catches 47 more with 20 fewer false
alarms. Those false alarms are why model output only sets review priority: it never triggers enforcement by itself.

## 4. Automation effectiveness (how it is measured)

The platform logs every agent run (`ai_agent_executions`) and every human decision (`human_review_decisions`). These
metrics are defined on those tables (AI automation and Human review pages, `/reports/automation`):

| Metric | Definition | Target direction |
|---|---|---|
| Runs sent to review | share of runs with an enforcement recommendation | stable |
| Approval rate | approved as recommended / decided | up, while appeals do not rise |
| Override rate | rejected or modified / decided | down over time; a rising rate means the AI is drifting |
| Time to decision | review created -> decided | down |
| Evidence grounding | cited IDs that exist in the database | 100% (checked by `.\scripts\integration.cmd`) |
| Agent latency and error rate | per agent, per day | down |

**Status:** at the time of writing no live agent traffic has been logged (the integration check reports 0 runs), so
these metrics have no values yet. They are not estimated here.

## 5. Capacity estimate (assumption, not a measurement)

If AI pre-assembly of evidence saved 30 minutes per investigation (an assumption to be tested, not a result), the
5,085 investigations of the last 90 days would free about 2,540 analyst hours per quarter, roughly 1.3 full-time
analysts at 1,950 hours a year. Replace the 30 minutes with the measured time to decision once agent traffic exists.

## 6. Controls that protect the business

- Every enforcement recommendation (warning and above) needs a named human reviewer's decision. The rule is enforced
  by the API, not by the prompt.
- Agents read through fixed, parameterized queries with a least-privilege role; they cannot run their own SQL.
- Every AI recommendation, its evidence, the reviewer, the final action and whether it overrode the AI are stored.
- Evidence IDs are checked against the database to catch invented records.

## 7. Recommendations

1. Put misleading-description cases on a dedicated, partly automated track: it is the fastest-growing violation type.
2. Route P1 sellers (405) to senior reviewers first; use the AI's evidence pack to bring average investigation time
   back under the SLA.
3. Review the 23.5% appeal reversal rate by violation type and team: reversals are the clearest cost of wrong
   decisions.
4. Run the agents on real traffic for four weeks and replace the assumption in section 5 with measured time to
   decision and override rate before any wider rollout.

## Limitations

- Synthetic data: patterns were designed into the generator, so the model's performance is an upper bound on what
  real, messier data would give.
- No live agent traffic yet; automation metrics are defined but not measured.
- Single-machine setup; no production deployment, load testing or per-user authentication.
