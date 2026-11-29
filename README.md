# Accio

*Built by [Nikita Naik](https://www.linkedin.com/in/nikitanaikuk/).*

Accio is a job-search agent I built for my own search. It finds roles worth
applying to, drafts a tailored resume and cover letter for the best one, and
sends them to me for approval. Every draft is tailored from a canon of my
experience that I wrote and maintain, so it can only say what that record
supports. It never submits anything on its own.

I built it because a careful application takes me about an hour, most of it
spent on work a system can do well: finding the role, reading the
description, and reshaping material I have already written. What a system
should not do is decide what is true about me or send something I have not
read. The design follows from that split.

## Two rules the design is built on

**A person approves every application.** The only way anything leaves the
system is a message to me with the documents attached, and nothing happens
until I reply. Automating submission before the approval step was reliable
would have been building the risky part first.

**It never claims what it cannot support.** Every statement in a draft has
to come from a record of my real experience. Where a role asks for
something that record does not contain, the draft carries a visible
`[GAP: ...]` marker instead of a plausible sentence, and the approval
message tells me how many there are and what they are about. A draft with
gaps is a prompt for me to decide, not something ready to send.

## How it works

1. **Source.** Read open roles from each target company's public job board.
2. **Rank.** Score every role on title, keywords, location and recency,
   then merge the same role across cities and cap how many can come
   from one company.
3. **Read.** A model reads the top 80 descriptions and rates each one
   against a written profile of what I am looking for. Titles alone cannot
   separate a customer-facing role from a similarly named engineering one.
4. **Tailor.** Edit my current resume for the best-rated role, fit it to
   one page, and write a one-page cover letter.
5. **Approve.** Text me a short summary with both PDFs. I reply in plain
   words to approve, reject, ask for a change, or hold the role for later.

Each day that is about 7,000 open roles scanned, 80 descriptions read, and
one application in front of me.

## What it produces

Everything below is generated from invented data by
`scripts/build_sample.py`: a fictional candidate, employers and role.

The approval message:

```
Today's pick: Deployment Strategist
Example AI · London
Also in: Amsterdam, Munich
https://example.com/careers/deployment-strategist

Why: strong fit. customer-embedded role owning discovery through production adoption

Needs your attention (3 gaps): The role asks for Kubernetes in production and
fluent German, and your archive supports neither. Decide how to handle both
before approving.

Reply: approve / reject / or tell me what to change

Attached: resume.pdf and cover_letter.pdf. If they're missing, tell me.
```

The resume that comes with it, with the unsupported requirement marked in
red where a claim would otherwise go ([PDF](docs/examples/sample-resume.pdf)):

![Sample one-page resume with a gap marker](docs/examples/sample-resume.png)

## Decisions I would defend

**The model edits; code enforces.** The resume is structured data. The
model may reword, reorder and cut, but employers, dates and education come
from my own record and are not in its hands. Its output passes through a
guard that rejects an edit which moves an achievement to a different role,
empties a section, or drops a gap marker.

**Layout is measured, not requested.** Asking a model to "keep it to one
page" does not work, because it cannot see the page. The layout engine
wraps the text itself, so the same code that draws a line can report that
the page overflows by twelve lines, or that a bullet ends with two words on
a line of its own. Those facts go back to the model as specific problems to
fix, for a bounded number of rounds. A failed round never costs the version
already in hand.

**Failures have to be loud.** The quiet ones were the dangerous ones:

- Messages accepted a scripted attachment and never delivered it, with no
  error. The tool now stores files where Messages can read them, confirms
  delivery afterwards, and tells me when it cannot confirm.
- A review found that reply times were compared in two different time
  zones, so one reply would have been acted on again at every check. It was
  caught by simulating consecutive checks, which no unit test had done.
- When a message is sent but the next step fails, the reply is still marked
  as handled and I am told once, so nothing repeats.

**Tests cannot touch the real world.** No test can reach the network, the
model, the messaging app or my files. That is enforced in one place, not
left to each test, and every block has a test proving it fires.

## How it was built

I built Accio by directing coding agents through the same cycle for every
change: a written design, a plan, a test-first build, and then a review by
a fresh agent that had not seen the work. The review step earned its place.
It found the time-zone bug above, a way for the layout loop to delete a gap
in order to tidy a line, and a font defect that spaced dates unevenly. Each
finding was reproduced with a failing test before it was fixed.

The designs and plans are in `docs/superpowers/`. The suite has over 500
tests.

## Honest limits

- It reads three job-board services. Companies that run their own careers
  site are not covered.
- It drafts answers to free-text application questions only, not dropdowns
  or uploads.
- It handles one pending decision at a time.
- It has been run end to end for real, from sourcing through to a recorded
  approval, but each command is still started by hand. Nothing is scheduled.
- Nothing is submitted. That step is deliberately not built.

## What comes next

Filling in the application form and stopping before the final click, so the
last action is still mine. Then a daily digest in place of one message per
role, and tracking outcomes so I can tell whether the tailoring is helping.

## Running it

Accio runs on macOS with Python 3.11 or later. Setup, commands and a
description of each stage are in [docs/USAGE.md](docs/USAGE.md). All
personal data lives in a folder that is never committed; the repository
ships placeholder versions of every file.
