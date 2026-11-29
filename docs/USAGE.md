# Using Accio

Setup, commands and how each stage works. For what Accio is and why it is
built the way it is, see the [README](../README.md).

## How the pieces work

**Ranking.** Each posting gets one credit for being the kind of role you
want (a title on your list is worth more than a department match), one
credit for the strongest role keyword left in the title, a location
adjustment, and a freshness score: +3 for roles up to 3 days old, +1.5 up to
a week, 0 up to two weeks, and -1.5 after that. Undated postings are
neutral. Words are credited once: a "Solutions Architect" in a "Solutions"
department is not rewarded three times for the same idea.

**Location rules.** An optional `location_rules` section in `targets.yaml`
says where you want to work. Places you list as `preferred` get a bonus
(default +5), places listed as `low_priority` get a penalty (default 5), and
anywhere else in the `exclude_country` is dropped. Only `United States` is
supported as that country; recognising a US location (states,
abbreviations, common cities, "Remote - <state>") is built into
`locations.py`. A posting that lists several places counts as preferred if
any of them is. A remote role is not treated as being in a city: "Remote -
New York" is not New York City. Without this section every location ranks
equally.

**Reading descriptions.** Titles alone cannot tell a customer-facing role
from a similarly named engineering one, so the top 80 roles are read by
Claude in four calls of 20. If a call fails, that batch stays unjudged and
the others keep their ratings. Roles are then ordered by rating, with
unjudged roles last. Only a role rated strong fit or worth considering can
be tailored; if none qualifies you get one text saying so, and nothing else
happens that day.

**The resume.** It is never written from scratch. Tailoring starts from
your own current resume, held as structured data in
`data/baseline-resume.json`, and edits it for the role: rewording,
reordering and dropping bullets. Employers, dates and education are never
changed. Job titles come from your baseline; if you list alternative wordings
for a role, the model may pick one, and the approval message names any title
that differs from your current one. It cannot write a title that is not on
your list; anything else is replaced with your current title. It
is laid out on one A4 page in a fixed format (centred name and contact line,
TL;DR, Key Skills, Work Experience with dates on the right, Education).
After layout, the code reports any overflow past one page and any bullet
whose last line is mostly empty, and sends those back to the model to fix,
for up to three rounds. Text never goes below 10pt. A fix round can change
only the lines that were flagged, can never remove a gap, and cannot lose
the resume already in hand if a call fails.

**The cover letter.** One page, same font, written in your voice from the
samples of your own writing in `data/voice-samples/`.

**Gaps.** Everything is drawn from your archives. Where a role needs
something they do not support, a `[GAP: ...]` marker appears in red in the
PDF instead of an invented claim. Requirements with no place on the page,
such as relocation or work authorisation, are counted too. The message
gives the number of gaps and a one- or two-sentence summary.

**The message.** Role, company, location (and other cities the role is open
in), link, why it was picked, the gap summary, any job title that differs
from your own resume, how to reply, and the two attachments. After sending,
Accio checks the Messages database to confirm the attachments were
delivered and warns you if it cannot confirm it.

**Replies.** `check-replies` reads your reply and classifies it. *Approve*
records the decision. *Reject* tailors and sends the next-best role from
that day. An *edit request* regenerates the material, refits it to the
page, and resends both PDFs. Only the latest version of each is kept: a
revision replaces the files in the pick's folder. An edit can apply to the resume, the cover letter, or
both at once; when it changes nothing, the reply says so instead of
resending. If your reply states something lasting about you ("I am a
British citizen", "I have written PRDs"), that fact is saved to
`data/confirmed-facts.md` and used in every later application, so the same
gap does not come back. *Hold* puts a role in your backlog, and naming a backlog role
brings it back. Anything unclear gets a clarifying question, not a guess.

## Setup

    pip install -e ".[dev]"
    python -m pytest

Requires macOS (it sends through Messages.app and uses the bundled Manrope
font) and Python 3.11 or later.

Real data lives in `data/`, which is gitignored. Copy each file from
`data/.example/` and replace the placeholders:

| File | What it holds |
|---|---|
| `targets.yaml` | Companies (with their Greenhouse token, Lever slug or Ashby slug), titles, departments, locations, and the optional `location_rules` |
| `applications_log.csv` | Roles you have already applied to |
| `relevance_profile.md` | What you are looking for, read by the model when it rates descriptions |
| `repository-resume.md` | Everything true about your career; the source for tailoring |
| `repository-application-answers.md` | Answers you have given to application questions before |
| `baseline-resume.json` | Your current resume as structured data, with the job titles you allow per role |
| `voice-samples/` | One or more `.md` or `.txt` files of your own writing |
| `confirmed-facts.md` | Facts you have confirmed, one per line; Accio appends to it from your replies |

Then create `.env` in the repository root:

    ANTHROPIC_API_KEY=...
    ACCIO_RECIPIENT_HANDLE=you@example.com

`ACCIO_RECIPIENT_HANDLE` is the phone number (in `+15551234567` form) or
email address your iMessages come from. Replies are only read from that
handle.

For the approval loop you also need Messages.app signed in on this Mac, and
Full Disk Access for the terminal that runs `check-replies`, since replies
are read from the Messages database.

## Usage

Rank today's roles and print the top pick's materials, without messaging
anyone:

    python -m accio.pipeline

The approval loop:

    python -m accio.messaging send
    python -m accio.messaging check-replies

`send` does nothing while an earlier decision is still waiting for your
reply. `check-replies` is meant to be run every few minutes.

Options shared by both commands, each defaulting to a file in `data/`:
`--targets`, `--log`, `--profile`, `--resume-archive`, `--answers-archive`,
`--baseline`, `--voice-samples`. The pipeline also takes `--top N` (how many
ranked roles to print, default 5). The messaging command also takes:

- `--state` (default `data/messaging_state.json`): the pending decision,
  backlog and approvals.
- `--outbox` (default `~/Pictures/accio-outbox/`): where PDFs are written,
  one folder per pick, holding the latest resume and cover letter. Keep it under `~/Pictures`: Messages
  silently drops scripted attachments sent from folders it cannot read,
  including this repository's `data/` folder.

## Applications gone quiet

```
python -m accio.applications_log
```

Lists every application still marked "Application submitted" four weeks or
more after its date, oldest first, so you can mark it as assumed rejected.
Use `--weeks` for a different cutoff and `--log` for a different file.

## Project layout

- `src/accio/sourcing/`: one reader per job-board service.
- `src/accio/`: `config.py`, `models.py`, `applications_log.py`, `dedup.py`,
  `locations.py` (location rules), `scoring.py`, `shortlist.py` (merging
  and the per-company cap), `relevance.py` (reading descriptions),
  `applications.py` (a posting's application questions), `resume_model.py`
  (the structured resume), `tailoring.py`, `pdf_render.py` (page layout),
  `messaging.py` and `messaging_state.py` (the approval loop and its saved
  state), `pipeline.py` (the ranking command).
- `src/accio/fonts/`: Manrope, under the SIL Open Font License, with its
  licence. The slanted variant used for dates is generated by
  `scripts/build_fonts.py`.
- `tests/`: one test file per module. No test can reach the network, the
  model API, Messages.app, the Messages database or your `~/Pictures`
  folder; `tests/conftest.py` blocks each of them.
- `data/.example/`: placeholder versions of every data file.
- `docs/superpowers/specs/` and `docs/superpowers/plans/`: the design and
  build plan for each piece.
