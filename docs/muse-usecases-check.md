# Can mobile-agent do what Muse users do? (9 Dec 2026)

I checked the use cases from three YouTube videos against this repository's code (`main` at `a5f0943`) and the phone setup on this Mac:

| Ref | Video | Use cases |
|---|---|---|
| V1 | "28 More Muse AI Use Cases Straight From Comments" (Chad Sheppard, 26 min) | viewer stories, about 30 |
| V2 | "10 Matured Meta Muse Use Cases That Work (And What to Avoid): 50 Days Later" (Sean Cypher, 16 min) | 10 workflows with prompts |
| V3 | "26 Meta Muse Use Cases I've Already Implemented" (Humanoid, 29 min) | 26, one person's setup |

I read the transcripts; I did not watch the visuals. Each verdict comes from the code: the orchestrator's actions (`prompts/orchestrator.md`), the phone worker's actions (`agent/loop.py`), routines (`agent/routines.py`), connectors (`agent/connectors.py`) and the Android app's manifest. The verdicts come from the code. Afterwards I rebuilt the phone and ran 12 of the 14 "Yes" rows live, logging every Muse API call and its cost; see "Live test" below.

## The phone setup before the live test

| Piece | State on 9 Dec | Effect |
|---|---|---|
| Phone (emulator `agent34ps`, Google Play) | `~/.android/avd` is empty since 10 Nov: the device was deleted. The Android 34 system images are still installed. | No Phone. Everything below that needs "the phone" has nowhere to run. |
| Phone 2 (Games phone, Redroid in Lima VM `rd`) | VM stopped | No Phone 2 until `limactl start rd`. |
| Owner's real phone (Mobile Agent app) | Nothing paired; `data/` (database, vault, pairings, connectors) no longer exists | The phone has to be paired again, and saved secrets and connectors added again. |
| Server | Not running. Port 8000 is used by another project (`~/Projects/websocket`, uvicorn) | mobile-agent would clash on its default port. |
| Model key | `META_API_KEY` is set in `.env` | Fine. |

Rebuilt for the live test: the emulator `agent34ps` was created again from the installed image (boots in 35 s), and the app ran on port 8001 (`mobile-agent-8001` in `.claude/launch.json`) so your `websocket` server on 8000 kept running. Phone 2 stayed stopped. The phone has **no Google account** yet, which limited two tests.

Before the rebuild, only the chat-only use cases worked (writing, image reading, web search, image generation, routines that only search the web). Everything marked "Yes" or "Partly" below assumes the phone is rebuilt, signed in to Google, and that the server can start.

## Live test (9 Dec 2026, 22:11 to 22:52)

Each row was asked in plain words in a chat, as an owner would. Costs come from the new spend ledger (`data/spend.jsonl`, list prices from `docs/models.md`).

