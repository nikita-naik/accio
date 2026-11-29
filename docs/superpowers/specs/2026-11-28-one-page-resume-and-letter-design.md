# One-page resume and cover letter in the owner's format: Design

**Date:** 2026-11-28
**Status:** Approved in conversation (previews signed off); written up for the build
**Size:** project

## Intent and why

The first live message in the new PDF format drew "many, many comments". The resume ran to four pages in a generic layout, the gap list was long and cut off mid-sentence, and the cover letter did not sound like its owner. These PDFs are the files that will be submitted to employers, so they have to look and read like the owner's own documents. Two throwaway previews (resume and cover letter for the Databricks pick) were iterated with the owner until they said yes; this design is what makes the pipeline produce those.

## Goals

- **Resume:** exactly one A4 page, in the layout of the owner's existing resumes: centred name (linked to LinkedIn) and one contact line; a "TL;DR" paragraph; "Key Skills" as bullets with bold labels; "Work Experience" with company and title in bold on the left and location and dates slanted on the right, then bullets; "Education" in the same two-column style. Dotted rule under each section heading.
- **One font:** Manrope throughout, including slanted dates and bullet dots. 0.4in margins on the resume.
- **No wasted lines:** no resume bullet or skills line ends on a mostly empty last line. Such a line is extended with relevant, supported detail or tightened.
- **Resume content** starts from the owner's current resume and is edited for the role, not written from scratch. Real contact details, never placeholders.
- **Job titles at one employer** may change per role, chosen from titles the owner has used before; a new title may be proposed when none fits.
- **Cover letter:** one page, Manrope, written to sound like the owner.
- **Gaps** stay visible in red in both PDFs.
- **Message:** gaps are summarised in a sentence or two. No per-gap list, and no text is ever cut off. When a title differs from the baseline, the message names the titles used.

## Non-goals

- Submission, and blocking approval while gaps remain.
- Reading or writing the owner's Google Doc at run time. A local copy is the baseline; the owner refreshes it.
- Matching the cover letter's margins to the resume's.

## Anti-goals

- A resume that fits one page by shrinking text below a readable size.
- A line filled with invented detail. Every added phrase must be supported by the baseline or the archive, or be a red gap.
- A letter that opens the same way every day.
- A title on the resume that the owner did not see named in the message.

## Constraints

- Preview-proven layout numbers. Resume: A4, 0.4in margins, 10.5pt body, 1.32 line height, name +3.5pt, section headings +1.5pt, bullet at 12pt indent and text at 26pt. Letter: A4, 0.8in margins, 11pt, 1.45 line height.
- Manrope has no italic. The previews slanted the regular weight by 11 degrees; the owner's existing PDFs show the same synthetic slant. The font is open-licensed (OFL) and is not installed on the Mac, so the font files ship with the package.
- A measurement taken with a different font weight than the render mis-predicts line breaks (seen in the previews: a bold label changed where a line wrapped). Line fill must be measured from the actual layout.
- Everything already established for this codebase: no real API, `osascript`, database or `~/Pictures` access in tests; structured model output uses the strict tool pattern with `tool_choice` auto; the anti-fabrication instruction travels with every generation and revision.
- PDFs already sent or approved are never overwritten (existing versioned-folder rule).

## Approaches

**Where the layout comes from**
- **A structured resume rendered by code (chosen).** The model returns sections and bullets as data; the renderer owns the look. One page and line fill can be checked precisely and fed back.
- Model writes Markdown, renderer guesses structure: today's approach, and the source of the four-page result. No reliable way to enforce the two-column role header or one page.
- Fill a Google Docs or Word template: closest to the owner's own file, but needs live Drive access at run time and gives no line measurements.

**Fitting one page and filling lines**
- **Lay out, measure, send back (chosen).** After rendering, code reports page count and every short last line; the model revises those items; repeat a bounded number of times.
- Ask the model to "keep it to one page": it cannot see the page, so it guesses.
- Shrink the font until it fits: produces unreadable resumes and does nothing for short lines.

**Sounding like the owner**
- **Voice samples in the prompt (chosen):** the owner's own letter and application answers are given as examples of voice, with instructions drawn from what they show (belief-led opening, short first-person paragraphs, British spelling, spaced dashes, concrete numbers).
- A fixed template with blanks: consistent, but reads like a form and repeats daily.

## Decided design

**Baseline resume.** A local, gitignored file holds the owner's current resume as structured data: name, link, contact items, TL;DR, skills (label and text), roles (company, default title, allowed title variants, location-and-date lines, bullets), education. Seeded from the owner's Google Doc. A placeholder version ships under `data/.example/`.

**Tailored resume.** Tailoring receives the baseline, the posting and the archive, and returns the same structure edited for the role: it may rewrite the TL;DR, reorder and rewrite skills and bullets, drop bullets, and pick a title per role. Roles stay in date order, newest first. Dates, employers and education are never changed. Unsupported requirements appear as `[GAP: ...]` markers placed where they belong.

**Fit loop.** Render, then check: one page, and no bullet or skills line whose last line is under 60% of the available width. If either fails, the model is given the specific items (too long by N lines; these lines are short, with their current last line) and revises only those. At most three rounds. Body text may step down from 10.5pt to 10pt to fit, never lower. If it still does not pass, the best attempt is sent and the message says what is still off.

**Cover letter.** Plain paragraphs with a bold subject line, "Dear Hiring Team," and "Best regards," then the name. About 300 to 350 words. One page, same check and feedback as the resume (letters may step from 11pt to 10.5pt). Voice samples live in a local, gitignored folder, seeded with the text of the owner's existing letter; the owner can add more. The prompt says to follow the samples' voice without reusing their sentences, and to vary the opening from letter to letter.

**Message.** The gap list is replaced by one line, "Needs your attention:" followed by a count and a one- or two-sentence summary written during tailoring. Unfilled placeholders and unprintable characters are folded into that summary. A "Titles used:" line appears when any title differs from the baseline default, marking new ones. The rest of the message is unchanged.

**Edits.** An edit request revises the structured resume or the letter and goes through the same fit loop before it is resent.

**Saved state.** The pending, backlog and approved records hold the structured resume. State written before this change cannot be read; the loader says so plainly and names the file to move aside.

## Builder's calls (the owner can overrule)

- 60% as the short-line threshold, three fit rounds, 10pt as the floor.
- The letter keeps 0.8in margins.
- The old Markdown renderer is removed once the new one is in place; nothing else uses it.
- A new title proposed by the model is allowed, and is marked "new" in the message.

## What's left to the builder

- The exact file format for the baseline and the model's tool schema.
- How line fill is measured from the layout.
- The wording of the fit-feedback prompt and of the voice instructions.
- How the fonts are generated and stored, with their licence.
