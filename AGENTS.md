# controlplane-events agent instructions

Standing engineering, deployment, tagging, and AI workflow rules live in [FyberLabs/infra `AGENTS.md`](https://github.com/FyberLabs/infra/blob/main/AGENTS.md). Product design, architecture, and the feature roadmap live in [hyperme-sh/docs](https://github.com/hyperme-sh/docs) ([v0+ design paper](https://github.com/hyperme-sh/docs/blob/main/design/v0-plus-design-paper.md), [roadmap](https://github.com/hyperme-sh/docs/blob/main/planning/roadmap.md)).

## Package development

Run `bash scripts/check.sh` for source, wheel, and source-distribution checks. Keep public contracts, wire bytes, and package versions stable for packaging-only changes. Do not import service implementations or search parent checkouts for dependencies.

Migration coordination and supporting documentation live in the internal hypermesh-docs repository; describe durable development behavior in this repo's `docs/`.

Container publication and the `0.1` runtime admission flow are documented in `docs/releasing.md` and `docs/publication/README.md`.

## Component dependencies

Components never call, pin, or import workflows or code from their parent/consumer repo. The parent pulls the component's version-tagged artifact.

## Azure runtime publication

Publish the approved runtime version tag with the repository-scoped Writer. Verify the digest that the version tag resolves to after publication.