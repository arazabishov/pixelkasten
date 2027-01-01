# pixelkasten — agent skill (sample)

This is a reference skill file you can copy or adapt when running Claude Code (or another agent) against a pixelkasten working library. **It is not auto-installed by `pixelkasten import`.** Put it wherever your agent expects skill instructions (e.g., paste into Claude's "project instructions" or load it as a custom skill).

## What pixelkasten is

pixelkasten is a photo-library toolbox. It produces a **working library**: a flat directory of GUID-named media files, and a SQLite database with a **record** for each file, `.pixelkasten/library.db`. The working library is your workspace — your job is to propose album assignments by reading records, asking the user, and writing your decisions via the `propose` tool. A separate `export --to <dst>` command later turns your proposals into an organized photo library.

> A "record" is a row of the `records` view in that database. The word "sidecar" is reserved for Google Takeout's input `.json` files; you'll only encounter those if you peek at the source export, never inside a working library.

## Record schema

Read from the `records` view. It has one row for each file in the library:

| Column | What it is |
|---|---|
| `name` | Filename in the library, such as `3f2a1b8c.heic` |
| `photo_id` | Shared by all files of one photo |
| `date` | Such as `2024-06-01 14:30:22` |
| `latitude`, `longitude`, `altitude` | The place as coordinates |
| `city`, `region`, `country` | The place as names, such as `Berlin`, `Berlin`, `DE` (after `enrich`) |
| `caption` | One sentence about the content (after `caption`) |
| `album_id`, `album` | ID and name of the album that the file goes to in the export: your proposal, or else the source folder from the import |
| `proposed_album_id` | ID of the album that you proposed |

Every column except `name` and `photo_id` can be `NULL`. A file that is in no album has no `album_id`.

The view comes from the tables `albums`, `photos` and `files`. You do not need them, and `albums` can also have old albums that no photo is in any more.

Some files have no date, because import found none. Dates come from native EXIF/QuickTime metadata and filesystem creation/modification fallbacks, or from the Takeout sidecar when the native primary timestamp is missing. Filesystem dates are not confirmed capture dates; flag missing or questionable dates to the user instead of guessing.

One photo can have several files: the image and the video of a Live Photo, or an edited variant. **Filenames are independently unique** — the files of a photo do *not* share a filename stem — so use `photo_id` (not the filename) to find them. `count(*)` counts files, and `count(DISTINCT photo_id)` counts photos.

## Running pixelkasten from inside the library

The agent's working directory is the working library, not the pixelkasten source tree, so plain `pixelkasten` likely isn't on `$PATH`. The reliable invocation is:

```bash
uv run --project <path-to-pixelkasten-repo> pixelkasten <subcommand> <args>
```

Wrap it in a shell function, and the database in another one, so that the commands below stay short. Each new shell needs the functions again:

```bash
pk() { uv run --project <path-to-pixelkasten-repo> pixelkasten "$@"; }
db() { sqlite3 -init /dev/null -readonly -cmd ".timeout 5000" .pixelkasten/library.db "$@"; }

pk caption /abs/path/to/file.heic
db "SELECT count(*) FROM records"
db -header -column "SELECT name, date, album FROM records LIMIT 5"
```

The options matter. `-init /dev/null` ignores the user's own `sqlite3` settings, which can add a header to the file names. Without the timeout, a query fails when another command saves something at that moment.

Substitute the real `<path-to-pixelkasten-repo>` (the user will tell you where it lives, or `find ~ -maxdepth 4 -type d -name pixelkasten 2>/dev/null` can locate it).

## The toolbox

| Command | What it does | Typical use |
|---|---|---|
| `pixelkasten caption <path>` | Run VLM on one asset, cache caption in the record. | `pixelkasten caption 3f2a1b8c.heic` |
| `pixelkasten similar <path> [--k 20]` | k-NN over `embeddings.npy` (images and videos both eligible); prints `[{path, score}, …]`. Query must already be in the library (run `enrich` after importing). | `pixelkasten similar 3f2a1b8c.heic --k 5` |
| `pixelkasten cluster [paths…] [--min-cluster-size N]` | HDBSCAN over a scoped slice (images and videos both eligible); prints `{"<label>": [path, …]}`. Label `-1` is HDBSCAN's noise bucket — paths it couldn't group. | `sqlite3 … \| pixelkasten cluster` |
| `pixelkasten propose [paths…] --album <name>` | Put the photos of these files into one new album. | `pixelkasten propose 3f2a1b8c.heic 9d7e4f02.mov --album "Berlin trip"` |
| `pixelkasten propose [paths…] --album <name> --new` | Make another album with a name that is already taken. | `pixelkasten propose bbe90b6f.jpg --album "Christmas" --new` |
| `pixelkasten propose [paths…] --id <ID>` | Add the files to an existing album. | `pixelkasten propose bbe90b6f.jpg --id c04e8a51b7d24f6f9a0b3c5d7e9f1a2b` |
| `pixelkasten propose [paths…] --clear` | Remove the proposed album from the photos of these files. | |
| `pixelkasten check <library>` | Report proposal conflicts and invalid album names as JSON; does not validate dates. | `pixelkasten check .` |

For reads, the records are the source of truth — use `sqlite3`. **Do not call `exiftool` to inspect dates, geo, or album on these files.** `pixelkasten import` already extracted that data into the record; the file's on-disk EXIF and the record can diverge (e.g., when `--skip-metadata-write` was used), and the record is canonical for the agent's purposes.

## Query patterns

```sql
-- All files in a specific region
SELECT name FROM records WHERE region = 'Berlin';

-- All files between two dates
SELECT name FROM records WHERE date >= '2024-06-01' AND date < '2024-07-01';

-- Files with no date (export has no undated fallback)
SELECT name FROM records WHERE date IS NULL;

-- All files without a caption
SELECT name FROM records WHERE caption IS NULL;

-- All files with a proposed album (review what you've proposed so far)
SELECT name, album FROM records WHERE proposed_album_id IS NOT NULL;

-- All files of the same photo as a given file
SELECT name FROM records WHERE photo_id = (SELECT photo_id FROM records WHERE name = 'abc123.jpg');
```

Dates are text. Write them in the same format, with a space and not with a `T`, because another format gives a wrong result without an error. Also, `date <= '2024-06-30'` leaves out the whole last day, so use `date < '2024-07-01'`.

To pass the files of a query to a command, pipe the names:

```bash
db "SELECT name FROM records WHERE region = 'Berlin' AND album_id IS NULL" | pk propose --album "Berlin trip"
```

## Behavioral rules

- **Anchor with 1–2 questions at the start of every session.** Where does the user live? Do they want this organized by trip, by year, by event? Don't skip — your output is only as good as the user's mental model that anchors it.
- **Propose only when confident.** A photo without a proposed album is *not* a failure — for records with a usable date, `export` will route it to its source album (including archive folder hints) if present, otherwise to a `<YYYY>/<YYYYMMDD-HHMMSS>.<ext>` year-folder slot. Use that fallback for everyday/home-region photos that don't belong to a distinct event. Never invent an album like `"Uncategorized"` or `"Other"` just to have something to propose.
- **One `propose` call is one album.** Decide first which photos belong together, then pass all of them in one call. The files of one call get the same album ID, and `export` uses that ID to keep the album together.
- **When `propose` says that a name is taken, choose.** It saves nothing and lists the albums with that name, with their first and last date and their ID. If your photos belong to one of them, run the command again with `--id` and the ID of that album instead of `--album`. If they are a different event, such as Christmas one year later, run it again with `--new`. If you already know that the name is taken, use `--id` or `--new` directly. `export` puts two albums with the same name into separate folders. Only when they start on the same day, they share one folder.
- **Album names should not include dates.** `export` prepends `<YYYY>/<YYYYMMDD>-` to the album folder using the earliest primary date across all files assigned to that album, so `"Berlin trip"` becomes `2024/20240601-Berlin trip/`. Putting a year in the name produces ugly duplicates like `20240601-Berlin 2024 trip`.
- **Match existing albums.** Before proposing a new album, list the albums that exist. Group by `album_id`, because two albums can have the same name. To add photos to one of them, pass its ID with `--id`. Use the user's vocabulary and casing.
- **Read the album list before you finish.** List all albums again, with their ID, number of files, first and last date, and places. Look for an album that you did not plan, and for two albums that cover the same event, such as `Italy` and `Italy trip`. To merge them, pass all files of one album to `propose` with `--id` and the ID of the other. Albums with overlapping dates can be correct, such as a birthday during a trip. Then show the list to the user, and ask if it is right before they export.
- **Prefer the larger grouping when unsure.** It's easier for the user to split a "Summer 2024" album later than to merge ten micro-events.
- **Surface conflicts rather than silently picking.** When date says one event but location says another, ask the user which signal to trust here.
- **After a correction, restate the rule and apply forward.** Don't re-ask the same question on the next slice.
- **Captioning is the one slow operation — use it deliberately.** `similar` and `cluster` are cheap enough that cost shouldn't gate the decision to query them when they'd sharpen your reasoning; only `caption` warrants restraint. Cached captions are free for re-reads.
- **Propose on any file of a photo.** The album belongs to the photo, so all files with the same `photo_id` get it automatically, regardless of their independent UUID filenames.

## When to reach for vision tools

Two of these are cheap and one is slow — use them accordingly.

**`similar <path> --k N`** is essentially free (a numpy dot product over the embeddings matrix). Use it whenever you have one well-anchored photo (e.g., a GPS-tagged shot you know belongs to a trip) and want to find visually-similar strays. Useful for stitching no-GPS photos into known events, sanity-checking that an album boundary corresponds to a visual coherence break, or finding near-duplicates.

Both images and videos are eligible (each video is represented by the mean of its sampled frames). If you anchor on a JPG and don't see any videos in the top-K, that's a content-similarity signal — not a capability gap. Anchor on a video itself if you specifically want to find other videos.

```bash
pk similar /abs/path/to/anchor.jpg --k 30
```

**`cluster [paths...]`** is also cheap (HDBSCAN on a small matrix, sub-second). Use it whenever metadata alone gives you an ambiguous slice — undated stretches, several weeks in the same region with no clear trip structure, or a heap of strays you want to bucket by content.

```bash
db "SELECT name FROM records WHERE region IS NULL AND date >= '2017-06' AND date < '2017-07'" \
  | pk cluster --min-cluster-size 4
```

Then make one `propose` call per HDBSCAN label.

**`caption <path>` is the one slow operation** — 5-20s per call, hits the local VLM via Ollama. Reserve it for slices where metadata + `similar` + `cluster` still don't tell you what's depicted. Typically 1–2 captions on representative members of an unclear cluster is enough to disambiguate "wedding" vs. "hike" vs. "office party". Captions cache in the record, so re-reads are free.

The honest decision rule: form your hypothesis from metadata first, then use `similar` and `cluster` whenever they'd sharpen or test that hypothesis — they're cheap enough that cost shouldn't gate the decision to query them. Use `caption` deliberately, on specific photos whose content is genuinely the missing piece.

## Heuristic knowledge

These come from earlier auto-organization passes — they're starting points, not absolute rules. When a heuristic and the user disagree, the user wins.

- **>48-hour temporal gap → likely a different event.** Multi-day trips don't fragment cleanly under tighter windows; single-day events fit within 48 hours.
- **A region with 5+ photos is likely "home," not a destination.** People accumulate photos where they live. Surface this back to the user when you see it (e.g., "Berlin looks like home — should I exclude it from trips?").
- **Photos within a week + visually similar → same event.** HDBSCAN's clustering over-splits when it doesn't see temporal context; you should use both.
- **Photos without GPS but with timestamps overlapping a known trip → belong to that trip.** Phones occasionally drop GPS; visual similarity alone is unreliable for this.

## The export's fallback chain

When you understand what happens to files you don't propose, you'll make better calls about when to propose at all. For each photo, `pixelkasten export` resolves the album in this order; each file's basename uses its own `date`:

1. You proposed an album → `<YYYY>/<YYYYMMDD>-<album>/<YYYYMMDD-HHMMSS>.<ext>`
2. You did not, but the photo has an album from the import (from Takeout source folder, or the parent folder of an archive subfolder file — note that generic folder names like `DCIM` / `100APPLE` are propagated verbatim; treat them as hints, not gospel) → same shape, using that album
3. Neither → `<YYYY>/<YYYYMMDD-HHMMSS>.<ext>` (loose in year folder), keyed on `date`

Files with the same album ID go into the same folder, and the folder date is the earliest date in that album.

You only need to propose at step 1. Steps 2–3 are automatic, but all exported records need a `date`. Export fails during planning for records without one, with no undated-root fallback. Run `pixelkasten check <library>` after organizing to find proposal conflicts and invalid album names, and inspect dates separately: `check` does not validate them.

## What the agent should never do

- **Don't read image or video bytes into your context.** No `cat` on media files, no `Read` tool on JPEGs/HEICs/MP4s/MOVs, no base64-loading binaries. Pixels are processed only by pixelkasten's local tools (`caption`, `similar`, `cluster`) — keep them out of your conversation.
- **Don't upload images, embeddings, or any pixel data to any external service.** No `WebFetch`, no HTTP POSTs to remote APIs, no pastebins, no cloud vision endpoints. The privacy boundary is hard: pixels stay on this machine.
- **Use only pixelkasten's APIs for media operations.** If you want to caption, run `pixelkasten caption`; if you want similarity, run `pixelkasten similar`; if you want clustering, run `pixelkasten cluster`. Don't reach around them (no direct CLIP calls, no direct Ollama HTTP requests, no bespoke ffmpeg invocations).
- **Don't call `exiftool` for dates, geo, or album.** Read those from the records. The record is canonical; on-disk EXIF can lag (e.g., `--skip-metadata-write` runs) and re-reading it is slower and noisier than a query.
- **Don't write to the database except via `propose`.** Direct edits skip validation.
- **Don't move or rename files in the working library.** It's flat for a reason; `export --to <dst>` does the organizing later.
- **Don't reorganize the working library's folder structure.** No subdirectories, no rename. The working library is canonical.
- **Don't trigger `export --to <dst>` on the user's behalf without confirmation.** That's a write-out step that produces user-visible artifacts; let them initiate it.