| "Yes" use case | Result | Muse cost | What happened |
|---|---|---|---|
| Nightly news report with sources | **Pass** | $0.143 a run | Two web searches, a tidy AI + EV digest with 4+ source URLs. |
| Breaking-news watch (routine) | **Pass**, one flaw | $0.029 to set up, **$0.113 a run** | Bot made a daily 07:00 routine and an every-60-min routine on its own. A manual run sent a sensible alert, but its "Sources" line named sites instead of giving links. Both test routines deleted afterwards. |
| Job board watch | **Pass**, costly | $0.155 | Fetch read the page, then the bot still sent the phone to Chrome (16 Wonder steps, $0.144) and could not pull the job links, only domains. Saved the list to knowledge so "what is new" works next time. First Fetch connect timed out (20 s) while `uvx` downloaded the server; the second worked. |
| Book a table, stop at the final click | **Fail** | **$0.505** | OpenTable in Chrome. The worker reached the booking details page (2 people, Dec 10, 7:30 pm, Olio e Più) at step 2 of the retry, which is exactly the stop point, but left it to look for the restaurant's address (the orchestrator's goal asked for it), then spent 30 steps swiping a time-slot row. 60 steps over 2 runs; the bot then stopped and asked how to go on (correct). Chrome crashed once. |
| Calendar: add an event | **Fail** (setup) | **$0.381** | No Google account, so Google Calendar has no calendar and its form never opens. The worker re-fired the `insert_event` intent and tapped "create" for 51 steps over 2 runs instead of saying "the phone needs a Google sign-in". Needs a re-test after sign-in. |
| Photo of an appliance error code | **Pass** | $0.023 | Picture of a dishwasher panel showing E:24: named a drain blockage, and the image edit marked the filter, spray arm and drain sump. |
| Text as me, approve before send | **Pass** (emulator) | $0.040 | Drafted the exact SMS in Messages in 3 steps, raised an approval card, and left it unsent when declined. A real send needs the paired real phone (the emulator has no SIM). |
| Voice notes in | **Pass** | $0.0003 for 5 s | `/api/transcribe` returned the sentence word for word. |
| Resume line rewrite | **Pass**, one flaw | $0.011 | Two strong versions, but one invented "99.9% uptime", which was not in the input. |
| D&D notes, recall later | **Pass** | $0.024 | Saved to the knowledge store (the entry has an empty title), recalled correctly, plus 3 session hooks. Recall was tested in the same chat only. |
| Talk-radio run sheet | **Pass** | $0.092 | Timed 60-minute sheet, 3 segments, guest briefing, cited URLs. |
| Image generation | **Pass** | $0.021 | Prompt rewritten well, labelled AI-generated. |
| Not run: connector check routine, continue a novel | | | Same pieces as the rows above (routine + connector; plain chat). |

**Score: 10 pass (3 with a flaw), 2 fail.** Both failures are the same pattern: the worker keeps acting on a screen it cannot make progress on, and the automatic retry repeats the whole run.

### Spend for the whole test

| Model | Calls | Input tokens (cached) | Output | Cost |
|---|---|---|---|---|
| muse-wonder-1.0 (phone steps) | 130 | 494K (338K) | 16K | $1.009 |
| muse-spark-1.3 chat (orchestrator) | 28 | 234K (47K) | 7K | $0.271 |
| muse-spark-1.3 web search | 4 | 126K (47K) | 19K | $0.270 |
| muse-image-1.0 | 3 | | | $0.030 |
| muse-voice-transcribe-1.0 | 2 | 10 s audio | | $0.0005 |
| **Total** | **168** (incl. 1 extra test image) | | | **$1.59** |

What the spend says:
- **Failures were 56% of the bill.** The two failed phone tasks cost $0.89 of $1.59. The money goes on Wonder steps (about $0.007 each) that repeat on a screen that is not changing.
- **A web search costs $0.05 to $0.09**, almost all of it tokens (12K to 20K input of search results), not the $0.0025 search fee.
- **Routines add up.** The hourly news watch at $0.11 a run would be about $2.70 a day (about $80 a month); the daily report about $4 a month.
- An orchestrator turn is about $0.01 and grows with chat history (Master went from 9K to 12.5K input tokens in three turns), so a separate bot per topic stays cheaper.

### Fixes the live test points to
1. **Done.** Worker: once on a final confirm or review screen, never navigate away; report what is visible and name what is not (`agent/loop.py`, "Stop points").
2. **Done.** Worker: notice when it is going in circles. A screen counts as seen before when its words and its picture match a recent one; after 6 such moves the prompt says "stop going in circles" (finish, fail with the cause, or ask), and after 12 the task stops with a "Going in circles:" result. Tuned on the saved screenshots of the failed runs: the calendar runs would have stopped at steps 14 and 23 instead of 25 and 26, and no passing run gets even a warning. Before `insert_event`, the phone's calendars are counted: with none, the worker is told at once that the owner must sign in to an account (`agent/loop.py`, `agent/graph.py`, `agent/device.py`).
3. **Done.** Orchestrator: a "Going in circles" result is never retried automatically; the bot says what blocked it and asks the owner (`agent/orchestrator.py`). A budget that runs out while circling is reported as circling, not as `max_steps`.

