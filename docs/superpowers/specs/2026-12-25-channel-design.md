# A channel that runs itself

**Asked for on 2026-12-25:** "Our Goal ... is like a Fully Automated OS for Social media and self learning while automating
the social media fully", with clean module boundaries, nothing over-complex, and nothing of the goal silently dropped.

## Where it stands

One goal with one fixed topic runs by itself from research to post. Nothing above it decides anything: not what the next
post is about, not whether it is a video or a text, not when it goes out. What is learned is only how a video opens and its
pace, one goal at a time, and nothing is learned for texts.

## Approaches

1. **A goal that chooses its own topic (chosen).** A goal gets `channel`. At the start of a cycle one topic, one form and one
   time are chosen and kept with the cycle; from there on it is a cycle like any other. So the timetable, the yes, what is
   allowed ahead of time, budgets, stops, results and the record all work without a second copy of any of them.
2. A planner above goals that starts a one-off goal for each item. Permissions, learning, "nothing twice" and the timetable
   belong to a goal, so each would have to be built again above it.
3. An agent that plans. It can already do that with the tools, and nothing would run without it.

## Decisions, and why

1. **`channel: {about, forms, posts, characters, times}`.** `about` is the field. `forms` are among `video`, `post` and
   `thread`. `times` are times of day to try, or none.
2. **Topics are ideas.** The list of ideas is the backlog of a channel (`goal_id`). It has three sources: the owner or an
   agent; the headlines that each research run finds anyway and that were judged to be about the field; and questions that
   people ask under the channel's posts. The owner sees them and can drop any.
3. **An outside headline never becomes our words.** Only its main words are kept as the topic, with the field in front
   ("Solar power: India, capacity, November"). One that names somebody's wrong is left out. A topic that is not the owner's
   own is never used as a headline.
4. **What comes next:** the owner's ideas first. Then the one expected to do best, by how earlier posts about similar things
   did, drawn towards "as usual" while little is known. Every third choice tries what is least like anything before, so that it
   goes on learning. Nothing like the last 30 topics comes again. Without any idea the topic is the field itself.
5. **Form and time are tried in turns** and compared with the test that openings and paces have, at the same few moments, with
   one shared limit for being fooled by chance. Each choice is written down with its reason.
6. **Texts have results too**, by the same number at the same age. A usual of zero no longer means that nothing is learned.
7. **Videos leave out what the goal has told, too**, as texts do.
8. **The owner hears of it:** a report for any number of days (what went out, how it did, what was learned, what comes next,
   what needs them), and once a week by itself.
9. **Nothing new may go out without a yes.** A channel asks as any goal does; what the owner allows ahead of time for it
   covers its topics, forms and times, since these are what was allowed.

## The rest of the goal, and where it is

| Part | State |
| --- | --- |
| Runs after a reboot, restarts what died, backups | `scripts/service.sh`, with this |
| One place for each thing, one direction of imports | with this, see the ledger |
| Old architecture that nothing uses | removed with this, its list in the ledger; it stays in the history |
| Answers written by itself | after this: drafts from the post's checked facts, sent only as replies are today |
| Thread from a finished video | after this |
| Real networks | need the owner's accounts |
| Better footage and eye | need the owner's decision on money or allowance |
