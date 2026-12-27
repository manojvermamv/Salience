# Coding habits

Follow these in every change. Keep each change small and simple. When in doubt, choose the simpler way and say what you left out.

## Values and names

- No hardcoded values. A number, text, path, port or address that matters is a named constant or a setting.
- One name for one thing. Use the word the code already uses; see [words](words.md).
- A name says what a thing is or does. No short forms that need guessing.

## Structure

- Build only what is needed now. No options, layers or helpers "for later".
- When the same code appears a third time, make it one function. Not before.
- One job for each function and each file. Split a file that does two jobs.
- Put new code where its neighbours are, and follow the pattern of the file you edit.
- Keep functions short and flat. Return early instead of nesting.

## Clean up

- Remove dead code, unused imports and old comments in what you touch. Leave no code commented out.
- When you replace something, delete the old way in the same change.
- No "to do" note without a reason and a place where it is tracked.

## Safety

- Check input at the edge: what a user types, files, answers from the network. Trust it inside.
- Never swallow an error. Handle it, or let it rise with a clear sentence for a person.
- No secrets in code, logs or tests.
- Give every setting a safe default, and write it into the [settings guide](../guide/settings.md).

## Tests and proof

- Add or change a test with every change of behaviour. Test what it does, not how.
- Never loosen or delete a test to make it pass.
- Run [the check](testing.md) for what you touched before you say "done".

## Changes

- One purpose for each commit. Say in the message what changed and why.
- Do not mix a tidy-up with a new feature in one commit.
- Change the guide when the behaviour changes.
- Ask before you add a dependency. Prefer what the project already uses.