Re-test after fixes 1 to 3 (same words, fresh bots):

| Task | Before | After |
|---|---|---|
| Calendar, no Google account | Fail, 51 phone steps over 2 runs, $0.381 | Clear answer ("no Google account; sign in under Settings > Passwords & accounts and I'll add it"), 2 steps, **$0.042**, no retry |
| Book a table, stop at the final click | Fail, 60 steps over 2 runs, $0.505 | **Pass**: stopped on the details page (Eataly NYC Downtown, Thu Dec 10, 7:30 pm, 2 people), 29 steps, **$0.259**. The first run reached the page at step 24 and spent its last 4 steps scrolling on it (it stayed there); the allowed retry finished in 1 step |

With these, the live score is 11 pass, 1 blocked on setup (Calendar needs the Google sign-in). Tests: `tests/test_circles.py` (10), full suite 895 passing.

Still open:
1. Orchestrator: when a connector already returned the page, do not also send the phone; ask Fetch for links (raw mode) when links are needed.
2. Connectors: allow a longer first connect for `uvx` servers, or pre-download them when they are added.
3. Small: routine alerts should give source links; knowledge notes need a title; writing help should not add numbers that were not given.

### Spend tracking added for this test
Every paid Muse call now writes one line to `data/spend.jsonl` (model, kind, bot, job, tokens, estimated USD; turned on by the server, off in tests). `python -m agent.spend [--since 2026-12-09T22:00]` prints totals. Code: `agent/spend.py`, hooks in `agent/model.py` and `agent/museimage.py`, bot/job tags bound in `agent/jobs.py` and `agent/orchestrator.py`, tests in `tests/test_spend.py`.

## How to read the verdicts

- **Yes**: the code has the pieces today; it works once a signed-in phone is there. Sends, payments, deletes and settings changes always stop for the owner's approval (a design rule, not a gap).
- **Partly**: the core works, but a named part is missing or much slower than in Muse (often: Muse uses an API or a cloud browser where we tap through an app).
- **No**: a capability the app does not have at all.

The biggest structural differences from Muse:
1. **No Google API sign-in.** Connectors accept a token or API key only, no OAuth, so Gmail, Calendar and Drive are reached by tapping their apps on the phone: possible, but slow and one screen at a time.
2. **No voice out and no phone calls.** Voice notes are transcribed in (`/api/transcribe`), but nothing speaks back, and the `dial` intent never places a call.
3. **No code execution or hosting.** The bots can write code in chat and talk to GitHub through its connector, but cannot run code, tests or scripts, and cannot host an app they write.
4. **No location.** The Android app has no location permission, so nothing can be triggered by where the owner is.
5. **Schedules are "every N minutes" (5 to 10080) or "daily at HH:MM"**. There are no weekday-only schedules and no one-time reminders (the prompt says so on purpose).

## Verdicts by theme

### Watching things on a schedule (news, prices, job boards, alerts)
| Use case | Video | Verdict | How, or what is missing |
|---|---|---|---|
| Nightly news report on topics I care about, with sources | V3 | **Yes** | `routine_create` daily + `web_search` (grounded, cites URLs). Text only, no voice note. |
| Breaking-news watch on named companies | V3 | **Yes** | Same, `every_minutes`. |
| Watch a hospital job board, report every morning | V1 | **Yes** | Routine + Fetch connector (keyless) or `web_search`; the phone's Chrome when the page needs a sign-in. |
| Crypto/stock price alert when it moves more than 2% in 6 h | V3, V1 | **Partly** | Routine every 360 min + `web_search` for the price. "Since the last report" needs the last value kept: `knowledge_save` can hold it, but that has not been tested. |
| Watch a wallet's outgoing activity from an xpub every 30 min | V3 | **Partly** | Possible only through a block-explorer API via the Fetch connector; deriving addresses from an xpub needs code the app cannot run. |
| Competitor intelligence every weekday | V1 | **Partly** | Daily routine + search; weekends are skipped by an instruction in the routine text, not by the schedule. |
| Check every day whether a broken connector is fixed | V3 | **Yes** | A routine that calls the connector; it already reports "Not responding" states. |
| Shadow shopper: compare 3 stores every 4 h, real total incl. shipping, alert below the historic low | V2 | **Partly** | Routine every 240 min + phone task across store apps or Chrome. No price history source, and every 4 h holds the one phone for minutes at a time. Never checks out (right). |
| Facebook Marketplace watch for wanted items | V1 | **Partly** | Routine + phone task in the Facebook app (signed in). Slow; one phone. |
| Weekly hunt for unclaimed money and bank bonuses | V1 | **Partly** | `web_search` routine can list programmes. Searching a state register needs the owner's name and address typed into a site: the worker asks with `need_info` each time. |
| Bills going up, due dates, financial goals | V1 | **No** | No bank or Plaid connection. |

