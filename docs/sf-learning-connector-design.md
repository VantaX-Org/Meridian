---
author: NXT Jidoku
date: 2027-01-01
---

# SuccessFactors Learning: connector design (slice L10g)

Author: NXT Jidoku. This note says how NXT Meridian would write Learning data to SAP SuccessFactors Learning, and what is built today. Every call below is named in the SAP SuccessFactors API Reference Guide (OData V2), 2H 2026, called [G] here: https://help.sap.com/doc/a7c08a422cc14e1eaaffee83610a981d/2611/en-US/SF_HCM_OData_API_DEV.pdf. Page numbers are the guide's own.

## What is built

- **A flag.** The project policy `learning_licensed` (`api/services/migration/move_policy.py`) says whether the customer licenses SuccessFactors Learning. It is off by default.
- **A stated route.** The Learning tables `LEARNINGASSIGNMENT` and `LEARNINGCOMPLETION` name no OData V2 entity, so a move plan never sends them to `/odata/v2/upsert`.
  - With the flag off, the plan lists them as not licensed and names the route they would take.
  - With the flag on, each becomes an `archive_only` step with the route `move_order.LEARNING_ROUTE`. Its rows go to the archive file, and nothing is sent.
- **Rules.** The 95 Learning rules (LMS001-LMS101) already run on both tables. They include the ones the record call needs: learner, item and completion status present (LMS017-LMS019), and one history record per learner, item and date (LMS027).

No Learning writer is built. [G] does not give one complete list of Learning write endpoints, and the calls below are spread over many services. SAP says it prefers them ("we prefer that you use our micro-services", [G] 6.7.8.1, p.1823; see also KBA 2931079, https://userapps.support.sap.com/sap/support/knowledge/en/2931079). A writer is built only when a customer licenses Learning and the calls are confirmed against that customer's own `$metadata`.

## The documented calls

All paths are relative to the customer's Learning host. Each service publishes its own `$metadata` ([G] p.2392: "please call the service metadata").

| Data | Call | [G] |
| --- | --- | --- |
| Learning history (completions) | `POST /learning/odatav4/public/admin/learningEvent/v1/recordLearningEvents` | 6.7.8.2.5.4, p.2392 |
| Limits of the record call | 10 learner and item pairs per call, 100 calls a minute, no update of a history record, no attachments | 6.7.8.2.5.1, p.2388 |
| Item assignments | `POST /learning/odatav4/public/admin/userService/v1/itemAssignments` | 6.7.8.2.1.1.2, p.2270-2271 |
| Remove an assignment | `POST /learning/odatav4/public/admin/userService/v1/removeItemAssignments` | 6.7.8.2.1.1.4, p.2273 |
| Assign learning items (v2) | `POST /learning/odatav4/public/admin/user-service/v2/UserCourses` | 6.7.8.2.1.2.2, p.2277-2278 |
| Programs | `POST /learning/odatav4/public/admin/user-service/v1/UserPrograms` | 6.7.8.2.1.3, p.2283-2291 |
| Curricula | `POST /learning/odatav4/public/admin/curriculum-service/v1/Curricula` | 6.7.8.2.1.4.2, p.2295-2296 |
| Class enrolment | `POST /learning/odatav4/public/admin/scheduledoffering-service/v1/Enrollments` | 6.7.8.2.3.1.2, p.2322 |
| Learning users | `POST /learning/odatav4/user/v1/Users`, and PUT to update | 6.7.8.2.2.2.2-3, p.2314-2315 |
| Read back: history | `GET /learning/odatav4/public/user/learningHistory/v1/learninghistorys` | 6.7.8.2.1.6, p.2309-2310 |
| Read back: curriculum status | `GET /learning/odatav4/curriculum/v1/CurriculumStatuses` | 6.7.8.2.2.3.1, p.2317 |

External learners who are not employees are OData V2 sets: `ExternalLearner` and its `ExternalLearnerAddressInfo`, `ExternalLearnerEmailInfo`, `ExternalLearnerPersonalInfo` and `ExternalLearnerPhoneInfo` take query and upsert ([G] 6.7.1.14.4.1, p.527-539). A move loads them like any other upsertable set when the source has rows. They sit in Platform, not in the Learning module.

## How the writer would work

1. **Learners first.** Each learner must exist in Learning before an assignment or a history record names it. Employees come from Employee Central; external learners go in through `ExternalLearner`.
2. **Assignments next**, through `itemAssignments` as an administrator. `LEARNINGASSIGNMENT` holds the learner (`studentID`), the item (`componentID`, `componentTypeID`) and the revision.
3. **History last**, through `recordLearningEvents`. One `LEARNINGCOMPLETION` row becomes one element of the call's array: `componentTypeID`, `componentID`, `studentID`, `completionStatusID`, `completionDate` (epoch milliseconds in SAP's sample), `completionTimeZoneID`, `grade`, `revisionNumber`, `creditHours`, `cpeHours`, `contactHours`, `totalHours`, `instructorName` and `scheduleOfferingID` (sample, p.2392). `revisionDate` may be left out; the call then records on the latest revision (p.2392).
4. **Limits.** At most 10 pairs per call and 100 calls a minute (p.2388). A history record cannot be updated through the call (p.2388), so a re-run must skip what an earlier run posted: the writer keeps the per-record status of the move (`move_record_status`) and reads history back before it posts.
5. **Guards.** The same guards as every live load: the migration-target flag (`check_safety`), four-eyes approval (`check_live_approval`) and the sign-in check (`auth_preflight`). A dry run runs the rules and sends nothing.

## Gaps

- **Completion status values.** The call does not list the completion status values it accepts ("We do not support the discovery of enumerated lists", p.2388). They are the customer's own configuration, and the writer must read them from the customer before it posts.
- **Sign-in and OData V4.** The connector in `sap/successfactors.py` calls OData V2 only. How it signs in to the `/learning/` services, and their OData V4 payloads, are not built or tested.
- **No complete write list.** The table above is what [G] documents. Anything not in it is not built.
