---
title: Check the runtime at both ends of a sealed shelf transfer
scope: local
proposed_surface: test
source: kickoff
slug: pumpkin-antelope
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: "Biblios 1.0.0 preparation \u2014 first sealed shelf transfer from macOS to\
    \ Linux"
---

A sealed shelf written with CPython 3.13 on macOS failed to open with 3.12 on Linux. The same package worked on each host independently. Castle records the Unicode version used to compare names. Changing only the runtime reproduced the refusal, while transfers with matching minor versions preserved the seal, rows and mixed search results.

Check the writer and reader runtime versions when testing portability. Move one sealed fixture across hosts with matching runtimes. Separately verify that incompatible Unicode versions leave every file intact and that the original reader still works. Try the original runtime before considering a legacy migration.
