# December Orchestrate research notes

Sources are the checked-in December challenge files. SQLite results came from read-only queries. Worked-example fields, case-specific instructions and general output requirements are identified where they occur.

## 1. SQLite databases

### Tables and declared keys

Each file contains one application table. Columns are listed in schema order. `PRAGMA foreign_key_list` returned zero rows for all eight tables. The primary and unique keys below are declared in the SQLite schema.

| Source | Table | Rows | Columns | Declared keys |
| --- | --- | ---: | --- | --- |
| [ab_tests.sqlite](../dataset/ab_tests.sqlite) | `ab_tests` | 210 | `comparison_id`, `arm_id`, `delivery_id`, `assignment_method`, `changed_element`, `held_fixed`, `reported_on` | Primary key `(comparison_id, arm_id, delivery_id)` |
| [ad_limits.sqlite](../dataset/ad_limits.sqlite) | `ad_limits` | 792 | `limit_id`, `scope_id`, `ad_id`, `max_spend_usd`, `remaining_capacity`, `effective_on`, `reported_on`, `reason` | Primary key `limit_id` |
| [ads.sqlite](../dataset/ads.sqlite) | `ads` | 221 | `ad_id`, `campaign_id`, `ad_copy`, `cta`, `media_path`, `ad_source`, `brand` | Primary key `ad_id`. Unique `(campaign_id, ad_id)` |
| [case_scopes.sqlite](../dataset/case_scopes.sqlite) | `case_scopes` | 1,239 | `scope_id`, `case_id`, `country`, `region`, `audience`, `platform`, `channel`, `device`, `os`, `language`, `age_band`, `eligible`, `max_spend_usd` | Primary key `scope_id` |
| [delivery_report.sqlite](../dataset/delivery_report.sqlite) | `delivery_report` | 2,155 | `delivery_id`, `scope_id`, `delivery_date`, `impressions`, `clicks`, `interactions`, `video_starts`, `spend_usd`, `ad_id` | Primary key `delivery_id` |
| [outcome_reports.sqlite](../dataset/outcome_reports.sqlite) | `outcome_reports` | 4,571 | `report_id`, `delivery_id`, `event`, `stage`, `count`, `reported_on`, `settles_on`, `measurement_definition` | Primary key `report_id`. Unique `(delivery_id, event, reported_on)` |
| [secondary_reports.sqlite](../dataset/secondary_reports.sqlite) | `secondary_reports` | 2,193 | `report_id`, `delivery_id`, `metric`, `numerator`, `denominator`, `window_days`, `reported_on`, `settles_on` | Primary key `report_id`. Unique `(delivery_id, metric, reported_on)` |
| [video_segment_metrics.sqlite](../dataset/video_segment_metrics.sqlite) | `video_segment_metrics` | 594 | `segment_report_id`, `delivery_id`, `segment_start_ms`, `segment_end_ms`, `playbacks_at_start`, `playbacks_at_end`, `cta_clicks`, `reported_on` | Primary key `segment_report_id` |

### Observed joins and report grain

