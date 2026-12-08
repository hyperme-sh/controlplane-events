# Release compatibility

The owner admission workflow verifies the version and source on the exact tag.
Runtime publication verifies the successful owner qualification run and the image
manifest before publishing the version tag. Spanopticon admits the published
image through its own [release workflow](https://github.com/hyperme-sh/spanopticon/blob/main/docs/releases.md).

The archived release record preserves the original source revision and published asset digests. [Historical provenance](https://github.com/hyperme-sh/controlplane-events/blob/4906ef8c7740f7157cb4c493a4c560cd4d91d45f/releases/accepted/provenance.json)
