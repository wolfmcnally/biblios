---
title: Keep command output outside the directory being captured
scope: methodology
proposed_surface: skill
source: kickoff
slug: mature-shellfish
status: candidate
filed: '2026-12-20'
occurrences:
- date: '2026-12-20'
  ref: relational-shelf-reads, first verification of the completion event after the
    accepted close
---

The shell opened an empty output file inside the directory the close command was about to capture. After recording the files, that command wrote its success message there. Verification refused the changed file. All 256 other files still matched. The earlier dashboard observation in `warm-hare` involved a later edit to an input.

Send output to a separate private directory before starting the capture. Preserve success and refusal messages there. Check the original record and every input before concluding that the only difference came from the output file.