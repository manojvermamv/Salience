# Make videos, posts and slides

This guide shows how to make each kind of content, look at it and change it.

First [start Salience and sign in](install.md). Nothing goes to a social network without [your yes](approvals.md). See `content base <command> --help` for all options.

## A video from a few words

```bash
content base make "How bees find their way home"
```

It posts nowhere and uses only free tools. Add what you want:

- `--seconds 45`: how long it should be.
- `--ask-first`: you see the facts and the plan before it is made.
- `--post-to own-page`: post it there after your yes.
- `--post-at 18:00 --time-zone Europe/Berlin`: when to post it.
- `--every 1d --at 09:00`: make one again and again.
- `--spend 3`: the most it may cost in dollars, with a [video AI or voice you connected](connect-ai.md).

To see the places you can post to:

```bash
content base places
```

## A post or a thread from checked facts

Salience looks up the facts, checks them and writes only what they say.

```bash
content base write "Why honeybees dance" --to own-page
```

For a thread, add `--posts 5` (the most posts you want).

## Picture slides

A cover, one fact on each picture, and the sources at the end.

```bash
content base slides "Why honeybees dance" --to own-page
```

## Your own words

Each text in quotes is one post. More than one makes a thread.

```bash
content base post-text "Bees dance to tell the way." --to own-page
```

To read a longer thread from a file, use `--file thread.txt`, with a line of three dashes between posts. You are always asked before it is posted.

## Your own story, with people who speak

This needs a [video AI](connect-ai.md) and costs money.

1. See how a script looks.

```bash
content base story --example
```

2. Write your own in a file. Or let your [connected model](connect-ai.md) write it, then read and change it.

```bash
content base story story.txt --write "two friends talk about bees"
```

3. Film it. `--spend` is the most it may cost. You are asked again at the price.

```bash
content base story story.txt --spend 9
```

To keep a face the same in every shot, give each person a picture. This makes one of an invented person, and asks before it costs money:

```bash
content artist portrait "a woman of 28 with a long black plait" --to priya.png
```

Use invented people, or people who agreed.

## Look at it and save it

1. Find what is made and what waits for you. Note the `production_id` of your video.

```bash
content base status
```

2. See its words, shots, checks and cost.

```bash
content base video show PRODUCTION_ID
```

3. Save the file. Captions and credits are saved beside it.

```bash
content base video save PRODUCTION_ID --to bees.mp4
```

For slides, save the pictures into a folder:

```bash
content base video slides PRODUCTION_ID --to slides
```

## Change it

Take the line and shot numbers from `video show`. A change that alters the result makes you be asked again.

Say something else in line 2:

```bash
content base video set-line PRODUCTION_ID 2 "Bees share the way by dancing."
```

Show something else in shot 1:

```bash
content base video set-shot PRODUCTION_ID 1 "a bee on a yellow flower"
```

Make shot 1 again:

```bash
content base video redo-shot PRODUCTION_ID 1 --note "closer"
```

`content base video --help` lists the other changes. A posted video cannot be changed: take it down first.

## Your library

All your finished videos, clips, pictures and music, with whose they are:

```bash
content base library bees
```

## If it does not work

- **It waits:** `content base status` shows what needs you.
- **No video is made:** check the tools with `content base tools`.
- **More help:** [troubleshooting.md](troubleshooting.md).

You can do much of this on the [web page](agents.md) too.
