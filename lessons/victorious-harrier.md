---
title: Pause at the handoff after a file commit to test a competing operation
scope: local
proposed_surface: test
source: kickoff
slug: victorious-harrier
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: "searchable-live-tables \u2014 an occupied row pass hid an ordinary file receipt"
- date: '2026-12-18'
  ref: "searchable-live-tables \u2014 a competing seal slipped between the file commit\
    \ and the row pass"
- date: '2026-12-18'
  ref: "searchable-live-tables \u2014 an explicit sweep silently skipped its row pass\
    \ on contention"
- date: '2026-12-19'
  ref: "A later accepted edit restored the first writer\u2019s original bytes before\
    \ that writer retried its interrupted mirror operation"
- date: '2026-12-19'
  ref: "A caller acknowledged a resumed edit between the lost acceptance and the explicit\
    \ resumer\u2019s retry"
- date: '2026-12-19'
  ref: A status read between maintained counts straddled one acceptance and missed
    the only file
- date: '2026-12-19'
  ref: Replaying a completed file request between reader settlement and reopening
    changed the accepted database journal
- date: '2026-12-19'
  ref: An observer marked a file after a completed pass saved its counts. Both the
    current and the next owner reported no lag until a later pass discovered the mark.
- date: '2026-12-19'
  ref: Two handles on one directory shelf disagreed after a committed removal. Pauses
    before dispatch, before installing the next store and during cleanup tested exact
    retries, a competing mutation and waiting readers through both handles.
- date: '2026-12-19'
  ref: After exchanging a mirror, a worker exit released its locks but left a publication
    in progress. Try a store switch, same-entry reclamation without a switch, a source
    edit and a parent move before the next owner resumes. Check an independent entry
    and the original stage identity too.
- date: '2026-12-19'
  ref: A pause during embedding allowed other source edits, but a pause in the local
    row index write still blocked them. Pause on both sides of publication with a
    competing edit and a request for permanent erasure.
---

An ordinary pass can commit its file result before it considers pending rows. A test that covers each call alone cannot tell whether another caller can make that result disappear or skip an explicitly requested row check. Pause on both sides of the handoff. Check the original reply, the replay under the same operation ID and the outstanding work in each store. An explicit sweep must reveal a refusal even when a separate file receipt can be recovered.