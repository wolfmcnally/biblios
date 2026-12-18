---
title: Measure discovery work alongside the number of rows the worker publishes
scope: local
proposed_surface: test
source: kickoff
slug: portable-lemur
status: candidate
filed: '2026-12-18'
occurrences:
- date: '2026-12-18'
  ref: "searchable-live-tables \u2014 a producer extended the running drain"
- date: '2026-12-18'
  ref: "searchable-live-tables \u2014 a status query walked an undiscovered backlog"
- date: '2026-12-18'
  ref: "searchable-live-tables \u2014 cleanup discovery visited the entire backlog"
---

A small publication limit can hide unbounded calls to discover more work. Include a backlog across several tables, missed notifications and a producer that appends during each embedding call. Check which changes each read and cleanup pass visits, whether claimed counts are exact and whether later arrivals extend the original drain. Keep independent reads responsive and expose estimates until discovery catches up.