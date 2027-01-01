# AGENTS.md

The core objective of this tool is to help organize a photo library. The `pixelkasten import` command normalizes a messy source — either a Google Takeout export (`--from-takeout`, matches JSON sidecars and writes timestamps + geo into copies via exiftool) or an archive of media files (`--from-archive`) — into a **working library**: a flat directory of GUID-named copies plus a SQLite database with a record for each of them, under `.pixelkasten/`. From there, the rest of the toolbox (`enrich`, `caption`, `similar`, `cluster`, `propose`, `export --to`) lets a user (or an LLM agent driving the toolbox) enrich records with location/embeddings/captions, query the library, decide album assignments, and export a final organized photo library.

## Terminology

Two unrelated things are easy to confuse, and earlier versions of the codebase used "sidecar" for both. The codebase now keeps them strictly distinct:

- **Sidecar** — Google Takeout's per-asset `.json` files. Read-only input to `import`. Parsed by `stores/sidecar.py:read_sidecar()`. Represented in `IngestEntry.sidecar` as a `SidecarMatch` dataclass holding the matched path + confidence score.
- **Record** — what the library knows about one media file: a row of the `records` view in the library's database, `<library>/.pixelkasten/library.db`. Canonical per-asset state across the lifecycle: written by `emit`, enriched by `enrich`/`caption`/`propose`, read by `export`. The constants are `RECORDS_DIR` and `DATABASE` in `configuration.py`; `stores/database.py` has the schema and opens the database; the rest lives in `stores/record/` — the `Record` model (in `types.py`), plus `read_record`, `read_records`, and `records_dir_home` (walks up from any file to find its enclosing library) in `record.py`.

Rows in the library's database are records. Files that Google wrote are sidecars. The word never refers to both in code or docs.

## Guiding principles

### 1. Correctness and transparency

It is critical that the tool updates the correct media files with the correct metadata and never loses user data. Changes must only be applied to copies. Original source files are never modified in place. If the tool has low confidence in any change, or if errors occur during processing, this must be communicated to the user.

#### 1.1. Do not overwrite existing data

If a media file already contains the relevant native metadata, it MUST NOT be updated. Always read and parse existing metadata before deciding to write.

#### 1.2. Validate input data

Invalid data from the Google Takeout `.json` sidecar must be ignored. For example, if `geoData.latitude` or `geoData.longitude` are `0`, `0.0`, or `None`, skip geo-data entirely. Sidecar rejects either-zero (Google placeholder); disk EXIF rejects only both-zero.

#### 1.3. Use native tags & correct formatting

Metadata MUST be written to the correct native tags for each file format (EXIF for JPEG, QuickTime for MOV, etc.), and the value MUST be formatted to that tag's standard. The JSON sidecar provides `photoTakenTime.timestamp` (UTC Unix epoch) and `geoData` (signed decimal lat/lon/alt).

#### 1.4. Maintain transparency

Log outcomes of different phases and report file statuses: matched, skipped (with reason), unmatched pairs.

### 2. Prioritize simplicity

Minimize third-party dependencies. Any added dependency should be justified.

### 3. Ensure testability

All code changes must be covered by unit and/or integration tests. Tests must be reliable, reproducible, and fast. No dependencies on long-running tools like LLMs or VLMs. Mock external services where needed.

### 4. Privacy

User data must never leave the device. All processing, including AI-powered categorization, happens offline using local models. No cloud API calls, no telemetry, no network requests.

## Architecture

The project is a uv workspaces monorepo: `packages/core` contains command modules, the import pipeline, and shared utilities with no UI dependencies; `packages/cli` is a thin typer + rich consumer that wires up progress, hooks, and reporting.

A simple `core/` and `cli/` directory split inside one package would not be enough. uv workspaces enforce the dependency boundary at install time, so core can never accidentally import typer or rich. This matters because the CLI should not be the only frontend. A web UI or desktop app should be able to import core directly without pulling in CLI dependencies.

### Source layout

