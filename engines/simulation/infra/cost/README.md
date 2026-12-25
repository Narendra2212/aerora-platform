# Cost-control permissions (v0.3)

Two small, read-only permissions that the cost-optimization features in `tools/adp24ctl.py` need on the
**`aerora-adp24`** profile (never `aws-admin`). Neither one lets anything be changed, started, stopped or
deleted beyond what `aerora-adp24` can already do — see exactly what each grants below.

**This is an IAM change.** Per the project rules, IAM changes need your explicit approval and must use the
`aws-admin` profile (the only profile allowed to touch IAM) — Claude does not and cannot apply this for you.
Review `AeroraADP24CostReadOnly.json` below, then attach it yourself.

## What's missing and why

| Permission | Used by | Why it's needed | Blocking if missing? |
|---|---|---|---|
| `ec2:DescribeInstanceAttribute` (on the one worker instance) | `adp24ctl.autostop()` | Before installing the idle auto-stop, the tool reads `instanceInitiatedShutdownBehavior` and **refuses to install unless it reads back `"stop"`** — this is the safety check that guarantees the watchdog can never accidentally terminate the instance instead of stopping it. | **Yes** — `install_autostop` / MCP `adp24_cost install_autostop` raises a `CtlError` and does nothing without it. |
| `ce:GetCostAndUsage` (Cost Explorer, account-wide — AWS does not support scoping this to a resource) | `adp24ctl.cost_report()` | Reports actual month-to-date AWS spend by service, as a cross-check against the uptime-based estimate. | No — `cost report` / MCP `adp24_cost report` works without it and just notes the line is unavailable; everything else in the report (worker uptime/estimate, EBS size, S3 size, recent auto-stops) still works. |

`ec2:DescribeVolumes` and `ec2:DescribeInstances` (also used by the cost report) are already granted by
`infra/iam/AeroraADP24EC2InspectionPolicy.json` — nothing to add there.

## Applying it

```powershell
# as aws-admin — review the file first
aws iam put-user-policy `
  --profile aws-admin `
  --user-name <the IAM user behind aerora-adp24> `
  --policy-name AeroraADP24CostReadOnly `
  --policy-document file://infra/cost/AeroraADP24CostReadOnly.json
```

Swap `put-user-policy`/`--user-name` for `put-role-policy`/`--role-name` if `aerora-adp24` is a role rather than
an IAM user. After attaching, re-run `.\tools\adp24.ps1 cost` or `.\tools\adp24.ps1 autostop IDLE_MIN=30
MAX_UPTIME_H=24` — no restart of anything is required, IAM policy changes take effect immediately.

## Scope notes

- `ec2:DescribeInstanceAttribute` is scoped to the single worker instance ARN
  (`i-049bfc8c905599866`) — it cannot be used to read attributes of any other EC2 instance in the account.
- `ce:GetCostAndUsage` is read-only and cannot be scoped to a resource (a Cost Explorer / IAM limitation, not a
  choice made here); it still cannot change, start, stop or delete anything.
- Starting/stopping the worker itself (`ec2:StartInstances` / `ec2:StopInstances`, scoped to the same instance)
  was granted separately when `adp24_worker` was first set up and tested — not part of this file.