### Booking and forms (the phone's home ground)
| Use case | Video | Verdict | How, or what is missing |
|---|---|---|---|
| Book a tennis/badminton court, restaurant table, dentist slot; check the calendar first; stop at the final click | V2, V3 | **Yes** | `mobile_task` in the venue's app or site, Calendar app read first, `ask` before submit. This is the app's core loop (it also hands over sign-ins and relays SMS codes). |
| Movie showtimes, seats and tickets | V3 | **Partly** | Up to the payment screen; the owner pays (payments always stop for them). |
| Flight/hotel matrix across sites: layovers, bag fees, totals | V2 | **Partly** | Phone task with `report: "plain"` captures each site; one phone, so sites are checked one after another and a run takes many minutes. No direct travel APIs. |
| Executive transport quotes for 25 people, ranked spreadsheet | V1 | **Partly** | Search + phone for quotes; the answer is a list in chat or a report page, not a spreadsheet. Calling companies for quotes: no. |
| Apply to 15 jobs with my resume | V1 | **Partly** | Forms on the phone work, with an approval per submit. Getting the resume file onto the phone: `files` copies pictures to Phone only, and the `push_file` op for paired phones is still open in `todo.md`. |
| Upload $4,000 of receipts into Concur | V1 | **Partly** | Receipt pictures can be copied to Phone and attached in the Concur app, one by one. Slow but possible; not to a paired phone yet. |

### Email, calendar, documents (Google apps)
| Use case | Video | Verdict | How, or what is missing |
|---|---|---|---|
| Calendar: add, edit, delete events | V3 | **Yes** | Calendar app on the phone or the `insert_event` intent; deletes need approval. |
| Inbox triage into urgent/info/newsletter, replies saved as drafts, never sent | V2, V3 | **Partly** | Gmail app on the phone: reading and saving drafts works, but every thread is opened by tapping (minutes for a busy inbox). No Gmail connector (OAuth missing). |
| Draft business replies in my voice, learn from corrections | V3 | **Partly** | Same Gmail limit; the "voice" lives in `memory_save` / knowledge notes. |
| Support emails: draft, approve, send (xTool case) | V1 | **Partly** | Gmail on the phone with approval per send. |
| Unsubscribe from 22 mailing lists | V1 | **Partly** | Possible in Gmail one by one with approvals; slow. |
| Scan 18 months of email for class-action claims and file them | V1 | **No** | Reading 18 months through the Gmail screen is not practical; filing claims in the owner's name is beyond what the app should do unattended. |
| Grocery specials from email, meal plan, list | V1 | **Partly** | Reading the email is the slow part (phone); preferences come from memory; the plan and list are plain chat. |
| Google Drive / Docs live co-editing | V3 | **Partly** | Docs app on the phone can type into a document; nothing like Muse's live edit through the API. |
| Monthly finance statement from all accounts (Plaid) | V3 | **No** | No bank aggregation. |