```
packages/core/src/pixelkasten/
  configuration.py    # IngestOptions, EnrichOptions, ExportOptions, ProposeOptions + RECORDS_DIR / DATABASE / EMBEDDINGS_* constants
  types.py            # Status enum — types shared across command pipelines
  handlers/           # format-specific metadata handlers (EXIF, QuickTime, shared)
  commands/           # user-facing operations
    ingest/           # multi-stage pipeline (CLI: `pixelkasten import`)
      __init__.py     # exports ingest() + Ingest
      types.py        # IngestEntry + its sub-dataclasses + Ingest (the pipeline state)
      stages/         # scan, link, dedupe, reconcile, group, emit, report
    enrich/           # multi-stage command (read, geocode, embed, emit)
    export/           # multi-stage command (read, plan, emit)
    caption.py check.py cluster.py propose.py similar.py
  tools/              # wrappers around external tools & services (installed/loaded separately)
    exiftool.py ffmpeg.py ollama.py clip.py
  stores/             # disk I/O for the working library's artifacts (its model + persistence)
    database.py       # the library's SQLite database: schema, create_database / open_database
    record/           # what the library knows about one media file
      record.py       # read_record / read_records + records_dir_home (finds the library of a file)
      types.py        # Record + Album models
    library/          # working-library walk shared by enrich + export
      library.py      # read_library (the walk)
      types.py        # Library / LibraryEntry
    sidecar.py        # Google Takeout sidecar parser
    embeddings.py     # embeddings.npy I/O + path helpers (embeddings_npy_path, etc.)
  utils/              # generic, domain-free helpers (no disk I/O of library artifacts)
    album.py          # album-name validation + proposed_album conflict detection (propose, check, export)
    dates.py pil.py progress.py
```

Commands live under `commands/`. Multi-stage commands use a package: `ingest` has its orchestrator in `commands/ingest/ingest.py` and stages under `commands/ingest/stages/`; `enrich` and `export` follow the same shape (orchestrator + `types.py` + `stages/`) and share their working-library walk via `stores/library` — `read_library` returns typed library entries with a media path and its `Record` plus the files/records that didn't pair, and each command maps those entries onto its own state type. The remaining commands — `caption`, `cluster`, `propose`, `similar` — are single-file modules. The Python module is named `ingest` (not `import`) because `import` is a reserved keyword; the CLI command name `pixelkasten import` is independent of the Python module name. Wrappers around external tools and services (`exiftool`, `ffmpeg`, `ollama`, `clip`) live under `tools/`; the disk I/O for the working library's artifacts (its `Record`/`Library` models + persistence) lives under `stores/`, but a SQL statement that only one command needs stays in that command; generic domain-free helpers (including pure validation like `album`) live under `utils/`.

### Import pipeline

Processing photos requires multiple steps (scanning, matching sidecars, deduplicating, reading EXIF, grouping, emitting) that must happen in order. The pipeline tracks all work in a single in-memory manifest that each stage reads from and enriches. Stages are decoupled: each reads fields that upstream stages wrote, without needing to know about the stages themselves. Only the final `emit` stage touches the filesystem (and reconcile reads it). This is what makes `--dry-run` possible (just skip emit), makes the pipeline safe to retry (a failed stage leaves disk untouched), and keeps tests simple (assert on manifest state).

```
scan → link → dedupe → reconcile → group → emit
```

- `scan` walks the source and partitions files into media, metadata (Takeout sidecars), and album marker files.
- `link` matches each media file to its Google Takeout sidecar (Takeout mode only). Archive mode short-circuits the matching but still populates `source`: files in subfolders become `Source(type="album", folder=<parent path>)`, files at the source root stay `Source(type="loose")`. Folder names propagate as album hints for the agent and the export. Each folder is its own album, so two folders with the same name stay two albums. In Takeout mode, `folder` is the folder name alone, because a large Takeout comes in parts and each part repeats the album folder.
- `dedupe` hashes files and keeps unique files. In both modes, an identical-content group containing both `album` and `loose` entries retains every copy of the type selected by `--prefer` (default: `album`) and omits the other type from the working library. Uniform all-album or all-loose groups retain every copy, preserving cross-album / cross-folder organization and also retaining identical loose files at an archive's source root. `DedupeResult.DELETE` means omission from the output, never deletion of a source file. `--skip-dedupe` bypasses this filtering.
- `reconcile` reads disk EXIF, compares with sidecar data (when present), and queues `write_tags` for any metadata missing from disk. Always runs.
- `group` assigns a `group_id` (uuid4 hex) to each keeper, and the files of one group become one photo in the library, so an album decision covers all files of one logical asset. Takeout mode buckets by shared sidecar — Live Photo image+video, edited variants, and Motion Photos all share a sidecar in Takeout. Archive mode buckets by `(directory, stem)` where `stem` is the literal `basename-without-extension`; Live Photo image+video and RAW+JPEG captures group via shared stem. Edit pairs aren't recognized in archive mode — filename conventions like `-edited` don't generalize across sources. Use `--from-takeout` for Takeout content to get edit pairing via sidecars.
- `emit` writes the working library: `<dst>/<file_id>.<ext>` for each file (a fresh uuid4 hex per file — filenames are independently unique), and its record in `<dst>/.pixelkasten/library.db`. The entry's `group_id` becomes the `photo_id`, so downstream commands (`propose`, `export`) recover group membership from records rather than filenames. Each record is saved right after its file is copied, so an import that stops leaves a library with the files copied so far. In Takeout mode, queued `write_tags` are applied via exiftool to the destination copy. Unsupported file formats are skipped (not emitted).

