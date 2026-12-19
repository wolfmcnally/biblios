---
{"at": "2026-12-19T19:40:02.171446+00:00", "body_sha256": "587f060243124b258627993c0ce92ba9a2f1d9119172910171215bcc28ff0f07", "id": "c04ee5fa4a8c478ea3de79cff4a7be81", "previous": "6b9435a35cb74fb49a2206dc473a8ae8", "sequence": 29, "writer": "biblios-acid"}
---
## 2026-12-19 19:40 — END (correction)

Allow source changes during a local row index write

Scope
- Continued “Direct inter-phase implementation without formal review” and “No source publication yet before verified qualification/coordinator handoff.” All work used disposable local shelves.

Changes
- A pause while Palace opened or wrote the row index had blocked unrelated source writes and direct reads. Keep the index writer during that work and release the source mutex. Recheck the live row and schema before recording coverage. The committed sequence still drives discovery.
- A permanent removal still requires access to the index writer. It can refuse before making a change. No public request, receipt or provider policy changed.

Evidence
- A paused local write blocked two row edits and a file addition on the previous code. The regression passed after correction and detected the planted fault. Lint, 147 related tests and all 842 tests in the changed selection passed.
- Six disposable writer exits before and after local index publication covered edits to the same and different rows and a changed column selection. While the first owner lived, a second was refused and an independent shelf stayed usable. After exit and reap, a fresh worker found the correct receipts, withheld obsolete results and caught up without a manual sweep. The unchanged projection committed before exit needed no repeated document embedding. A retried erasure removed the row and its text.

Limits
- This does not make whole-shelf maintenance concurrent with ordinary writes. A separate injected storage failure during removal exposed an unresolved recovery case. Earlier client behavior with new retention records also needs corrected guidance. Storage, performance and independent qualification remain open.

Lessons:
- victorious-harrier now includes the local row index write as a separate place to pause competing writers. Human disposition remains open.