### Pictures, receipts, "look at this"
| Use case | Video | Verdict | How, or what is missing |
|---|---|---|---|
| Photo of an appliance error code: identify it, find the manual, show where to act | V2 | **Yes** | Pictures in chat (up to 4) + `web_search` + `make_image` with `edit_of` the photo to mark the part (labelled AI-edited). |
| Receipt photos read and filed to the right job; running ledger | V1 | **Partly** | Reading receipts works. The running ledger is notes in the knowledge store, not a spreadsheet or folders. |
| Receipts against a bank statement, flag duplicates | V2 | **Partly** | Works when the statement is a picture (at most 4 per message); PDFs are not accepted as attachments. |
| Saved Instagram reels into a weekend route with opening hours | V2 | **Partly** | Instagram app on the phone (owner signs in) and Maps: possible but slow. Muse reads saved posts natively. |

### Messages and social
| Use case | Video | Verdict | How, or what is missing |
|---|---|---|---|
| Text as me (draft first, then send) | V3 | **Yes** | On the paired real phone's Messages app; `compose_sms` prefills, the owner approves the send. (The emulator has no SIM.) |
| The assistant has its own phone number and texts my partner | V3 | **No** | No telephony; the bot talks only to its owner by design. |
| YouTube comment replies: drafts weekly, post after approval | V3 | **Partly** | Weekly routine (`every_minutes` 10080) + YouTube/Studio app on the phone; posting one by one with approval. |
| Social post drafts, then post | V3, V1 | **Partly** | Drafting is chat; posting through each app on the phone with approval. |
| Wedding leads: watch ads and contact form, keep following up | V1 | **Partly** | Reading the inbox is the phone route; every follow-up needs an approval, so it is not autonomous like Muse's. |
| Negotiate a Marketplace price; later a car dealer | V1 | **Partly** | Messages in the Facebook app, each message approved. |
| Etsy shop: designs, listings, sales | V1 | **Partly** | Designs with `make_image` (daily limit 20); listing in the Etsy app with approvals; sales tracking by hand. |

### Phone calls and voice
| Use case | Video | Verdict | How, or what is missing |
|---|---|---|---|
| Call plumbers or dry cleaners until one books / gives a price (Twilio) | V1 | **No** | No calling. `dial` only opens the dialer. |
| Call a restaurant to book | V3 | **No** | Same. |
| Voice notes in | V3 | **Yes** | Microphone button, `muse-voice-transcribe-1.0`. |
| Voice notes out, a personal morning podcast, generated debates | V1, V2, V3 | **No** | No text-to-speech; the brief arrives as text. |

### Home, location, devices
| Use case | Video | Verdict | How, or what is missing |
|---|---|---|---|
| Set my alarm from tomorrow's first job and the drive time | V1 | **Partly** | Evening routine → phone task: Calendar for the first job, Maps for the time, `set_alarm` intent. Each piece exists; the chain has not been tried. |
| Geofenced lists ("show my Target list when I walk in") | V1 | **No** | No location. |
| Lights on when I get home, thermostat by weather | V1 | **No** | No smart-home connector, no location trigger. |
| Spotify: play liked songs, playlist of unheard songs | V3 | **Partly** | Playing in the Spotify app works; building a "never heard" playlist needs the listening history, not visible on screen. |
| Watch my PC screen and coach me | V3 | **No** | The app watches its phones, not the computer. |

### Writing, research, planning (chat only)
| Use case | Video | Verdict | How, or what is missing |
|---|---|---|---|
| Resume, LinkedIn text, interview preparation ($95K job story) | V1 | **Yes** | Chat + pictures; editing LinkedIn itself is a phone task. |
| Continue a novel in my voice, back-cover copy | V1 | **Yes** | Chat. |
| D&D campaign assistant with all past notes | V3 | **Yes** | Knowledge store holds the notes; chat recalls them. |
| Talk-radio run sheet and guest briefings | V1 | **Yes** | `web_search` + chat. |
| Deep-research report with sources | V3 | **Partly** | Up to 3 searches per turn, answered in chat; no PDF report with pictures (reports are only built from phone screenshots). |
| Proactive help after I mention a trip | V1 | **Partly** | Memory keeps the trip; nothing fires without a routine the owner asked for. |
| Emergency walk-through (machine nearly on fire), return and replacement | V1 | **Partly** | Guidance in chat yes; the return form on the phone with approvals. |

