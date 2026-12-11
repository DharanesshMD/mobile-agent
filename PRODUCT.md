# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
Primary: busy, non-technical people who hand everyday phone chores to an assistant (book a table, send a message, set a reminder, check a calendar, read something off an app) and want them done with as few questions as possible. They glance at the app between other things, often on a laptop, sometimes on a phone browser.
Secondary: developers and testers who drive the same phones from a coding assistant through MCP (confirmed 2026-12-11).

## Product Purpose
Mobile Agent runs tasks on real Android phones (an emulator, a LineageOS virtual phone, a Linux server image, or the owner's own phone) from plain-language requests in a chat. Success: the chore gets done on the phone, the owner can see what happened, and the app only interrupts for decisions that are truly theirs (approvals, choices, sign-ins, one-time codes).

## Positioning
Not a test console: a personal assistant with phones. A master bot oversees many bots, each with its own focus; tasks wait and resume by themselves (parked tasks, "resume when"), repeat on schedules, and use secrets from a local vault without showing them. Compared with Google's Artemis (developer-first Android automation), it is chat-first for everyday owners, and also offers developers an MCP door.

## Operating Context
- Web app served by the Python service (port 8001 on the owner's Mac; HTTPS domain on a Linux server via `compose.server.yml`), token sign-in through `#token=` link.
- Phones: Android emulator (Android 14, Google Play), LineageOS 24 VM, Phone 2 (Redroid), paired real phones via the companion Android app.
- Models: Meta Muse (chat and phone worker); spend tracked in `data/spend.jsonl`.
- Answers that need the owner arrive as cards: approval, choice, question, handoff ("your turn on the phone"), one-time code, secure input.

## Capabilities and Constraints
- Bots and a master bot, chat with attachments and voice, library, knowledge, routines and reminders, vault, connectors (MCP client), A2A, replay, Setup window, phone pairing, live phone screen, step recordings per task (`data/runs/<job>/`).
- Front end: vanilla HTML/CSS/JS in `web/`, no build step; Geist and Geist Mono fonts bundled in `web/fonts`.
- Everything must keep working through the existing HTTP API and event streams.

## Brand Commitments
- Name: "Mobile Agent" (confirmed 2026-12-11).
- Voice: plain, calm, direct; short sentences; says what happened and what is needed, never hype.

## Evidence on Hand
- Measured numbers and use-case results: README "Measured numbers", `docs/muse-usecases-check.md`.
- No customers, testimonials or benchmarks beyond those; do not invent any.

## Product Principles
1. Do the chore; ask only what is truly the owner's decision, once.
2. Show the work: every phone step is visible and replayable, never a black box.
3. Safe by default: approvals for irreversible actions, secrets never shown, results checked.
4. Calm: one thing needs attention at a time; nothing shouts.

## Accessibility & Inclusion
Keyboard reachable, visible focus, WCAG AA contrast in light and dark, reduced motion respected (assumed standard; no specific requirement given).
