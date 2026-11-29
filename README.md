# Accio

*Built by [Nikita Naik](https://www.linkedin.com/in/nikitanaikuk/).*

Accio is the agent I built to run my job search. It finds the roles worth
applying to, tailors my resume and cover letter to the best one, and texts
me both for a yes or no. It works from a canon of my experience, so every
claim traces back to something I wrote. It never hits submit.

A good application takes me a few hours, and most of that time is work a
machine does well: finding the role, reading the description, and reshaping
things I've already written. Two parts I keep for myself: deciding what's
true about me, and deciding what goes out under my name. Everything in the
design comes from that split.

## Two rules I won't bend

**I approve every application.** The only thing Accio can send is a message
to me, with the documents attached. Nothing else happens until I reply. I
built the approval step first and left submission for later, because
automating the risky part before the safe part works is backwards.

**It doesn't make things up.** Every line in a draft has to trace back to
my canon. When a role asks for something I haven't done, the draft gets a
visible `[GAP: ...]` marker where the claim would go, and the message tells
me how many gaps there are and what they're about. A draft with gaps is a
question for me to answer before anything is sent.

## How it works

1. **Source.** Pull open roles from each target company's public job board.
2. **Rank.** Score every role on title, keywords, location and recency,
   merge the same role across cities, and cap how many one company can
   take.
3. **Read.** A model reads the top 80 descriptions and rates each against
   a written profile of what I want. Titles can't tell a customer-facing
   role from an engineering one with a similar name, so this step reads
   the whole description.
4. **Tailor.** Edit my resume for the best-rated role, fit it to one page,
   and write a one-page cover letter.
5. **Approve.** Text me a short summary and both PDFs. I reply in plain
   words: approve, reject, change something, or hold it for later.

Each day that's about 7,000 open roles scanned, 80 descriptions read, and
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

Why: Strong fit. Customer-embedded role owning discovery through production adoption

Needs your attention (2 gaps): The role asks for Kubernetes in production and
fluent German, and your archive supports neither. Decide how to handle both
before approving.

Reply: approve / reject / or tell me what to change

Attached: resume.pdf and cover_letter.pdf. If they're missing, tell me.
```

And the resume that comes with it. This one is shortened for illustration;
a real one fills the page. The red marker sits where a made-up claim would
otherwise have gone ([PDF](docs/examples/sample-resume.pdf)):

![Sample one-page resume with a gap marker](docs/examples/sample-resume.png)

## Decisions I'd defend

**The model edits. Code enforces.** My resume is structured data. The model
can reword, reorder and cut, but it can't touch employers, dates or
education, because those come straight from my record. Everything it
returns goes through a guard that rejects an edit if it moves an
achievement to a different job, empties a section, or drops a gap marker.

**Titles come from a list I wrote.** Some of my roles had more than one
accurate title: the official one, and the one that describes the work. For
each role I've recorded the titles I'd stand behind, and Accio picks the
best fit for the posting. It can't write a new one. The approval message
tells me which title it used.

**I measure the layout.** Telling a model to "keep it to one page" doesn't
work, because the model can't see the page. So the layout engine wraps the
text itself and reports exactly what's wrong: the page runs over by twelve
lines, or a bullet ends with two words stranded on their own line. The
model gets those as specific problems to fix, for a fixed number of rounds.
If a round fails, I keep the version I already had.

**Failures have to be loud.** The quiet ones did the damage:

- Messages accepted an attachment from a script and never delivered it. No
  error. Accio now stores files where Messages can read them, checks
  delivery afterwards, and tells me when it can't confirm.
- Reply times were being compared in two different time zones, so one
  reply would have been acted on again at every check. A review caught it
  by simulating back-to-back checks, which no unit test had done.
- If a message sends but the next step fails, the reply is still marked as
  handled and I'm told once. Nothing repeats.

**Tests can't touch the real world.** No test can reach the network, the
model, Messages or my files. That's enforced in one place, and every block
has its own test proving it fires.

## How I built it

I directed coding agents through the same cycle for every change: a
written design, a plan, a test-first build, then a review by a fresh agent
that hadn't seen the work. The review step paid for itself. It found the
time-zone bug above, a way for the layout loop to delete a gap just to
tidy a line, and a font defect that spaced dates unevenly. I reproduced
every finding with a failing test before fixing it.

The designs and plans are in `docs/superpowers/`. The suite has over 500
tests.

## What it doesn't do yet

- It reads three job-board services. Companies that run their own careers
  site aren't covered.
- It drafts answers to free-text application questions only. No dropdowns,
  no uploads.
- It handles one pending decision at a time.
- I've run it end to end for real, from sourcing through to a recorded
  approval, but I still start each command by hand. Nothing is scheduled.
- It doesn't submit anything. I haven't built that step, on purpose.

## What's next

Filling in the application form and stopping before the final click, so
the last action is still mine. Then a daily digest to replace one message
per role, and outcome tracking so I can tell whether the tailoring is
actually helping.

## Running it

Accio runs on macOS with Python 3.11 or later. Setup, commands and a
walkthrough of each stage are in [docs/USAGE.md](docs/USAGE.md). My
personal data lives in a folder that's never committed, and the repository
ships placeholder versions of every file.
