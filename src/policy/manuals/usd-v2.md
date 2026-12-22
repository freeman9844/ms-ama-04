# Policy manual for ruleset usd-v2

Explanatory notes for officers. The ruleset makes the decision; this manual does not change any rule or threshold.

## R001 — Transaction history too short

### Purpose
A knockout for applications whose observed transaction history is shorter than the ruleset threshold, because there is too little cash flow to judge repayment ability.

### What to verify
Check how many complete months of transactions the consented account provides and whether it is the main sales account. If marketplace data is available, check whether the conditions of S001 are met.

### Common false signals
An established marketplace seller can have a short bank history, for example after opening a new account. S001 exists for this case and sends it to officer review.

## R002 — DSCR below the minimum

### Purpose
A knockout for applications whose operating cash flow does not cover existing debt payments plus the new installment at the ruleset threshold. Marketplace reputation cannot substitute for this rule.

### What to verify
Check monthly revenue, operating costs, existing loan repayments and the installment implied by the requested amount and tenor. Review transactions classified as loan or high-cost lender repayments.

### Common false signals
Revenue paid into another account or assigned to an early-payout lender lowers the measured ratio, so check R108 and R112 to see why revenue fell. Advance deposits are treated as loan proceeds, not revenue. A different requested amount or tenor changes the installment and the ratio.

## R003 — Recent selling suspension

### Purpose
A knockout for sellers with a marketplace selling suspension inside the ruleset window. A platform sanction is not offset by ratings or reviews.

### What to verify
Check which marketplace suspended the seller, when the latest suspension happened and whether selling has resumed on that platform.

### Common false signals
The data carries no suspension reason, so a suspension for a minor or disputed issue is treated the same as a serious one. The rule reads only the time since the most recent suspension.

## R004 — Tax filings cover too little of bank revenue

### Purpose
A knockout for applications where filed revenue and revenue seen in the bank account match less than the ruleset threshold, because the reported sales cannot be confirmed.

### What to verify
Compare filed revenue with bank revenue for the same filing periods. If settlement data is available, check whether the conditions of S005 are met.

### Common false signals
Filing schedule differences and simplified or exempt filers can produce a gap. A seller with no filings on record reads as no match. The ratio is also low when bank revenue falls well short of filed revenue, for example when payouts go to another account.

## R102 — High revenue volatility

### Purpose
Sends the case to officer review when monthly revenue varies more than the ruleset threshold, since unstable income makes installments harder to meet.

### What to verify
Look at the monthly revenue series and identify which months drive the swings and whether settlement holds or sales slumps explain them.

### Common false signals
Seasonal sellers swing widely while demand stays steady, which S004 addresses. A single unusually large or small month can also raise the measure.

## R103 — Insufficient cash buffer

### Purpose
Sends the case to officer review when recent account balances cover fewer days of operating spending than the ruleset threshold.

### What to verify
Check recent balances, regular operating outflows and the timing of settlement deposits around installment dates.

### Common false signals
Sellers whose settlements arrive quickly and reconcile fully refill funds often, which S003 addresses. Money held in another account is not seen by this measure.

## R104 — Young business

### Purpose
Sends the case to officer review when the registered business is younger than the ruleset threshold.

### What to verify
Check the business age on the profile and, if marketplace data is available, the earliest listing date and the rating.

### Common false signals
A seller may have traded on marketplaces before registering the business. S002 addresses this case.

## R105 — High-cost lender repayment detected

### Purpose
Sends the case to officer review when a repayment to a high-cost lender appears in the transactions, since it can signal debt stress.

### What to verify
Open the cited transactions, confirm the payee is a lender, and check whether the debt is still outstanding and how much it costs each month.

### Common false signals
A payment to a similarly named vendor can be classified as a lender repayment. The rule counts repayments across the observed history, so a loan already paid off can still raise it.

## R106 — Recent revenue fall

### Purpose
Sends the case to officer review when average daily revenue in the recent window falls below the ruleset threshold relative to the earlier period.

### What to verify
Compare recent and earlier revenue, and check order trends, settlement holds and any assignment of payouts.

### Common false signals
The comparison is not adjusted for season, so an off-season stretch can look like a decline. Payout timing can move deposits across the window boundary.

## R107 — Sales concentrated on one platform

### Purpose
Sends the case to officer review when the largest marketplace's share of settlement sales exceeds the ruleset threshold, because trouble on that platform would cut most income.

### What to verify
Check the platform shares in the settlement data and the seller's standing on the main platform.

### Common false signals
A seller who uses only one platform always meets this rule. Concentration on its own does not show that sales are weak or falling.

## R108 — Settlement deposits do not reconcile

### Purpose
Sends the case to officer review when the share of settlement ledger payouts found as matching bank deposits is below the ruleset threshold, which questions whether sales revenue reaches this account.

