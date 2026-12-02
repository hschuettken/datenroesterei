---
title: Sales planning - key-user training
confidential: Internal - training material
---

<!-- layout: title -->
# Sales planning
## Key-user training
Module 1: from region selection to a published plan

---
<!-- layout: agenda -->
# Today: four steps from an empty plan to a published version
1. Choose your region
2. Copy actuals as a starting point
3. Enter quantities and calculate values
4. Check and publish

Notes: Ask who has planned in the old spreadsheet process. Keep this slide short.

---
<!-- layout: section -->
# Enter and calculate
Plan entry page

---
<!-- layout: image -->
# Plan entry: enter quantities, values follow automatically
![Plan entry page](img/plan-entry.png)
- Quantities per product and month [I]
- **Calculate values** runs `DEMO_DA_VALUE` [I]
- **Save** publishes the version for everybody [I]

Notes: Demonstrate with one product first. Point out that Save publishes.

---
<!-- layout: two-column -->
# Copy actuals is optional, Calculate values is not
**Copy actuals**
- Starting point from last year [I]
- Overwrites existing plan values (derived)
|||
**Calculate values**
- Needed after every change of quantities [I]
- Uses the price plan of `DEMO_PRICE` [I]

---
# Three buttons, three effects
| Button | Starts | Result |
|---|---|---|
| Copy actuals | `DEMO_DA_COPY_ACTUALS` | Plan filled from actuals |
| Calculate values | `DEMO_DA_VALUE` | Amounts recalculated |
| Save | `DEMO_MA_PLAN_RUN` | Version published |

---
<!-- layout: statement -->
# Nothing is published until you confirm "Save"
Until then, your entries are private to you.