Each run is a full run: there is no checkpoint or resume.

The link stage is complex enough to have its own documentation; see `docs/takeout.md` for Google Takeout's filename-truncation quirks.

### Working library layout

```
<destination>/
  3f2a1b8cdef01234567890abcdef01230.heic   # one file (unique uuid4 hex stem)
  9d7e4f02ab12c34d5e67f89012345678.mov     # group sibling — different filename,
                                           # same photo_id in its record
  bbe90b6fd17f468c86da78ab484fd469.jpg     # singleton
  ...
  .pixelkasten/
    library.db                             # the records (SQLite)
    report.csv                             # per-file CSV summary of the run
```

Filenames are independent uuid4 hex strings — even members of the same logical group don't share a stem. Group membership lives in each record's `photo_id`. This makes filename collisions impossible by construction (no `_N` suffixes) and lets group siblings share an extension cleanly (an HEIC + its `-edited.heic` variant from Takeout both land as their own uuid-named files with one shared `photo_id`).

### Database schema

`stores/database.py` has the schema of `library.db`. It has three tables:

- `albums`: the folders from the import and the albums from `propose`. Two albums can have the same name, so the ID tells them apart.
- `photos`: one row for each logical asset (Live Photo image + video, edited variant), with its album from the import and its proposed album. The files of a photo always go to one album, because the album belongs to the photo.
- `files`: one row for each media file.

To read, use the `records` view. It has one row for each file, and a proposed album wins over the album from the import:

| Column | Written by | Value |
|---|---|---|
| `name` | `import` | filename in the library |
| `photo_id` | `import` | uuid4 hex shared by all files of one photo |
| `date` | `import` | such as `2024-06-01 14:30:22`, or `NULL` |
| `latitude`, `longitude`, `altitude` | `import` | signed decimal degrees and meters, or `NULL` |
| `city`, `region`, `country` | `enrich` (reverse geocode) | such as `Berlin`, `Berlin`, `DE`, or `NULL` |
| `caption` | `caption` (VLM) | one short string, or `NULL` |
| `album_id`, `album` | `import`, `propose` | ID and name of the album for the export; `NULL` for loose files |
| `proposed_album_id` | `propose` | ID of the album the agent chose, or `NULL` |

- `date` is used for export naming. Reconcile collects native EXIF/QuickTime metadata dates and filesystem creation/modification fallbacks, puts the Takeout sidecar timestamp first when the native primary timestamp is missing, and `emit` saves the first date. A date that does not exist, such as `0000:00:00 00:00:00`, counts as missing. Filesystem dates are not confirmed capture dates. When there is no usable date, `Record.require_date()` makes export fail. The text has the format of SQLite's own date functions, so a query can compare it with `datetime(...)`.
- An album from the import has the name of the Takeout album folder, or of the immediate parent folder in an archive. Its ID is a hash of the folder, so a second import of the same folder adds to the same album.

Each command updates only its own columns, in a short transaction. Never keep the database open while a model runs or files are copied, because other commands wait for it.

There is no code for libraries from older versions. When the schema changes, the user imports the source again.

### The toolbox

Beyond `import`, the CLI exposes a small set of commands that the agent (or a human) can use to enrich, query, and export the working library:

