# PDF attachments and a readable message: Design

**Date:** 2026-11-28
**Status:** Pending approval
**Size:** small-to-medium change to the messaging step

## Intent and why

The first live run showed the approval message is unreadable: the full resume and cover letter are pasted as raw text, Markdown symbols included. The user wants a short message they can take in at a glance, with the resume and cover letter as real PDF files. These PDFs are the files that will later be submitted to the employer, so they must look like a real resume and cover letter.

## Goals

- Every message that carries materials (daily pick, reject fallback, backlog offer, edit resend) is a short text plus two attachments named exactly `resume.pdf` and `cover_letter.pdf`.
- The text shows: role, company, location, link, one line on why it was picked, any gaps needing attention, and how to reply.
- `[GAP]` markers are listed in the message text and visibly highlighted in the PDFs, so they cannot be missed.
- An edit request regenerates the affected PDF and resends both.
- An approval records the paths of the exact PDFs that were approved.

## Non-goals

- Submission. Approving still only records the decision.
- Blocking approval when gaps remain. That belongs to the submission step.
- Matching the visual design of the user's existing resume. A clean single-column layout is enough for now.

## Anti-goals

- A message reported as sent whose attachments silently did not arrive.
- A PDF that hides a `[GAP]` marker, or one whose content differs from the text the user approved.

## Constraints

- Verified live on this Mac (2026-11-28): Messages accepts a scripted file send from the repo's `data/` folder but silently never delivers it. The same file sent from a folder under `~/Pictures` arrives. Outgoing PDFs must therefore live under `~/Pictures`.
- A scripted send returns success even when delivery fails, so success of the script is not proof of delivery.
- Tests never call real `osascript`, as everywhere else in this codebase.

## Approaches

**Making the PDFs**
- **Pure-Python PDF library (chosen):** one small dependency, no system installs, deterministic, easy to test. Plainer styling.
- Headless browser rendering HTML: finer control over the look, but a heavy install and slower. Worth revisiting when submission brings browser tooling in anyway.
- Markdown converter (pandoc): needs a large LaTeX install and gives an academic-paper look.

The user left the how to the builder; these are the builder's calls.

## Decided design

- **Rendering:** a new module turns the model's Markdown-style resume and cover-letter text into PDFs (headings, bullets, bold, highlighted `[GAP]` markers).
- **Storage:** `~/Pictures/accio-outbox/<date>-<company>-<title>/resume.pdf` and `cover_letter.pdf`. One folder per pick keeps the filenames exact. The base folder is configurable.
- **Message text:**

  ```
  Today's pick: <title>
  <company> · <location>
  <url>

  Why: <tier>. <one-line reason>

  Needs your attention: 7 gaps in the resume, 4 in the cover letter
  - <each gap, one line>

  Reply: approve / reject / or tell me what to change
  ```

  Application answers, when present, stay in the text. Backlog offers use the same shape with "submit today or hold".
- **Sending:** the text goes first, then each file as its own send.
- **State:** the pending decision and the approval record carry the two PDF paths alongside the text.
- **Delivery check:** when the process can read the message database, confirm the attachment's delivery state after sending and warn if it failed; when it cannot, log that delivery is unconfirmed.

## What's left to the builder

- Which PDF library, and the exact layout.
- Exact wording of the gap lines and how each gap is summarised.
- How the delivery check reads attachment state.
- Whether old outbox folders are ever cleaned up (not required now).