### Building and code
| Use case | Video | Verdict | How, or what is missing |
|---|---|---|---|
| Build a football simulation game | V1 | **No** | No code execution or build tools. |
| Custom Kanban board / single-file HTML tool | V3, V2 | **No** | Code can be written in chat, but nothing runs or hosts it. |
| Sentry error → look at the repo → draft a fix | V3 | **Partly** | GitHub connector (token) can read code and open an issue or PR with approval; a Sentry MCP server can be added as a custom connector if it accepts a token. Cannot run the tests. |
| Overnight repo janitor: reproduce, fix, run tests, draft PR | V2 | **No** | Needs a shell and a test runner. |
| Scan NASA data with Python for exoplanets | V1 | **No** | No code execution. |
| CAD parts | V1 | **No** | — |
| Manage other AIs | V3 | **Partly** | `ask_bot` between the owner's bots and the A2A service (other agents can hire this one, and `scripts/a2a_client.py` calls out). |
| Image generation | V3 | **Yes** | `make_image` (Muse Image), labelled AI-generated, daily limit. |
| Video generation, video editing (cut dead time from 90 min of tennis), radio MP3 / SDR commercial proof | V3, V1 | **No** | No audio or video processing. |

### Whole-business offloads
| Use case | Video | Verdict |
|---|---|---|
| Electrical company back office (receipts, P&L by job, timesheets, folders) | V1 | **Partly**: receipts and notes yes; ledgers, folders and labour costing no. |
| Plumbing company (booking, website, SEO, social, bookkeeping, invoices) | V1 | **No** as a whole; single pieces (drafts, social posts) partly. |
| 80–90% of a church finance job, 20+ projects | V1 | **No**: needs spreadsheets, accounting systems and documents the app cannot reach. |
| Ten side businesses at once (Instagram, Gumroad, Pinterest, Substack, cold email) | V1 | **Partly**: each through its phone app with approvals; one phone makes it slow. |

## Count

66 rows (a row can stand for the same use case in two videos):

| Verdict | Count | Share |
|---|---|---|
| Yes | 14 | 21% |
| Partly | 34 | 52% |
| No | 18 | 27% |

The "Yes" group is the app's own strength: booking and forms on a real phone, texting with approval, calendar, picture diagnosis, scheduled web watching, chat-only writing. Most "Partly" verdicts come down to two missing pieces; most "No" verdicts to three.

## What would move the most verdicts

| Change | Moves | Size |
|---|---|---|
| 0. Rebuild the phone setup (new AVD from the installed image, sign in to Google, start `rd`, pair the real phone, free port 8000 or set another one) | everything phone-based from "can't run" to the verdicts above | small, needs the owner for sign-ins |
| 1. Gmail, Calendar and Drive connectors (OAuth, or a Google MCP server that takes a token) | about 10 "Partly" email/calendar/doc rows to "Yes" | medium |
| 2. Text-to-speech replies (voice notes and a spoken morning brief) | 3 "No" rows to "Yes" | small |
| 3. One-time reminders and weekday schedules in `agent/routines.py` | reminders, weekday briefs, vet reminders | small |
| 4. File outputs: spreadsheet/CSV and PDF research reports in the Library | ledgers, quote comparisons, research PDFs | small–medium |
| 5. `push_file` to paired phones, and PDF attachments in chat | job applications, Concur, bank statements | small |
| 6. A sandbox to run code (tests, scripts) | GitHub janitor, NASA scan, small tools | large, with security work |
| 7. Calls (Twilio) and location | calling businesses, geofenced lists, home triggers | large; calls also raise consent and disclosure issues |

## What was not checked

- No use case was run: there is no phone today (see the first section). The verdicts say what the code supports, not that a run succeeded.
- I read the transcripts, not the on-screen prompts the videos show.
- Speed claims ("slow", "many minutes") come from earlier QA runs in `docs/qa-run-2026-10-31.md` and the step times in `tasks/todo.md`, not from new timing.