| Command | Purpose | Writes to |
|---|---|---|
| `pixelkasten enrich <library>` | Bulk reverse-geocode + CLIP embed every asset. Each run is a full run — re-geocodes and re-embeds every asset, overwriting prior output (no resume). | Records, `.pixelkasten/embeddings.npy` |
| `pixelkasten caption <path>` | On-demand VLM caption for one asset. Cached in the record; `--force` to re-caption. | One record |
| `pixelkasten similar <path> [--k N]` | k-NN over `embeddings.npy` by cosine. | Stdout (JSON) |
| `pixelkasten cluster [paths…]` | HDBSCAN over a scoped slice of embeddings. Reads paths from args or stdin. | Stdout (JSON) |
| `pixelkasten propose [paths…] --album <name>` / `--id <ID>` / `--clear` | Put files and their group siblings into one album. One call is one album, so pass all its files together. `--album` stops when another album has the name: use `--id` to add to that album, or `--new` to make another one. Reads paths from args or stdin. | Records |
| `pixelkasten check <library>` | Report `proposed_album` conflicts (group members disagreeing) and invalid album names as JSON; exits non-zero when any are found. It does not validate dates or guarantee that `export` will succeed. | Stdout (JSON) |
| `pixelkasten export <library> --to <dst>` | Export the working library to an organized photo library. Reads records, resolves albums by fallback chain (proposed album → album from the import → date-driven year folder), copies into year/album folders. | Files at `<dst>` |

### Export library layout

`export` writes the user-facing organized photo library:

```
<dst>/
  2024/
    20240615-Wedding/                    # album: <YYYYMMDD>-<album_name>
      20240615-143022.heic
      20240615-143022.mov                # group sibling, same timestamp, diff ext
    20240620-100530.jpg                  # loose file in year folder
    20240620-100530-1.jpg                # -N suffix on collision (unrelated assets)
```

Every successfully exported file lands in a `<YYYY>/` year folder; `export` requires a date in each paired record. Import can find no date, and `Record.require_date()` raises during planning for those records, before any export copies are written. There is no undated-root fallback.

Every album gets its own folder, also when two albums have the same name. The one exception is two albums with the same name and the same first day: they share a folder.

The export is regenerable from the working library + record decisions. The working library is never modified by `export`.

### Agent integration

A sample agent skill file lives at `docs/SKILL.md`. It is not auto-installed — users who want to drive pixelkasten from Claude Code copy or adapt it into their own agent configuration. The agent reads records (via the `sqlite3` command), runs the toolbox commands on demand, and proposes albums via `propose`.

### Handlers

Different media formats store metadata in incompatible ways: EXIF tags for images (JPEG, HEIC, PNG) and QuickTime tags for video (MP4, MOV). The tag names differ, the value formats differ, and the GPS encoding differs. Handlers encapsulate all of this behind a common interface (`read_tags`, `parse()`, `timestamp()`, `geo()`), so pipeline stages work with metadata without knowing the underlying format. Adding a new format means registering a new handler; nothing else in the pipeline changes. Formats without an explicit handler (e.g., `.mkv`, `.avi`) are skipped and reported in the final summary.

## Dependencies

Python 3.12+ and uv are required to run the project. The following must be installed separately at the OS level:

- **exiftool** — required for all runs of `import`. Used by `reconcile` (read EXIF) and `emit` (write EXIF in Takeout mode). Install: `brew install exiftool`.
- **ffmpeg + ffprobe** — required when `enrich` or `caption` touches videos (`.mp4`, `.mov`). Used to extract N evenly-sampled frames. Install: `brew install ffmpeg`.
- **Ollama** with a vision model (default: `gemma4:e4b`) — required only for `caption`. Run `ollama serve` and `ollama pull gemma4:e4b` once.
- **sqlite3** (the command-line tool) — required only for the agent, to read the library. macOS has it. On other systems, install it, such as with `apt install sqlite3`. The code itself uses Python's `sqlite3` module.

All Python dependencies (open-clip-torch, scikit-learn, numpy, ollama, reverse_geocoder, pillow-heif, ruff, pytest) are managed by uv. Run `uv sync` to install them. Note that CLIP weights (~890MB) and the reverse_geocoder data file are downloaded on first use and cached locally; thereafter the toolbox operates offline.

`uv.lock` must only have links to PyPI, so that everyone can install the project. The `[[tool.uv.index]]` setting in the root `pyproject.toml` makes sure of that, so don't remove it.

## Useful commands

```bash
# CLI usage and all available options
uv run pixelkasten --help

# Run all tests
uv run pytest -v

# Lint
uv run ruff check packages/

# Format check
uv run ruff format --check packages/

# Type check, also of the tests
uv run pyright
```

## Code conventions

