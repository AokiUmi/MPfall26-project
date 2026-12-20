# Independent review packets

Each packet contains the same 90 blinded final suites and source contracts, with separate blank sheets for one reviewer.

- [Nikola's packet](reviewer_a_packet.zip)
- [Ismayil's packet](reviewer_b_packet.zip)

Work independently before discussing labels. Read the enclosed guide, enumerate every replacement you find, including detector misses, and record a label and reason. Complete the inventory for every suite, including suites with no replacements. Locations are one-based; columns count UTF-8 bytes and point to the start of the replacement call.

Use the Q packets for the corrected study. Earlier P packets belong to development. Keep completed sheets private until both independent reviews are locked. Avoid consulting per-suite outcomes or the private arm mapping during review. The packets contain no such mapping and no other reviewer's sheet. Blank templates are not annotation results.

The aggregate study report is separate from these packets. Per-suite analysis and the private mapping are retained outside Git while review is pending. After both reviews, use the reconciliation tool and adjudicate disagreements before scoring accuracy or agreement. The protocol describes the limits of blinding when a pipeline author is also a reviewer.

Source excerpts come from the pinned Flask, Click and Requests repositories. Their notices are retained in [THIRD_PARTY_LICENSES](THIRD_PARTY_LICENSES/).
