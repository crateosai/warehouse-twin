# How Warehouse Twin makes decisions

Warehouse Twin helps teams model warehouse operations, replay records and compare simulations. We maintain reusable building blocks that different warehouses can configure. A passing test suite tells us how a change behaves. Maintainers decide whether to support it.

[Start a proposal](https://github.com/crateosai/warehouse-twin/discussions/categories/ideas) · [Public roadmap](docs/roadmap.md) · [Review playbook](docs/governance/review.md) · [Release policy](docs/governance/releases.md)

## Choose a path

| Contribution | Before implementation | Before merge |
|---|---|---|
| Documentation | A small correction can go straight to a PR | One independent owner checks the instructions |
| Bug fix | Show the expected behavior and a failing example | One independent owner checks the regression test |
| Minor improvement | Identify the subsystem and show the measurable benefit | One independent owner checks compatibility and cost |
| Roadmap feature | Link an issue with accepted scope and a testable outcome | Two maintainers agree on scope and one independent owner reviews the final code |
| New feature or architectural change | Discuss the proposal and agree on scope first | Record the group decision and obtain independent code review |

One human code owner other than the PR author can approve routine contributions, including fixes that restore documented behavior. The reviewer may use AI to inspect the diff, reproduce the problem and run tests. They can also push routine corrections. The human makes the decision and remains accountable. Every required check must pass on the current revision.

Ask a second maintainer to agree before changing a public contract, architecture, security boundary, permissions, licensing, governance or release authority. Record that agreement on the proposal or PR. GitHub enforces one code owner approval. Maintainers check the extra agreement for sensitive changes. Report vulnerabilities [privately](SECURITY.md).

## Decide what belongs

Use [Ideas](https://github.com/crateosai/warehouse-twin/discussions/categories/ideas) for proposals. Start with the operator's problem, two different configurations, the smallest reusable solution, alternatives, expected output and cost of ongoing support. Use synthetic examples. Use Q&A for help and Show and tell for working extensions.

The roadmap describes intent. **Next** items still need an accepted issue. **Exploring** invites investigation. When a feature arrives as an unsolicited PR, thank the contributor and discuss the scope before asking for more work.

1. A maintainer adds `needs-decision`, links related work and invites affected operators and subsystem owners. For architecture or breaking changes, add `architecture` and allow at least seven calendar days for public discussion after posting the design. Reopen discussion if the design changes materially.
2. Two distinct maintainers record their positions on the same scope. An author may take part in this product decision. The code approver must be independent. Votes inform the discussion. An agent may summarize arguments and identify gaps. It has no vote.
3. Choose **core**, **reusable module**, **external extension**, **explore**, **defer** or **decline**. Prefer configuration for behavior that already exists. A pallet wrapper with typed inputs and outputs could be a module. A site's private routing rules belong in configuration. A single vendor's connector may live outside the project.
4. The facilitator records the decision on the issue, with a link from the PR. Include the problem, alternatives, public rationale, objections and their resolution, names, date, scope, exclusions, owner, acceptance tests and conditions for reconsideration. Use `accepted-scope` only for approved work. Link an [architecture record](docs/governance/decision.md) for durable changes. Declines deserve a reason and a path to revisit.
5. If agreement fails, leave the proposal deferred. The project lead may resolve scope disputes in writing, but cannot waive independent review, licensing, publication or safety checks. If the lead is conflicted or unassigned, keep the item deferred. Revisit ownership and priorities at the next maintainer meeting.

## Who is accountable

The [initial maintainers](MAINTAINERS.md) take turns facilitating and appoint a release manager for each version. Code owners review changes to shared interfaces. Anyone may propose, contribute, question a decision or offer to maintain a module. Nominate new maintainers in a public issue with examples of sustained reviews and stewardship. Two maintainers must agree before a separate permissions change and CODEOWNERS PR. Use the same process to rotate or remove an owner. Disclose conflicts and recuse from independent review.

Record accepted work as GitHub Issues. Link each to a roadmap theme and assign a milestone only after a release manager accepts it. A project board may mirror the issues. Keep the decision and acceptance criteria on the issue. Move a roadmap item to Available when users can run it in a published version.