### Design priorities

Three principles, applied in this order when they conflict:

1. **Correctness.** The code does what it claims; edge cases are handled at boundaries (user input, external APIs); tests cover the observable contract.
2. **Simplicity.** The minimum code that solves the problem. No speculative features, no abstractions for single-use code, no defensive logic for impossible scenarios.
3. **Readability.** Code is easy to follow on a first read by someone who hasn't seen it before.

When in doubt: correct beats simple beats clever.

### Function granularity

A function should represent a coherent unit of work — something a reader can hold in their head as one concept. Two failure modes to avoid:

- **Too small:** a function whose body is one or two lines, called from one place, with a name that's basically a synonym for what the code does. The wrapping adds reading hops without adding meaning.
- **Too big:** a function whose body covers multiple distinct phases (load → transform → format → write). The reader has to mentally segment it; helpers per phase would let them follow the orchestration top-to-bottom.

The right cut is "does this name describe a step in the algorithm's narrative?" If yes, it earns the helper. If you'd just be naming a line, leave it inline.

### Style

#### Clarity over conciseness

Avoid inline ternaries and dense one-liners when a local variable would be more readable:

```python
# Bad — hard to parse
return {
    "timestamp": photo_taken_time.get("timestamp") if photo_taken_time else None,
    "geo": geo,
}

# Good — explicit and readable
timestamp = photo_taken_time.get("timestamp") if photo_taken_time else None
return {"timestamp": timestamp, "geo": geo}
```

#### Type annotations and imports

All public functions should have full type annotations. Always use proper imports for type annotations — never use string annotations (e.g., `"PipelineOptions"`) as a workaround. If an import would cause a circular dependency, fix the dependency structure instead. Imports for heavy dependencies (torch, sklearn, ollama) are deferred inside functions. This is not just about startup speed. A user running only `import` and `export` should not pay the cost of loading CLIP or the Ollama client; those are reserved for `enrich`, `caption`, `similar`, and `cluster`. Deferred imports keep the lightweight paths lightweight.

#### Comments and docstrings

Comments should explain *why*, not *what*. Don't restate what the code already says. Keep comments as single-line inline comments above the relevant line. Docstrings should focus on design intent, invariants, and non-obvious constraints — not mechanical parameter/return descriptions that duplicate the type annotations.

Non-trivial logic warrants a comment. The "don't comment what the code already says" rule can read as "don't comment at all," which under-corrects. When the *why* isn't obvious from the code — a non-trivial algorithm, a workaround for a quirk, a constraint that isn't visible in the local scope — add a one-line comment above the relevant line. Default to no comment when the code is self-explanatory; default to a comment when it isn't.

#### Visual grouping

Inside a function, separate semantically distinct blocks (load → filter → transform → write) with a single blank line. The visual break is a low-cost reading aid; functions without it tend to fuse steps in the reader's mind.

#### None handling

Never coerce `None` to a default value with `or` (e.g., `destination = options.destination or ""`). Handle `None` explicitly — either check and branch, or assert non-`None` when the pipeline guarantees the value is set.

#### os.path only — no pathlib

All path manipulation MUST use `os.path`. Do not use `pathlib.Path` anywhere in the codebase. The link stage requires `os.path` because pathlib normalizes Pixel mode tags like `.MP`/`.NIGHT` that look like extensions (e.g. `photo.MP.jpg`) and duplicate markers `(1)`, which breaks Takeout filename parsing. All other stages use `os.path` for consistency. File paths are represented as plain strings throughout the pipeline — in `IngestEntry`, in function signatures, and in return values.

#### Typing at boundaries

Stages are the type boundary, not individual functions within a stage. Internal helpers (exiftool, sidecar, handlers) can freely use raw dicts — they never leave the stage. But when a stage writes to `IngestEntry`, it must use the typed structures from `commands/ingest/types.py` (e.g., `Geo`, `Metadata`, `Dedupe`). This keeps typing focused where it matters (the manifest contract between stages) without fighting Python's dynamic nature inside stage internals.

#### Stage structure

Each mutating stage follows the same shape: filter keepers, iterate entries, try/except per entry, set the stage's field on `IngestEntry`. The try body should be extracted into a private helper that returns the per-entry outcome type — this keeps the main function flat and the per-entry logic testable. See `_resolve` in reconcile and `_emit_entry` in emit for examples.

#### Batching shape