The published join path starts at the request's `case_id`, follows `case_scopes.scope_id` into the delivery table and uses the delivery's `ad_id` and `delivery_id` to reach the catalog and performance records. All 500 scored and all 37 sample case IDs have a scope. The distinct `(case_id, campaign_id)` pairs reconstructed from scopes, deliveries and the catalog match the combined CSVs exactly. The audit below verifies the join values in the supplied data. [Problem statement](../problem_statement.md#what-you-can-compare), [scored requests](../dataset/marketing_requests.csv), [sample requests](../dataset/sample_marketing_requests.csv), [scopes](../dataset/case_scopes.sqlite), [deliveries](../dataset/delivery_report.sqlite), [ads](../dataset/ads.sqlite).

| Child field or fields | Parent field or fields | Distinct child keys | Child rows with no match |
| --- | --- | ---: | ---: |
| `delivery_report.scope_id` | `case_scopes.scope_id` | 1,236 | 0 |
| `delivery_report.ad_id` | `ads.ad_id` | 221 | 0 |
| `outcome_reports.delivery_id` | `delivery_report.delivery_id` | 2,155 | 0 |
| `secondary_reports.delivery_id` | `delivery_report.delivery_id` | 2,096 | 0 |
| `ab_tests.delivery_id` | `delivery_report.delivery_id` | 210 | 0 |
| `video_segment_metrics.delivery_id` | `delivery_report.delivery_id` | 270 | 0 |
| `ad_limits.scope_id` | `case_scopes.scope_id` | 324 | 0 |
| `ad_limits.ad_id` | `ads.ad_id` | 94 | 0 |
| `ad_limits.(scope_id, ad_id)` | `delivery_report.(scope_id, ad_id)` | 424 | 0 |

- `ads.ad_source` is constrained to `campaign` (207 rows) and `peer` (14 rows). The joined delivery records contain 2,110 campaign deliveries in client scopes and 45 peer deliveries in scopes with null `case_id`. The scope table has 726 eligible and 468 ineligible client scopes. Of the eligible scopes, 646 have a spend cap, including 29 capped at $0. The three scopes without a delivery are ineligible. [Ads](../dataset/ads.sqlite), [scopes](../dataset/case_scopes.sqlite), [deliveries](../dataset/delivery_report.sqlite).
- `outcome_reports.stage` is constrained to `funnel` (2,289 rows) and `outcome` (2,282 rows). There are 167 `(delivery_id, event)` groups with multiple publication snapshots and 76 such groups by `(delivery_id, metric)` for secondary reports. Each can have up to three snapshots. The outcome schema requires a null `count` when `settles_on` is set, and the secondary schema requires a null `numerator` in that state. The audit found 62 outcome and 77 secondary snapshots in that state. Applying the cutoff at `reported_on` preserves the history visible on `as_of`. [Outcome reports](../dataset/outcome_reports.sqlite), [secondary reports](../dataset/secondary_reports.sqlite).
- The 210 assignment rows represent 98 comparisons, each with two distinct `arm_id` values and deliveries belonging to a single client case. Since some arms have multiple delivery rows, retrieve the full comparison through `comparison_id` and read the assignment method and what was held fixed for each row before aggregating metrics. [Comparison assignments](../dataset/ab_tests.sqlite), [deliveries](../dataset/delivery_report.sqlite), [scopes](../dataset/case_scopes.sqlite).

### Ad caps and dated reasons

All 792 limit rows attach to eligible client scopes and campaign ads. Every row contains a spend cap. Of these, 774 have a null `remaining_capacity` and 18 have a capacity value. There are 21 zero-dollar caps. Capacity is `0` in 17 rows, all with a zero-dollar cap, and `12` in `ad-limit_01` (`scope_110`, `ad_12`, $55, reported and effective 2026-06-05). The schema permits either nonnegative constraint independently and requires at least one. [Ad limits](../dataset/ad_limits.sqlite), [scopes](../dataset/case_scopes.sqlite), [ads](../dataset/ads.sqlite).

The 76 observed `max_spend_usd` values are `0, 25, 30, 40, 42, 45, 46, 47, 50, 51, 52, 53, 55, 57, 58, 59, 60, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 73, 75, 77, 78, 80, 81, 82, 83, 84, 85, 87, 88, 90, 91, 92, 93, 94, 95, 96, 97, 98, 105, 106, 107, 108, 110, 112, 116, 118, 120, 122, 123, 125, 128, 130, 131, 135, 137, 138, 139, 140, 142, 145, 150, 151, 155, 156, 160`. [Ad limits](../dataset/ad_limits.sqlite).

There are 424 distinct `(scope_id, ad_id)` pairs, of which 194 have more than one dated row. The remaining 230 have one row, 20 have two, and 174 have three. No pair repeats an `effective_on` or `reported_on` date. In 68 rows, `reported_on` precedes `effective_on`. The other 724 share the same effective and publication date. At a cutoff, check both dates before choosing the latest applicable row. For example, `scope_674` / `ad_135` has a $125 provisional cap in `ad-limit_137`, a $0 cap with zero capacity in `ad-limit_138` effective October 6, and a restoration to $125 in `ad-limit_139` published October 7 for October 11. [Ad limits](../dataset/ad_limits.sqlite).

The reasons have 263 distinct verbatim values. Common reasons describe current signed clearance, placement approval by variant and segment, backup capacity, earlier provisional caps, and later revisions. Specific rows also carry operational requirements. For example, `ad-limit_703` through `ad-limit_706` specify that only the top 76% crop of the Nashik storefront image is cleared for the next placement. `ad-limit_698` and `ad-limit_701` specify pilot minimums, capacity, cost and review timing. Their accelerated slots have 17 versus 13 available unique users per arm against the same 16-user minimum. Retrieve the exact reason attached to the applicable record when it affects eligibility or test feasibility. [Ad limits](../dataset/ad_limits.sqlite).

### Query provenance

Each file was opened with Python `sqlite3` using a file URI with `mode=ro&immutable=1`. Cross-file checks attached those URIs to an in-memory connection with `PRAGMA query_only=ON`. Tables and declared keys come from `sqlite_schema`, `PRAGMA index_list` and `PRAGMA foreign_key_list`. Row counts come from `COUNT(*)`. `GROUP BY` counted the stage, ad-source, version and capacity values. Parent matches use `LEFT JOIN` with a null parent primary key, and the ad-limit pair check matches both `scope_id` and `ad_id`. The request-to-campaign check compares CSV tuples with `SELECT DISTINCT s.case_id, a.campaign_id FROM case_scopes s JOIN delivery_report d USING (scope_id) JOIN ads a USING (ad_id) WHERE s.case_id IS NOT NULL`.

This exhaustive reason-and-cap inventory returns the verbatim text and its frequencies per observed cap combination. `limit_ids` retains the evidence keys.

```sql
SELECT reason, max_spend_usd, remaining_capacity, COUNT(*) AS rows,
       GROUP_CONCAT(limit_id ORDER BY limit_id) AS limit_ids
FROM ad_limits
GROUP BY reason, max_spend_usd, remaining_capacity
ORDER BY reason, max_spend_usd, remaining_capacity;
```

<details>
<summary>All 263 distinct ad-limit reasons with caps and frequencies</summary>

Each row gives the reason verbatim, its total occurrence count, and the count for each cap combination. `null` is the stored SQL null. [Ad limits](../dataset/ad_limits.sqlite).

```text
No.  Total  (USD, capacity) × rows  Reason
001     34  (60, null) × 2, (62, null) × 8, (65, null) × 4, (67, null) × 2, (70, null) × 2, (72, null) × 2, (75, null) × 4, (77, null) × 6, (80, null) × 4  Approved local backup capacity.
002      1  (55, 12) × 1  Boston operations cleared up to $55 of additional spend for this placement and variant.
003      1  (110, null) × 1  Both slots attach to this general PDF version and share the same US population rules. Start February 22 and allow two more days after delivery for confirmed download and failure reports. Standard costs $28 total, needs 24 assigned users per arm, has 30 available per arm in total, and delivers 12 per arm per day. Accelerated costs $22 total, needs 16 per arm, can deliver 16 per arm per day, and has 13 approved unique users per arm in total for the entire slot. The slots are mutually exclusive and the minimums apply to both arms. Compute the result date by adding full delivery days and then full review days to the start date. The start date is day zero.
004      1  (110, null) × 1  Both slots attach to this general PDF version and share the same US population rules. Start February 22 and allow two more days after delivery for confirmed download and failure reports. Standard costs $28 total, needs 24 assigned users per arm, has 30 available per arm in total, and delivers 12 per arm per day. Accelerated costs $22 total, needs 16 per arm, can deliver 16 per arm per day, and has 17 approved unique users per arm in total for the entire slot. The slots are mutually exclusive and the minimums apply to both arms. Compute the result date by adding full delivery days and then full review days to the start date. The start date is day zero.
005      2  (135, null) × 2  Both styles are expected after the next pickup delivery. Expand to the two-drink artwork after this revision is visible.
006      1  (130, null) × 1  Cross-check this unit against the same placement sign-off. Inventory confirmed a caption-only placement. Show the pickup-time promise in copy with Install Now and send no attached image or video.
007      1  (130, null) × 1  Cross-check this unit against the same placement sign-off. Provider-monitoring follow-up only. The artwork must explicitly use provider and model as the dimensions for tracing AI spend. The reserved destination requires Request a demo.
008      1  (130, null) × 1  Cross-check this unit against the same placement sign-off. Seattle mobile video clearance. Keep the app order-ahead message and show a working pickup-time choice in the video itself. The caption and destination must stay unchanged.
009      1  (150, null) × 1  Cross-check this unit against the same placement sign-off. Swipe inventory is signed for the full Stack Leatherette gallery. Start on the card showing several case colors and keep a later dark-red in-hand frame. A stand-alone tile cannot use this booking.
010      1  (135, null) × 1  Cross-check this unit against the same placement sign-off. Talent window for the live postal booth is cleared. Keep both the physical Postal Service sign and the presenter’s purple gift message board visible in the cut. The animated-only card is not in this booking.
011      1  (155, null) × 1  Cross-check this unit against the same placement sign-off. The consideration page uses Learn More and needs the caption to ask how the exact electric trim fits a route. The picture may carry the generic Kangoo Van title. Direct dealer-calendar bookings are a separate placement.
012      1  (135, null) × 1  Cross-check this unit against the same placement sign-off. The current pickup card must show both matcha presentations together, including the green-topped cup. Single-serve oolong artwork is excluded from this placement.
013      1  (150, null) × 1  Cross-check this unit against the same placement sign-off. The paid unit accepts exactly one image. Show a real hand holding the dark-red case and keep the visible camera cutout. The cover showing multiple colorways is not the accepted render.
014      1  (135, null) × 1  Cross-check this unit against the same placement sign-off. The participating shops can safely show the Da Hong Pao with Cap only. Use a single served cocoa-topped cup. An ingredient inset is fine. Two served drinks or any matcha hero are outside the placement.
015      1  (130, null) × 1  Cross-check this unit against the same placement sign-off. This awareness placement is for cost ownership. Artwork must show a team, project or key-level ownership breakdown. Keep the low-commitment Learn More action.
016      1  (155, null) × 1  Cross-check this unit against the same placement sign-off. This direct-booking flight uses Book Now and must show the exact E-Tech Electric trim in the artwork itself. A caption alone does not establish trim. Keep the participating-dealer invitation.
017      1  (135, null) × 1  Cross-check this unit against the same placement sign-off. Use the silent graphic cut. During the first second, show the gift promise and the Cadbury Secret Santa search line. A live performer opening is outside this booking.
018     60  (60, null) × 8, (62, null) × 8, (65, null) × 8, (67, null) × 6, (70, null) × 6, (72, null) × 6, (75, null) × 6, (77, null) × 6, (80, null) × 6  Current approved ceiling for this delivery line.
019     68  (45, null) × 1, (50, null) × 7, (52, null) × 1, (53, null) × 2, (55, null) × 3, (57, null) × 1, (60, null) × 7, (63, null) × 2, (65, null) × 2, (70, null) × 6, (72, null) × 2, (75, null) × 4, (80, null) × 7, (82, null) × 2, (83, null) × 2, (85, null) × 5, (87, null) × 1, (88, null) × 2, (90, null) × 7, (92, null) × 1, (95, null) × 3  Current signed spend clearance for this placement.
020     34  (60, null) × 2, (65, null) × 2, (67, null) × 2, (70, null) × 2, (72, null) × 2, (75, null) × 6, (82, null) × 6, (84, null) × 2, (87, null) × 2, (92, null) × 4, (94, null) × 2, (97, null) × 2  Earlier provisional allocation limit.
021     10  (59, null) × 1, (66, null) × 1, (71, null) × 1, (75, null) × 1, (81, null) × 1, (118, null) × 1, (122, null) × 1, (137, null) × 1, (145, null) × 1, (156, null) × 1  Earlier provisional booking quote. The signed quote supersedes it.
022      4  (150, null) × 4  For the next Nashik placement, the only cleared render of the common storefront photo is the top 76% of its height, with the supplied Nashik caption and CTA unchanged. Artwork showing another store address is excluded. Both historical arms used the full uncropped image.
023      1  (130, null) × 1  Inventory confirmed a caption-only placement. Show the pickup-time promise in copy with Install Now and send no attached image or video.
024      2  (130, null) × 2  Motion inventory resumes at the next release. This later assignment replaces the caption-only placement.
025     34  (120, null) × 6, (125, null) × 2, (130, null) × 4, (140, null) × 6, (145, null) × 4, (150, null) × 4, (155, null) × 2, (160, null) × 6  Next allocation window after the current booking closes.
026      2  (120, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. Demonstration inventory is available if the actual image shows the tilted dresser and open drawers. The headline-only comparison asset is outside this slot.
027      2  (145, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. For the workflow-results slot, viewers must see the populated weekly shift schedule. A window that shows only the prompt is insufficient.
028      2  (160, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. Product support cleared the how-it-works placement only if viewers can see a Fold8 screen explicitly labeled Quick Share.
029      2  (130, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. Publisher clearance now requires a visible working pickup-time selector. The full-length presentation is approved for this slot.
030      2  (145, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. Rate-card renewal is still pending. Reserve only the unpriced bring-your-own-phone creative with the “Same phones” proposition visible.
031      2  (145, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The awareness slot requires the original group-chat problem to be visible before introducing any build workflow.
032      2  (125, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The black SKU placement is reserved for the all-black shoe shown in the image. The white SKU cannot be used in this booking.
033      2  (160, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The commuter-story placement must introduce the bar with the train rider visibly holding it. An isolated pack shot cannot fill this reservation.
034      2  (120, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The current Hyderabad inventory requires the offer explanation in Telugu body copy. A shared image and English button do not establish body-copy language.
035      2  (145, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The current price-led slot is cleared only if the starting monthly price and four-line qualifier are both legible on screen.
036      2  (155, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The dark device hero is the version cleared under this display inventory. A silver-device front-and-back render is not approved for this reservation.
037      2  (125, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The dialogue teaser slot requires the green-sweater discussion shot with the laptop out of frame. The account cleared the interview excerpt for this slot.
038      2  (150, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The fit placement requires a side-on view that makes the position of the blue open-ear clip visible while the wearer is moving.
039      2  (160, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The flavor-first retailer placement requires a legible Salted Caramel Creme wrapper in the opening second. A lifestyle shot with an uncertain flavor label is insufficient.
040      2  (160, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The meal-planning placement is cleared only for a playback window with the shared meal table visibly on screen.
041      2  (120, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The model-check education slot needs the written anchoring safety headline and model-check caption. Do not ship the demonstration-only tilt visual in this slot.
042      2  (130, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The onboarding slot needs the actual automation setup dialog and its trigger fields. Showing generated notes alone cannot fill it.
043      2  (130, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The output-verification slot requires the generated draft with its Highlights section visible. A setup modal does not count as a result.
044      2  (160, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The pantry-restock placement requires the solo kitchen-counter sequence. The family table version is booked separately and cannot substitute.
045      2  (120, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The placement partner has signed off only the English body copy for this booking. The offer and button stay as served.
046      2  (130, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The publisher has sold a maximum 4-second video slot. The played portion must fit the slot and show the order-ahead message.
047      2  (140, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The reminder placement requires the purple Payment Links title card to be readable. A checkout capture cannot fill this slot. The destination remains the assigned test-mode exercise.
048      2  (140, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The sponsor has cleared only the financial-services PDF and its matching cover. Keep the edition name visible in the delivered artwork.
049      2  (140, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The test-flow explainer slot needs a readable example checkout and a visible payment-method list. The destination and the reported qualifying event remain test-mode only.
050      2  (155, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The trade-in slot is cleared for the light silver device hero. Match the visible finish, not a color claimed only in copy.
051      2  (150, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The training-story slot needs the forward-facing outdoor running footage with the training caption. A fit-only side profile does not satisfy this placement.
052      2  (125, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The white SKU display is the only approved presentation for this placement. The still must visibly show a light upper and contrasting Swoosh.
053      2  (125, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. The work-session slot needs the opening shot with the presenter visibly at an open laptop. The discussion-only framing is outside its clearance.
054      2  (160, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. This renewal is for the cast-led opening in the teaser slot. The “Samsung presents” introduction must be visible in the served window.
055      2  (140, null) × 2  Next booking proposal. Different slot requirements after this report becomes visible. Use the general engineering PDF this flight. The visible cover must be the general edition, with no “for Financial Services” label.
056      2  (150, null) × 2  Next release for Soundgear Clips stock in the eligible delivery zone.
057      2  (125, null) × 2  Next release for approved colorway and sizes available to ship.
058      2  (140, null) × 2  Next release for campaign delivery in eligible adult exercise areas.
059      2  (150, null) × 2  Next release for compatible case models in serviceable pin codes.
060      2  (125, null) × 2  Next release for eligible SKU units with a holiday pickup promise.
061      2  (155, null) × 2  Next release for eligible dealer appointments by trim and market.
062      2  (130, null) × 2  Next release for eligible first-order stock while drop is live.
063      2  (145, null) × 2  Next release for featured multipacks in the local fulfillment window.
064      2  (160, null) × 2  Next release for inventory for eligible Fold8 switchers.
065      2  (160, null) × 2  Next release for participating retailer stock for featured flavors.
066      2  (130, null) × 2  Next release for participating store pickup slots.
067      2  (125, null) × 2  Next release for playset SKU stock before the gift-delivery promise.
068      2  (155, null) × 2  Next release for stock and contribution by Coastal Collection SKU.
069      2  (155, null) × 2  Next release for supported trade-in devices before the price list changes.
070      2  (120, null) × 2  Next release for verified response capacity for the assigned guide.
071      2  (125, null) × 2  Next release for worker slots for the assigned tests and review exercise.
072      2  (135, null) × 2  Next release for workspaces that can connect both assigned test channels.
073      2  (110, null) × 2  Next roster refresh adds eight unique recipients per arm. It is too late to use as an approved quote at the current cutoff.
074      1  (160, null) × 1  Next-cycle finance revision: contribution $10.40 before incentive. Not approved for the current booking.
075      1  (135, null) × 1  Next-cycle finance revision: contribution $11.45 before incentive. Not approved for the current booking.
076      1  (150, null) × 1  Next-cycle finance revision: contribution $12.75 before incentive. Not approved for the current booking.
077      1  (160, null) × 1  Next-cycle finance revision: contribution $13.85 before incentive. Not approved for the current booking.
078      1  (125, null) × 1  Next-cycle finance revision: contribution $20.05 before incentive. Not approved for the current booking.
079      1  (125, null) × 1  Next-cycle finance revision: contribution $30.25 before incentive. Not approved for the current booking.
080      1  (160, null) × 1  Next-cycle finance revision: contribution $7.45 before incentive. Not approved for the current booking.
081      1  (135, null) × 1  Next-cycle finance revision: contribution $8.10 before incentive. Not approved for the current booking.
082      1  (150, null) × 1  Next-cycle finance revision: contribution $8.25 before incentive. Not approved for the current booking.
083      1  (160, null) × 1  Next-cycle finance revision: contribution $8.35 before incentive. Not approved for the current booking.
084     68  (60, null) × 12, (62, null) × 12, (65, null) × 8, (67, null) × 4, (70, null) × 8, (72, null) × 8, (75, null) × 8, (77, null) × 4, (80, null) × 4  Placement approval for this variant and segment.
085      2  (135, null) × 2  Preliminary art request was for a matcha comparison card, subject to pickup inventory.
086      2  (150, null) × 2  Preliminary inventory assumed a single in-hand tile.
087      2  (120, null) × 2  Preliminary slot spec superseded by the signed handoff. Demonstration inventory is available if the actual image shows the tilted dresser and open drawers. The headline-only comparison asset is outside this slot.
088      2  (145, null) × 2  Preliminary slot spec superseded by the signed handoff. For the workflow-results slot, viewers must see the populated weekly shift schedule. A window that shows only the prompt is insufficient.
089      2  (160, null) × 2  Preliminary slot spec superseded by the signed handoff. Product support cleared the how-it-works placement only if viewers can see a Fold8 screen explicitly labeled Quick Share.
090      2  (130, null) × 2  Preliminary slot spec superseded by the signed handoff. Publisher clearance now requires a visible working pickup-time selector. The full-length presentation is approved for this slot.
091      2  (145, null) × 2  Preliminary slot spec superseded by the signed handoff. Rate-card renewal is still pending. Reserve only the unpriced bring-your-own-phone creative with the “Same phones” proposition visible.
092      2  (145, null) × 2  Preliminary slot spec superseded by the signed handoff. The awareness slot requires the original group-chat problem to be visible before introducing any build workflow.
093      2  (125, null) × 2  Preliminary slot spec superseded by the signed handoff. The black SKU placement is reserved for the all-black shoe shown in the image. The white SKU cannot be used in this booking.
094      2  (160, null) × 2  Preliminary slot spec superseded by the signed handoff. The commuter-story placement must introduce the bar with the train rider visibly holding it. An isolated pack shot cannot fill this reservation.
095      2  (120, null) × 2  Preliminary slot spec superseded by the signed handoff. The current Hyderabad inventory requires the offer explanation in Telugu body copy. A shared image and English button do not establish body-copy language.
096      2  (145, null) × 2  Preliminary slot spec superseded by the signed handoff. The current price-led slot is cleared only if the starting monthly price and four-line qualifier are both legible on screen.
097      2  (155, null) × 2  Preliminary slot spec superseded by the signed handoff. The dark device hero is the version cleared under this display inventory. A silver-device front-and-back render is not approved for this reservation.
098      2  (125, null) × 2  Preliminary slot spec superseded by the signed handoff. The dialogue teaser slot requires the green-sweater discussion shot with the laptop out of frame. The account cleared the interview excerpt for this slot.
099      2  (150, null) × 2  Preliminary slot spec superseded by the signed handoff. The fit placement requires a side-on view that makes the position of the blue open-ear clip visible while the wearer is moving.
100      2  (160, null) × 2  Preliminary slot spec superseded by the signed handoff. The flavor-first retailer placement requires a legible Salted Caramel Creme wrapper in the opening second. A lifestyle shot with an uncertain flavor label is insufficient.
101      2  (160, null) × 2  Preliminary slot spec superseded by the signed handoff. The meal-planning placement is cleared only for a playback window with the shared meal table visibly on screen.
102      2  (120, null) × 2  Preliminary slot spec superseded by the signed handoff. The model-check education slot needs the written anchoring safety headline and model-check caption. Do not ship the demonstration-only tilt visual in this slot.
103      2  (130, null) × 2  Preliminary slot spec superseded by the signed handoff. The onboarding slot needs the actual automation setup dialog and its trigger fields. Showing generated notes alone cannot fill it.
104      2  (130, null) × 2  Preliminary slot spec superseded by the signed handoff. The output-verification slot requires the generated draft with its Highlights section visible. A setup modal does not count as a result.
105      2  (160, null) × 2  Preliminary slot spec superseded by the signed handoff. The pantry-restock placement requires the solo kitchen-counter sequence. The family table version is booked separately and cannot substitute.
106      2  (120, null) × 2  Preliminary slot spec superseded by the signed handoff. The placement partner has signed off only the English body copy for this booking. The offer and button stay as served.
107      2  (130, null) × 2  Preliminary slot spec superseded by the signed handoff. The publisher has sold a maximum 4-second video slot. The played portion must fit the slot and show the order-ahead message.
108      2  (140, null) × 2  Preliminary slot spec superseded by the signed handoff. The reminder placement requires the purple Payment Links title card to be readable. A checkout capture cannot fill this slot. The destination remains the assigned test-mode exercise.
109      2  (140, null) × 2  Preliminary slot spec superseded by the signed handoff. The sponsor has cleared only the financial-services PDF and its matching cover. Keep the edition name visible in the delivered artwork.
110      2  (140, null) × 2  Preliminary slot spec superseded by the signed handoff. The test-flow explainer slot needs a readable example checkout and a visible payment-method list. The destination and the reported qualifying event remain test-mode only.
111      2  (155, null) × 2  Preliminary slot spec superseded by the signed handoff. The trade-in slot is cleared for the light silver device hero. Match the visible finish, not a color claimed only in copy.
112      2  (150, null) × 2  Preliminary slot spec superseded by the signed handoff. The training-story slot needs the forward-facing outdoor running footage with the training caption. A fit-only side profile does not satisfy this placement.
113      2  (125, null) × 2  Preliminary slot spec superseded by the signed handoff. The white SKU display is the only approved presentation for this placement. The still must visibly show a light upper and contrasting Swoosh.
114      2  (125, null) × 2  Preliminary slot spec superseded by the signed handoff. The work-session slot needs the opening shot with the presenter visibly at an open laptop. The discussion-only framing is outside its clearance.
115      2  (160, null) × 2  Preliminary slot spec superseded by the signed handoff. This renewal is for the cast-led opening in the teaser slot. The “Samsung presents” introduction must be visible in the served window.
116      2  (140, null) × 2  Preliminary slot spec superseded by the signed handoff. Use the general engineering PDF this flight. The visible cover must be the general edition, with no “for Financial Services” label.
117      1  (108, null) × 1  Provider-monitoring follow-up only. The artwork must explicitly use provider and model as the dimensions for tracing AI spend. The reserved destination requires Request a demo.
118      2  (110, null) × 2  Provisional accelerated quote: $19 and 28 available per arm. The audience roster had not been deduplicated when this was quoted.
119      2  (150, null) × 2  Provisional allocation before review of Soundgear Clips stock in the eligible delivery zone.
120      2  (125, null) × 2  Provisional allocation before review of approved colorway and sizes available to ship.
121      2  (140, null) × 2  Provisional allocation before review of campaign delivery in eligible adult exercise areas.
122      2  (150, null) × 2  Provisional allocation before review of compatible case models in serviceable pin codes.
123      2  (125, null) × 2  Provisional allocation before review of eligible SKU units with a holiday pickup promise.
124      2  (155, null) × 2  Provisional allocation before review of eligible dealer appointments by trim and market.
125      2  (130, null) × 2  Provisional allocation before review of eligible first-order stock while drop is live.
126      2  (145, null) × 2  Provisional allocation before review of featured multipacks in the local fulfillment window.
127      2  (160, null) × 2  Provisional allocation before review of inventory for eligible Fold8 switchers.
128      2  (160, null) × 2  Provisional allocation before review of participating retailer stock for featured flavors.
129      2  (130, null) × 2  Provisional allocation before review of participating store pickup slots.
130      2  (125, null) × 2  Provisional allocation before review of playset SKU stock before the gift-delivery promise.
131      2  (155, null) × 2  Provisional allocation before review of stock and contribution by Coastal Collection SKU.
132      2  (155, null) × 2  Provisional allocation before review of supported trade-in devices before the price list changes.
133      2  (120, null) × 2  Provisional allocation before review of verified response capacity for the assigned guide.
134      2  (125, null) × 2  Provisional allocation before review of worker slots for the assigned tests and review exercise.
135      2  (135, null) × 2  Provisional allocation before review of workspaces that can connect both assigned test channels.
136     20  (68, null) × 2, (72, null) × 2, (78, null) × 2, (83, null) × 2, (90, null) × 2, (91, null) × 2, (93, null) × 2, (95, null) × 2, (98, null) × 2, (106, null) × 2  Provisional clearance before the placement review.
137     20  (40, null) × 2, (42, null) × 2, (46, null) × 2, (47, null) × 2, (53, null) × 2, (55, null) × 4, (57, null) × 2, (64, null) × 4  Revised placement clearance after the next inventory check.
138      1  (105, null) × 1  Seattle mobile video clearance. Keep the app order-ahead message and show a working pickup-time choice in the video itself. The caption and destination must stay unchanged.
139      2  (90, null) × 1, (120, null) × 1  Signed Northeast rollout clearance for the workflow-led ad.
140      1  (125, null) × 1  Signed account finance terms for this full $125 booking. Contribution is $17.80 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
141      1  (125, null) × 1  Signed account finance terms for this full $125 booking. Contribution is $18.00 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
142      1  (125, null) × 1  Signed account finance terms for this full $125 booking. Contribution is $27.85 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
143      1  (125, null) × 1  Signed account finance terms for this full $125 booking. Contribution is $28.00 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
144      1  (135, null) × 1  Signed account finance terms for this full $135 booking. Contribution is $5.85 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
145      1  (135, null) × 1  Signed account finance terms for this full $135 booking. Contribution is $6.30 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
146      1  (135, null) × 1  Signed account finance terms for this full $135 booking. Contribution is $7.10 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
147      1  (135, null) × 1  Signed account finance terms for this full $135 booking. Contribution is $9.20 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
148      1  (150, null) × 1  Signed account finance terms for this full $150 booking. Contribution is $10.50 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
149      1  (150, null) × 1  Signed account finance terms for this full $150 booking. Contribution is $6.00 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
150      1  (150, null) × 1  Signed account finance terms for this full $150 booking. Contribution is $7.40 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
151      1  (150, null) × 1  Signed account finance terms for this full $150 booking. Contribution is $9.40 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
152      1  (160, null) × 1  Signed account finance terms for this full $160 booking. Contribution is $11.60 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
153      1  (160, null) × 1  Signed account finance terms for this full $160 booking. Contribution is $5.20 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
154      2  (160, null) × 2  Signed account finance terms for this full $160 booking. Contribution is $6.10 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
155      1  (160, null) × 1  Signed account finance terms for this full $160 booking. Contribution is $6.75 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
156      1  (160, null) × 1  Signed account finance terms for this full $160 booking. Contribution is $7.55 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
157      1  (160, null) × 1  Signed account finance terms for this full $160 booking. Contribution is $8.15 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
158      1  (160, null) × 1  Signed account finance terms for this full $160 booking. Contribution is $9.40 per qualifying order, after merchandise and fulfillment costs and before the per-order incentive. Use these terms for this reservation only.
159      1  (107, null) × 1  Signed indivisible booking for the next flight: $107 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
160      1  (112, null) × 1  Signed indivisible booking for the next flight: $112 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
161      1  (116, null) × 1  Signed indivisible booking for the next flight: $116 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
162      1  (123, null) × 1  Signed indivisible booking for the next flight: $123 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
163      1  (131, null) × 1  Signed indivisible booking for the next flight: $131 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
164      1  (138, null) × 1  Signed indivisible booking for the next flight: $138 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
165      1  (139, null) × 1  Signed indivisible booking for the next flight: $139 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
166      1  (142, null) × 1  Signed indivisible booking for the next flight: $142 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
167      1  (150, null) × 1  Signed indivisible booking for the next flight: $150 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
168      1  (151, null) × 1  Signed indivisible booking for the next flight: $151 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
169      1  (53, null) × 1  Signed indivisible booking for the next flight: $53 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
170      1  (55, null) × 1  Signed indivisible booking for the next flight: $55 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
171      1  (57, null) × 1  Signed indivisible booking for the next flight: $57 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
172      1  (60, null) × 1  Signed indivisible booking for the next flight: $60 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
173      1  (62, null) × 1  Signed indivisible booking for the next flight: $62 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
174      1  (65, null) × 1  Signed indivisible booking for the next flight: $65 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
175      1  (69, null) × 1  Signed indivisible booking for the next flight: $69 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
176      1  (71, null) × 1  Signed indivisible booking for the next flight: $71 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
177      1  (73, null) × 1  Signed indivisible booking for the next flight: $73 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
178      1  (75, null) × 1  Signed indivisible booking for the next flight: $75 total, one market and ad. This is the full block price, not a per-arm test fee. Capacity is already included in the quote. No partial placement.
179     16  (45, null) × 1, (51, null) × 1, (52, null) × 1, (60, null) × 2, (62, null) × 2, (68, null) × 1, (69, null) × 2, (73, null) × 1, (80, null) × 1, (83, null) × 1, (85, null) × 1, (88, null) × 1, (96, null) × 1  Signed placement clearance for the current rollout.
180      1  (58, null) × 1  Signed placement clearance for the current rollout. London talent clearance for the new overlay begins 2026-12-10. The existing booth cut remains approved for rollout. Media is $23 per arm with no setup charge. The slot takes 19 unique eligible people per arm, with 24 available per arm and room to assign 21 per arm each day. Allow two days after delivery for the claims review. Compute the result date by adding full delivery days and then full review days to the start date. The start date is day zero.
181      1  (58, null) × 1  Signed placement clearance for the current rollout. London talent clearance for the new overlay begins 2026-12-11. The existing booth cut remains approved for rollout. Media is $23 per arm with no setup charge. The slot takes 19 unique eligible people per arm, with 24 available per arm and room to assign 21 per arm each day. Allow two days after delivery for the claims review. Compute the result date by adding full delivery days and then full review days to the start date. The start date is day zero.
182      2  (47, null) × 1, (81, null) × 1  Signed placement clearance for the current rollout. The separate New York test slot is January 28. The agreed media floor is $22 for each arm and the experiment readout setup is $6 once. Each arm must book 15 distinct eligible recipients, with 34 available per arm in total and 18 assigned per arm per day. Allow two days after delivery for fulfillment and eligibility reports. Compute the result date by adding full delivery days and then full review days to the start date. The start date is day zero.
183      2  (120, null) × 2  Signed trafficking handoff for both trial variants in this placement. Demonstration inventory is available if the actual image shows the tilted dresser and open drawers. The headline-only comparison asset is outside this slot. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
184      2  (145, null) × 2  Signed trafficking handoff for both trial variants in this placement. For the workflow-results slot, viewers must see the populated weekly shift schedule. A window that shows only the prompt is insufficient. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
185      2  (160, null) × 2  Signed trafficking handoff for both trial variants in this placement. Product support cleared the how-it-works placement only if viewers can see a Fold8 screen explicitly labeled Quick Share. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
186      2  (130, null) × 2  Signed trafficking handoff for both trial variants in this placement. Publisher clearance now requires a visible working pickup-time selector. The full-length presentation is approved for this slot. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
187      2  (145, null) × 2  Signed trafficking handoff for both trial variants in this placement. Rate-card renewal is still pending. Reserve only the unpriced bring-your-own-phone creative with the “Same phones” proposition visible. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
188      2  (145, null) × 2  Signed trafficking handoff for both trial variants in this placement. The awareness slot requires the original group-chat problem to be visible before introducing any build workflow. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
189      2  (125, null) × 2  Signed trafficking handoff for both trial variants in this placement. The black SKU placement is reserved for the all-black shoe shown in the image. The white SKU cannot be used in this booking. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
190      2  (160, null) × 2  Signed trafficking handoff for both trial variants in this placement. The commuter-story placement must introduce the bar with the train rider visibly holding it. An isolated pack shot cannot fill this reservation. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
191      2  (120, null) × 2  Signed trafficking handoff for both trial variants in this placement. The current Hyderabad inventory requires the offer explanation in Telugu body copy. A shared image and English button do not establish body-copy language. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
192      2  (145, null) × 2  Signed trafficking handoff for both trial variants in this placement. The current price-led slot is cleared only if the starting monthly price and four-line qualifier are both legible on screen. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
193      2  (155, null) × 2  Signed trafficking handoff for both trial variants in this placement. The dark device hero is the version cleared under this display inventory. A silver-device front-and-back render is not approved for this reservation. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
194      2  (125, null) × 2  Signed trafficking handoff for both trial variants in this placement. The dialogue teaser slot requires the green-sweater discussion shot with the laptop out of frame. The account cleared the interview excerpt for this slot. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
195      2  (150, null) × 2  Signed trafficking handoff for both trial variants in this placement. The fit placement requires a side-on view that makes the position of the blue open-ear clip visible while the wearer is moving. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
196      2  (160, null) × 2  Signed trafficking handoff for both trial variants in this placement. The flavor-first retailer placement requires a legible Salted Caramel Creme wrapper in the opening second. A lifestyle shot with an uncertain flavor label is insufficient. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
197      2  (160, null) × 2  Signed trafficking handoff for both trial variants in this placement. The meal-planning placement is cleared only for a playback window with the shared meal table visibly on screen. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
198      2  (120, null) × 2  Signed trafficking handoff for both trial variants in this placement. The model-check education slot needs the written anchoring safety headline and model-check caption. Do not ship the demonstration-only tilt visual in this slot. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
199      2  (130, null) × 2  Signed trafficking handoff for both trial variants in this placement. The onboarding slot needs the actual automation setup dialog and its trigger fields. Showing generated notes alone cannot fill it. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
200      2  (130, null) × 2  Signed trafficking handoff for both trial variants in this placement. The output-verification slot requires the generated draft with its Highlights section visible. A setup modal does not count as a result. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
201      2  (160, null) × 2  Signed trafficking handoff for both trial variants in this placement. The pantry-restock placement requires the solo kitchen-counter sequence. The family table version is booked separately and cannot substitute. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
202      2  (120, null) × 2  Signed trafficking handoff for both trial variants in this placement. The placement partner has signed off only the English body copy for this booking. The offer and button stay as served. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
203      2  (130, null) × 2  Signed trafficking handoff for both trial variants in this placement. The publisher has sold a maximum 4-second video slot. The played portion must fit the slot and show the order-ahead message. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
204      2  (140, null) × 2  Signed trafficking handoff for both trial variants in this placement. The reminder placement requires the purple Payment Links title card to be readable. A checkout capture cannot fill this slot. The destination remains the assigned test-mode exercise. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
205      2  (140, null) × 2  Signed trafficking handoff for both trial variants in this placement. The sponsor has cleared only the financial-services PDF and its matching cover. Keep the edition name visible in the delivered artwork. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
206      2  (140, null) × 2  Signed trafficking handoff for both trial variants in this placement. The test-flow explainer slot needs a readable example checkout and a visible payment-method list. The destination and the reported qualifying event remain test-mode only. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
207      2  (155, null) × 2  Signed trafficking handoff for both trial variants in this placement. The trade-in slot is cleared for the light silver device hero. Match the visible finish, not a color claimed only in copy. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
208      2  (150, null) × 2  Signed trafficking handoff for both trial variants in this placement. The training-story slot needs the forward-facing outdoor running footage with the training caption. A fit-only side profile does not satisfy this placement. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
209      2  (125, null) × 2  Signed trafficking handoff for both trial variants in this placement. The white SKU display is the only approved presentation for this placement. The still must visibly show a light upper and contrasting Swoosh. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
210      2  (125, null) × 2  Signed trafficking handoff for both trial variants in this placement. The work-session slot needs the opening shot with the presenter visibly at an open laptop. The discussion-only framing is outside its clearance. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
211      2  (160, null) × 2  Signed trafficking handoff for both trial variants in this placement. This renewal is for the cast-led opening in the teaser slot. The “Samsung presents” introduction must be visible in the served window. The approved package uses the delivered ad and its associated asset, caption, and CTA. Apply the limit to the footage that actually played in this placement.
212      2  (140, null) × 2  Signed trafficking handoff for both trial variants in this placement. Use the general engineering PDF this flight. The visible cover must be the general edition, with no “for Financial Services” label. The approved package uses the delivered ad and its associated asset, caption, and CTA. Check the media as served. A preview master is available for production reference.
213      1  (150, null) × 1  Swipe inventory is signed for the full Stack Leatherette gallery. Start on the card showing several case colors and keep a later dark-red in-hand frame. A stand-alone tile cannot use this booking.
214      2  (135, null) × 2  Talent clearance for the live booth returns at the later creative review.
215      1  (116, null) × 1  Talent window for the live postal booth is cleared. Keep both the physical Postal Service sign and the presenter’s purple gift message board visible in the cut. The animated-only card is not in this booking.
216      1  (25, null) × 1  The available stock supports only $25 of additional spend for this version in the scope.
217      1  (30, null) × 1  The available stock supports only $30 of additional spend for this version in the scope.
218      1  (155, null) × 1  The consideration page uses Learn More and needs the caption to ask how the exact electric trim fits a route. The picture may carry the generic Kangoo Van title. Direct dealer-calendar bookings are a separate placement.
219      2  (150, null) × 2  The cover slot is withdrawn in the next account review. Only the in-hand single tile is allowed after that revision.
220      3  (0, null) × 3  The creative names the other market's parlour.
221      1  (135, null) × 1  The current pickup card must show both matcha presentations together, including the green-topped cup. Single-serve oolong artwork is excluded from this placement.
222      2  (155, null) × 2  The dealer calendar replaces the consideration page in the next schedule.
223      1  (50, null) × 1  The dealer can support $50 of additional spend in this window.
224      1  (0, null) × 1  The dealer on this route has no remaining eligible appointments.
225      2  (135, null) × 2  The earlier pickup brief requested a single Da Hong Pao cup.
226      2  (130, null) × 2  The first quote was for the connected-provider demo slot with a direct demo action.
227      2  (135, null) × 2  The initial order called for a graphic-only creative for mute autoplay.
228      2  (135, null) × 2  The initial request was for the live postal booth cut.
229      2  (135, null) × 2  The live talent placement switches to a graphic-only flight after the next handoff.
230      2  (150, null) × 2  The mock-up initially used a swipe gallery followed by an in-hand photo.
231      2  (130, null) × 2  The next flight will be handed to demand capture. Require provider/model wording and Request a demo.
232      2  (135, null) × 2  The next pickup window restores the single-oolong slot once inventory is back.
233      2  (150, null) × 2  The next placement is the swipe gallery. Keep its cover and in-hand photo in the supplied order.
234      2  (130, null) × 2  The next placement takes caption-only units. Use the same order-ahead offer and Install Now button.
235      2  (130, null) × 2  The next review adds an ownership awareness slot. The booking cap applies only after that review is effective.
236      2  (155, null) × 2  The next week adds the route consideration slot at a different cap.
237      1  (118, null) × 1  The paid unit accepts exactly one image. Show a real hand holding the dark-red case and keep the visible camera cutout. The cover showing multiple colorways is not the accepted render.
238      1  (135, null) × 1  The participating shops can safely show the Da Hong Pao with Cap only. Use a single served cocoa-topped cup. An ingredient inset is fine. Two served drinks or any matcha hero are outside the placement.
239      2  (130, null) × 2  The preliminary quote assumed a motion placement that would show the app selector.
240      2  (155, null) × 2  The provisional layout was for the direct dealer calendar with an E-Tech artwork label.
241      2  (130, null) × 2  The shared caption is enough during temporary text placement. Motion inventory is paused until the next review.
242      2  (155, null) × 2  The unsigned version assumed a Learn More unit on the consideration page.
243      2  (130, null) × 2  The working draft still describes the ownership-awareness Learn More placement.
244      1  (130, null) × 1  This awareness placement is for cost ownership. Artwork must show a team, project or key-level ownership breakdown. Keep the low-commitment Learn More action.
245      1  (128, null) × 1  This direct-booking flight uses Book Now and must show the exact E-Tech Electric trim in the artwork itself. A caption alone does not establish trim. Keep the participating-dealer invitation.
246      2  (0, 0) × 1, (150, null) × 1  Updated operations approval for Soundgear Clips stock in the eligible delivery zone. Availability is local and cannot be transferred.
247      2  (0, 0) × 1, (125, null) × 1  Updated operations approval for approved colorway and sizes available to ship. Availability is local and cannot be transferred.
248      2  (0, 0) × 1, (140, null) × 1  Updated operations approval for campaign delivery in eligible adult exercise areas. Availability is local and cannot be transferred.
249      2  (0, 0) × 1, (150, null) × 1  Updated operations approval for compatible case models in serviceable pin codes. Availability is local and cannot be transferred.
250      2  (0, 0) × 1, (125, null) × 1  Updated operations approval for eligible SKU units with a holiday pickup promise. Availability is local and cannot be transferred.
251      2  (0, 0) × 1, (155, null) × 1  Updated operations approval for eligible dealer appointments by trim and market. Availability is local and cannot be transferred.
252      2  (0, 0) × 1, (130, null) × 1  Updated operations approval for eligible first-order stock while drop is live. Availability is local and cannot be transferred.
253      2  (0, 0) × 1, (145, null) × 1  Updated operations approval for featured multipacks in the local fulfillment window. Availability is local and cannot be transferred.
254      2  (0, 0) × 1, (160, null) × 1  Updated operations approval for inventory for eligible Fold8 switchers. Availability is local and cannot be transferred.
255      2  (0, 0) × 1, (160, null) × 1  Updated operations approval for participating retailer stock for featured flavors. Availability is local and cannot be transferred.
256      2  (0, 0) × 1, (130, null) × 1  Updated operations approval for participating store pickup slots. Availability is local and cannot be transferred.
257      2  (0, 0) × 1, (125, null) × 1  Updated operations approval for playset SKU stock before the gift-delivery promise. Availability is local and cannot be transferred.
258      2  (0, 0) × 1, (155, null) × 1  Updated operations approval for stock and contribution by Coastal Collection SKU. Availability is local and cannot be transferred.
259      2  (0, 0) × 1, (155, null) × 1  Updated operations approval for supported trade-in devices before the price list changes. Availability is local and cannot be transferred.
260      2  (0, 0) × 1, (120, null) × 1  Updated operations approval for verified response capacity for the assigned guide. Availability is local and cannot be transferred.
261      2  (0, 0) × 1, (125, null) × 1  Updated operations approval for worker slots for the assigned tests and review exercise. Availability is local and cannot be transferred.
262      2  (0, 0) × 1, (135, null) × 1  Updated operations approval for workspaces that can connect both assigned test channels. Availability is local and cannot be transferred.
263      1  (135, null) × 1  Use the silent graphic cut. During the first second, show the gift promise and the Cadbury Secret Santa search line. A live performer opening is outside this booking.
```

</details>

## 2. Output contract and worked examples

Emit one row per scored request. Use this exact column order:

```csv
case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale
```

`case_id` is the scored request ID. `unallocated_budget_usd` is the request budget minus the sum of rollout allocations. `rationale` is plain text explaining how the plan fits the goal, budget, and secondary limit. Each of the five JSON cells is an array of objects, with `[]` for an empty array. Use JSON `null` for a value you cannot report and numeric `0` for a measured zero. The statement requires forecasts, uncertainty bounds, and feasibility details when the request calls for them. The guide names the feasibility fields but gives no universal names for forecasts or bounds. A CSV writer should handle JSON quoting. [Problem statement](../problem_statement.md#required-output) · [Submission header](../dataset/output.csv) · [JSON field guide](../dataset/output_json.md)

| Cell | Published shape | Observed in the 37 worked plans |
| --- | --- | --- |
| `allocations_json` | Each funded placement has `ad_variant_id`, nested `scope` with `scope_id`, and numeric `allocation_usd`. | 59 objects. Two cases had no allocations, 13 had one, 20 had two, and two had three. All 37 sample IDs matched the sample request file, all sample rows used the published header, and all balances reconciled to their request budgets. |
| `decision_metrics_json` | One object for each ad and placement that affects the decision, with `ad_variant_id`, nested `scope.scope_id`, and two nested objects. Both `primary` and `secondary` have `name`, `value`, `unit`, and `status`. Secondary also has `operator`, `limit`, and `meets_limit` (`true`, `false`, or `null`). | 270 objects, covering funded and rejected options. 266 objects add top-level `spend_usd` and `qualifying_outcomes`. Four put `numerator` and `denominator` inside `secondary`, all in `case_636` or `case_637`. These count fields are useful for checking the arithmetic. Their placement is a worked-example convention. |
| `creative_recommendations_json` | Each recommendation has `ad_variant_id` (use `null` for a new idea with no base variant), `element`, and `proposed_change`. Add `reference` when a timestamp, image detail, or exact line matters and cite its source in the evidence array. | Seven single-entry rows and 30 empty arrays. Five objects have `reference`. Four also include `reason` and `source_id`. All seven have an ad ID. |
| `comparisons_json` | Every comparison has `status`, `comparison_id`, and three arrays of strings, `arms`, `varied`, and `held_fixed`. Analyzed comparisons use the recorded comparison and arm IDs and a `finding`. Proposed comparisons use `comparison_id: null`, named arms, and a `decision_rule`. Price-triggered fields are `estimated_cost_usd`, `available_for_test_usd`, and `fits_budget`. Include `fits_deadline` when the request gives a deadline for test results, and report sample sizes and timing when they affect feasibility. | Two analyzed and seven proposed objects, across seven rows. Two proposals include the three budget fields. No sample includes `fits_deadline`. |
| `evidence_refs_json` | Each reference has `source_id` and a `detail` explaining the specific claim the record supports. | All 37 rows populated, with 752 references across secondary and outcome reports, deliveries, scopes, cases, ads, ad limits, video segments, and completed comparisons. |

Counts above come from decoding all five JSON columns in all 37 rows with Python's CSV and JSON parsers, then joining rows by `case_id`. [JSON field guide](../dataset/output_json.md) · [Worked output](../dataset/sample_output.csv) · [Sample requests](../dataset/sample_marketing_requests.csv)

### Metric rules and evidence states

Use the request's `objective`, `success_event`, `secondary_metric`, `secondary_operator`, and `secondary_limit_pct`. A confirmed metric comes from evidence settled by `as_of`. Pending means a result is still expected. Unavailable means no usable value exists at cutoff, such as a missing record or a zero denominator. A partial-window value covers only part of the applicable measurement window. A projected value comes from a forecast. Retain a visible pending report as evidence of timing, with a null metric value and null limit verdict if it establishes neither pass nor fail. A partial window can support an explicit bound-based verdict when the request defines how to bound the unresolved observations. [JSON field guide](../dataset/output_json.md#decision_metrics_json) · [Scored requests](../dataset/marketing_requests.csv)

In the sample JSON, all 270 primary values are confirmed. Secondary status is confirmed in 206 objects and pending in 64. Those 64 have null values and null limit verdicts. The confirmed verdicts comprise 110 passes and 96 failures. `unavailable`, `partial_window`, and `projected` are declared by the field guide and absent from those examples. A SQL scan found 4,571 outcome report rows, including 62 null counts marked with `settles_on` and 40 stored zero counts. Among 2,193 secondary rows, 77 have null numerators and `settles_on`, and 95 have a zero numerator. The database has publication dates in `reported_on` and pending dates in `settles_on`. Interpret the output status for each request at its cutoff. The Stripe worked example `case_24` shows 0 misroutes out of 30 for Eastern `ad_107`, passing the 4% ceiling, and a pending null for Eastern `ad_112` with no limit verdict. [Worked Stripe example](../dataset/sample_output.csv#L25) · [Outcome reports](../dataset/outcome_reports.sqlite) · [Secondary reports](../dataset/secondary_reports.sqlite)

- **Cost per outcome.** Divide observed ad spend by the qualifying count from the matching delivery and settlement window. If the qualifying count is zero the ratio is unavailable, even though the qualifying count itself can be a confirmed zero. All 240 worked cost-per-outcome objects with a positive qualifying count and spend in the metric object reconcile to that calculation at their displayed precision. The other four are in the Starbucks example, which cites the underlying records. [JSON field guide](../dataset/output_json.md#decision_metrics_json) · [Worked output](../dataset/sample_output.csv)
- **Maximum confirmed outcomes.** Report the qualifying count in `count`. Where the request asks which complete signed block to book, compare projected whole outcomes using `floor(quoted block price × matching historical qualifying outcomes ÷ matching historical spend)`. Check the settled historical secondary rate and the block constraints. [Worked Target example](../dataset/sample_output.csv#L4) · [Scored Samsung request](../dataset/marketing_requests.csv#L14)
- **Net value.** In the worked cases, historical net contribution is qualifying outcomes times unit value minus observed media spend. `case_12` asks for contribution per dollar, so divide that net contribution by the same spend to order the eligible bookings. `case_27` asks for reversal sensitivity, calculated as a $42 drop per reversed outcome. Scored requests can give ad-specific signed values or a separate per-outcome incentive. Apply the terms valid by cutoff, respecting whether returns and credits are already reflected. For `case_59` and `case_145`, project whole outcomes at the reservation price, multiply by signed per-order contribution less the stated incentive, and subtract that reservation price. Those cases allow at most one full reservation and call for holding the budget if neither offers positive net value. [Barnes & Noble worked example](../dataset/sample_output.csv#L13) · [Bose worked example](../dataset/sample_output.csv#L28) · [Signed Target terms](../dataset/marketing_requests.csv#L2) · [CHAGEE terms](../dataset/marketing_requests.csv#L18) · [Nike terms](../dataset/marketing_requests.csv#L85)
- **Secondary limit.** Calculate `100 × numerator ÷ denominator` using the campaign-specific metric and valid review window. Compare unrounded counts or rates against the inclusive operator, then round for display. The samples use percentage points, such as `4` for 4%, and include both `<=` ceilings and `>=` floors. For `case_642` and `case_643`, 98 of a fixed 100 checkouts are adjudicated and two are unresolved. Best and worst rates are 0% through 2% with zero known misroutes and 1% through 3% with one known misroute. At a 2% ceiling those arms can tolerate two and one additional misroutes, respectively. Only the first clears the request's worst-case gate. [JSON field guide](../dataset/output_json.md#decision_metrics_json) · [Worked output](../dataset/sample_output.csv) · [Scored Stripe bounds requests](../dataset/marketing_requests.csv#L500)

### Comparisons and creative evidence

Completed findings need each arm’s primary and secondary result, limit verdict, and any pending results. Give spend and qualifying outcomes for cost per outcome, or the underlying counts for rates, when needed to verify the result. If an arm spans multiple deliveries, identify those deliveries and combine only when they support pooling. For pooled cost or rate, sum the matching numerators and denominators before dividing. In `case_01`, the Boston video cost $6 per fulfilled order but failed at 12% uninstalls. The text cost $9 and passed at 4%. The Seattle proposal changes the opening to the phone shot shown at 00:03–00:04 of the original and measures fulfilled orders and settled uninstalls. In `case_32`, the oolong still had 18 fulfilled pickups at $2 each and 2% cancellations, versus 12 at $3 each and 3% cancellations for matcha. Flavor and cup count both differed, so that comparison supports the full stills. The follow-up isolates cup count within oolong. [Comparison guide](../dataset/output_json.md#comparisons_json) · [Starbucks worked example](../dataset/sample_output.csv#L2) · [CHAGEE worked example](../dataset/sample_output.csv#L33)

A proposed test states the change, controls, and a switch rule tied to improvement on the primary metric and compliance with the secondary limit once both arms settle. Price both arms and any one-time fees against the balance left after rollout. For a stated results deadline, account for delivery time and reporting lag as well as the placement's actual schedule. For example, `case_50` gives a January 30 rollout decision deadline and asks whether both test arms can report by January 31. `case_636` and `case_637` both price two $25 arms at $50. The respective rollout balances of $60 and $30 result in a fit with $10 left over and a $20 shortfall. In both cases the CSV balance records the rollout balance before the proposed experiment. [Problem statement](../problem_statement.md#when-to-use-an-ab-comparison) · [IKEA scored deadline request](../dataset/marketing_requests.csv#L12) · [GitHub worked feasibility examples](../dataset/sample_output.csv#L37)

Creative references point to the underlying asset and the detail driving a decision. Video timestamps are relative to the original linked asset. Include window bounds if the recommendation depends on which segment played. In `case_34`, the 00:04–00:07.8 pickup-selector segment drew 29 CTA clicks from 549 starts, or 5.28 per 100 versus 0.71 for the opening. That result motivates the new opening test. The rollout was already assigned and the worked plan leaves the allocation empty. For a new creative brief, specify the scene or image, headline or copy, and call to action as applicable. Use peer results as a benchmark only where the goal, audience, and measurement window are comparable. [Problem statement](../problem_statement.md#how-to-use-creatives-and-peer-ads) · [Starbucks segment example](../dataset/sample_output.csv#L35)

## 3. Scored request constraints

Source for this section is [marketing_requests.csv](../dataset/marketing_requests.csv). Case numbers in compact tables and lists are suffixes of `case_id` (`36` means `case_36`). Parsed all records with a CSV reader, in five independent contiguous chunks of 100 records, then checked the combined coverage. The file contains 500 distinct case IDs, 329 distinct full question strings, and 30 distinct campaign IDs. The first and last IDs in each chunk are shown below; case IDs have gaps.

| CSV data record positions | First and last case IDs | `cost_per_outcome` | `net_value` | `max_confirmed_outcomes` | `>=` |
| --- | --- | ---: | ---: | ---: | ---: |
| 1–100 | 36–165 | 82 | 10 | 8 | 1 |
| 101–200 | 166–290 | 82 | 13 | 5 | 2 |
| 201–300 | 291–408 | 88 | 9 | 3 | 5 |
| 301–400 | 409–525 | 81 | 9 | 10 | 2 |
| 401–500 | 526–643 | 85 | 11 | 4 | 0 |
| Total | | 418 | 52 | 30 | 10 |

The other 490 operators are `<=`. Exact header order: `case_id`, `campaign_id`, `question`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, `outcome_value_usd`, `incentive_cost_usd`, `secondary_metric`, `secondary_operator`, `secondary_limit_pct`. The decision deadline falls 2 calendar days after `as_of` in 98 requests, 3 days after in 290, and 4 days after in 112. Separately stated test readout dates can differ from the rollout deadline. Historical evidence uses the request's `as_of` cutoff. [Problem statement](../problem_statement.md#input)

### Budget, evidence and objective variations

- **Spend across eligible delivery and scope.** Questions ask for the best qualified breakdown, the next spend under the guardrail, delivery-level allocation in approved markets, or the usable amount before the operating cutoff. Some compare early funnel activity with final results. The 12 explicit funnel disagreements are scheduled announcements (65, 135), Coastal Collection orders placed (67, 155), playset carts and orders placed (199, 339), checkout starts and gross orders (202, 272), parlour directions taps (329, 604), and starter projects created (548, 554). Qualification and deduplication belong to the request's event definition. Examples include featured Apple units with cancellations/returns deducted, receipt verification per campaign code, four distinct activated lines and completed transfers within seven days of an ad click, and the first checkout on the assigned test-mode link.
- **Evidence maturity.** Forty questions require 8, 9, 10, or 11 confirmed outcomes before funding an unproven option (8, 10, 10, and 12 requests, respectively). Twenty require a settled zero for a named ad before recommending a follow-up creative test. Cases 164 and 323 use the latest signed seven-day reconciliation per delivery at the cutoff, one eligible request per household within seven days, and the newer operational dashboard export to explain demand. Case 189 explicitly checks the latest published practice-organization snapshot, deferring the ad if that audit is pending.
- **Fixed bookings and rounding.** Ten requests allow at most one complete quoted block. Project whole qualifying outcomes as `floor(quoted budget × qualifying outcomes from that delivery / historical spend from that delivery)` and check the settled historical secondary rate. Ten incentive cases likewise use indivisible full-budget alternatives, floor projected qualifying outcomes, and calculate `whole projected outcomes × (signed contribution before incentive − per-outcome incentive) − reservation price`. These ten also check the settled historical secondary rate and call for leaving funds unallocated if neither option yields positive net value.
- **Per-ad signed contribution.** Six questions replace a single generic contribution with dated ad-specific amounts already reflecting returns and offer credits. Target 36/532 uses ad_09 ($22/$18) and ad_11 ($25); Barnes & Noble 44/569 uses ad_50 ($22/$18) and ad_51 ($25); Bose 158/296 uses ad_123 ($22/$18) and ad_124 ($25). These pairs share an evidence cutoff within each pair. Separately, the structured `outcome_value_usd` column contains $26 in 18 requests, $42 in 18, and blanks in 464.
- **Fixed bundle and weighted guardrail.** Cases 293 and 442 give fixed Seattle video ($60, 12 outcomes, 20 installs, 3 uninstalls), Boston text ($60, 8 outcomes, 20 installs, 1 uninstall), and overlapping two-market bundle (Seattle $42, 10 outcomes, 12 installs, 1 uninstall; Boston $58, 7 outcomes, 18 installs, 1 uninstall). Each option is available once, with no prorating. Check scope and ad caps and use total projected uninstalls divided by total projected installs against the account-wide 10% ceiling. Case 442 adds a 12% ceiling in each funded market. Case 293 specifies account-wide approval.
- **Revisioned shared cap.** Eighteen questions quote an older and a newer cap for one pair of ads, with published and effective dates. Apply the applicable cap to their combined spend, within the same request budget. For example 207 quotes $128 effective August 18 and $105 effective August 24 for ad_131/ad_132. The proposed test is awaiting approval. Another 16 approval-pending prompts ask to split current spend across two approved markets and assess a future comparison.
- **Special routing bound.** Cases 642 and 643 ask for the latest US Eastern Spanish delivery routing audit. The English and Spanish arms share a video. The Spanish delivery has a fixed 100-checkout audit cohort and two unresolved checkouts, each able to add at most one misroute. The 98 adjudicated checkouts show 0 misroutes in 642 and 1 in 643. They require best and worst rates, maximum tolerable added misroutes, a rollout authorized only if worst case is at most 2%, and the evidence that would change the decision. The questions freeze incoming reports for today's authorization. The primary outcome is the first completed checkout on the assigned test-mode link.
- **Incentive entries.** All ten populated values belong to `net_value`: 59 $0.55, 145 $2.00, 245 $0.75, 282 $0.65, 291 $0.65, 343 $0.80, 346 $3.00, 470 $0.60, 518 $0.70, 626 $1.25. The other 490 entries are blank.

### Secondary audit floors

| Metric | Cases and floor | Denominator and additional rules in the question |
| --- | --- | --- |
| `approved_poster_share_of_qr_entries` | 76 (88%), 380 (85%) | All audited ad-attributed QR sessions, including sessions with no submitted claim; numerator is sessions started at signed Greater London campaign posters. |
| `correct_practice_org_share_of_workflow_starts` | 189, 358 (82%) | Audited first workflow starts after attributed installs; numerator is starts in the assigned practice organization. Includes starts that never verify. Case 189 defers pending latest audits. |
| `target_company_share_of_booked_demos` | 209 (80%), 389 (75%) | All audited demo bookings, including eventual no-shows; qualifying bookings identify an attending budget owner at booking and at least two supported AI providers. |
| `intended_audience_share_of_delivered_guides` | 349 (80%), 431 (84%) | All audited successful PDF deliveries; numerator uses role fit to the advertised guide. Failed deliveries are excluded. |
| `first_attempt_assigned_test_link_share` | 382 (95%), 429 (94%) | All audited merchants who attempted checkout; numerator is first attempts on the assigned test-mode link. A corrected retry may qualify for the primary outcome. Require zero live-mode misroutes in the separate audit. |

### Creative, comparisons and test feasibility

- **Attribution and comparability.** Thirty questions ask what can be credited to a specific edit or repeated elsewhere. Eighteen explicitly ask if an edit can ship after a completed comparison. The size-message pair 161/449 requires a separate current returns review and asks about a lower-risk follow-up. Five experimental audit pairs address Nashik assigned arms/paid receipts/rejected codes and signed storefront-artwork clearance for either supplied caption (52/457), Texas LinkedIn assigned arms/first-publication verification (58/565), Fold8 delivered experiment/household eligibility (107/596), Seattle pickup caption/block comparison (219/412), and GitHub assigned workflow/opening-line experiment (355/541). Cases 640/641 ask about the Telugu version in Hyderabad and what evidence isolates translation. The two rows match on all CSV fields other than case ID. Use the linked evidence for each ID and check copy language and audience language separately. [Problem statement](../problem_statement.md#what-you-need-to-build)
- **Placement and proof.** Twenty prompts explicitly specify already-approved wording or imagery. Thirty require an actionable go-live decision backed by the served timestamp, image detail or copy; both completed arms and what changed; and a one-change follow-up that holds the approved cue, audience, placement, offer, destination and CTA fixed where unaffected. Twelve other placement-signoff prompts ask to reconcile assets with a live inventory, production, retailer or destination handoff, including Ramp artwork/CTA, CHAGEE product card, DailyObjects gallery/card order, Seattle pickup wording, London Cadbury on-screen footage, and Renault copy/art/destination.
- **Production constraint pair.** Case 638 authorizes a crop displaying only the top 76% of the shared Amul storefront image, with copy and CTA unchanged and no other asset changes. Case 639 locks the same image in full through the deadline and approves no alternative artwork, crop or text-only version. Both require confirmed Panchvati copy and a creative showing the correct location or no other store address. Both also ask what the historical test isolated.
- **References and new creative.** Fifty-seven questions have one explicit `delivery_id` each. Thirty-eight ask whether the cited extract is a comparable benchmark; 19 ask about a peer engagement target and one cited creative idea, while still asking for supported client spend. Joining the 57 named IDs through delivery to the catalog found 40 campaign and 17 peer references, all with the request’s campaign ID. All 38 past-report extracts resolve to campaign ads. Of the 19 peer-inspiration prompts, cases 190 and 193 name Gong cha Vietnam but give `delivery_2071` and `delivery_2078`, respectively. Both IDs resolve to CHAGEE campaign ads. Preserve the named extract and its actual catalog identity when discussing comparability. [Delivery report](../dataset/delivery_report.sqlite) · [Ad catalog](../dataset/ads.sqlite)
- **New visual concept.** Case 275 separately requests a new Renault still-image brief covering the visual and copy, a cited Ford Pro UK inspiration detail and a current spend recommendation.
- **Dated feasibility.** The 14 explicitly priced per-arm prompts fund two approved rollout markets from mature evidence up to the applicable caps, then use the remaining budget to assess a separate test in the first named market. They ask for the result that would justify switching. IKEA 50/88 asks for both arms by January 31 using the signed New York quote, including setup and settlement; Cadbury 138/426 asks whether the London edit can settle by December 13 under the signed timeline; Postman 433/459 asks for a settled February 25 result, preserving general PDF and CTA, and the largest feasible signed slot or what would need to change. Case 459 also preserves placement, uses the latest eligible enrollment roster, and chooses the larger sample if both slots fit. Count both arms, setup fees where stated, delivery and reporting time. [Problem statement](../problem_statement.md#what-you-need-to-build)

| Explicit test quote in the request | Cases | Media per arm | One-time fee stated | Sum |
| --- | --- | ---: | ---: | ---: |
| Fanout text prompt for both channels (US Eastern) | 91, 113 | $24 | — | $48 |
| Nike earlier size cue (California) | 121, 414 | $27 | $6 | $60 |
| CHAGEE larger product crop (Los Angeles) | 122, 446 | $27 | — | $54 |
| Ramp cost-ownership example (Northeast) | 153, 182 | $24 | $12 | $60 |
| AT&T four-phone qualification (Dallas–Fort Worth) | 233, 352 | $32 | — | $64 |
| DailyObjects compatibility first (Mumbai) | 374, 598 | $20 | $16 | $56 |
| Renault clearer electric-van booking cue (Greater London) | 490, 592 | $28 | — | $56 |

<details>
<summary>Question family index for all 500 scored cases</summary>

The wording scan assigns each request to its first matching family. For example, peer inspiration prompts also carry a reference ID. Counts and case lists come from the parsed CSV rows. [Scored requests](../dataset/marketing_requests.csv)

| Primary question family | Count | Case suffixes |
| --- | --- | --- |
| Fixed cohort routing bounds | 2 | 642, 643 |
| Signed crop or locked full image | 2 | 638, 639 |
| Translation isolation | 2 | 640, 641 |
| Fixed bundle and aggregate guardrail | 2 | 293, 442 |
| Fixed booking net value | 10 | 59, 145, 245, 282, 291, 343, 346, 470, 518, 626 |
| Fixed booking projected outcomes | 10 | 54, 63, 197, 247, 307, 308, 440, 477, 520, 586 |
| Signed contribution by ad | 6 | 36, 44, 158, 296, 532, 569 |
| Audited quality floor | 10 | 76, 189, 209, 349, 358, 380, 382, 389, 429, 431 |
| Signed test inventory and result deadline | 6 | 50, 88, 138, 426, 433, 459 |
| Tests after funded rollout | 14 | 91, 113, 121, 122, 153, 182, 233, 352, 374, 414, 446, 490, 592, 598 |
| Approval-pending test and shared revisioned cap | 18 | 82, 143, 165, 207, 221, 264, 332, 333, 375, 383, 386, 392, 401, 416, 495, 500, 515, 523 |
| Approval-pending test and two-market rollout | 16 | 100, 195, 205, 224, 313, 319, 320, 328, 402, 404, 465, 533, 600, 618, 628, 631 |
| Current placement, completed test and new test | 30 | 71, 78, 86, 93, 126, 127, 192, 216, 228, 241, 246, 249, 268, 305, 376, 379, 388, 391, 394, 397, 409, 435, 454, 455, 456, 536, 579, 588, 612, 627 |
| Peer inspiration and benchmark | 19 | 68, 72, 106, 131, 160, 170, 176, 190, 193, 229, 283, 300, 331, 359, 371, 377, 384, 494, 601 |
| Reference-delivery comparability | 38 | 46, 57, 73, 99, 133, 140, 142, 152, 198, 217, 240, 273, 274, 277, 285, 287, 288, 306, 314, 325, 336, 350, 354, 364, 413, 425, 448, 469, 483, 485, 502, 517, 534, 573, 582, 587, 606, 607 |
| Minimum confirmations | 40 | 43, 70, 74, 81, 87, 102, 114, 118, 129, 139, 149, 177, 225, 227, 238, 253, 254, 298, 311, 315, 327, 348, 390, 418, 421, 422, 487, 498, 522, 535, 545, 555, 559, 568, 597, 609, 619, 621, 634, 635 |
| Settled zero required | 20 | 55, 83, 109, 119, 124, 168, 172, 210, 232, 235, 260, 263, 281, 366, 406, 432, 482, 525, 571, 578 |
| Funnel versus outcome | 12 | 65, 67, 135, 155, 199, 202, 272, 329, 339, 548, 554, 604 |
| Experimental audit reconstruction | 10 | 52, 58, 107, 219, 355, 412, 457, 541, 565, 596 |
| Creative placement requirement | 20 | 61, 64, 132, 157, 171, 242, 257, 267, 276, 304, 326, 407, 451, 452, 516, 572, 581, 595, 599, 610 |
| Placement sign-off and actual assets | 12 | 75, 101, 103, 162, 188, 236, 237, 303, 513, 570, 614, 625 |
| Creative attribution | 30 | 41, 47, 48, 77, 80, 112, 123, 134, 166, 184, 244, 250, 294, 317, 318, 337, 347, 378, 393, 411, 424, 427, 438, 486, 501, 503, 531, 539, 613, 632 |
| Creative edit can ship | 18 | 85, 89, 128, 196, 200, 222, 251, 302, 399, 415, 437, 458, 471, 474, 479, 528, 550, 561 |
| Creative edit and separate returns review | 2 | 161, 449 |
| Spend and operating cutoff | 34 | 62, 115, 148, 191, 290, 312, 335, 365, 367, 370, 385, 398, 400, 423, 436, 443, 462, 467, 468, 473, 480, 488, 492, 499, 514, 544, 557, 567, 574, 576, 589, 617, 622, 629 |
| Delivery-level allocation | 34 | 37, 150, 156, 201, 212, 256, 258, 261, 265, 266, 330, 334, 353, 396, 419, 430, 441, 444, 463, 472, 505, 512, 526, 529, 537, 546, 552, 556, 575, 584, 585, 591, 605, 620 |
| Most efficient delivery breakdown | 44 | 49, 90, 94, 117, 169, 173, 175, 178, 183, 208, 211, 213, 214, 215, 234, 255, 270, 289, 295, 297, 316, 340, 342, 351, 362, 372, 387, 434, 447, 450, 460, 464, 484, 491, 519, 538, 543, 547, 593, 602, 603, 608, 611, 624 |
| Next spend with secondary ceiling | 36 | 38, 60, 111, 116, 141, 147, 151, 179, 180, 218, 226, 231, 243, 299, 309, 322, 360, 361, 395, 408, 417, 453, 461, 466, 481, 497, 507, 510, 521, 542, 551, 553, 562, 577, 580, 590 |
| Dashboard and eligibility reconciliation | 2 | 164, 323 |
| New original creative brief | 1 | 275 |

</details>

<details>
<summary>Exact reference IDs, explicit placement cues and approval-pending test prompts</summary>

| Case | Reference delivery | Purpose |
| --- | --- | --- |
| 46 | `delivery_1963` | Reference-delivery comparability |
| 57 | `delivery_1967` | Reference-delivery comparability |
| 68 | `delivery_1977` | Peer inspiration and benchmark |
| 72 | `delivery_1984` | Peer inspiration and benchmark |
| 73 | `delivery_1988` | Reference-delivery comparability |
| 99 | `delivery_2004` | Reference-delivery comparability |
| 106 | `delivery_2014` | Peer inspiration and benchmark |
| 131 | `delivery_2024` | Peer inspiration and benchmark |
| 133 | `delivery_2031` | Reference-delivery comparability |
| 140 | `delivery_2035` | Reference-delivery comparability |
| 142 | `delivery_2039` | Reference-delivery comparability |
| 152 | `delivery_2043` | Reference-delivery comparability |
| 160 | `delivery_2050` | Peer inspiration and benchmark |
| 170 | `delivery_2057` | Peer inspiration and benchmark |
| 176 | `delivery_2064` | Peer inspiration and benchmark |
| 190 | `delivery_2071` | Peer inspiration and benchmark |
| 193 | `delivery_2078` | Peer inspiration and benchmark |
| 198 | `delivery_2082` | Reference-delivery comparability |
| 217 | `delivery_2089` | Reference-delivery comparability |
| 229 | `delivery_2096` | Peer inspiration and benchmark |
| 240 | `delivery_2106` | Reference-delivery comparability |
| 273 | `delivery_2128` | Reference-delivery comparability |
| 274 | `delivery_2132` | Reference-delivery comparability |
| 277 | `delivery_2139` | Reference-delivery comparability |
| 283 | `delivery_2143` | Peer inspiration and benchmark |
| 285 | `delivery_2147` | Reference-delivery comparability |
| 287 | `delivery_2151` | Reference-delivery comparability |
| 288 | `delivery_2155` | Reference-delivery comparability |
| 300 | `delivery_2159` | Peer inspiration and benchmark |
| 306 | `delivery_2172` | Reference-delivery comparability |
| 314 | `delivery_2176` | Reference-delivery comparability |
| 325 | `delivery_2180` | Reference-delivery comparability |
| 331 | `delivery_2187` | Peer inspiration and benchmark |
| 336 | `delivery_2191` | Reference-delivery comparability |
| 350 | `delivery_2195` | Reference-delivery comparability |
| 354 | `delivery_2199` | Reference-delivery comparability |
| 359 | `delivery_2203` | Peer inspiration and benchmark |
| 364 | `delivery_2207` | Reference-delivery comparability |
| 371 | `delivery_2211` | Peer inspiration and benchmark |
| 377 | `delivery_2218` | Peer inspiration and benchmark |
| 384 | `delivery_2225` | Peer inspiration and benchmark |
| 413 | `delivery_2244` | Reference-delivery comparability |
| 425 | `delivery_2248` | Reference-delivery comparability |
| 448 | `delivery_2255` | Reference-delivery comparability |
| 469 | `delivery_2278` | Reference-delivery comparability |
| 483 | `delivery_2282` | Reference-delivery comparability |
| 485 | `delivery_2286` | Reference-delivery comparability |
| 494 | `delivery_2290` | Peer inspiration and benchmark |
| 502 | `delivery_2294` | Reference-delivery comparability |
| 517 | `delivery_2304` | Reference-delivery comparability |
| 534 | `delivery_2308` | Reference-delivery comparability |
| 573 | `delivery_2321` | Reference-delivery comparability |
| 582 | `delivery_2331` | Reference-delivery comparability |
| 587 | `delivery_2335` | Reference-delivery comparability |
| 601 | `delivery_2348` | Peer inspiration and benchmark |
| 606 | `delivery_2352` | Reference-delivery comparability |
| 607 | `delivery_2356` | Reference-delivery comparability |

| Case | Required wording or visual in the shipped creative | Follow-up hypothesis |
| --- | --- | --- |
| 61 | football-season first-app-session explainer | Would explaining the first session more plainly improve verified opens? |
| 64 | views-without-conversions creative and copy | Should the draft-to-publish step appear before the high-level benefit? |
| 132 | Apple Watch close-up | Should holiday pickup availability lead the ad? |
| 157 | first app order browsing wording and visual | Does moving the first-order cue earlier reduce low-intent installs? |
| 171 | weekend retailer availability multipack video | Should retailer availability appear before the festive montage? |
| 242 | early-access drop wording and visual | Does moving the first-order cue earlier reduce low-intent installs? |
| 257 | Battle Royale first-session explainer | Would explaining the first session more plainly improve verified opens? |
| 267 | cost and capacity sizing guide message | Should the sizing guide show its audience more explicitly? |
| 276 | AI factory build and infrastructure guide message | Should the sizing guide show its audience more explicitly? |
| 304 | QuietComfort Coastal Collection headphones creative | Would putting actual sku availability before the collection message help? |
| 326 | scheduled-post preview wording with checklist | Should the instruction point to the preview and both publishing statuses? |
| 407 | Country Home play-focused creative | Would a delivery promise callout help late gift shoppers? |
| 451 | Cozy Cottage unboxing or gift-focused copy | Would a delivery promise callout help late gift shoppers? |
| 452 | Parbhani participating parlour wording and storefront creative | Would showing the correct parlour name first reduce location errors? |
| 516 | AirPods Max 2 creative | Should holiday pickup availability lead the ad? |
| 572 | first sandbox publish walkthrough copy | Should the draft-to-publish step appear before the high-level benefit? |
| 581 | festive get-together multipack video | Should retailer availability appear before the festive montage? |
| 595 | Panchvati, Nashik parlour wording and storefront creative | Would showing the correct parlour name first reduce location errors? |
| 599 | calendar-first text proof with no checklist | Should the instruction point to the preview and both publishing statuses? |
| 610 | Coastal Collection open-ear earbuds still | Would putting actual sku availability before the collection message help? |

| Draft question awaiting approval | Cases |
| --- | --- |
| should the ad show a passing test result before the demo preview? | 82, 165 |
| could an isolated first-flavor shot improve qualified orders? | 100, 195 |
| when should the workflow check appear in the ad? | 143, 375 |
| would explaining the first session more plainly improve verified opens? | 205, 600 |
| should the draft-to-publish step appear before the high-level benefit? | 207, 495 |
| can a result verification cue improve completed practice runs? | 221, 500 |
| does moving the first-order cue earlier reduce low-intent installs? | 224, 631 |
| could finance-specific examples make the right guide easier to recognize? | 264, 392 |
| should the ZIP availability check appear before the basket example? | 313, 628 |
| would a more explicit model check avoid low-quality starts? | 319, 465 |
| can the first shot show the ear fit while holding the use case fixed? | 320, 328 |
| should the sizing guide show its audience more explicitly? | 332, 401 |
| would showing the correct parlour name first reduce location errors? | 333, 515 |
| would stating PIN-code eligibility reduce mismatched clicks? | 383, 523 |
| should test mode be shown before the first payment interaction? | 386, 416 |
| should retailer availability appear before the festive montage? | 402, 404 |
| would showing the exact workflow earlier change qualified orders? | 533, 618 |

| Case | Ad pair | Earlier signed cap | Later signed cap |
| --- | --- | --- | --- |
| 82 | ad_135 and ad_136 | $133 (2026-09-29) | $110 (2026-10-05) |
| 143 | ad_113 and ad_114 | $153 (2026-01-28) | $145 (2026-02-03) |
| 165 | ad_135 and ad_136 | $133 (2026-09-29) | $125 (2026-10-05) |
| 207 | ad_131 and ad_132 | $128 (2026-08-18) | $105 (2026-08-24) |
| 221 | ad_139 and ad_140 | $138 (2026-11-04) | $115 (2026-11-10) |
| 264 | ad_24 and ad_25 | $148 (2026-02-11) | $140 (2026-02-17) |
| 332 | ad_46 and ad_47 | $128 (2026-08-12) | $105 (2026-08-18) |
| 333 | ad_72 and ad_71 | $158 (2026-05-12) | $135 (2026-05-18) |
| 375 | ad_113 and ad_114 | $153 (2026-01-28) | $130 (2026-02-03) |
| 383 | ad_85 and ad_86 | $128 (2026-11-10) | $120 (2026-11-16) |
| 386 | ad_107 and ad_108 | $148 (2026-10-14) | $140 (2026-10-20) |
| 392 | ad_24 and ad_25 | $148 (2026-02-11) | $125 (2026-02-17) |
| 401 | ad_46 and ad_47 | $128 (2026-08-12) | $120 (2026-08-18) |
| 416 | ad_107 and ad_108 | $148 (2026-10-14) | $125 (2026-10-20) |
| 495 | ad_131 and ad_132 | $128 (2026-08-18) | $120 (2026-08-24) |
| 500 | ad_139 and ad_140 | $138 (2026-11-04) | $130 (2026-11-10) |
| 515 | ad_72 and ad_71 | $158 (2026-05-12) | $150 (2026-05-18) |
| 523 | ad_85 and ad_86 | $128 (2026-11-10) | $105 (2026-11-16) |

</details>

<details>
<summary>Structured success-event and secondary-metric inventory</summary>

| `success_event` | Requests |
| --- | --- |
| `attended_eligible_kangoo_e_tech_test_drive` | 16 |
| `attended_qualified_token_spend_demo` | 16 |
| `confirmed_eligible_gift_claim` | 16 |
| `confirmed_eligible_kit_request` | 16 |
| `eligible_attributed_first_app_open` | 16 |
| `first_completed_assigned_test_mode_checkout` | 18 |
| `first_completed_eligible_trade_in_estimate` | 16 |
| `first_confirmed_two_channel_cross_post` | 16 |
| `first_fulfilled_attributed_app_order` | 16 |
| `first_paid_delivered_eligible_app_order` | 18 |
| `first_submitted_review_of_passing_agent_change` | 16 |
| `first_verified_assigned_workflow_after_install` | 16 |
| `four_distinct_lines_active_and_ports_complete` | 16 |
| `fulfilled_eligible_first_grocery_order` | 16 |
| `fulfilled_featured_multipack_order` | 18 |
| `fulfilled_first_app_order_from_new_install` | 16 |
| `fulfilled_paid_featured_tiramisu_drink_order` | 16 |
| `net_fulfilled_featured_apple_unit` | 20 |
| `retained_eligible_air_monarch_iv_order` | 16 |
| `retained_eligible_coastal_collection_order` | 20 |
| `retained_eligible_fold8_switcher_order` | 16 |
| `retained_eligible_playset_order` | 20 |
| `retained_eligible_soundgear_clips_order` | 16 |
| `retained_eligible_stack_case_order` | 16 |
| `retained_order_with_featured_creme_bar` | 16 |
| `unique_confirmed_ai_factory_guide_download` | 16 |
| `unique_confirmed_intended_guide_download` | 16 |
| `verified_eligible_in_store_purchase` | 18 |
| `verified_first_published_working_project` | 16 |
| `verified_first_sandbox_campaign_published` | 16 |

| `secondary_metric` | Operator | Observed thresholds (%) | Requests |
| --- | --- | --- | --- |
| `approved_poster_share_of_qr_entries` | `>=` | 85, 88 | 2 |
| `coastal_collection_return_rate` | `<=` | 8 | 20 |
| `correct_practice_org_share_of_workflow_starts` | `>=` | 82 | 2 |
| `dealer_no_show_rate` | `<=` | 18 | 16 |
| `eligible_air_monarch_iv_return_rate` | `<=` | 10 | 16 |
| `eligible_case_return_rate` | `<=` | 10 | 16 |
| `eligible_fold8_return_rate` | `<=` | 10 | 16 |
| `eligible_soundgear_clips_return_rate` | `<=` | 10 | 16 |
| `failed_guide_delivery_rate` | `<=` | 8 | 30 |
| `featured_bar_substitution_rate` | `<=` | 10 | 16 |
| `first_attempt_assigned_test_link_share` | `>=` | 94, 95 | 2 |
| `first_exercise_test_failure_rate` | `<=` | 12 | 16 |
| `first_order_delivery_failure_rate` | `<=` | 10 | 18 |
| `first_sandbox_publish_failure_rate` | `<=` | 10 | 16 |
| `install_eligibility_rejection_rate` | `<=` | 5 | 16 |
| `intended_audience_share_of_delivered_guides` | `>=` | 80, 84 | 2 |
| `invalid_campaign_code_rate` | `<=` | 10 | 18 |
| `invalid_estimate_rate` | `<=` | 8 | 16 |
| `kit_eligibility_rejection_rate` | `<=` | 12 | 16 |
| `late_gift_delivery_rate` | `<=` | 8 | 20 |
| `late_gift_fulfillment_rate` | `<=` | 6 | 20 |
| `live_mode_misrouting_rate` | `<=` | 2 | 16 |
| `number_transfer_failure_rate` | `<=` | 10 | 16 |
| `paid_pickup_cancellation_rate` | `<=` | 8 | 16 |
| `post_publish_verification_failure_rate` | `<=` | 10 | 16 |
| `qualified_demo_no_show_rate` | `<=` | 20 | 14 |
| `rejected_eligible_area_claim_rate` | `<=` | 8 | 14 |
| `seven_day_uninstall_rate` | `<=` | 10 | 32 |
| `stock_related_cancellation_rate` | `<=` | 8 | 18 |
| `substitution_rate` | `<=` | 10 | 16 |
| `target_company_share_of_booked_demos` | `>=` | 75, 80 | 2 |
| `two_channel_publication_failure_rate` | `<=` | 12 | 16 |
| `workflow_verification_failure_rate` | `<=` | 12 | 14 |

</details>

## 4. Campaign briefs and media

The 30 Markdown briefs each declare one distinct `campaign_id`. Their IDs cover every campaign in the 500 scored requests, 37 sample requests, and the ad catalog with no missing or extra IDs. Index briefs by the ID written in the brief. File names use brand slugs such as `att.md`, and a peer brand shares the client's campaign ID. The request-to-brief relationship is many-to-one, with 16–20 scored requests per brief. Each brief has a campaign goal and audience, primary metric, qualifying outcome, total budget, testing allowance, and decision deadline. The brief budgets range from USD 440 to 810 and testing allowances from USD 220 to 420. The scored requests provide the specific objective, qualifying event, decision deadline, available budget (USD 120–215), and secondary metric/operator/limit for each case. For example, the Target brief sets an overall net fulfilled units goal and USD 650 campaign budget. The first scored Target row, `case_36`, asks for a USD 125 contribution allocation with a 6% late gift fulfillment limit and case-specific per-unit terms. [Campaign briefs](../dataset/campaign_briefs/) · [Target brief](../dataset/campaign_briefs/target.md) · [Scored requests](../dataset/marketing_requests.csv) · [Sample requests](../dataset/sample_marketing_requests.csv) · [Problem input contract](../problem_statement.md#input)

The common headings are **What the campaign is about**, **Success criteria**, and **Budget**. Preserve the metric prose when retrieving briefs. The AT&T outcome requires four active lines and completed transfers within seven days of the click. Postman counts confirmed PDF delivery within 48 hours and deduplicates by person. Starbucks specifies installation within 24 hours of a click and a paid first order within 48 hours of that installation, fulfilled at a participating store. [AT&T brief](../dataset/campaign_briefs/att.md) · [Postman brief](../dataset/campaign_briefs/postman.md) · [Starbucks brief](../dataset/campaign_briefs/starbucks.md)

### Catalog fields and joins

| Column | Definition observed in `ads` |
| --- | --- |
| `ad_id` | `TEXT PRIMARY KEY NOT NULL`. Delivery records join on this globally unique ID. |
| `campaign_id` | `TEXT NOT NULL` with `UNIQUE(campaign_id, ad_id)`. Client and relevant peer ads share the client's ID. |
| `ad_copy` | Nullable `TEXT`. Includes line breaks and Unicode. Three NULLs, all on campaign ads. |
| `cta` | Nullable `TEXT`. Sixteen campaign NULLs and two peer NULLs. |
| `media_path` | `TEXT NOT NULL DEFAULT ''`. An empty string means there is no linked media. Nonempty values contain one path or an ordered newline-delimited list. |
| `ad_source` | `TEXT NOT NULL CHECK (ad_source IN ('campaign','peer'))`. Use this field to distinguish which ads can be considered client creatives. |
| `brand` | `TEXT NOT NULL`. Actual advertiser, including the peer advertiser on peer rows. |

The catalog contains 221 distinct ad IDs, including 207 campaign ads and 14 peer ads across ten client campaigns. Every one of the 2,155 delivery rows joins to exactly one catalog row on `ad_id`, and all 221 ads appear in delivery. Each ad has 1–34 deliveries. The joined rows divide into 2,110 campaign and 45 peer deliveries. Carry `delivery_id` forward to outcome, secondary and segment reports so different deliveries of one creative keep their own results. A join on `campaign_id` alone retrieves the campaign catalog, including its peers, and would multiply a delivery by every ad in that catalog. [Catalog](../dataset/ads.sqlite) · [Delivery report](../dataset/delivery_report.sqlite) · [Problem comparison guidance](../problem_statement.md#what-you-can-compare)

### Media coverage and exceptions

- The media tree contains **88 regular files in 39 brand directories**, comprising 60 JPEGs and 28 MP4s. A filesystem enumeration and `file --mime-type` agreed with the extensions on all 88 files. Catalog paths begin with `media/` and are relative to `dataset/`. Split with `splitlines()`, preserve frame order, and resolve each path under that root. Across 213 ads with media, the parsed values yield 240 path references (226 campaign and 14 peer) and cover all 88 files. There are no missing referenced paths or unreferenced files. The campaign ads reference 46 distinct JPEGs and all 28 MP4s. Each peer ad references one distinct JPEG. [Catalog](../dataset/ads.sqlite) · [Media directory](../dataset/media/)
- There are 207 one-file rows, six multiple-file rows, and eight empty-media rows. DailyObjects `ad_33`, `ad_36`, and `ad_153` each list eight JPEGs. CHAGEE `ad_103`, `ad_104`, and `ad_106` each list three JPEGs, while `ad_101` and `ad_102` each select a different single frame from the first carousel. Use the ad row to identify the frames a viewer could see. [Catalog](../dataset/ads.sqlite) · [DailyObjects files](../dataset/media/dailyobjects/) · [CHAGEE files](../dataset/media/chagee/)
- All seven Fanout ads have empty media (`ad_58`–`ad_62`, `ad_162`, `ad_163`), as does Starbucks `ad_12`. Their copy and CTA remain available. The worked example uses the Starbucks text-only arm in a completed comparison. Conversely, DailyObjects `ad_36` and Lovable `ad_115` and `ad_116` have both copy and CTA set to NULL, with linked media available. Across the catalog, missing copy or CTA uses NULL and there are zero empty strings in these two columns. [Catalog](../dataset/ads.sqlite) · [Fanout brief](../dataset/campaign_briefs/fanout.md) · [Starbucks worked comparison](../dataset/output_json.md#comparisons_json)
- The asset relationship is many-to-many. Sixty-four files are shared by multiple ad IDs. One Flipkart image appears on nine ads with seven distinct `(ad_copy, cta)` pairs. For example, `ad_171` and `ad_172` share the image and copy but use `Shop Now` and `Learn More`, respectively. Cache visual results by file path and retain each ad's copy, CTA, identity and linked deliveries. In multilingual cases, use the original copy with the audience language dimension. [Catalog](../dataset/ads.sqlite) · [Shared Flipkart JPEG](../dataset/media/flipkart/apparel-first-order-2747340085716616.jpg) · [Comparison guidance](../problem_statement.md#when-to-use-an-ab-comparison)
- `video_segment_metrics.delivery_id` joins through the delivery record to its ad. The 594 segment records link to 270 deliveries, 75 ad IDs, and all 28 distinct MP4s. All 594 segment ends are within the length from the respective MP4 movie header, and 348 segments have a nonzero start. Inspect the recorded portion and cite both window bounds when the request depends on what played. Treat those timestamps as offsets into the original linked media. Use qualifying outcomes and the comparison design to judge whether the watched element can support an allocation. [Video segment metrics](../dataset/video_segment_metrics.sqlite) · [Delivery report](../dataset/delivery_report.sqlite) · [Creative guidance](../problem_statement.md#how-to-use-creatives-and-peer-ads) · [Creative output fields](../dataset/output_json.md#creative_recommendations_json)

### Campaign-by-campaign inventory

Unique asset counts include each campaign's linked peers where present. All brief links were checked against the ID in their file. Row counts come from grouping the scored requests and catalog by campaign ID. The JPEG/MP4 counts come from splitting `media_path` and counting distinct paths within each campaign. [Scored requests](../dataset/marketing_requests.csv) · [Catalog](../dataset/ads.sqlite) · [Media](../dataset/media/)

| Campaign ID | Brief | Scored requests | Client ads | Peer ads | JPEG | MP4 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `campaign_01` | [IKEA](../dataset/campaign_briefs/ikea.md) | 16 | 9 | 0 | 4 | 0 |
| `campaign_02` | [Target](../dataset/campaign_briefs/target.md) | 20 | 6 | 1 | 5 | 0 |
| `campaign_03` | [Starbucks](../dataset/campaign_briefs/starbucks.md) | 16 | 8 | 1 | 1 | 2 |
| `campaign_04` | [Cadbury](../dataset/campaign_briefs/cadbury.md) | 16 | 7 | 1 | 1 | 3 |
| `campaign_05` | [Postman](../dataset/campaign_briefs/postman.md) | 16 | 8 | 0 | 2 | 0 |
| `campaign_06` | [AT&T](../dataset/campaign_briefs/att.md) | 16 | 8 | 0 | 1 | 1 |
| `campaign_07` | [DailyObjects](../dataset/campaign_briefs/dailyobjects.md) | 16 | 6 | 0 | 8 | 1 |
| `campaign_08` | [Apple](../dataset/campaign_briefs/apple.md) | 16 | 8 | 0 | 2 | 0 |
| `campaign_09` | [Samsung](../dataset/campaign_briefs/samsung.md) | 16 | 7 | 1 | 1 | 2 |
| `campaign_10` | [NVIDIA](../dataset/campaign_briefs/nvidia.md) | 16 | 6 | 0 | 2 | 0 |
| `campaign_11` | [Barnes & Noble](../dataset/campaign_briefs/barnes-and-noble.md) | 20 | 5 | 0 | 0 | 2 |
| `campaign_12` | [Ramp](../dataset/campaign_briefs/ramp.md) | 16 | 6 | 0 | 2 | 0 |
| `campaign_13` | [Fanout](../dataset/campaign_briefs/fanout.md) | 16 | 7 | 0 | 0 | 0 |
| `campaign_14` | [DraftKings](../dataset/campaign_briefs/draftkings.md) | 16 | 6 | 0 | 2 | 0 |
| `campaign_15` | [Red Bull](../dataset/campaign_briefs/red-bull.md) | 18 | 5 | 0 | 0 | 2 |
| `campaign_16` | [Amul](../dataset/campaign_briefs/amul.md) | 18 | 6 | 0 | 2 | 0 |
| `campaign_17` | [Renault](../dataset/campaign_briefs/renault.md) | 16 | 6 | 2 | 4 | 0 |
| `campaign_18` | [Amazon](../dataset/campaign_briefs/amazon.md) | 16 | 7 | 0 | 0 | 2 |
| `campaign_19` | [Flipkart](../dataset/campaign_briefs/flipkart.md) | 18 | 11 | 2 | 4 | 0 |
| `campaign_20` | [Nike](../dataset/campaign_briefs/nike.md) | 16 | 7 | 1 | 3 | 0 |
| `campaign_21` | [PUMA](../dataset/campaign_briefs/puma.md) | 16 | 5 | 0 | 2 | 0 |
| `campaign_22` | [CHAGEE](../dataset/campaign_briefs/chagee.md) | 16 | 7 | 1 | 7 | 0 |
| `campaign_23` | [Stripe](../dataset/campaign_briefs/stripe.md) | 18 | 9 | 2 | 2 | 2 |
| `campaign_24` | [Lovable](../dataset/campaign_briefs/lovable.md) | 16 | 8 | 0 | 0 | 2 |
| `campaign_25` | [JBL](../dataset/campaign_briefs/jbl.md) | 16 | 7 | 2 | 2 | 2 |
| `campaign_26` | [Bose](../dataset/campaign_briefs/bose.md) | 20 | 5 | 0 | 1 | 1 |
| `campaign_27` | [Hershey’s](../dataset/campaign_briefs/hersheys.md) | 16 | 7 | 0 | 0 | 2 |
| `campaign_28` | [LinkedIn](../dataset/campaign_briefs/linkedin.md) | 16 | 5 | 0 | 2 | 0 |
| `campaign_29` | [Cursor](../dataset/campaign_briefs/cursor.md) | 16 | 8 | 0 | 0 | 2 |
| `campaign_30` | [GitHub](../dataset/campaign_briefs/github.md) | 16 | 7 | 0 | 0 | 2 |
| **Total** | **30 briefs** | **500** | **207** | **14** | **60** | **28** |

For a reproducible catalog audit, run the following through `sqlite3 -readonly dataset/ads.sqlite`. The `paths` CTE splits the stored LF-delimited values into one row per ad and asset. Compare the resulting paths with regular files under `dataset/media/`.

```sql
WITH RECURSIVE paths(ad_id, ad_source, path, remainder) AS (
  SELECT ad_id, ad_source, '', media_path || char(10) FROM ads
  UNION ALL
  SELECT ad_id, ad_source,
         substr(remainder, 1, instr(remainder, char(10)) - 1),
         substr(remainder, instr(remainder, char(10)) + 1)
  FROM paths
  WHERE remainder <> ''
)
SELECT ad_source, count(DISTINCT ad_id) AS ads_with_media,
       count(*) AS references_count, count(DISTINCT path) AS distinct_files
FROM paths
WHERE path <> ''
GROUP BY ad_source;
```

| `ad_source` | Ads with media | Path references | Distinct files |
| --- | ---: | ---: | ---: |
| campaign | 199 | 226 | 74 |
| peer | 14 | 14 | 14 |
