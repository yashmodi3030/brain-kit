# Daily use on one page

**Add something.** Drop it into `inbox/`, or `brain add FILE` / `brain add https://...`. It is usually filed within a minute.
`brain status` shows progress and says why something is waiting.

**Ask.** Open any connected agent in any folder and ask normally: "What did I decide about the battery?" You can also run
`brain search "battery"` or browse in Obsidian.

**Save a session.** Say **"save this"**. The agent records decisions, progress, open questions and next steps, and updates
the project page. If you do not say it, it is not saved.

**Fix a wrong classification.**

```
brain undo                                   # takes back the last filing, keeps your file
brain review                                 # shows its number
brain review accept 12 --area study          # files it where you want
```

For something older: `brain undo --list`, then `brain undo ID`.

**Decide about uncertain items.** `brain review` lists them with the reason and the exact command to type.

**Settle a contradiction.** Open the page, look for the yellow warning, write what is true, and change `open` to
`resolved`. `brain lint` lists those still open.

**Back up.** `brain backup`, about once a month. It goes only to your private repository.

**Something is wrong?** `brain doctor`.
