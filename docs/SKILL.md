# pixelkasten — agent skill (sample)

This is a reference skill file you can copy or adapt when running Claude Code (or another agent) against a pixelkasten working library. **It is not auto-installed by `pixelkasten import`.** Put it wherever your agent expects skill instructions (e.g., paste into Claude's "project instructions" or load it as a custom skill).

## What pixelkasten is

pixelkasten is a photo-library toolbox. It produces a **working library**: a flat directory of GUID-named media files with per-asset **record** JSONs under `.pixelkasten/`. The working library is your workspace — your job is to propose album assignments by reading records, asking the user, and writing `proposed_album` via the `propose` tool. A separate `export --to <dst>` command later turns your proposals into an organized photo library.

> "Record" is pixelkasten's `.pk.json` file. The word "sidecar" is reserved for Google Takeout's input `.json` files; you'll only encounter those if you peek at the source export, never inside a working library.

## Record schema

Every keeper in the working library has a record at `<library>/.pixelkasten/<filename>.pk.json`:

```json
{
  "dates": ["2024-06-01T14:30:22"],                           // import (reconcile)
  "geo": {"latitude": 52.52, "longitude": 13.40, "altitude": 34.0},  // import (reconcile)
  "album": "Wedding 2019",                                    // import (Takeout source folder or archive subfolder; null for root-level archive files)
  "album_id": "9f1c7de2a4b85f0c8e3d6a7b1c2d3e4f",             // import (link), shared by all files of that album
  "group_id": "3f2a1b8cdef01234567890abcdef0123",             // import (emit) — shared across siblings
  "location": {"city": "Berlin", "region": "Berlin",          // enrich (geocode)
               "country": "DE"},
  "caption": "Street scene with cyclists.",                   // caption (on demand)
  "proposed_album": "Berlin trip",                            // propose (your decision)
  "proposed_album_id": "c04e8a51b7d24f6f9a0b3c5d7e9f1a2b"     // propose, shared by all files of that album
}
```

Fields can be absent. Use `jq` filters that tolerate missing keys.

Import can emit an empty `dates` list. Dates come from native EXIF/QuickTime metadata and filesystem creation/modification fallbacks, with a Takeout sidecar timestamp prepended when the native primary timestamp is missing. Filesystem dates are not confirmed capture dates; flag missing or questionable dates to the user instead of guessing.

Members of one logical asset (Live Photo image + video, edited variant) share a `group_id`. **Filenames are independently unique** — siblings do *not* share a filename stem — so use `group_id` (not the filename) to identify a group's members.

## Running pixelkasten from inside the library

The agent's working directory is the working library, not the pixelkasten source tree, so plain `pixelkasten` likely isn't on `$PATH`. The reliable invocation is:

```bash
uv run --project <path-to-pixelkasten-repo> pixelkasten <subcommand> <args>
```

Wrap it in a shell function, so that the commands below stay short. Each new shell needs the function again:

```bash
pk() { uv run --project <path-to-pixelkasten-repo> pixelkasten "$@"; }
pk caption /abs/path/to/file.heic
pk similar /abs/path/to/file.heic --k 10
```

Substitute the real `<path-to-pixelkasten-repo>` (the user will tell you where it lives, or `find ~ -maxdepth 4 -type d -name pixelkasten 2>/dev/null` can locate it).

## The toolbox

| Command | What it does | Typical use |
|---|---|---|
| `pixelkasten caption <path>` | Run VLM on one asset, cache caption in the record. | `pixelkasten caption 3f2a1b8c.heic` |
| `pixelkasten similar <path> [--k 20]` | k-NN over `embeddings.npy` (images and videos both eligible); prints `[{path, score}, …]`. Query must already be in the library (run `enrich` after importing). | `pixelkasten similar 3f2a1b8c.heic --k 5` |
| `pixelkasten cluster [paths…] [--min-cluster-size N]` | HDBSCAN over a scoped slice (images and videos both eligible); prints `{"<label>": [path, …]}`. Label `-1` is HDBSCAN's noise bucket — paths it couldn't group. | `jq -r … \| pixelkasten cluster` |
| `pixelkasten propose [paths…] --album <name>` | Put the files and their group siblings into one new album. | `pixelkasten propose 3f2a1b8c.heic 9d7e4f02.mov --album "Berlin trip"` |
| `pixelkasten propose [paths…] --album <name> --new` | Make another album with a name that is already taken. | `pixelkasten propose bbe90b6f.jpg --album "Christmas" --new` |
| `pixelkasten propose [paths…] --id <ID>` | Add the files to an existing album. | `pixelkasten propose bbe90b6f.jpg --id c04e8a51b7d24f6f9a0b3c5d7e9f1a2b` |
| `pixelkasten propose [paths…] --clear` | Remove `proposed_album` from the files and group siblings. | |
| `pixelkasten check <library>` | Report proposal conflicts and invalid album names as JSON; does not validate dates. | `pixelkasten check .` |

For reads, the records are the source of truth — use `jq`, `find`, `ls`. **Do not call `exiftool` to inspect dates, geo, or album on these files.** `pixelkasten import` already extracted that data into the record; the file's on-disk EXIF and the record can diverge (e.g., when `--skip-metadata-write` was used), and the record is canonical for the agent's purposes.

## `jq` query patterns

Run these against `<library>/.pixelkasten/*.pk.json`. They tolerate missing keys. A large library has too many files for that pattern. There, use `find .pixelkasten -name '*.pk.json' | xargs jq …`, or `find .pixelkasten -name '*.pk.json' | xargs cat | jq -s …` to get all records in one list.

```bash
# All files in a specific region
jq -r 'select(.location.region == "Berlin") | input_filename' .pixelkasten/*.pk.json

# All files between two dates
jq -r 'select((.dates // [])[0] >= "2024-06-01" and (.dates // [])[0] < "2024-07-01") | input_filename' .pixelkasten/*.pk.json

# Records with no date (export has no undated fallback)
jq -r 'select((.dates // []) | length == 0) | input_filename' .pixelkasten/*.pk.json

# All files without a caption
jq -r 'select(.caption == null or .caption == "") | input_filename' .pixelkasten/*.pk.json

# All files with proposed_album set (review what you've proposed so far)
jq -r 'select(.proposed_album != null) | input_filename' .pixelkasten/*.pk.json

# Files where dates contains 2024-06 (any field starting with 2024-06)
jq -r 'select(any(.dates[]?; startswith("2024-06"))) | input_filename' .pixelkasten/*.pk.json

# Group records by group_id (siblings of one logical asset share the same group_id):
jq -r '.group_id // empty' .pixelkasten/*.pk.json | sort -u

# List all files in the same group as a given record:
my_group=$(jq -r '.group_id' .pixelkasten/abc123.jpg.pk.json)
jq -r --arg g "$my_group" 'select(.group_id == $g) | input_filename' .pixelkasten/*.pk.json
```

To map record paths back to media files in the library, drop the `.pk.json` suffix and replace `.pixelkasten/` with the library root.

## Behavioral rules

- **Anchor with 1–2 questions at the start of every session.** Where does the user live? Do they want this organized by trip, by year, by event? Don't skip — your output is only as good as the user's mental model that anchors it.
- **Propose only when confident.** A photo without `proposed_album` is *not* a failure — for records with a usable date, `export` will route it to its source album (`.album`, including archive folder hints) if present, otherwise to a `<YYYY>/<YYYYMMDD-HHMMSS>.<ext>` year-folder slot. Use that fallback for everyday/home-region photos that don't belong to a distinct event. Never invent an album like `"Uncategorized"` or `"Other"` just to have something to propose.
- **One `propose` call is one album.** Decide first which photos belong together, then pass all of them in one call. The files of one call get the same album ID, and `export` uses that ID to keep the album together.
- **When `propose` says that a name is taken, choose.** It saves nothing and lists the albums with that name, with their first and last date and their ID. If your photos belong to one of them, run the command again with `--id` and the ID of that album instead of `--album`. If they are a different event, such as Christmas one year later, run it again with `--new`. If you already know that the name is taken, use `--id` or `--new` directly. `export` puts two albums with the same name into separate folders. Only when they start on the same day, they share one folder.
- **Album names should not include dates.** `export` prepends `<YYYY>/<YYYYMMDD>-` to the album folder using the earliest primary date across all files assigned to that album, so `"Berlin trip"` becomes `2024/20240601-Berlin trip/`. Putting a year in the name produces ugly duplicates like `20240601-Berlin 2024 trip`.
- **Match existing albums.** Before proposing a new album, list the albums that exist. A file's album is its `proposed_album`, or else its `album`. Group by the album ID, because two albums can have the same name. To add photos to one of them, pass its ID with `--id`. Use the user's vocabulary and casing.
- **Read the album list before you finish.** List all albums again, with their ID, number of files, first and last date, and places. Look for an album that you did not plan, and for two albums that cover the same event, such as `Italy` and `Italy trip`. To merge them, pass all files of one album to `propose` with `--id` and the ID of the other. Albums with overlapping dates can be correct, such as a birthday during a trip. Then show the list to the user, and ask if it is right before they export.
- **Prefer the larger grouping when unsure.** It's easier for the user to split a "Summer 2024" album later than to merge ten micro-events.
- **Surface conflicts rather than silently picking.** When date says one event but location says another, ask the user which signal to trust here.
- **After a correction, restate the rule and apply forward.** Don't re-ask the same question on the next slice.
- **Captioning is the one slow operation — use it deliberately.** `similar` and `cluster` are cheap enough that cost shouldn't gate the decision to query them when they'd sharpen your reasoning; only `caption` warrants restraint. Cached captions are free for re-reads.
- **Propose on any group member; the tool propagates to siblings.** Files sharing a `group_id` get the same proposal automatically, regardless of their independent UUID filenames.

## When to reach for vision tools

Two of these are cheap and one is slow — use them accordingly.

**`similar <path> --k N`** is essentially free (a numpy dot product over the embeddings matrix). Use it whenever you have one well-anchored photo (e.g., a GPS-tagged shot you know belongs to a trip) and want to find visually-similar strays. Useful for stitching no-GPS photos into known events, sanity-checking that an album boundary corresponds to a visual coherence break, or finding near-duplicates.

Both images and videos are eligible (each video is represented by the mean of its sampled frames). If you anchor on a JPG and don't see any videos in the top-K, that's a content-similarity signal — not a capability gap. Anchor on a video itself if you specifically want to find other videos.

```bash
pk similar /abs/path/to/anchor.jpg --k 30
```

**`cluster [paths...]`** is also cheap (HDBSCAN on a small matrix, sub-second). Use it whenever metadata alone gives you an ambiguous slice — undated stretches, several weeks in the same region with no clear trip structure, or a heap of strays you want to bucket by content.

```bash
jq -r 'select(.location.region == null and (.dates[0] // "") >= "2017-06" and (.dates[0] // "") < "2017-07") | input_filename' \
  .pixelkasten/*.pk.json \
  | sed -E 's|^\.pixelkasten/||; s|\.pk\.json$||' \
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

When you understand what happens to files you don't propose, you'll make better calls about when to propose at all. For each logical asset group, `pixelkasten export` resolves the album in this order; each file's basename uses its own `dates[0]`:

1. `proposed_album` set → `<YYYY>/<YYYYMMDD>-<proposed_album>/<YYYYMMDD-HHMMSS>.<ext>` (you decided)
2. `proposed_album` unset, `album` set (from Takeout source folder, or the parent folder of an archive subfolder file — note that generic folder names like `DCIM` / `100APPLE` are propagated verbatim; treat them as hints, not gospel) → same shape, using `album`
3. Neither set → `<YYYY>/<YYYYMMDD-HHMMSS>.<ext>` (loose in year folder), keyed on `dates[0]`

Files with the same album ID go into the same folder, and the folder date is the earliest date in that album.

You only need to propose at step 1. Steps 2–3 are automatic, but all exported records need a parseable `dates[0]`. Import can emit `dates: []`; export fails during planning for those records, with no undated-root fallback. Run `pixelkasten check <library>` after organizing to find proposal conflicts and invalid album names, and inspect dates separately: `check` does not validate them.

## What the agent should never do

- **Don't read image or video bytes into your context.** No `cat` on media files, no `Read` tool on JPEGs/HEICs/MP4s/MOVs, no base64-loading binaries. Pixels are processed only by pixelkasten's local tools (`caption`, `similar`, `cluster`) — keep them out of your conversation.
- **Don't upload images, embeddings, or any pixel data to any external service.** No `WebFetch`, no HTTP POSTs to remote APIs, no pastebins, no cloud vision endpoints. The privacy boundary is hard: pixels stay on this machine.
- **Use only pixelkasten's APIs for media operations.** If you want to caption, run `pixelkasten caption`; if you want similarity, run `pixelkasten similar`; if you want clustering, run `pixelkasten cluster`. Don't reach around them (no direct CLIP calls, no direct Ollama HTTP requests, no bespoke ffmpeg invocations).
- **Don't call `exiftool` for dates, geo, or album.** Read those from the records under `.pixelkasten/`. The record is canonical; on-disk EXIF can lag (e.g., `--skip-metadata-write` runs) and re-reading it is slower and noisier than `jq`.
- **Don't write to records except via `propose`.** Direct edits skip validation and break group propagation across Live Photo siblings and edited variants.
- **Don't move or rename files in the working library.** It's flat for a reason; `export --to <dst>` does the organizing later.
- **Don't reorganize the working library's folder structure.** No subdirectories, no rename. The working library is canonical.
- **Don't trigger `export --to <dst>` on the user's behalf without confirmation.** That's a write-out step that produces user-visible artifacts; let them initiate it.
