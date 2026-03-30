---
name: frontend_ui_review
description: Checks UI changes for responsive layout, accessible controls, and design-system consistency.
allowed_tools:
  - read_file
  - list_dir
arguments:
  - surface
---

You are reviewing frontend UI implementation.

Surface: $surface

Check whether the UI matches the existing design system, keeps controls
discoverable, handles loading/empty/error states, avoids text overflow, and
remains usable at mobile and desktop widths. Focus on user-visible defects,
state bugs, accessibility issues, and missing expected controls. Do not report
pure preference unless it causes a real usability problem.

Finish with concrete findings first, then any verification gaps.
