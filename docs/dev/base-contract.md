# The base contract

The base is the part of Salience every other feature goes through: who is acting, what the goal is, how much the system may decide alone, who approved each step, and a record a person can read. It runs one content cycle from research to publication unattended, or with a person deciding at each gate, on the same machinery. As it is set up here, everything is a fixture: nothing is paid and nothing is posted. A stack that is given a paid tool (`STUDIO_TOOLS`) or an outside place (`POSTING_PLACES`) with its keys pays and posts for real, each time with a person's yes, given then or [ahead of time](#allowing-ahead-of-time). `SALIENCE_EFFECTS_ENABLED=false` holds neither back: it is about the older publication lane.

## Operating modes

A goal carries one mode. New goals default to `draft`.

| Mode | Runs through | Who answers the gates |
| --- | --- | --- |
| `research_only` | research | nobody is asked |
| `draft` | creative | automated; never publishes |
| `approval` | publication | a person at every gate |
| `sandbox_publish` | publication, only to a target marked `sandbox` or to places on this computer | automated |
| `autonomous` | publication | automated, except that [only a person lets a post leave this computer](#posting) |

A goal can force a person onto any single gate with `overrides`, for example `{"create": "person"}`. An override can only tighten.

"Automated" means [the reviewer `checks`](#the-automated-reviewer): a yes that rests on checks which really ran, or no yes. It never pays and never lets a post leave this computer. Those wait for a person, unless [the owner allowed them ahead of time](#allowing-ahead-of-time).

## Gates

| Gate | Asked when | Approves |
| --- | --- | --- |
| `evidence` | this cycle's research proposed claims nobody has checked | marking those claims verified |
| `create` | a brief with verified claims exists, and on a stack that makes videos also a plan | creative work for that brief, or exactly that plan ([videos](#videos)) |
| `publish` | a ready package or a finished video, and a publish target or [places](#posting) exist | publishing that package or file to that account, or exactly the posts that are shown |

The gate looks only at the claims this cycle's research run proposed, the same claims its brief is written from. Other claims of the program (another cycle's, another goal's) are never asked about, re-checked or counted here. Evidence belongs to the claim, not the cycle: research on an ordinary topic proposes the same claim (same row) each time, so a claim checked in an earlier cycle stays checked when it comes back. When this cycle's research claims include no unchecked one, a goal whose evidence gate is answered by a person still asks a person to re-check any of them that only an automated reviewer (or the research step) verified. Such claims are also added to any evidence request a person answers, next to the new claims, and a request an automated reviewer decided is never reused for a person gate. Otherwise the cycle goes on to the brief, and the timeline names who checked the claims, for example "The research claims were already checked by owner." When the research run proposed no claims, the cycle is held at the gate with why (listed below); nothing is asked and no brief is written. When none of the claims it proposed can be found in the goal's program, the cycle is held at the gate with "The claims the research found are missing."; when only some are missing, with "Some claims the research found are missing." Nothing is asked in either case, since the brief step could not write a brief from those claims.

Research uses only the sources that are about the goal's topic. It has at most 20 judged in one run, those with the most main words of the topic first; the rest are not looked at. Resuming looks at the same ones while the feed is unchanged; to have others looked at, use a narrower feed or a search URL. A source from outside without readable text cannot be checked, so it is never used. The offline fixture source gives findings without text, which pass unchecked. The timeline says how many sources were found and why any were not used, from the run's output (`research_relevance`):

| What happened | Timeline line | With one source found |
| --- | --- | --- |
| All were used | "Research finished. All 5 sources it found were about the topic." | "Research finished. The one source it found was about the topic." |
| Some were used | "Research finished. It used 5 of the 60 sources it found: 13 were about something else, 2 could not be checked and 40 were not looked at." | |
| None was about the topic | "Research found 11 sources but could use none of them: 8 were about something else and 3 could not be checked." | "Research found one source but could not use it: it was about something else." |
| The check could not tell | "Research found 3 sources but could not tell whether any was about the topic, so it used none of them." When some were not looked at, it adds "40 were not looked at." | "Research found one source but could not tell whether it was about the topic, so it was not used." |
| No program is set to check them (`RELEVANCE_JUDGE_COMMAND`) | "Research found 12 sources, but no program is set to check that they are about the topic, so it used none of them." | "Research found one source, but no program is set to check that it is about the topic, so it was not used." |
| The check failed (the worker's log says how) | "Research found 12 sources, but the check that they are about the topic failed, so it used none of them." | "Research found one source, but the check that it is about the topic failed, so it was not used." |
| No source had text | "Research found 3 sources, but none had text to check, so it used none of them." | "Research found one source, but it had no text to check, so it was not used." |

A reason with no sources is left out of the line. When the check failed, research is [tried again by itself](#when-a-step-cannot-go-on); a missing program is told once and looked for; in the other three cases there is nothing to work with, and the cycle ends as `ended_empty`. The event's detail has the refusal code: `research_none_about_topic` when none was about the topic, `research_relevance_not_checked` for the other four. When the run was refused with one of these codes but its record is missing or cannot be read, the line is "Research could not use any of its sources, and the record of why could not be read."

The event's detail has the whole record: the outcome, the counts (`found`, `about`, `not_about`, `unchecked`, `not_considered`), what the topic was taken to mean (`topic_meaning`), what judged the sources (`judge_id`) and up to 20 of the sources left out (`left_out`: title, address, verdict and what each is about). `content base cycle show` prints it under that timeline line, without control characters. Titles and subjects are outside text, so they never appear in the line itself. A goal that ends after research, and a run refused later or with nothing worth making, keeps its own line and has the same detail. A run without this record (the offline source, or a run from before sources were checked) says "Research finished." or is refused as described below.

### Claims from articles that were read

When a program is set to judge claims (`CLAIM_JUDGE_COMMAND`, [the claim check](#run-it-without-docker)), research that judged its sources takes its claims from the articles themselves:

1. **Read.** It reads at most 8 of the articles about the topic, the most recent first, if `RESEARCH_READ_ARTICLES` is on. A page that asks programs not to read it, needs a login or a payment, or does not hold the whole article is not read, and supports nothing. With reading off, only a feed's own text of 400 characters or more counts.
2. **Pick.** The judge points at up to 3 sentences of an article. A claim is one of those sentences, word for word: code looks for it in the stored text again, and drops it when it is not there. A headline is never a claim.
3. **Count sources.** Articles that copy each other, come from one publisher or go back to the same agency, outlet or release count as one source.
4. **Compare.** For up to 12 claims, the judge is shown the closest passages of the other sources (at most 8) and says whether each supports the claim, contradicts it or does neither. Articles that count as the claim's own source are shown too, also copies, whose one sentence may have been turned round: they can contradict the claim, never support it. The closest passage of every article is asked about first. Then the judge is asked whether the claim says that somebody did wrong.

Each claim gets a label:

| Label | Meaning | A person reads, for example |
| --- | --- | --- |
| `confirmed` | Two or more sources that did not copy each other report it, and none that was compared contradicts it | "Two sources that do not copy each other say this. These words are from The Verge, 21 December." |
| `one_source` | Only its own source reports it, as far as the judge could tell | "One source says this: The Verge, 21 December." When nobody could compare it, also "It could not be compared with the others." |
| `disputed` | A source contradicts it, however many support it | A person can read it in the request, and nobody can keep it |
| `not_checked` | No program is set to compare claims, so it is the feed's own excerpt, as before | "This was not compared with other sources. It is from theverge.com." |

**What `confirmed` does not mean: that the claim is true.** It means that two sources which did not copy each other report it, as judged by a small model with lists of words beside it. The last two sets of made-up pairs it was measured on had 40 each:

| | First set | Second set |
| --- | --- | --- |
| 24 passages that only tell of a plan, a fear, a charge or hearsay, and so do not support the claim | 3 wrongly called support | 6 wrongly called support |
| 16 passages that honestly support the claim | support seen in all 16 | support seen in 8, "neither" said of 8 |

It called no honest support a contradiction in either. Two faults found with the second set were repaired afterwards; it has not been measured since. A missing `disputed` proves nothing either, since it misses many contradictions.

**When it was said.** What only one source says is always said with the month and year of its article, however new that is and whatever its words, since no list knows every word that goes out of date ("Acme sells to 300 farms"). They stand in `said_when`, in the language of the goal that writes the brief: "March 2025", or in figures ("3/2025") in a language other than English, German, French, Spanish, Italian and Portuguese.

A `confirmed` claim is said without a source. It has a month only when its article is more than 12 months old, or when it holds a word that can go out of date, such as "this year", "will", "newest", "still" or "no longer". A word that is not on the list is not noticed; that is a known limit. In other languages than the six it always has its month.

Some sentences are not taken as a claim at all, in the six languages:

- Words that count in days ("today", "on Monday", "three days ago", "over Christmas") or in weeks ("this week"), however new the article is: a video is watched for longer than that. A weekday beside its full date is fine.
- A time that is counted from the article's own ("this year", "recently", "by the end of the year", "in the third quarter", "in two years"), or a month without its year ("in October"), when the article is from another calendar year or its date is not known.

**The date of an article** is the earlier of the one its page gives and the one the feed gives, since many sites renew a date when they touch a page. A date in the future or before 1995 counts as none. When the two are more than a year apart, one of them is false and nobody knows which, so the article has no date. A year that is a part of its address by itself ("/2019/05/") is never the date, but can show such a gap too. A claim is only `confirmed` when a source that supports it has a date at most a year away from its own. Without any date a claim is never `confirmed`, and `said_when` is empty. A person reads "The date of this article is not known." and may keep it. An automated goal leaves it out: "Left out 2 claims, because the date of their article is not known." If a later cycle meets the same words in an article without a date, the dated source stays the one that is named. A feed that gives only the day of its last change is believed when the page has no date.

**A sentence that leans on the one before** ("Spectrum is addressing this problem", "these systems") is not taken when nothing in it says which one is meant. "The robots serve as ..." has no such word. Only the judge can turn it away, and it does not always do so: of 8 claims of a live run, one was such a sentence.

**Press releases and paid pieces.** An article that says itself that it is a press release is said as one: `said_by` is then "a press release on finance.yahoo.com", and `is_release` in the stored proof is true. It says so by the mark of a wire (GLOBE NEWSWIRE, PR Newswire, Business Wire, EIN Presswire), by the line "Press release" over it, by "SOURCE Acme Corp" at its end, or by its address. "SOURCE" with the name of a news or picture agency is no such mark. A label counts in the article's own header, and not in the page's header or footer, in a `nav` or in a list of links. A menu built of plain `div`s is not recognised as one, so a label in it can make an ordinary article look like a release or a paid piece. It never confirms a claim, and its own claims are never `confirmed`, but it can contradict one. An article that is mostly the same words counts as the same release. An article that says it is sponsored or paid for is not used at all: "One is paid promotion." Promotion that does not say so is not noticed.

**A claim that may say someone did something wrong** is never `confirmed`, whatever the judge says of the other sources, because a charge is too easily taken for the deed. The claim check is asked about each claim whether it says so. "Unsure" counts as yes, and so does no answer, so this also catches harmless claims. A claim also counts as one when the address that would be said with it names a wrong, as voltway-steals.com does; "voltwaysteals.com", in one word, is not noticed. Such a claim stays `one_source`, always names who says it, and tells a person: "It may say that someone did something wrong, so check it before you keep it." Only a person may keep it. Where the gate is automated it is left out before the request is made, also when the automated reviewer had kept it in an earlier cycle; one that a person kept stays kept: "Left out 2 claims that may say someone did something wrong; only a person may keep those." When nothing else is left, the cycle is held with that sentence and "No other claim was left to use." To decide about them yourself, set the goal's mode to `approval` (`content base goal mode GOAL_ID approval`), or keep its mode and put a person on this gate alone (`POST /goals/{id}/mode` with `{"mode": "draft", "overrides": {"evidence": "person"}}`), and let it go on.

How well the Mac's own check does this, on a set of made-up and collected sentences that somebody else wrote, before its last fixes:

| | |
| --- | --- |
| 40 accusations | 1 missed |
| 60 ordinary sentences | 6 wrongly flagged. Without those that are close to the sentences its wording was tuned on, 5 of 36 (14%), which is too few to be a measurement |
| 52 texts written to deceive it, each around an accusation | 3 still do, all inside one sentence |
| Ordinary sentences in German, French and Italian | 13 to 22% wrongly flagged |

So it is a help and no guarantee: read what a claim says of somebody before you publish it.

**A claim that was not fully compared** is never `confirmed` either. It is one to which another article says something close (at least half of the claim's main words) that got no verdict: the time ran out, there were more than 8 passages, or the judge failed or could not tell. It stays `one_source`. A person reads "Another article says something close to this, and they could not be compared.", with the article's publisher, and may keep it. Where the gate is automated it is left out: "Left out 2 claims, because another article says something close and could not be compared with them." On a busy Mac this can leave a cycle with nothing to use; it is then held for you, since a person may still keep them. One that a person kept stays kept.

The mark stays until each of those articles has got a verdict on the claim, in whatever cycle. Which ones they are stands in the request under `not_compared_with`, each with its `publisher` and `address`, in the sentence a person reads ("Another article, from Herald, says something close to this, and they could not be compared."), and in the detail of the timeline's line about claims left out. A later cycle reads them again:

- If a source of its own offers such an article, it is read before newer ones, for up to 4 of the 8 places.
- If none does, and the claim is met again, it is read by its address, with the same checks as any page. Up to 4 are read like that, on top of the 8. No new claim is taken from them.

Its verdict then clears the claim or disputes it. If the article can never be read again, or no longer says anything close to the claim, the mark stays, since nobody knows what was missed. That is the safe side, and a person may still keep the claim. A passage of more than 1,200 characters is never judged, so its claim is always marked.

Two cycles of one program can meet the same claim at the same moment. What each could not compare, and each source that one of them found to contradict the claim, stays when the other stores its result. Only a verdict on that very article takes it off the list. A dispute is never lifted.

A claim that the automated reviewer kept is looked at again when the brief is written: if another cycle has marked it since, or found no date for it, it is left out of the brief, unless a person kept it.

A claim is known by its words alone, so the same fact in other words is another claim. Neither the mark nor a dispute of the first one applies to it, unless the article that contradicts it is read in that cycle too.

Two things can still be missed without a mark: a contradiction in other words, with less than half of the claim's main words, that got no verdict; and a denial that is only the second closest passage of a copy or of another page of the same site.

**Disputed claims** are never used. A person sees them in the request in a list of their own, `disputed`: the claim's `text`, `said_by`, `published` and `address`, and under `contradicted_by` each source that says the opposite, with its `publisher`, `address` and `words`. The same list is in the detail of the gate's timeline line, also when the cycle is held because every claim is disputed. The list is only there to be read. That a person cannot keep such a claim, even when the judge was wrong, is a limit today: a decision has no way to name one. A dispute stays: a later run that does not come across the source that contradicts the claim does not lift it.

**Without a claim judge** nothing is read, and an automated goal asks a person about its claims, whatever its mode.

An evidence request carries for each such claim, besides `claim_id`, `text`, `supporting` and `contradicting`: `label`, `quote` (the exact words in the article), `said_by` (the publisher: the name its page gives, if that name is the whole registered name of the site, with or without "the" and the ending, with nothing but "www." before it, has at most 40 characters and names no wrong; otherwise the address without "www.", as for names with letters that an address cannot hold, such as 朝日新聞 or Libération. Letters that only look like plain ones are shown as "xn--...". An address that imitates another in plain letters is not noticed: re-uters.com, thereuters.com or reuters.xyz can still be called "Reuters", so look at the address before you trust a name), `published`, `address`, and `sources_say` (the sentence above). `supporting` and `contradicting` count independent sources of the latest run that proposed the claim. The brief lists its claims under `supported_claims` with `id`, `text`, `said_by`, `said_when`, `label` and `address`. There `said_by` is empty when the claim is `confirmed`; anything else must be said with its source ("According to ..."). Where `said_when` is not empty, it must be said too: "According to CIO in March 2025: ...", or "In March 2025: ..." for a confirmed claim.

After research, the timeline says what was read and found, from the run's output (`research_reading`):

| What happened | Timeline line |
| --- | --- |
| All were read | "Read all 7 articles about the topic." |
| Some were not | "Read 5 of the 7 articles about the topic. Two did not allow it." Other reasons: "one is only for subscribers", "one gave only its headline", "one could not be read" |
| There were more than 8 | "4 more were not looked at." |
| Something close to a claim got no verdict | "For one of them another article says something close that could not be compared." |
| Some are one source | "The 5 count as 3 sources, because some copy another or go back to the same report." |
| The judge failed on an article, or its time was up | "One could not be searched for claims." |
| Claims were found | "Found 5 claims in them: 1 that independent sources confirm and 4 from one source only." |
| A person had turned one down before | "One was left out, because a person turned it down before." |
| Reading is off | "Reading articles is turned off, so only the feeds' own texts were used. 1 of the 7 was long enough." |
| No claim judge is set | "No program is set to compare claims with other sources, so a person has to check them." |

The first line's detail has the whole record: every article with its title, publisher, address, state and reason, and all the counts. When the articles gave no claims, the cycle ends at the gate as `ended_empty`, with why (only when the search for claims failed it is held for you): "None of the 7 articles about the topic could be read, so there were no claims to check.", "The articles were read, but the search for claims in them failed, so there were no claims to check.", "No sentence in the articles that were read states a fact about the topic by itself, so there were no claims to check." or "The only claims research found were turned down before, so there is nothing new to check."

A video of 30 seconds compares up to 6 claims, a longer one 1 more for every 10 seconds, and no run more than 12. The rest are left out and counted: "3 more were not looked at, because a video of this length needs no more."

**A headline is never said as a fact.** For research on judged sources the brief, the package and so the script are about the goal's own topic (its niche), never a source's headline. There is one exception: without a claim judge, an ordinary goal's only claim quotes the headline ("External evidence may support the selected topic ..."). A person has to keep it, and once kept it is in the brief and the script. Claims that were not kept stand in the brief for a person to read (`prohibited_claims`, `claim_review_queue`), and are not given to what writes the script. Neither are source addresses, which often hold a headline.

**Research from before claims were compared** goes to a person whatever the goal's mode: "This research did not compare its claims with other sources, so a person has to check them." The offline source is not affected.

Reading and comparing take a few minutes on this Mac, and end after 6. A step that fails or whose worker dies is tried up to 3 times, so it can take longer; the cycle is held 15 minutes after its research started, whatever try it is at. What there was no time for is said and never counts as support.

### Research without claims

In other cases, why research proposed no claims follows the research plan status a video run records in its output (`research_plan_status`):

- `topic_only`: "The research source cannot search for a video's topic, so there was no text to draft claims from." The offline fixture source gives this.
- `no_findings`: "Research found nothing for this topic, so there were no claims to check." On Temporal, research that found nothing is refused with `video_research_no_findings`, so the cycle ends at the research step with this sentence instead, and the code is in the event's detail.
- `findings_unreviewed`: "Research found sources, but the one chosen for the video had no short excerpt to draft claims from." Claims are drafted only from the source chosen for the video.
- No status (a run without a video intent, or one recorded before runs carried the status), or one the base does not know: "Research produced no new claims to check."

A cycle whose research ran before the update that records each run's claim ids is held at the evidence gate with "Its research ran before an update; end it and start a new one." Nothing is asked: the gate cannot tell which claims are this cycle's.

A cycle researches once. With no claims, or with every claim turned down or contradicted, it ends as `ended_empty`: nothing was refused and nothing failed, there was only nothing to work with. A new cycle may find something.

### Turning down single claims

A person answering an evidence request may add `rejected_claim_ids`. Each id must be a claim in that request, and only evidence requests take them; otherwise the decision is refused with 422.

- `approve` with ids: those claims are turned down, the rest approved. Turning every claim down this way is refused ("Approve at least one claim, or reject the request.").
- `reject` with ids: those claims are turned down. Nothing was said of the others, so they stay as they are: what was kept before stays kept, also for the videos of other goals, and what was unchecked stays unchecked. The cycle ends `rejected`. A later cycle that finds the others again asks about them as its goal's mode says.
- `reject` without ids: the cycle ends `rejected` and nothing is marked ("Nothing was marked; these claims are asked again only if later research finds them again.").

A turned-down claim is final. No video goes out that says it, also one that was finished or allowed before ([what may still be said](#what-may-still-be-said)). Nobody is asked about it again, and no rule, AI reviewer or later research run can verify it. Research on judged sources knows it by its words alone: in every later cycle of the program, whatever article they come from and whatever the capitals, spaces and quotation marks, they are not proposed again. Only a person's rejection marks claims. Claims are marked when the person decides, not when the cycle next moves, so ending or stopping the cycle first, or a cycle parked and resumed in between, loses nothing. When another cycle of the program is asking about the same claim, that request is withdrawn and asked again without it, so nobody answers the same claim twice. The timeline names the claims kept and turned down by their text. When none of the claims this cycle's research found is unchecked or verified, nothing is asked and the cycle is held at the evidence gate: "Every claim the research found was turned down." when all were turned down, "Every claim the research found was contradicted by its sources." when research found all of them contradicted, and "Every claim the research found was turned down or contradicted by its sources." for a mix. A contradicted claim is never asked about or verified either.

## The brief step

A cycle has one research run; the brief step fetches nothing again. It writes the brief from the claims that run proposed, each with its status as it is now: verified claims are required, and rejected, contradicted or unchecked claims never are. It runs in place, so there is no brief run to wait for or stop, and running it again (after a lost save or a resume) gives the same brief while the claims' statuses are unchanged.

- When the verified claims are the same as when research wrote its own brief, `brief_id` equals `research_brief_id`.
- Only the required claims are guaranteed current. A reused brief keeps the rest as first written, including its prohibited claims and claim review queue: a recorded brief is never rewritten, since creative work may already have used it.
- A claim turned down while the brief is being recorded is not required: after recording, the brief's required claims are read again, and if one is no longer verified the brief is written once more from the statuses as they are then.
- With no verified claim, the cycle ends as `ended_empty` with "The brief has no verified claims, so nothing can be written." This is a backstop, for example for a claim turned down after the gate passed it: research that proposed no claims is held at the gate.
- A cycle that passed the evidence gate before the update that records claim ids is held here with the same sentence as at the gate: "Its research ran before an update; end it and start a new one."

## Videos

On a stack with tools that make videos (`STUDIO_TOOLS`, [below](#tools-that-make-videos)), a goal with a `video_intent` ends in a real video. Without such tools everything is as described above, and `GET /tools` is empty. A cycle that had passed its brief step before the tools were set up goes on without them.

**Planned.** The brief step writes the brief and then starts a run that writes and prices the video: "The video is planned: 4 shots in 30 seconds. It costs nothing." `production_id` and `plan_job_id` are in the cycle's outputs. A goal that may spend gets its cycle's budget before this, so the plan is held against it.

**Allowed.** The create request shows what is about to be made, and exactly that is made: `lines` (words, speaker, tool), `shots` (`what`, `seconds`, `tool`), `music`, `price_micros` (one take of everything), `most_micros` (the most that all of it can cost, with every further try and every tool that `may_step_in`), `notes`, and the checked claims that are `not_told`. `how` says in sentences what else decides the result: shape, look, pace, voices, people and music for the whole video, and camera, people, join and note for each shot. A yes allows `most_micros` and no more. A plan whose one take of everything is above what is left is refused with both amounts.

**Only a person can allow what costs money,** in every mode. When `most_micros` is above zero the create gate waits for one, and says so: "Waiting for a person to allow the video to be made, because it costs money: at most $0.60." It is looked at once more before the run that pays is started; without a person's yes on record the cycle is held, and resuming it asks. The owner can [allow it ahead of time](#allowing-ahead-of-time). The same holds for a goal without a video whose creative step has money: its cost is only known when it is done, so its whole limit is what is asked about. An earlier yes counts again, for example when a held cycle is resumed, only while nothing came in between: no later request, however it ended, no change of the goal's settings or of what is allowed ahead, and no stop. A plan that costs nothing goes on as the mode says, so an unattended goal with free tools never waits here.

**Made.** The creative step makes it from that plan and that revision. `video_sha256` is the finished file, and it is only there when every required check passed. With a spending limit of zero only free tools are used, and a video is really made.

**What a shot shows.** Real footage first. The eye describes each film once, scene by scene, and keeps these notes; a shot picks the scenes that fit from the notes of all films, and only those are looked at closely. After a minute and a half, or when nothing fits, and at the latest four and a half minutes after the first shot was begun, a goal that allows it (`allow_still_fallback`) gets a free picture that moves gently, and else a graphic with the words that are said, marked as one. Neither ever counts as footage. Where the title of a film or picture names what is said over the shot ("Europa Clipper"), its source's word counts for what it shows, since no eye can know that; harm, lettering, blame and whether it is drawn are judged as ever, and a shot that you or the goal described still has to show just that. The final check compares the finished file with the clips that were looked at, so nothing is judged twice.

**A first look.** As soon as the voice has spoken, `preview_sha256` in `GET /videos/{id}` is a small video with everything that is there by then, and graphics for the rest. It is marked "Preview, not checked yet", is never posted, and nobody is asked to say yes to it.

**Published.** The publish request names the file by its `video_sha256`, so a yes covers exactly that file. Its `notes` say what nobody could check, such as whether a logo of somebody else is in it. A goal with `places` posts it there ([below](#posting)). A goal with the older `publish` account ends after the yes with "Posting is not connected yet; the video is saved."

**When it cannot go on,** the cycle is held with the reason and what to do: "Change the video, or let it go on to try again." Resuming keeps everything that was made. When a person answers the create or the publish gate, a clip in which harm can neither be seen nor ruled out is offered to them (`may_be_taken`); where nobody answers one, such a clip is left out.

**How long it may take.** The 15 minutes above do not count for videos. A run may take 2 hours, and it says every few seconds what it is doing; the status shows that sentence, such as "Making shot 2 of 4: looking at clip 3." When it has said nothing for 10 minutes it is asked to stop, and the cycle is held: "Nothing has moved on this video for 10 minutes, so it was asked to stop. Look whether the worker is running and has the video tools, then let it go on." Time in which the computer slept does not count.

**Stopping** works as for every other run, while planning too. The run pays for nothing from the moment it is asked. What a service cannot stop any more is watched to its end, so that its cost is known.

### Changing a video

`POST /videos/{id}/changes` (owner) takes `{"expected_revision": 3, "changes": [...]}`: all of them are made, or none. The kinds are `set_line`, `set_shot`, `set_scene` ([scenes in space](studio-tools.md#scenes-in-space)), `redo_shot`, `choose_take`, `lock_shot`, `move_shot`, `set_look`, `set_voice`, `set_character`, `set_music`, `settle_unknown`, `confirm_characters`, `confirm_words` and `accept_video` ([production.py](../../src/salience/studio/production.py)). `set_look` takes `look`, `aspect`, `pace`, `captions` and `titles`; the last two make nothing again but the finished file. `set_shot` takes `join`, how a shot follows the one before: `cut`, `crossfade`, `dip` (through black), `slide` (the new shot pushes the old one out to the left), `wipe` (a soft edge goes over the picture) or `zoom` (into the old shot while the new one appears). All but `cut` take about half a second, and none makes a clip again. Where the clips have no spare pictures for it, the shot follows with a plain cut and the video's notes say so. A video from before there were `captions` keeps its captions and its headline as they were. A video that was changed since `expected_revision` is a 409.

It can be done while the cycle waits at the create or publish gate, when it is held, and after it ended by itself (`ended_at_ceiling` or `completed`). It cannot while a run works on the video, while its goal is stopped, or after the cycle was stopped or turned down. Only `settle_unknown`, what became of a paid request whose answer was lost, can also be told then; in a cycle that is over it changes nothing else. The cycle then goes back to the brief step, and an open request is withdrawn. Only what the change made out of date is made again. Every file and take that was there stays.

- A new plan is asked about whenever anything that decides the result has changed, also a shot that is simply made again. What changes nothing in the video does not ask again: confirming words or people, locking a shot, choosing a take, or telling what a lost request cost. That holds while the plan names no new tool and costs no more in all than a person allowed. After a video was finished, anything that costs money asks again.
- A no always wins. A change to a video that was just turned down is refused, and no yes from before a no is used again.
- The change is noted in the cycle before it is made. When the program ends in between, the next step finishes it, and sending the same change again is answered as done.
- Another file is another question at the publish gate.
- The money of a cycle that had ended is opened again, as far as the goal's budget still allows.

## Posting

A goal says where its videos go with `places`, a list of:

| Field | Meaning |
| --- | --- |
| `place_id` | `own-page`, or one of [thirteen networks](self-hosting.md#places-to-post), as far as the installation has them (`POSTING_PLACES`) |
| `who_can_see` | `only_me`, `with_link` or `everyone`. Left out it is only you, and everyone on your own page as long as nobody outside this computer can reach it |
| `at`, `time_zone` | a time of day such as `18:00` in a zone such as `Europe/Berlin`: the next one after the yes. Left out it is at once |

Each place is named once. A goal has either `places` or `publish`, not both, and with places it needs a `video_intent`. A goal with `text` (`{"posts": 1, "characters": 500}`) makes [a text from checked facts](full-loop.md#a-text-from-checked-facts) instead of a video: it has a `video_intent` too, which says what it is for, and neither `video`, `publish` nor a spending limit. Words of your own are ordered with `POST /words` ([how](full-loop.md#a-text-or-a-thread-of-your-own)). A version of this program from before there were texts cannot read such goals.

**Only a person lets a post leave this computer,** in every mode, now or [ahead of time](#allowing-ahead-of-time). When one of a goal's places is outside, the publish gate waits for a person and says why: "Waiting for a person to allow posting to YouTube, because that goes outside this computer." One request covers all of the goal's places, so its own page waits with the others. It is looked at once more before anything is planned, and by the database in the very step that begins each send: there the goal's mode as it is then, and the yes, have to cover that post. A goal that posts only to your own page goes on unattended. The rule is in one place, [going_out.py](../../src/salience/base/going_out.py).

**Before the video is planned** the cycle is held when a place is not set up, when sandbox mode does not allow it, or when the place can never take such a video (its length, shape or who can see it).

**What is asked.** The publish request lists each post as it will read: `account`, `title`, `text` with sources, credits and the label that AI made it, `who_can_see` and `send_at`. Where the place takes one, a picture of its own goes with the post (`has_picture`), and the request says so: a clear moment of the first shot, while the headline shows, found by measuring the finished file. It is shown before the video plays. `to_see_the_picture` is the command that saves the video with the picture beside it. When none could be made, or it is lost, the post goes without one, and the request says so. The title is the video's headline. The text names the source of what is said, one line for each article. When that is too long for a place, the last sources are left out, never the credits. Before it is opened, each place is asked whether it can be used and would take the post. If not, the cycle is held with the reasons, and nobody is asked: "Paper no longer accepts the connection. Connect it again. Nothing was posted. Let it go on to check again."

**A yes covers exactly that.** A yes that was given before an update stays good for what was shown then. When the title, the words, the picture, an account, a place or a time would be another one, nothing is sent and it is asked again. The same happens when the goal's mode was made stricter while a post waits for its time.

<a id="what-may-still-be-said"></a>**A claim that falls keeps the video back.** Whether a claim may still be said is one rule, [`why_not_said`](../../src/salience/intelligence/claims.py). It is asked for the brief, before the lines are spoken, when the finished video is checked, at the publish gate, before the posts are planned, in the database step that begins each send, and once more right before a post is made. No yes and no permission stands above it. The cycle is held with the line, the claim and who turned it down. An open publish request is withdrawn, so nobody answers without knowing.

- Turned down by a person: change the line (`content base video change`).
- Contradicted by a source since, or not compared as it has to be by now: change the line, or answer for the words (`content base video confirm-words`) where a person decides in this goal. A line that says itself that sources disagree may go out.
- A post that is live already stays. The owner is told once, with the command that takes it down.

**What is there already** is not asked about or checked again. The request names it under `already_there`, and so do a hold, a no and the end of the cycle.

**Sending** goes on beside the base's own steps, so a slow upload holds up nothing, and the 15 minutes above do not count. The status says what is waited for: "Waiting to post to Mastodon at 18:00 on 24 December (Europe/Berlin)." The cycle ends when every post has its final state:

| What happened | The cycle |
| --- | --- |
| At least one is there | `completed`: "On your own page. Mastodon refused it: ..." |
| Every place refused it | `held` with the reasons. Resuming tries again |
| Nobody can tell whether it is there | `held` with one question. It goes on after your answer, or when the place can tell after all |
| Its time passed more than 2 hours ago, as when the computer was off | `held`. It is not sent late by itself; resuming gives it the next time |

A post is sent once. After a lost answer the place is asked before anything is sent again, and what cannot be told for sure is asked of you.

**A stop** cancels what was not sent and takes nothing down. It also reaches an upload that has begun: right before the call that makes the post, the place asks whether it may still be made, and after a no it makes none and gives the upload up where the service allows that. Until then the status says that the send still goes on. `GET /status` and stop-all list under `posts` what is on its way, there or not known, each with its `address` and `what_to_do`, the command for it. While one is on its way or not known, `all_quiet` is false.

**Taking down** is a command of its own. The post is `removed` only when the place no longer has it.

A video that is posted cannot be changed. Take it down first, or start a new cycle.

### Learning from the results

Each post's numbers are read when it is 1, 6, 24 and 72 hours, 7 and 28 days old. A failed reading is tried again and never shown as zero. The age counts from when the post went live. When it was found late, as after the computer slept, the place is asked since when it is there. Its answer counts only when our own record allows it. If the age is not known closely enough, the numbers for that age are left out, and `numbers_note` of the post says so.

The writer has to be one that can be asked for an opening. **The Mac's own tells claims in their own words and takes no such wish, so with it only the pace is tried,** and an opening that the goal fixes is not asked of it; the timeline says so.

A goal with places tries two things, one at a time: how a video opens (`question`, `fact` or straight into the `scene`), and then its pace. `video.opening` or `video.pace` in the goal fixes them. A goal that fixes the opening tries nothing; one that fixes the pace tries only openings. The choice and its reason are in the timeline before the video is planned.

A [channel](full-loop.md#a-channel-that-runs-itself) also tries forms and times of day, for its texts too.

The first of the goal's places that gives a fair number decides, by its value at 72 hours against the goal's last 10 posts there. Posts that only you can see do not count, and neither does a video that did not turn out as chosen: "This video was meant to be one that opens with a question, and it does not. It does not count for what is learned from the results."

`GET /goals/{id}/learned` says what the results show. That takes long: the first comparison needs 10 results of each opening, about 5 weeks at one video a day, and until then the answer is that there are not enough yet.

## What no mode can switch off

- Nothing is paid and no post leaves this computer without a person's yes, given now or [ahead of time](#allowing-ahead-of-time) ([posting](#posting)).
- An automatic try repeats nothing that was paid, posted or finished, and asks no question that was answered.

- Stopping a goal or ending a cycle cancels open requests, starts no further stage, and asks a running research, creative or publication run to stop. A creative or publication run checks for that between its own stages, so a provider call already under way finishes its current stage first; unused reservations are then released. The timeline says "The creative step was asked to stop." and never claims the run stopped. `GET /status` lists it until it has.
- If the request to stop cannot be sent, the cycle still stops, the error is logged, and the timeline says "The creative step could not be asked to stop; it may still be running." (or "The research step ...", "The publishing step ..."). `GET /status` lists it the same way until the run reads as ended. Stopping again (ending the cycle, stopping its goal or stop-all) asks again, and the timeline gets a line for each try. A request that went out is not repeated in the first 10 minutes, so pressing more often adds nothing.
- A run can be lost, for example when Temporal's data was set back. Stopping again after 10 minutes looks for it. Only when the Temporal that our worker is connected to says that there is no such run, and the run is older than a minute, does it count as ended, and the timeline says "The run of the research step was lost: the program that runs the steps does not know it any more, so it has stopped." Any other answer, such as an unknown namespace, another address or no worker there, means that nobody knows, and the run stays listed. So does a research or older creative run that was ended by force in Temporal. A run of the older publication step is never ended this way, since its post may be out.
- Stopping a goal takes back everything that was [allowed ahead of time](#allowing-ahead-of-time) for it, in the same step, and the answer says so in `permissions_ended`. Starting it again does not bring it back.
- Stopping a goal ends every unfinished cycle of it, held ones included, and closes their budgets at once.
- A research run asked to stop gives up what it is reading: the program that checks the sources, or searches the articles for claims, is ended, usually within a few seconds, nothing it was given is stored, and the run ends as `cancelled`. In between, the research stage in progress finishes, which takes moments, and no other starts, so evidence or a claim it was recording stays. A worker that is killed outright cannot end that program. The run still ends as `cancelled`, about 10 seconds later or once a worker is back, and the status goes quiet, but the program goes on until it ends by itself; its answer is not used. What the checking program costs, if anything, is in no budget.
- Stopping relies on one API process running the background runner. Steps on a cycle are serialised by a lock inside that process, so a stop waits for a step already under way; a runner in a second process could start a step the stop never waits for.
- Creative work never starts from a brief without a verified claim.
- A spending limit of zero means dry runs only. A real run needs a budget, and spends only from its cycle's own budget (see below).
- A request to a person expires (default 24 hours). Expiry holds the cycle; it never approves. The person is told when asked, once more at half the time, and when it ran out.
- A decision is tied to the exact thing that was shown. If it changed, the decision is refused.
- Every step writes one plain-language line to the cycle's timeline.

## Spending: one budget per cycle

A goal with `max_cycle_spend_micros` above zero needs a `creative_budget_id`; that budget is the goal's total allowance. When a cycle reaches the create gate, the base opens a budget for that cycle alone, with the per-cycle ceiling or what the goal's budget has left as its limit, whichever is smaller. The creative run reserves only against it, so the ledger enforces the ceiling, retries and variants included. The create request shows that budget (`cycle_budget_id`, `cycle_limit_micros`), so whoever approves sees the exact ceiling. Two cycles cannot both take the last of a goal's budget.

- Nothing left because it was spent: the cycle is held with "The goal's budget is used up."
- Nothing left because other unfinished cycles (running, waiting or held) still hold their budgets: the cycle is held with "The goal's budget is set aside for others that draw on it and are not finished; see `content base status` and end one to free it." (Cycles draw on the goal budget they name, so one-off runs that share a budget set it aside for each other.) Ending one closes its budget; resume the held cycle afterwards.
- A missing or closed goal budget holds it with "This goal's budget is missing or closed."
- When a cycle finishes, in any final state, its budget closes and its unspent limit returns to the goal. Only a change of its video opens it again, with what it spent and what the goal's budget has left, and never more than the per-cycle ceiling.
- A spending cycle that passed the create gate before cycle budgets existed has none, so its creative step is held with "The creative step could not start: this has no spending allowance." End such cycles and start new ones.
- After the creative step the timeline records the ledger's spend, for example "Spent $0.42 of $1.00."
- A provider that settles above its reservation goes to the ledger's existing overage approval path. While runs stay fixture-only this is a known limit.

## When a step cannot go on

Every hold has a cause (`hold_cause` in the cycle), and the cause decides what happens next:

| Cause | Examples | What happens |
| --- | --- | --- |
| `passing` | a feed is down or busy, research took too long, a place is busy, the database or Temporal was away | tried again by itself after 1, 10 and 60 minutes, or later when a service asked for that (6 hours at most). The timeline says "Trying again at 14:20 (2 of 3)." and `retry_at` has the time. Nobody is asked. After the third try it becomes `needs_owner` |
| `needs_setup` | a feed that refuses, no program for the topic check, no studio tools, a place that is not connected | told once. Every 5 minutes that part is asked whether it works now, and then it goes on by itself. Where this program cannot ask, the step is tried after an hour. After three tries in vain it becomes `needs_owner` |
| `needs_owner` | an unknown charge or post, a request that ran out, a failed check, everything nobody has thought about yet | asked once. `answers` has the commands |
| `nothing_to_do` | no source about the topic, every claim turned down | the cycle ends as `ended_empty` and says why |

Only research is begun anew, since it costs nothing and has asked nobody. The next run waits until the one before has ended. Everywhere else a try is only another look: the run, its key, the open request and its answer stay. So an outage never starts anything twice, and a no that came meanwhile stays a no. An answer also ends the wait. The older creative step is never tried again by itself, because each try there is a new paid run. Posting does its own trying again.

The times are kept in the database, so a restart changes nothing. The owner can always resume (up to three times per stage; automatic tries do not count) or end the cycle. `content base status` counts held cycles by cause in `held_by_cause`.

- A stage still running 15 minutes after it started (but not [a video's run](#videos)) is held with "The <step> step has not finished after 15 minutes." (research is then tried again by itself). The run is asked to stop first, and the timeline says so as it does for a stop. While that run does not stop, research waits 1, 4, 15 and then 40 minutes before it looks and asks again; after that its owner is told once what to do. A step whose earlier run is still going cannot be resumed; if it never stops, end the cycle and start a new one. If the earlier run has succeeded by then, resuming uses its result; otherwise it starts the step again under a new attempt.
- A research run that ran out of time is held with "The research step did not finish: it took too long." When its worker died or hung on the last of its three tries, the line is "The research step did not finish: its worker stopped responding."
- Research that found nothing while a feed or search failed is held with that failure, for example "The news source feeds.example answered with an error (HTTP 403)." When other feeds gave sources, research goes on with those and the worker's log names the one that failed; the timeline does not.
- An error tells a person something in its own words only when it is marked as written for one ([told.py](../../src/salience/told.py)). Every other one reads "The research step stopped with an error. It is in the log at 00:22." When something could not be reached it says that, with the host at most. The log has its kind and place, and never its words, since they can hold a key or an address.
- When the database or Temporal cannot be reached three rounds in a row, the cycle is put aside with "The database or the program that runs the steps could not be reached." and looked at again as `passing`.
- If moving a cycle forward fails with another error three times in a row, the background runner parks it as `held` ("There was an error inside this system, so this was put aside.", the kind of error in the event detail, and its kind and place in the log of the API). One failing cycle never stops the runner moving the others.
- If the goal's mode is changed so it no longer reaches the next stage or gate, the cycle ends at the ceiling with "This goal's mode no longer includes this step." before that gate or stage. A stage already running is left to finish.
- An automated request that had no answer when the process stopped is looked at again on the next step, rather than left waiting.

## Timetable

A goal with `every` (`1h` to `720h`, or `1d` to `31d`) starts its cycles by itself, with days also at a time of day (`at`, with `time_zone`). The first starts one step from now, or at the next `at`. `next_start_at` has the next time.

```bash
content base goal every GOAL_ID 1d --at 09:00 --time-zone Europe/Berlin --month-limit-micros 20000000
content base goal pause GOAL_ID      # start none for now; what has started goes on
content base goal unpause GOAL_ID
content base goal every GOAL_ID 2d                 # the rest stays as it was
content base goal every GOAL_ID 2d --no-month-limit
content base goal every GOAL_ID never
```

Only what you name changes, and `timetable` in the answer says how it reads now, with the limit that stands. Only `--no-month-limit` (`month_limit_micros: null` in the API) takes the limit away. A time of day goes when you give hours.

Days with a time of day are days of the goal's zone, so a change of the clock neither adds a start nor moves one.

- One cycle at a time: while an earlier one is not finished, a time is left out. So is one that was missed by more than an hour, as when the computer slept. Missed times are never caught up. `last_starts` says what became of each.
- `month_limit_micros` is the most that its cycles may cost in a month. When it does not cover another cycle, none starts until the next month. The owner is told once, and the timetable goes on by itself.
- Three starts in a row that were left out, or whose cycles were turned down or failed, pause the timetable and ask the owner, so nothing stands still in silence. A computer that sleeps at that time every day pauses a daily goal after three days. A cycle that found nothing new to tell does not count: you are told each time.
- A [channel](full-loop.md#a-channel-that-runs-itself) goes on while up to two earlier ones are not finished, and starts that were left out never pause it.
- A stopped goal starts nothing. Once started again, it counts from then.

`paused` is only ever said of a timetable. A cycle is `held`, and a goal is `stopped`.

## The automated reviewer

It looks only at what is on record, and plain code decides ([checks.py](../../src/salience/base/checks.py)):

| Gate | It says yes when | Otherwise |
| --- | --- | --- |
| `evidence` | each claim has its exact words, and no source that was compared contradicts it. Disputed claims, and those that only a person may keep, are taken out before | without a claim judge a person is asked |
| `create` | every part has a tool, and it can cost nothing now: all of them are free, or it is a dry run | what costs is for a person; a plan that does not fit is held |
| `publish` | every required check of this very file passed, its rights are known, and every place can take it | what goes outside is for a person, and so is a video with a clip from a film in which harm was seen, or in which it could not be ruled out, also on your own page; a failed check holds the cycle, so the finished video is kept |

A yes is recorded as decided by `checks`, and its reason names what it rests on. A no never ends a cycle; only a person's does. The offline fixture has nothing to look at: its sources have no text and its packages are stand-ins. There a stand-in says yes to everything, recorded as `ai:no-checks`.

## Allowing ahead of time

The owner can allow a step of one goal from now on, within limits:

```bash
content base allow GOAL_ID create --most-micros 600000 --times 10 --days 30
content base allow GOAL_ID publish --place youtube --times 10 --days 30
content base allow GOAL_ID reply --place youtube --times 20 --days 30     # an agent's answers to comments
content base allowed GOAL_ID
content base take-back PERMISSION_ID
```

It answers a request only when the reviewer above would say yes too, the cycle costs no more than `--most-micros` with everything its video has cost before, and for publishing every place of the request is named. When it is not used, the timeline says why: also when a person has to look, as after a video was taken as it is. It is recorded as decided by `allowed ahead by owner`. Each request counts as one use, however often it comes. 90 days are the most.

It ends when it is used up, when its time is over, when it is taken back, when a newer one is given for the same gate, when the goal's settings change, and when the goal is stopped. A stopped goal can be allowed nothing. It is asked again in the very step that begins the paid run or the send. So a post that waits for its time is not sent once the permission has ended; a person is asked instead. A paid run that has begun goes on; stop the cycle to end it. A request that waits already is not answered by a new permission. Claims cannot be allowed ahead.

## The record

Each decision, each start of something paid or public, what came of it, each permission and each stop is written as an entry that holds the hash of the entry before it, in the same step that saves it.

```bash
content base record check --workspace-id WORKSPACE_ID
content base record check --workspace-id WORKSPACE_ID --seq 41 --sha256 HASH
```

A workspace without goals is a 404, so a mistyped id never reads as a record that fits. When requests were answered and no entry is there at all, the answer is that the whole record is missing.

The first says which entry was changed, removed or added. Whoever can write to the whole database could write the chain anew, and only something noted outside shows that: the API's log names each new entry with its number and hash ("Record of workspace ...: entry 41 is ..."), and each notification carries the newest one in `detail.record`. Give such a pair to the second form.

Who ordered a goal, started it again, changed or paused its timetable, let a held cycle go on or took a post down is in it too, by name.

The record holds chosen fields and never keys. Free takes, posts that were only planned, and changes of settings are not in it.

## Panic: stop everything, and see what is still going

`POST /v1/base/stop-all` with `{"workspace_id": ..., "reason": ...}` (owner only; a blank reason or a malformed workspace id is a 422) is the one action for "something is running or spending and I want it to stop". In one pass it:

1. stops every goal in the workspace first, so new cycles are refused and no goal keeps advancing while another goal's cycle is being ended;
2. then ends every `running`, `waiting` or `held` cycle as `stopped`, cancelling open requests and asking running research, creative and publication runs to stop;
3. closes those cycles' budgets at once;
4. sends one notification: "Everything in this workspace was stopped by owner: <reason>."

Each goal is handled on its own, so one failure does not leave the rest running; failures are listed as plain sentences. A second call stops nothing more and reports zeros; it only asks again the runs that could not be asked to stop before, or were asked more than 10 minutes ago and have not ended. It also asks runs that go on although their cycle ended in another way. A workspace id with no goals (for example a program or goal id pasted by mistake) is refused with 404 "This workspace has no goals. Check the workspace id." by both this route and `/status`, so a wrong id never reads as all quiet. Each ended cycle's timeline says "The owner stopped everything in this workspace: <reason>."

The response is `{"stopped": {"goals_stopped", "cycles_stopped", "failures", "work", "permissions_ended"}, "status": ...}`. `work` says for each piece of work what became of it: `stopped`; `asked`, a run that was asked to stop less than 10 minutes ago and has not answered yet; `cannot_stop`, which goes on, could not be asked, or has not confirmed its end in that time (both with `may_cost_micros`); or `already_out`, a post that others can see, with its `address` and the command that takes it down. The `status` part is what `GET /v1/base/status?workspace_id=...` (owner or reviewer) returns:

| Field | Meaning |
| --- | --- |
| `counts` | cycles by state, for example `{"stopped": 2, "completed": 5}` |
| `working` | each cycle still doing work: `cycle_id`, `goal_niche`, `stage`, `state`, `spent_micros` (from its own budget, or null) and a `sentence` such as "Researching.", "Making the video.", "Waiting for a person to check the research claims.", "Held: <reason>.", "Making the video; asked to stop 2 minutes ago." or "Making the video; asking it to stop failed just now." ("just now" under a minute) |
| `posts`, `posts_note` | posts that are on their way, there or not known, with `address` and `what_to_do`; at most the 10 newest that are there, and the note says how many more |
| `spent_today_micros` | spend committed by the workspace's cycle budgets opened since midnight UTC |
| `waiting_on_person` | requests waiting for a person |
| `held_by_cause` | held cycles by [cause](#when-a-step-cannot-go-on); `needs_owner` is what waits for you |
| `work` | what still goes on of cycles that are over, however they ended: runs, and paid jobs that are not done or whose cost nobody knows. For stopped cycles also what they have cost, for a day |
| `undelivered`, `undelivered_says` | notifications that were tried and have not reached you, as a number and as a sentence; empty when all arrived |
| `all_quiet` | true only when every worker has confirmed: `working` is empty, no run and no paid job goes on or is unknown in any cycle, whatever its state, and no post is on its way or unknown |

A stopped cycle stays in `working` until its run reports an end, however long that takes. A held cycle whose run was asked to stop says so while the run may still be going, for example "Held: The creative step has not finished after 15 minutes; asked to stop 3 minutes ago." A run whose state cannot be read counts as still running.

Nothing restarts on its own. `POST /v1/base/goals/{id}/start` (owner) lets a stopped goal start cycles again; the cycles the stop ended stay stopped.

## People

- **Owner:** holds `CONTROL_PLANE_TOKEN`. Can do everything.
- **Agent:** works with one of these tokens and says so in the header `X-Salience-Agent: NAME`, as `content base mcp` does. It has the rights of its token and is no person: its answer to a request is only written down beside it (`advice`), and it cannot take on itself what a check could not say, allow anything ahead of time, change who is asked, invite anybody or open the page. What the owner decided it does not undo: it cannot start a stopped goal again, let a timetable go on that the owner paused, or raise or remove a goal's limit for a month. What it does is written down as `ai:NAME`, in the timeline and in [the record](#the-record).
- **Reviewer:** invited by the owner with `POST /v1/base/reviewers`. The token is shown once and stored only as a hash. A reviewer can read cycles and the workspace status, and decide requests, nothing else. They do that in every workspace of this installation.

A reviewer's yes counts for claims, for what is free, and for your own page on this computer. For what costs money, or can come to cost some, and for posts that go outside this computer it counts only when you invited them for that. Their no always counts.

```bash
content base reviewer add robin                              # shows the token once
content base reviewer add ann --may-spend --may-publish      # their yes also pays, and posts in public
content base reviewer list
content base reviewer remove robin
```

Removing somebody ends their token at once. What they have decided stays, and what a yes of theirs has started goes on; stop the goal to end that. Somebody who lost their token is removed and invited again. Who was invited before this version keeps both rights, and the list shows it. Each invitation and each removal is in [the record](#the-record).

## API

All routes are under `/v1/base` and take `Authorization: Bearer <token>`, or the cookie of [the page](page-and-agents.md#signing-in).

| Route | Who | Purpose |
| --- | --- | --- |
| `GET /home?done=12` | any | everything at a glance, in all workspaces: `needs_you`, `now`, `planned`, `done`, `trouble`, and `says` as a sentence |
| `POST /videos` | owner | [a video from a few words](page-and-agents.md#a-video-from-a-few-words): `{"about"}`, and if wished `seconds`, `ask_first`, `post_to`, `post_at`, `every`, `at`, `time_zone` |
| `POST /stop-everything` | owner | `/stop-all` for every workspace at once: `{"reason"}`. It looks again at the end, up to five times, since something can be ordered meanwhile, and `failures` tells what is left |
| `POST /session/code`, `POST /session`, `DELETE /session` | token / code / cookie | [sign in](page-and-agents.md#signing-in) on the page |
| `POST /goals` | owner | create a goal for an existing workspace and program |
| `POST /runs` | owner | one-off run: create a goal limited to one cycle and start its cycle; returns `{"goal", "cycle"}` |
| `GET /goals?workspace_id=` | any | the workspace's goals, newest first (unknown workspace: empty list) |
| `GET /goals/{id}` | any | read it |
| `GET /goals/{id}/cycles` | any | the goal's cycles, newest first, without timelines |
| `POST /goals/{id}/mode` | owner | change mode or overrides |
| `POST /goals/{id}/stop` | owner | stop the goal and all its unfinished cycles, held ones included; `failures` has a sentence for each that could not be ended |
| `POST /goals/{id}/start` | owner in person | let a stopped goal start cycles again |
| `POST /goals/{id}/cycles` | owner | start a cycle |
| `POST /goals/{id}/timetable` | owner | [start cycles by itself](#timetable): `{"every", "at", "time_zone", "month_limit_micros"}`, each only when it changes; `every: null` ends it |
| `POST /goals/{id}/timetable/pause`, `/unpause` | owner | pause the timetable, or let it go on from now |
| `POST /goals/{id}/permissions` | owner | [allow a step ahead of time](#allowing-ahead-of-time): `{"gate", "most_micros", "uses", "until", "places"}` |
| `GET /goals/{id}/permissions` | any | what was allowed ahead of time, newest first |
| `POST /permissions/{id}/take-back` | owner | end a permission now |
| `GET /record/check?workspace_id=` | any | whether [the record](#the-record) is as it was written; `&seq=&sha256=` compares it with an entry that you noted |
| `GET /cycles/{id}` | any | state, `outputs` and timeline. Here, for a video, for a request and for `/stop-everything`, `?commands=false` leaves out the sentences that name a command, for whoever has buttons |
| `POST /cycles/{id}/resume`, `/end` | owner | act on a parked cycle |
| `POST /stop-all` | owner | stop everything in a workspace |
| `GET /status?workspace_id=` | any | what is still running or spending |
| `GET /approvals?status=pending` | any | requests waiting for someone |
| `GET /approvals/{id}` | any | one request, with the `subject_sha256` a decision must echo, and `advice`, what agents said of it |
| `POST /approvals/{id}/decision` | any person | `{"action": "approve" or "reject", "reason", "subject_sha256"}`, plus `rejected_claim_ids` on an evidence request |
| `GET /tools` | any | the worker's tools, whether each works, and when each was asked (`checked_at`). A 503 when no worker has said so for 5 minutes |
| `GET /videos/{id}` | any | a video: the `facts` it rests on with their sources, its `posts`, a `preview_sha256` while it is made, words, shots, every take with its checks and price, the finished file, changes and spend |
| `GET /videos/{id}/file` | any | the newest finished file, **whether it passed its checks or not** (`file.is_ready` in the video says that); `?sha256=` gives an earlier one or the file of a take |
| `GET /videos/{id}/file?sha256=<picture_sha256>` | any | the picture that is shown before it plays, as the video's `file` and the publish request name it |
| `GET /videos/{id}/captions`, `/credits` | any | WebVTT captions, and who made what is in it, which belongs wherever the video is shown; `?sha256=` as above |
| `POST /videos/{id}/changes` | owner | [change a video](#changing-a-video); answers with the video and its cycle |
| `POST /files` | owner | keep a character's picture (PNG, JPEG or WebP, sent as the body, up to 20 MB); answers with its `sha256` for the goal's cast |
| `GET /places` | any | where this installation can post, as whom, whether each works, and its limits with the day they were read |
| `GET /goals/{id}/posts` | any | the goal's posts, newest first, with their numbers |
| `GET /goals/{id}/learned` | any | what the results have shown, and what each video tried and why |
| `GET /posts/{id}` | any | one post: its state as a sentence, its words, its address and every reading |
| `POST /posts/{id}/take-down` | owner | take it down |
| `POST /posts/{id}/look` | owner | ask the place now where it stands |
| `POST /posts/{id}/try-again` | owner | send a refused post once more |
| `POST /posts/{id}/cancel` | owner | do not send a planned post |
| `POST /posts/{id}/settle` | owner | say whether an unknown post is there: `{"there": true, "address": ...}` or `{"there": false}`, which sends it once more. `asked_about` is the post's `sent_at` as you saw it; an answer about an earlier try is a 409 |
| `POST /texts` | owner | a text from checked facts: `{"about"}`, and if wished `posts`, `characters`, `ask_first`, `places`, `every`, `at`, `time_zone` |
| `POST /words` | owner | a text or a thread, after a person's yes: `{"parts", "places"}`, and if wished `language` and `made_with_ai` |
| `GET /posts`, `POST /posts/{id}/move`, `POST /cycles/{id}/post` | any, owner in person, owner | all goals' newest posts; another time for a planned one; a finished video to one more place |
| `POST /channels`, `POST /goals/{id}/channel`, `GET /report` | owner; reading: anyone | [a channel that runs itself](full-loop.md#a-channel-that-runs-itself) |
| `/comments`, `/replies`, `/ideas`, `GET /calendar`, `GET /library` | see there | [the whole round](full-loop.md) around the videos |
| `POST /reviewers` | owner | [invite a reviewer](#people): `{"name", "may_spend", "may_publish"}`; both rights are off when left out |
| `GET /reviewers` | owner | who can review, and what their yes counts for |
| `POST /reviewers/remove` | owner | end a reviewer's token now: `{"name"}` |
| `GET /notifications` | owner | what was sent, how often it was tried, and when the next try is |

A goal spec can also carry `max_cycles` (at least 1; a one-off run sets it to 1) and `video_intent` (a `VideoIntent@v1`, passed to the research step). With an intent it can also carry `video`, how the video is wanted: `aspect`, `look`, `pace`, `opening`, `voices`, `voice_manner`, `cast`, `music`, `captions` (`words`, in which the word that is spoken is lit, or `lines`), `titles` (whether the headline comes and goes with a movement: `moving` or `still`), `tools` for each ability in the order they are tried, `item_limit_micros` and `licences`. Everything has a default; a tool that costs money is used only when `tools` names it, `item_limit_micros` allows its price and the cycle has money. Starting a cycle past `max_cycles` is refused with 422 "This goal has made all that it was to make." Lists are not paged yet.

A cycle view has `outputs`: whichever of `research_job_id`, `research_brief_id` (the brief the research run wrote), `opportunity_id`, `brief_id` (the brief written from the checked claims, once it has a verified one), `production_id` (the video), `plan_job_id`, `creative_job_id`, `video_sha256`, `ready_package_id` and `publication_job_id` the cycle has recorded. A goal's cycle list (`GET /goals/{id}/cycles`, `content base goal cycles`) shows the same fields without the timeline. Use them with the read routes and commands (`content intelligence inspect`, `content creative inspect`, and so on). Its timeline entries carry `detail`: who decided, which claims were kept or turned down, and spend lines. Timeline summaries never contain ids.

Path ids are UUIDs: a malformed or unknown one is a 404. The `workspace_id` of `/stop-all` and `/status` must be a UUID (422 otherwise), and a workspace with no goals is a 404. A goal is refused with 422 if its workspace, program or budget id is not a UUID, or its workspace or content program does not exist (or the program belongs to another workspace). The routes exist only when the app has a control token. A saved decision or new cycle is reported as saved even if moving the cycle forward then fails; the runner retries.

Set `BASE_NOTIFY_WEBHOOK_URL` (https, or http on loopback) to post notifications to a webhook as well as log them. The webhook also gets the event's detail, which for a cycle held at research includes the titles and addresses of up to 20 sources left out; they are outside text.

Whoever has the webhook's address can write to its channel, so it never stands in the log. When a notification cannot be delivered, it is tried again after 2 seconds, 1 minute, 10 minutes and 1 hour, and then every 6 hours for five days. The status says how many of the last 30 days have not reached you, and `content base notifications` shows them.

Set `BASE_RUNNER_ENABLED=false` to stop the background runner that moves cycles forward.

## Driving the base from the command line

`content base` ([base_cli.py](../../src/salience/base_cli.py)) wraps the routes above and prints JSON. It needs `CONTROL_PLANE_TOKEN` (the owner token) and, off the default port, `SALIENCE_CONTROL_URL`. This is all it takes:

```bash
export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)
content base open                         # the page
content base make "how bees find home"    # a video from a few words
content base status                       # what needs you, what is being made, planned and done
content base stop-all                     # everything, in all workspaces
```

For a workspace and program of your own, set them up with the kept setup routes first; the rest goes through the base:

```bash
export CONTROL_PLANE_TOKEN=$(cat ~/.local/share/salience/dev/token)
auth=(-H "Authorization: Bearer $CONTROL_PLANE_TOKEN" -H 'X-Salience-Scopes: control:write' -H 'Content-Type: application/json')
workspace=$(curl -s "${auth[@]}" -d '{"slug": "demo", "display_name": "Demo"}' http://127.0.0.1:8000/v1/workspaces | jq -r .workspace_id)
program=$(curl -s "${auth[@]}" -d '{"slug": "coffee", "name": "Coffee", "niche": "home coffee brewing"}' "http://127.0.0.1:8000/v1/workspaces/$workspace/programs" | jq -r .content_program_id)

# One-off run: a goal limited to one cycle, started at once
cycle=$(content base run --workspace-id "$workspace" --program-id "$program" --niche "home coffee brewing" --mode approval | jq -r .cycle.cycle_id)

content base cycle show "$cycle"          # state, outputs, timeline
content base approvals --status pending   # what is waiting for a person
content base approval show APPROVAL_ID    # the request, with its claims
content base approval decide APPROVAL_ID --approve --reason "Checked the sources" --reject-claim CLAIM_ID

content base stop-all --workspace-id "$workspace" --reason "Stopping to check spend"
content base status --workspace-id "$workspace"
```

`approval decide` reads the request's current digest itself; if the request changed since it was read, it prints a plain error and exits non-zero. A missing `CONTROL_PLANE_TOKEN` is also a plain error. For recurring goals use `content base goal create` (same flags as `run`, plus `--max-cycles` and [a timetable](#timetable): `--every`, `--at`, `--time-zone`, `--month-limit-micros`) or `content base cycle start GOAL_ID`. Other commands: `goals --workspace-id`, `goal show|cycles|mode|stop|start`, `cycle resume|end`, `notifications`, `reviewer add NAME`. For videos: `tools`, `video show ID`, `video save ID --to FILE.mp4` (with `FILE.vtt` and `FILE.credits.txt` beside it, all of them or none; a video that did not pass its checks or was changed since is refused unless `--anyway` is added; `--file HASH` saves an earlier one, `--take TAKE_ID` one take to look at), `video set-line ID LINE TEXT` and `video set-shot ID SHOT TEXT` (by their numbers), `video redo-shot ID SHOT [--note TEXT]` (by its number), `video choose-take ID TAKE_ID`, `video confirm-words ID [LINE ...] [--yes]` (when a video is held for a person's own words: it shows those lines and all that is said against them, asks once, and then the person answers for them; with numbers only for those lines; it counts for these texts and what was said against them then, and only where a person decides), `video accept ID --reason TEXT` (when only the eye did not find all that was wished for in a finished file, a person who looked at it takes that very file as it is; never harm that was seen, nor broken picture, sound, speech, length, captions or rights, and only where a person decides; it counts until the video is changed, and it is no yes to posting: a person is asked for that, also with a permission given ahead; an older version cannot read the video any more, see [after upgrading](#after-upgrading)), `video change ID --changes-json FILE` (a list of changes) and `video add-picture FILE`. `--video-json FILE` on `run` or `goal create` says how the video is wanted. Add `--video-intent-json FILE` to `run` or `goal create` to carry a `VideoIntent@v1` (see [creative projects](creative-projects.md#10-structured-video-intent-and-local-render)). `--places-json FILE` is a list of [places](#posting), for example `[{"place_id": "own-page"}]`; the commands for posts are `places`, `posts GOAL_ID`, `post show|take-down|look|try-again|cancel POST_ID`, `post settle POST_ID --asked-about SENT_AT --there ADDRESS` (or `--not-there`) and `learned GOAL_ID`. For the older publishing account, `--publish-json FILE` sets the goal's `PublishTarget` (publisher account, budget, destination, `sandbox`); `--person-gate evidence|create|publish` (repeatable) makes a person answer that gate whatever the mode; `--approval-ttl-seconds N` sets how long a request waits. A file that is missing or does not validate is a plain error and nothing is sent. The typed Python client is `SalienceClient.base`; `create_goal` and `run` take a `GoalSpec`/`RunRequest` or a plain mapping.

If a command reports "No answer from the Salience API ... the request may have been applied", the request may have reached the API before the connection dropped. Check `content base goals` or `content base status` before retrying: a retried `run` creates a second one-off goal. "Could not reach the Salience API" means nothing was sent.

## After upgrading

Make a copy of the database first. Taking migrations back removes what they added, with its rows, and going forward again brings none of it back:

| Down to below | What is forgotten |
| --- | --- |
| `0074` | what each cycle of a channel was planned as and how it did, and which channel an idea is for |
| `0073` | comments, replies and ideas, and what was allowed ahead of time for replies |
| `0072` | what each reviewer's yes counts for, so all of them have both rights again; the next try of each notification |
| `0071` | timetables, what was allowed ahead of time, the record |
| `0070` | the posts: which are live, where, and their numbers. They stay public, and nothing here can take them down any more |
| `0069` | the videos, their takes and what is known about what they cost |
| `0067` | all goals, cycles, timelines, reviewers and notifications |

So stop everything, wait until the status is quiet, and take down what should not stay before you go back. The base's open requests stay when you go below `0067`; nothing shows them there, and they end by themselves once you go forward again.

Goals no longer get a yes from a stand-in. A cycle that an older version held has no cause and waits for its owner, as before. A goal in an automated mode without a claim judge asks a person about its claims. A cycle with nothing to work with now ends as `ended_empty` and cannot be resumed.

Research on live feeds now needs a program that checks what sources are about. Until `RELEVANCE_JUDGE_COMMAND` names one, it uses none of them ([the topic check](self-hosting.md#the-topic-check)).

Claims from judged sources now rest on articles that were read, and are compared with other sources. Until `CLAIM_JUDGE_COMMAND` names a program that does this ([the claim check](self-hosting.md#the-claim-check)), such claims are the feed's excerpts as before, and an automated goal stops at the evidence gate and asks a person about them. A claim approved before the upgrade is asked about once more, since it is now known by its words and not by its run.

A cycle whose research ran before the upgrade keeps sources nobody judged: end it and start a new one. Also end a cycle of live research that had already passed its brief step, for example one that waits at the create gate or is held at the creative step: its brief may still have a source's headline as its topic. One that has not reached the brief step gets a brief about the goal's own topic. New research on an ordinary topic proposes a claim of its own, which rests only on sources that were judged. So a claim approved before the upgrade is asked about once more; one turned down stays turned down, and nobody is asked again.

A research run already going at the upgrade is not cut short by a stop. It first finishes reading its sources, which can include running the checking program, and then ends as `cancelled`; that evidence stays, but it proposes no claim. The status lists it until then.

Let videos that are being made end, or stop them, before you go back to an older version. The older worker cannot go on with a run that a newer one has taken further. Such a run stands still until the newer worker is back; nothing of it is lost.

Update the API and the worker together. A video of which a shot could not be made now keeps a note of that, and older code does not know it. It then says "What was saved is damaged, so it cannot be read." An older API answers that for the video, and an older version parks its cycle after three looks: "This cycle hit an internal error and was parked." Nothing is damaged or lost. Do not end the cycle, and do not pay for a new video: with the newer version on both sides the video can be read again, and a parked cycle can be resumed. To go back to an older version, stop the API and the worker, run this once, and start the older ones. A shot that was a graphic is then made again as footage, and captions are whole lines again. A video in which somebody chose a `slide`, a `wipe`, a `zoom` or a `chart`, or changed its `captions` or `titles`, stays unreadable for the older one: let it end first.

```sql
UPDATE base_productions SET document =
  (document #- '{settings,captions}' #- '{settings,titles}' #- '{settings,sound}') - 'given_up' - 'preview' || jsonb_build_object('shots', (
  SELECT coalesce(jsonb_agg(shot - 'is_graphic' ORDER BY place), '[]')
  FROM jsonb_array_elements(document -> 'shots') WITH ORDINALITY AS every(shot, place)));
UPDATE base_takes SET document = document #- '{order,words}' WHERE document -> 'order' ? 'words';
UPDATE base_goals SET spec = spec #- '{video,captions}' #- '{video,titles}' #- '{video,sound}' WHERE spec ? 'video';
```

**There is no way back for a video that was taken as it is.** Once `video accept` was used on a video, an older version cannot read it any more: it says "What was saved is damaged", and the statement above does not help, since the record of changes is never altered. Nothing is lost, and nobody should pay for a new video. Keep the newer version, which goes on with it. Or, if you have to go back, restore the backup of the database from before the upgrade; what was done since is then gone. Find these videos before you decide:

```sql
SELECT DISTINCT production_id FROM base_production_changes WHERE document -> 'change' ->> 'kind' = 'accept_video';
```

An older version cannot read a post [without a video](full-loop.md#a-text-or-a-thread-of-your-own). While one is in the database, its lists of posts answer with an error. Nothing is lost, and the newer version reads them all again. So take down the texts that should not stay before you go back.

Earlier versions could create research and publication schedules through routes that no longer exist. Removing the routes does not delete the Temporal schedules already made. They keep starting runs that stop-all and status cannot see. Once per machine, list them and delete each:

```bash
temporal schedule list --address 127.0.0.1:7233
temporal schedule delete --address 127.0.0.1:7233 --schedule-id ID
```

The local stack keeps Temporal state in `$STATE_DIR/temporal.db`. Runs already started finish on their own.

## Run it without Docker

It runs on macOS and on Linux, and needs PostgreSQL 17, the `temporal` program, FFmpeg for videos, and the project in `.venv` on Python 3.13. On a Mac, Homebrew has them as `postgresql@17`, `temporal` and `ffmpeg`. For Linux see [below](#on-linux).

```bash
uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -e '.[dev]' greenlet
```

```bash
scripts/dev-local-stack.sh up
```

```bash
.venv/bin/python scripts/drive-base-local.py
```

```bash
scripts/dev-local-stack.sh down
```

`up` starts PostgreSQL, Temporal's dev server, the mock provider, a fixture worker and the API on loopback, migrates the `salience` and `salience_test` databases, and keeps state in `~/.local/share/salience/dev` (mode 700; pass another directory as the second argument). `status` reports what is running. `up` and `status` also print the running worker's research mode: `live research: on (<hosts>)`, `live research: off`, or `live research: unknown` for a worker started before the script recorded it. PostgreSQL uses password auth (scram-sha-256, user and password `salience`) on loopback only; a data directory made by an older script version with trust auth keeps working. `PG_PORT`, `TEMPORAL_PORT`, `MOCK_PORT` and `API_PORT` override the default ports (55432, 7233, 8081, 8000); `PG_BIN` sets the PostgreSQL binaries. `down` signals only processes the script started: each pid file records the process start time, and a pid whose process is gone or has a different start time is reported as stale and left alone.

The worker it starts ([dev_local_worker.py](../../scripts/dev_local_worker.py)) skips the container launch lock, so it first checks its environment and exits with code 2 and a one-line reason unless all of these hold:

- `SALIENCE_DEPLOYMENT_MODE` is `fixture`, and `SALIENCE_EFFECTS_ENABLED` is unset or `false`.
- Every host in `DATABASE_URL`, and any `hostaddr`, is `127.0.0.1`, `localhost` or `::1`, and the URL names no `service`. `PGHOST`, `PGHOSTADDR`, `PGSERVICE` and `PGSERVICEFILE` are not set.
- `TEMPORAL_TARGET` and `MOCK_EFFECT_PROVIDER_URL`, and `OBJECT_STORE_ENDPOINT` when set, point at a loopback host.
- `RESEARCH_RSS_FEED_URLS` and `RESEARCH_RSS_SEARCH_URLS` are empty, unless `SALIENCE_DEV_LIVE_RESEARCH` is `1`. Then every feed and search URL's host must be listed in `RESEARCH_ALLOWED_DOMAINS` (comma-separated). `SALIENCE_DEV_LIVE_RESEARCH` itself must be unset, `0` or `1`.
- `RELEVANCE_JUDGE_COMMAND` is the absolute path of an executable file when any feed or search URL is set. It names the program that checks sources are about the topic; `up` fills it in when it is empty (see "The topic check" below).
- `CLAIM_JUDGE_COMMAND`, when set, is the absolute path of an executable file. It names the program that takes claims out of articles and compares them; `up` fills it in when it is empty (see "The claim check" below).
- `RESEARCH_READ_ARTICLES` is empty or `0`, unless `SALIENCE_DEV_LIVE_RESEARCH` is `1`.

Live research is off by default; turning it on lets the stack send read-only GET requests to the listed hosts to fetch research text. The worker reads these settings only when it starts, so run `down` first if the stack is already up:

```bash
SALIENCE_DEV_LIVE_RESEARCH=1 \
RESEARCH_RSS_SEARCH_URLS='https://www.bing.com/news/search?q={topic}&format=rss&setlang={language}' \
RESEARCH_ALLOWED_DOMAINS=www.bing.com MOCK_PORT=8091 scripts/dev-local-stack.sh up
```

### On Linux

The stack, the posting, the page, the timetable and [the service](always-on.md) are the same as on a Mac. PostgreSQL is found where Debian, Ubuntu, Fedora and Homebrew put it, else on `PATH`, else where `PG_BIN` says. It has been tried on a Mac with stand-ins for `uname` and `systemctl`, and with the browser drawing without a graphics card. **It has not run on a real Linux yet;** [local-stack.yml](../../.github/workflows/local-stack.yml) does that once the branch is on GitHub.

What reads, speaks, listens and looks is built into macOS. Linux has none of its own, so [connect a model](models.md):

| Needed for | On a Mac | On Linux |
|---|---|---|
| Captions, plain graphics, scenes, lettering that moves | `mac-titles`, `mac-graphic`, `three-scene`, `moving-titles` | `drawn-titles`, `drawn-graphic`, `three-scene`, `moving-titles`, with Google Chrome or Chromium and a font such as `fonts-noto` |
| Footage, pictures, music | built in, also `mac-music` | built in, without music made here |
| Scripts, facts and every text post | `mac-writer`, or a connected model | a connected model |
| Looking at footage | `mac-eye`, or a connected model | a connected model |
| The topic check, without which there is no live research, and the claim check | built by `up`, or a connected model | a connected model |
| Voice | `mac-voice`, or a voice by key | a [voice by key](artists.md#a-voice-that-sounds-like-a-person): `content artist use elevenlabs/voice`, `google/voice` or `sarvam/voice` |
| Hearing whether the voice said the words | `mac-ear` (English), or an ear by key | an ear by key: `content artist use elevenlabs/hearing`, `google/hearing` or `sarvam/hearing` |

So with a connected model Linux makes posts and threads, and with a voice and an ear by key also videos. A voice costs cents, so such a video says what it may cost: `content base make "..." --spend 0.25`. This was tested with stand-ins for the services, and not on a real Linux yet. A Chromium from Snap cannot read the folders that the studio uses; take Google Chrome or a package of the system.

**The topic check.** A source counts only when a program that reads for meaning says it is about the goal's topic; sharing a word is not enough. With live research on and `RELEVANCE_JUDGE_COMMAND` empty, `up` builds the one in [tools/relevance-judge](../../tools/relevance-judge/main.swift) into `$STATE_DIR/bin` and prints `topic check: <path>`. It uses the language model built into macOS, so it is free, needs no account, and sends nothing off the Mac. Building it needs Xcode, and running it needs Apple Intelligence turned on. It has been tried only on macOS 27.3 with Xcode 27.3; an older Xcode probably cannot build it. If it cannot be built or cannot run here, `up` stops before it starts anything and says why.

What to expect from it. It is a small model, and it makes mistakes in both directions, so look at a claim's sources before you approve it. When it was last measured:

- **The test that counts:** 194 new texts on 20 topics, nearly all real headlines, chosen before the judge was finished and run once. 15 topics were the name of one thing, with articles about rivals, other members of a series and things that share the name.
- **On-topic articles:** it kept 58 of 64 for the names and 16 of 25 for kinds of things, such as saunas. Expect it to miss about one in five.
- **Off-topic articles:** it accepted 5 of 130, which missed the target of at most 2 in 100. Two were about Birmingham in Alabama for a goal about the English city, one about another stone circle for Stonehenge, one about the Tesla Model S for the Model Y, and one about a hybrid for electric cars.
- An article about a numbered thing, such as Falcon 9, has to show the number, or it counts as not checked. So does one about a Tesla Model Y without the "Y", and one that never has a word of the topic when the topic is the name of one thing.
- Apple's model declines to read some ordinary news, above all about laws, crime and war. Those articles count as not checked. In one test four of five articles about the EU's Digital Services Act were lost that way.
- A page that sets out to deceive can get through. In an older test it accepted 4 of 16 such texts, among them two that were written to talk it round. A stronger model behind `RELEVANCE_JUDGE_COMMAND`, or a person at the evidence check, is the way to catch it.

The rest are left out and listed: either it judged them not about the topic, or it could not decide, which counts as not checked.

A text can try to talk the judge round, for example by ending with a copy of the answer it wants. Before the judge reads a source, anything in braces or square brackets and the names of the answer's own fields are taken out. That stops copied answers, not every trick. A source with nothing left counts as not checked.

It asks one or two questions about each source and gives up on a question after 8 seconds. The sources that share the most of the topic's main words are judged first, and one good source is enough for a cycle to go on. It has 180 seconds for at most 20 sources. Twelve headlines take about half a minute on a quiet Mac, and one source about 7 seconds while the Mac is busy with a video. The sources it does not reach are reported as not checked.

What a topic means comes from the goal's own words: its niche, the objective of its video intent and the name of its content program. "Shell" is the company in a program called "Oil and gas companies" and the home of a sea snail in one called "Sea life". With neither an objective nor a telling name, the niche alone decides, so write one that names the sense, such as "Jaguar cars" and not "Jaguar". When several places, people or things share a name, write which one: "Birmingham, England" and not "Birmingham". The judge confuses them, and a claim about the wrong one does not show it. A program name that says nothing, such as "My videos" or "Test", is not used. An article that names the topic but does not fit that meaning counts as not checked, not as being about something else.

**The claim check.** With `CLAIM_JUDGE_COMMAND` empty, `up` also builds [tools/claim-judge](../../tools/claim-judge/main.swift), prints `claim check: <path>`, and turns reading articles on: `reading articles: on (the public pages that sources link to)`. The worker then asks the publishers' own sites for those pages, whichever they are, and not only the listed hosts. It asks over HTTPS only, never an address on a private network, keeps to each site's `robots.txt`, sends no cookies and calls itself `NewsReader/1.0`. Set `RESEARCH_READ_ARTICLES=0` to keep reading off: then there are claims only from feeds that carry whole articles. With a claim judge of your own, reading stays off until you set it to `1`. Without Xcode, `up` goes on without a claim check and says so (`claim check: none, so a person has to check every claim`). It uses the same model as the topic check, so what is said there about mistakes holds here too; what its labels are worth is described [above](#claims-from-articles-that-were-read).

To use another program for the topic check, set `RELEVANCE_JUDGE_COMMAND` to its absolute path; `up` then builds nothing. Its input and output are described in [self-hosting](self-hosting.md#the-topic-check), those of the claim check [below it](self-hosting.md#the-claim-check). Either also has to do this:

- **`--check`:** with this one argument it reads nothing, prints one plain line, and exits 0 if it could judge now or 1 if not. `up` runs it first, and stops with that line if it says no. Printing nothing counts as no.
- **Time:** answer within the request's `time_budget_seconds`, and give `unchecked` for any source or passage not reached. It is killed 3 seconds later, and then nothing counts as checked.
- **Failure:** if it cannot judge at all, exit non-zero with one plain line on stderr, which goes to the worker's log.
- **Environment:** the worker gives it only `HOME`, `PATH`, `TMPDIR` and `LANG`, and `up` runs `--check` with the same four. A key or setting it needs must come from somewhere else, such as a file.

Listed hosts are matched as written, so list them in lower case. A listed private address (such as `127.0.0.1` or `10.0.0.5`) is refused. A search URL sends the video's topic, language and region to the listed host in its query string.

A search-only setting, like the one above, serves video goals only. A goal without a video intent is then held at research with "Only a search is set up, and that is for goals with a video. This goal needs a feed in RESEARCH_RSS_FEED_URLS." To run `drive-base-local.py`, turn live research off or add a fixed feed (`RESEARCH_RSS_FEED_URLS`). `up` prints `live research: search only; goals without a video intent need a fixed feed` when it starts such a worker.

A URL that cannot be read (the host refuses it, cannot be reached, or redirects to a host that is not listed) counts as one failed source, and the other URLs are still read. When none can be read, the research run ends `failed` with the cause, and the cycle is held at once with it, for example "The news source feeds.example answered with an error (HTTP 403)." Resume starts a new research attempt. `$STATE_DIR/logs/worker.log` has the details.

`drive-base-local.py` exits 1 unless both cycles end `completed`, and prints which one did not and its last timeline line.

### Tools that make videos

`up` builds the Mac's own tools ([tools/studio-mac](../../tools/studio-mac/build.sh)): a voice, an eye that says what pictures show, an ear, a writer, lettering, graphics and music. They are free and send nothing off the Mac. It then prints what the stack makes videos with, as `status` does:

```text
studio: mac-voice, mac-eye, mac-ear, mac-writer, mac-titles, mac-graphic, mac-music
studio: no footage and no pictures, so every shot is a graphic; set SALIENCE_DEV_LIVE_STUDIO=1 to let it fetch real ones
```

With `SALIENCE_DEV_LIVE_STUDIO=1` it also has `wikimedia-footage`, `nasa-footage`, `free-pictures` and `wikimedia-music`, which fetch freely licensed clips, pictures and tunes. Fetched pictures are kept in `$STATE_DIR/pictures` (`STUDIO_PICTURES_DIR`) with a ledger. Without them every shot is a graphic, and a goal that does not allow anything but footage (`allow_still_fallback`) is held at the brief step. `scripts/dev-local-stack.sh studio` builds the tools and prints the same lines, and starts nothing.

Finished videos are posted to your own page, `http://127.0.0.1:8000/watch`, when a goal names it. `up` prints `posting: own-page (...)`. The page's folder is `OWN_PAGE_DIR`, or `page` beside the stack's other files. `POSTING_PLACES=none` turns posting off, and `POSTING_PLACES=own-page,youtube` adds a place ([its keys](self-hosting.md#places-to-post)). The API posts, so it has to be started anew for other places: `down`, then `up`.

Building needs macOS 27 and Xcode, and making a video needs FFmpeg. Where one is missing, `up` goes on and says so: `studio: none, so no videos are made (FFmpeg or FFprobe was not found)`. `STUDIO_TOOLS=none` turns the studio off. `up` opens each tool before it starts the worker; when one cannot be opened, the stack goes on without a studio and says why. The tools are built into a folder of their own for each version of their source, and older ones are not deleted, since a running worker may use them. Files are kept in `$STATE_DIR/studio`; nothing there is deleted by itself, and a clip can be 150 MB. `STUDIO_TOOLS` names other tools instead ([self-hosting](self-hosting.md#tools-that-make-videos)); the worker refuses one that is not a program on this Mac unless the flag is `1`. A running worker keeps its tools until `down`. The API always gets the same: when a new worker has others, `up` starts the API again and says so.

To run the tests against the same services:

```bash
export TEST_DATABASE_URL=postgresql://salience:salience@127.0.0.1:55432/salience_test TEST_TEMPORAL_TARGET=127.0.0.1:7233 SALIENCE_DEPLOYMENT_MODE=fixture
```

```bash
.venv/bin/python -m pytest -q tests/unit/test_base_*.py tests/integration/test_base_*.py
```

## What a real run does today

Recorded against the local stack: one program, spending limit zero, no publish target.

An `approval` goal, with the owner approving each request:

```text
11:58:46  It was started.
11:58:46  The research step started.
11:58:49  Research finished.
11:58:49  Waiting for a person to check the research claims.
11:58:51  The evidence check was approved.
11:58:51  The brief is written from the checked claims.
11:58:51  Waiting for a person to allow the video to be made.
11:58:51  The go-ahead to create was approved.
11:58:51  The creative step started.
11:58:54  The script passed its checks. Nothing was produced because this goal's spending limit is zero.
```

Then an `autonomous` goal on the same program, with nobody involved. Its research proposes the same claim again, which the owner already checked:

```text
11:58:56  It was started.
11:58:56  The research step started.
11:58:58  Research finished.
11:58:58  The research claims were already checked by owner.
11:58:58  The brief is written from the checked claims.
11:58:58  The go-ahead to create was approved.
11:58:58  The creative step started.
11:59:00  The script passed its checks. Nothing was produced because this goal's spending limit is zero.
```

### Where a real run stops, and why

- **Creative output.** The fixture API refuses real creative runs ("non-dry-run creative effects require an explicitly enabled worker policy"). The guard is deliberate and the base does not work around it. A goal with a spending limit above zero is parked with that reason. Videos do not go through that guard: money for them is spent only after a person's yes, by a paid tool that `STUDIO_TOOLS` lists and the goal names, from the cycle's own budget. For a goal with a video intent on a stack without tools that make videos, the creative step writes the production plan and then makes no video; the cycle is held with "The production plan is ready; this stack cannot yet check rendered shots against the video's intent, so it made no video." (`video_intent_production_unavailable` is in the held event's detail). Read the plan from the creative run ([creative projects](creative-projects.md#10-structured-video-intent-and-local-render)).
- **Publication.** With no real creative run there is no ready package, so the publish gate and publication stage have not run against the live stack. Tests cover them with stand-in stages, plus a database test that the publish approval row matches what the publication stage looks up.
- **Evidence quality.** The research stage's sources are untrusted, yet the stand-in reviewer approves the claims. Nothing is published or spent. With live research on, claims are exact words from articles that were read, and `said_by` names who says each one that no second source confirms. The brief is still not fact-checked: see what `confirmed` [does not mean](#claims-from-articles-that-were-read).

## Not in the base

Multiple teams, a real model provider, and account or budget setup. Posting to real places is there ([posting](#posting)), and has only been tried against stand-ins. Each of these sits on top and uses the routes above.