For loops that slice work into constant-size batches and call an external service once per batch:

- **Inline the per-batch work** when it's a single external call followed by simple result handling (one example: `reconcile`'s exiftool batch).
- **Extract a `_batch(...)` helper** when error handling diverges between per-file failures and per-batch failures, or when the per-batch body grows beyond a handful of lines (one example: `enrich`'s `_embed_image_batch`, where a per-file PIL decode failure marks just that entry and the batch continues, but a per-batch CLIP failure is fatal and propagates).

Either shape is fine on its own; the divergence has a reason, but a fresh reader shouldn't have to guess at it.

#### When to use a typed options dataclass

Commands that take more than two or three inputs, or whose options round-trip through hooks / UI layers, get a typed dataclass in `configuration.py` (e.g., `IngestOptions`, `EnrichOptions`, `ExportOptions`). Commands with one or two scalar arguments don't — adding a dataclass for two scalars is ceremony. When in doubt, count the arguments and the layers they cross.

### Reporting and output

One pattern, one place. **All terminal rendering lives in `packages/cli/src/pixelkasten_cli/render.py`.** Every command has exactly one public renderer there, named `render_<command>(console, value, *extras) -> None`. `value` is what the command returned; `*extras` are whatever else the renderer needs (typically the command's `options`). The CLI's job per command is mechanical: build options, call the core function, pass the return value (and options when the renderer needs them) to the matching renderer.

```
commands/<x>.py → return value → cli.py → render_<x>() in render.py → console
```

Each multi-stage command (`ingest`, `enrich`, `export`) threads a single state object through its stages and returns it directly — `Ingest`, `Enrich`, and `Export`, each in its command's `types.py`. There is no separate result type: the end-of-run state *is* what the renderer consumes, so per-asset data and run output live on one object and counts are derived at render time (never stored as counters). Trivial returns (a string for `caption`, an `Album` for `propose`) stay as they are. Don't invent a new dataclass for two scalars.

**State objects don't duplicate option fields.** If a renderer needs an option's value (e.g. `dry_run`), it takes the `options` object as an extra renderer argument. That keeps the state focused on what the run actually *produced* and avoids the ambiguity of two sources of truth for the same field.

Two output channels exist, and the distinction is load-bearing:

- **`console.print` (Rich)** — human-styled tables, banners, errors. Used by every renderer for human-output commands.
- **`typer.echo`** — machine-readable stdout for piping. Used by `render_similar` and `render_cluster` (JSON), plus `render_caption` (single string) and `render_propose` (one-line confirmation). Renderers in this group still take a `console` argument for signature uniformity; they ignore it.

When you're looking for "how does X get displayed", grep `render.py` for `render_x`. That's the only place.

### Testing

Tests use pytest. Test names should describe observable behavior, not implementation details. Treat functions as black boxes and verify what you can observe externally (e.g., `test_does_not_perform_disk_operations_when_manifest_is_empty`, not `test_filters_out_entries_marked_for_deletion`).

Every assertion should have a descriptive comment explaining what it verifies:

```python
def test_queues_timestamp_write_when_missing_from_disk(self):
    manifest = [_entry("/tmp/image.jpg", "/tmp/image.json")]
    reconcile(manifest, make_options())

    # Verify entry was marked for processing
    assert manifest[0].metadata.status == Status.PROCESSED

    # Verify at least one tag was queued for writing
    assert len(manifest[0].metadata.write_tags) >= 1

    # Verify timestamp was prepended to dates
    assert manifest[0].metadata.dates[0] == "2023-01-01T12:00:00"
```

Keep test setup minimal. If the code under test doesn't reach a function, don't mock it.

Build a library with `make_library` and read it with `read_record`, both in `packages/core/tests/helpers.py`, so that a test does not have to know how the library is stored.

#### Tests follow source

The directory structure under `packages/core/tests/` mirrors `packages/core/src/pixelkasten/`. When a source file moves or splits, the corresponding test file moves or splits the same way. This makes "where does the test for X live?" answerable by following the same path.

#### Unit vs integration tests

Unit tests cover a single module's observable behavior. Integration tests cover **contracts between modules** — when module A's outputs feed module B's assumptions, the contract is integration territory. If three unit tests each happen to land on a happy path that bypasses a shared edge case (e.g., a filename-collision suffix that downstream code doesn't recognize), no unit test will catch the bug; the integration test that exercises the full chain will.