### What to verify
Review the unmatched settlements, ask where those payouts went and check for holds, another receiving account or an early-payout arrangement.

### Common false signals
Holds, clawbacks, partial payments and bundled deposits can break exact matching even when the money arrives. Payouts too recent to have reached the account are left out.

## R109 — High recent return rate

### Purpose
Sends the case to officer review when returns as a share of recent marketplace sales exceed the ruleset threshold, because returns reduce the settlements available for repayment.

### What to verify
Compare return rates by marketplace and check how return deductions appear in recent settlements.

### Common false signals
Return behaviour differs between marketplaces, so a high overall rate can reflect the platform mix rather than a product problem.

## R110 — Low marketplace rating

### Purpose
Sends the case to officer review when the review-weighted marketplace rating is below the ruleset threshold, as a sign of customer dissatisfaction.

### What to verify
Check the rating and review count on each marketplace and which platform pulls the average down.

### Common false signals
Platforms use different rating scales and review cultures, so the combined average is not a like-for-like comparison. A rating based on few reviews can move easily.

## R111 — Recent spike in order cancellations

### Purpose
Sends the case to officer review when cancellations as a share of recent marketplace sales exceed the ruleset threshold, because cancelled orders never turn into settlements.

### What to verify
Compare cancellation rates by marketplace and check recent order and settlement trends for the same platforms.

### Common false signals
Cancellation behaviour differs between marketplaces. The rule compares the rate with a fixed threshold, not with the seller's own past, so it does not by itself show a change.

## R112 — Settlements appear sold to an early-payout lender

### Purpose
Sends the case to officer review when unmatched settlements look as if they were paid out early by another party, which would mean those receivables are not free for repayment.

### What to verify
Check the source of the advance deposit, any assignment or early-payout agreement and the settlements that did not arrive.

### Common false signals
This is an estimate from amount and timing. An unrelated deposit of a similar amount shortly before a missing payout can be paired with it.

## R113 — Rising advertising offsets against settlements

### Purpose
Sends the case to officer review when advertising costs deducted from settlements, as a share of sales, rise more than the ruleset threshold.

### What to verify
Check the monthly advertising offsets in the settlement ledger against sales and ask about the advertising plan.

### Common false signals
A planned campaign can raise offsets for a while. A fall in sales raises the share even when advertising spend is flat.

## S001 — Marketplace history substitutes for short bank history

### Purpose
Replaces the R001 knockout with officer review when marketplace tenure, rating, review count and return rate all meet the ruleset conditions. The limit is capped at the substituted maximum. It is not applied when R002, R003 or an engine rule on limit or rate band also fails.

### What to verify
Confirm the listing history, rating, review count and return rate on each marketplace, and look at the cash flow that the short bank history does show.

### Common false signals
Ratings and reviews can be manipulated by self-purchases or incentives. A long listing history does not show how much the business earns now.

## S002 — Marketplace history substitutes for short business tenure

### Purpose
Clears the R104 reason when marketplace tenure and rating meet the ruleset conditions, showing the seller was operating before registration. It is not applied when a rule that cannot be substituted, such as R002 or R003, also fails.

### What to verify
Confirm the earliest listing date, the rating and that the listing belongs to the same business.

### Common false signals
Tenure is measured from the earliest listing, so an old listing with little activity still counts. Ratings can be manipulated.

## S003 — Fast, reconciled settlements offset a thin cash buffer

### Purpose
Clears the R103 reason when settlements reconcile with deposits and turn into cash quickly enough under the ruleset conditions, so repayment funds are refilled often. After the loan, monitoring watches the recent reconciliation ratio against a floor.

### What to verify
Check unmatched settlements, days to cash by platform and the balance around installment dates.

### Common false signals
Days to cash comes from platform payout schedules weighted by sales share, not from delays observed for this seller. A later hold or assignment can break a good past record.

## S004 — Long marketplace track record explains seasonal revenue swings

### Purpose
Clears the R102 reason when marketplace tenure, review count and rating meet the ruleset conditions, treating revenue swings as seasonal. After the loan, monitoring compares recent orders with the same period a year earlier.

### What to verify
Check the monthly revenue series for a repeating seasonal pattern and compare current orders with the same season before.

### Common false signals
The conditions test reputation and tenure, not seasonality itself, so swings from another cause can also be cleared.

## S005 — Settlement ledger confirms revenue that tax filings under-report

### Purpose
Replaces the R004 knockout with officer review when the settlement ledger reconciles with deposits and marketplace tenure meets the ruleset conditions. The limit is capped at the substituted maximum. After the loan, monitoring watches the recent reconciliation ratio against a floor.

### What to verify
Compare ledger payouts, bank revenue and filed revenue, and ask why the filings are lower.

### Common false signals
A reconciled ledger shows that sales money arrives, not why the filings differ. The under-reporting risk remains for the officer to judge.
