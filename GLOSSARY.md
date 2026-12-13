# Campaign budget review

This context covers decisions about which client ads to fund, where they can run, and what evidence supports the spend or a future test.

## Language

### Requests, ads, and delivery

**Campaign**:
A client's advertising initiative with a shared goal, audience, and budget.

**Campaign Brief**:
The shared description of a **Campaign**'s goal, audience, success criteria, budget, and deadlines.
_Avoid_: Case brief for the campaign-wide description

**Case**:
One client request for a funding decision, with its own **Objective**, **Case Budget**, **Guardrail**, **Evidence Cutoff**, and **Decision Deadline**. Several cases can refer to the same **Campaign Brief**.
_Avoid_: Campaign when referring to one decision

**Scope**:
The combination of market, audience, and delivery conditions associated with an advertising opportunity. **Scope Eligibility** determines whether it is open to the **Case**.
_Avoid_: Market when referring to the full set of conditions

**Scope Eligibility**:
The approval status of a **Scope** for a **Case**.

**Ad Variant**:
A particular ad configuration, including its copy, call to action, and any attached **Creative Asset**.
_Avoid_: Asset when referring to the whole ad

**Campaign Ad**:
An **Ad Variant** belonging to the client's **Campaign** and eligible for consideration for client spend when the case requirements are met.
_Avoid_: Peer Ad, benchmark ad

**Peer Ad**:
An **Ad Variant** from another advertiser supplied as a possible source of inspiration or a **Peer Benchmark**.
_Avoid_: Campaign Ad

**Creative Asset**:
An image or video attached to an **Ad Variant**. Several variants can share the same asset.

**Delivery**:
A historical instance of an **Ad Variant** running in a **Scope**, with its own date, spend, and performance evidence.
_Avoid_: Scope, booking, or rollout for the historical instance

**Served Window**:
The portion of a video that viewers received in a **Delivery**, identified by its start and end within the original **Creative Asset**.

**Creative Clearance**:
The approval conditions for the copy, call to action, imagery, video, or presentation of a specific **Booking**.

### Outcomes, limits, and evidence

**Funnel Event**:
A measured step toward a **Qualifying Outcome**, such as a click, start, or unverified submission.
_Avoid_: Conversion when the event is only an intermediate step

**Qualifying Outcome**:
A result that meets the **Case**'s success criteria, including any required eligibility, completion, measurement window, and counting unit.
_Avoid_: Funnel Event, gross result

**Objective**:
The criterion the **Case** asks the funding plan to improve, such as lower **Cost per Outcome**, a higher **Qualifying Outcome** count, or higher **Net Value**.
_Avoid_: Guardrail, success event

**Cost per Outcome**:
The media cost per **Qualifying Outcome** for the evidence being compared.

**Net Value**:
The economic contribution attributable to the **Qualifying Outcome** count after the applicable incentives and media cost.
_Avoid_: Gross contribution, revenue

**Secondary Metric**:
The measure the **Case** protects while pursuing its **Objective**, such as the uninstall rate or the share of bookings from intended companies.
_Avoid_: Guardrail when referring to the measure alone

**Guardrail**:
The acceptable ceiling or floor for a **Secondary Metric**, including which side of the threshold passes.
_Avoid_: Secondary Metric when referring to the limit itself

**Evidence Cutoff**:
The last date through which historical evidence may inform the **Case**.
_Avoid_: Decision Deadline, Settlement Date

**Publication Date**:
The date an **Evidence Snapshot** becomes available to the decision maker.
_Avoid_: Settlement Date, Effective Date

**Evidence Snapshot**:
A dated report of a **Delivery**'s measurement, audit, or settlement status at the time it was published.
_Avoid_: New delivery when referring to a revision of existing evidence

**Settlement Date**:
The date a measurement is expected to finalize. A finalized result becomes usable when evidence of it is published.
_Avoid_: Publication Date

**Decision Deadline**:
The date by which the client needs the **Case**'s rollout decision.
_Avoid_: Evidence Cutoff, Test Result Deadline

**Test Result Deadline**:
The latest date by which a proposed **A/B Comparison** must have usable results for the client.
_Avoid_: Decision Deadline, delivery end date

### Funding and comparisons

**Case Budget**:
The remaining funds available for the **Case**'s decision.
_Avoid_: Campaign budget when referring to the remaining funds for one case

**Effective Date**:
The first date on which an approval, price, or limit applies.
_Avoid_: Publication Date

**Spend Cap**:
The maximum spend allowed for a **Scope**, an **Ad Variant** in a scope, or a group sharing one limit.
_Avoid_: Case Budget, Remaining Capacity

**Remaining Capacity**:
The unused quantity of an operational resource, measured in the unit specified by the approval.
_Avoid_: Spend Cap when referring to a quantity of units

**Booking**:
A future opportunity to run an **Ad Variant** in a **Scope** under specified terms.
_Avoid_: Delivery for the future opportunity

**Fixed Booking**:
A **Booking** offered at a set price as an indivisible option, which may include several placements.
_Avoid_: Spend Cap when referring to the quoted price

**Rollout Allocation**:
A recommended amount of the **Case Budget** to spend on an **Ad Variant** in an approved **Scope**.
_Avoid_: Historical spend, test budget

**Unallocated Budget**:
The part of the **Case Budget** left after every **Rollout Allocation**, before any proposed test.
_Avoid_: Budget after testing

**A/B Comparison**:
A completed or proposed comparison between two conditions, each a **Comparison Arm**, with defined differences and conditions held fixed.
_Avoid_: A before-and-after trend when assignment and controls are unspecified

**Comparison Arm**:
One of the two conditions in an **A/B Comparison**, potentially represented by several **Delivery** records.
_Avoid_: Ad Variant when referring to the assigned condition as a whole

**Peer Benchmark**:
A reference performance measure from a **Peer Ad** with a comparable goal, audience, measurement window, and metric definition.
_Avoid_: Peer inspiration when referring to a numeric comparison

**Test Feasibility**:
Whether each **Comparison Arm** can enroll, run, and yield usable results within the available funds and any **Test Result Deadline**.
_Avoid_: Test approval, test success
