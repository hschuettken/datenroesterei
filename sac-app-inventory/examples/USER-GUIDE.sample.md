---
title: Sales planning: user guide
subtitle: How to enter, calculate and publish the quarterly sales plan
doctype: User guide
version: 0.9 (draft for review)
date: 2026-06-01
audience: Regional planners
application: DEMO_Sales_Planning
confidential: Internal - generated from facts, reviewed by the application owner
---

# Sales planning: user guide

## What the application is for

The application collects the quarterly sales plan per region and product. Planners enter quantities; the application calculates values from the price plan and publishes the result for reporting [D:BRS-sales-planning.pdf].

> **Note:** You need the role *Regional planner* to change data. Other users see the pages read-only [D:BRS-sales-planning.pdf].

## Pages at a glance

| Page | Purpose | Main actions |
|---|---|---|
| Overview | Choose your region, see plan against actuals | "Start planning" [I] |
| Plan entry | Enter quantities per product and month | "Copy actuals", "Calculate values", "Save" [I] |
| Plan vs. actual | Read-only comparison by region | Version filter [I] |

## Plan entry

![Plan entry page with the quantity table and the three action buttons](img/plan-entry.png)

### What you see

- A table "Quantities" with products in rows and months in columns [I].
- Three buttons above the table: "Copy actuals", "Calculate values" and "Save" [I] [S:plan-entry.png].

### Step by step

1. Select your region on the page *Overview* and click **Start planning** [I].
2. Optional: click **Copy actuals**, choose the source year and confirm with **Copy**. The data action `DEMO_DA_COPY_ACTUALS` copies last year's actuals into the plan version [I].
3. Enter or overwrite quantities in the table.
4. Click **Calculate values**. The data action `DEMO_DA_VALUE` multiplies quantity by the planned price (derived) [I].
5. Click **Save** and confirm. The multi action `DEMO_MA_PLAN_RUN` runs and the plan version is published [I].

> **Warning:** **Save** publishes the version for everybody. Check the values before you confirm [I].

### Messages

| Message | Meaning |
|---|---|
| "Actuals copied" | The copy has finished; the table is refreshed [I]. |

## Terms

| Term | Meaning |
|---|---|
| Plan version | The version `public.Plan` that holds your entries [F] |
| Data action | A stored calculation that the buttons start [F] |

## Open points for the editor

> **Open point:** Planning calendar (deadlines per quarter) is not in the sources. Ask the application owner.

> **Open point:** No screenshot of the dialog "Confirm save" was provided.
