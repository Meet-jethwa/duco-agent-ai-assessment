# Cost Flow
> INVENTED PLAN TERMS FOR ASSESSMENT ONLY — NOT REAL POLICY DATA

## standard second-payer rule, 29881 paid in full, physio covered, primary-first choice
```mermaid
flowchart LR
  pt["Priya Sen bill Rs 30,000"]
  pt -->|1st Rs 16,000| pt_1["Insurer1 (Plan A)"]
  pt -->|2nd Rs 4,500| pt_2["Insurer2 (Plan B)"]
  pt -->|you Rs 9,500| pt_3["Out of pocket"]
  surgery["Aarav Sen bill Rs 4,50,000"]
  surgery -->|1st Rs 3,82,500| surgery_1["Insurer2 (Plan B)"]
  surgery -->|2nd Rs 67,500| surgery_2["Insurer1 (Plan A)"]
  surgery -->|you Rs 0| surgery_3["Out of pocket"]
```

## non-duplication second-payer rule, 29881 cut by half, physio not covered, primary-first choice
```mermaid
flowchart LR
  pt["Priya Sen bill Rs 30,000"]
  pt -->|1st Rs 0| pt_1["Insurer1 (Plan A)"]
  pt -->|2nd Rs 0| pt_2["Insurer2 (Plan B)"]
  pt -->|you Rs 30,000| pt_3["Out of pocket"]
  surgery["Aarav Sen bill Rs 4,50,000"]
  surgery -->|1st Rs 3,37,500| surgery_1["Insurer2 (Plan B)"]
  surgery -->|2nd Rs 0| surgery_2["Insurer1 (Plan A)"]
  surgery -->|you Rs 1,12,500| surgery_3["Out of pocket"]
```

| Scenario | Insurer1 | Insurer2 | You |
|---|---|---|---|
| standard second-payer rule, 29881 paid in full, physio covered, primary-first choice | Rs 83,500 | Rs 3,87,000 | Rs 9,500 |
| standard second-payer rule, 29881 paid in full, physio covered, swapped choice | Rs 3,68,000 | Rs 1,02,500 | Rs 9,500 |
| standard second-payer rule, 29881 paid in full, physio not covered, primary-first choice | Rs 67,500 | Rs 3,82,500 | Rs 30,000 |
| standard second-payer rule, 29881 paid in full, physio not covered, swapped choice | Rs 3,52,000 | Rs 98,000 | Rs 30,000 |
| standard second-payer rule, 29881 cut by half, physio covered, primary-first choice | Rs 78,500 | Rs 3,42,000 | Rs 59,500 |
| standard second-payer rule, 29881 cut by half, physio covered, swapped choice | Rs 3,28,000 | Rs 92,500 | Rs 59,500 |
| standard second-payer rule, 29881 cut by half, physio not covered, primary-first choice | Rs 62,500 | Rs 3,37,500 | Rs 80,000 |
| standard second-payer rule, 29881 cut by half, physio not covered, swapped choice | Rs 3,12,000 | Rs 88,000 | Rs 80,000 |
| non-duplication second-payer rule, 29881 paid in full, physio covered, primary-first choice | Rs 16,000 | Rs 3,82,500 | Rs 81,500 |
| non-duplication second-payer rule, 29881 paid in full, physio covered, swapped choice | Rs 3,63,500 | Rs 35,000 | Rs 81,500 |
| non-duplication second-payer rule, 29881 paid in full, physio not covered, primary-first choice | Rs 0 | Rs 3,82,500 | Rs 97,500 |
| non-duplication second-payer rule, 29881 paid in full, physio not covered, swapped choice | Rs 3,52,000 | Rs 30,500 | Rs 97,500 |
| non-duplication second-payer rule, 29881 cut by half, physio covered, primary-first choice | Rs 16,000 | Rs 3,37,500 | Rs 1,26,500 |
| non-duplication second-payer rule, 29881 cut by half, physio covered, swapped choice | Rs 3,23,500 | Rs 30,000 | Rs 1,26,500 |
| non-duplication second-payer rule, 29881 cut by half, physio not covered, primary-first choice | Rs 0 | Rs 3,37,500 | Rs 1,42,500 |
| non-duplication second-payer rule, 29881 cut by half, physio not covered, swapped choice | Rs 3,12,000 | Rs 25,500 | Rs 1,42,500 |
