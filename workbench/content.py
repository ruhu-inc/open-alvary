"""Acts, machine readings and reviewed content for the workbench.

A page's machine reading becomes a list of editable units. A reviewer's page revision replaces
that list wholesale; the final content of an Act is, page by page, the latest revision if there
is one and otherwise the machine reading. Flags come from the reconciled reading and are
identified by page, position and text, so a resolution survives reloads.
"""

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from ingestion import cited_names, first_collection, layout_parser, native, render
from workbench.store import canonical_json

KINDS = {"heading", "paragraph", "list_item", "table"}
MARK_TYPES = {"bold", "italic", "underline", "superscript", "subscript"}
CELL_STATES = {"illegible", "unsupported"}
MATERIALS = {
    "operative_tables": "Tables match the gazette cell by cell; a cell that cannot be read is marked, not guessed",
    "amounts": "Amounts and figures match",
    "dates": "Dates match",
    "negations": "Negations (not, no, unless, except) are intact",
    "cross_references": "Section and Act cross-references match",
    "identity_citation": "Title, number, year and citation match",
}
# The same checks worded for a court's decision, which has no gazette, sections or number of its own.
JUDGMENT_MATERIALS = {
    **MATERIALS,
    "operative_tables": "Tables match the official text cell by cell; a cell that cannot be read is marked, not guessed",
    "cross_references": "References to laws, cases and the judgment's own paragraphs match",
    "identity_citation": "Case name, suit number, court and date match",
}


# A document whose text is held (words masked in the source): its details alone are approved.
DETAILS_ONLY_MATERIALS = {
    "identity_citation": "Case name, suit number, court and date match the official source",
    "text_held": "The text is not approved: it stays held until a complete copy is obtained",
}


# A record with names withheld: the approver confirms what the catalogue will show, not only the details
# (operations.publish.published_wording; findings 2026-11-16, item 32).
WITHHELD_WORDING = {
    "withheld_wording": "The title, citation, summary and other names, as shown for publication, name no one "
    "whose name is withheld",
}


def materials_for(act: dict, withheld: bool = False) -> dict:
    """The checks an approver confirms, worded for the document's kind (the keys are always MATERIALS',
    but for a document whose text is held, approved on its details alone), and the published wording
    when names are withheld."""
    if act.get("text_held"):
        found = DETAILS_ONLY_MATERIALS
    else:
        found = JUDGMENT_MATERIALS if act.get("type") in {"judgment", "ruling"} else MATERIALS
    return {**found, **WITHHELD_WORDING} if withheld else found


COLLECTION_ID = re.compile(r"[a-z]{2}-[a-z0-9-]{3,120}")


def extra_collections(unreadable: list | None = None) -> list[tuple[dict, Path]]:
    """Further collections to review beside the first, named in ALVARY_REVIEW_COLLECTIONS (separated by
    the path separator): a folder holding its manifest.json and its documents' readings and PDFs, or
    a place in the corpus store, a Cloud Storage bucket ("gs://open-alvary-corpus/collections/rw/")
    or an Azure Blob container ("az://<storage-account>/<container>/collections/rw/"), whose
    documents are fetched into a private cache the first time they are opened. A document id must
    be a plain slug, so no file outside its folder is reached. With ``unreadable`` a list, a place whose
    manifest cannot be read or checked is added to it as (place, staging, why) instead of raising: the
    workbench then serves its last verified inventory (workbench.inventory, AR23)."""
    from ingestion.corpus_store import split

    out = []
    listed = os.environ.get("ALVARY_REVIEW_COLLECTIONS", "")
    # Separated like PATH (":"), except the colon of a "gs://" or "az://" address.
    for place in filter(None, re.split(r":(?!//)" if os.pathsep == ":" else re.escape(os.pathsep), listed)):
        staging = None
        try:
            if place.startswith(("gs://", "az://")):
                # A bucket by its name; a container by its address, cached under az/<account>/<container>.
                bucket, prefix = split(place)
                staging = cache_root() / bucket.replace("az://", "az/", 1) / prefix
                store = _store(bucket)
                manifest = json.loads(store.get(f"{prefix}manifest.json"))
                staging.mkdir(parents=True, exist_ok=True)
                manifest["_remote"] = {"bucket": bucket, "prefix": prefix}
            else:
                staging = Path(place)
                manifest = json.loads((staging / "manifest.json").read_text())
            for document in manifest["documents"]:
                if not COLLECTION_ID.fullmatch(document["id"]):
                    raise ValueError(f"Invalid document id in {place}: {document['id']!r}")
        except Exception as error:
            if unreadable is None:
                raise
            unreadable.append((place, staging, f"{type(error).__name__}: {error}"[:300]))
            continue
        out.append((manifest, staging))
    return out


def cache_root() -> Path:
    return Path(os.environ.get("ALVARY_REVIEW_CACHE", "private-staging/cache"))


def mirror(place: str) -> Path:
    """The first collection's place in the corpus store, copied into the private cache, for a platform
    that cannot mount a bucket (Azure Container Apps; Cloud Run mounted it read-only): readings and
    other JSON are fetched again at every start, as the mount always showed the latest, and page
    images only when missing. Returns the folder to use as the collection's staging."""
    from ingestion.corpus_store import split

    root = mirror_root(place)
    bucket, prefix = split(place)
    store = _store(bucket)
    for name in store.list(prefix):
        relative = Path(name[len(prefix) :])
        if not relative.parts or ".." in relative.parts or name.endswith("/"):
            continue
        target = root / relative
        if target.exists() and target.suffix != ".json":
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".partial")
        partial.write_bytes(store.get(name))
        partial.replace(target)
    return root


def mirror_root(place: str) -> Path:
    """Where mirror() keeps a place's copy, found without reaching the store."""
    from ingestion.corpus_store import split

    bucket, prefix = split(place)
    return cache_root() / "mirror" / bucket.replace("://", "/", 1) / prefix


_LAST_TRIM_AT = 0.0


def trim_cache(*, min_interval: float = 0.0) -> None:
    """Keep the cache of a deployed workbench (source PDFs, readings, page images fetched from the
    bucket) within ALVARY_REVIEW_CACHE_MB: when it grows past that, the files least recently used
    go until it is back to four fifths. Without the setting the cache is not trimmed."""
    global _LAST_TRIM_AT
    budget = int(os.environ.get("ALVARY_REVIEW_CACHE_MB") or 0) * 1024 * 1024
    root = cache_root()
    if not budget or not root.is_dir():
        return
    now = time.monotonic()
    if min_interval and (now - _LAST_TRIM_AT) < min_interval:
        return
    _LAST_TRIM_AT = now
    files = []
    for path in root.rglob("*"):
        if path.suffix == ".part":
            continue
        if (root / "mirror") in path.parents:  # the first collection stays whole
            continue
        try:
            if not path.is_file():
                continue
            stat = path.stat()
        except FileNotFoundError:
            continue
        files.append((stat.st_mtime, stat.st_size, path))
    total = sum(size for _, size, _ in files)
    if total <= budget:
        return
    for _, size, path in sorted(files):
        path.unlink(missing_ok=True)
        total -= size
        if total <= 0.8 * budget:
            return


_STORES: dict = {}
_STORES_LOCK = threading.Lock()


def _store(bucket: str):
    from ingestion.corpus_store import open_store

    with _STORES_LOCK:
        if bucket not in _STORES:
            _STORES[bucket] = open_store(bucket)
        return _STORES[bucket]


def render_fonts() -> list[str]:
    """Fonts lent to the renderer, read-only: PDFs that do not embed their fonts (Times New Roman,
    Arial) render almost blank without them. ALVARY_RENDER_FONTS names a folder of font files;
    by default private-staging/fonts is used when present."""
    folder = os.environ.get("ALVARY_RENDER_FONTS") or str(first_collection.ROOT / "private-staging" / "fonts")
    return ["-v", f"{folder}:/usr/share/fonts/lent:ro"] if Path(folder).is_dir() else []


def write_whole(path: Path, data: bytes) -> None:
    """Write a file so no reader ever sees part of it: into a temporary file of this write's own in the
    same folder, then moved into place in one step. Two requests fetching the same file each write their
    own (findings 2026-11-16, item 25: they shared one name and cut each other's file short)."""
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


class Library:
    """The collections' documents and their reconciled readings in private staging."""

    def __init__(self, staging: Path | None = None, *, tolerant: bool = False):
        """With ``tolerant``, a collection whose manifest cannot be read is kept in ``unreadable`` instead
        of stopping the start (the workbench, AR23); publishing and the tools build it strict."""
        place = staging or os.environ.get("ALVARY_REVIEW_STAGING") or first_collection.STAGING
        # A place in the corpus store ("az://<account>/<container>/collections/ng/") is mirrored.
        is_place = isinstance(place, str) and place.startswith(("gs://", "az://"))
        self.unreadable: list[tuple[str, Path | None, str]] = []
        if not is_place:
            self.staging = Path(place)
        elif not tolerant:
            self.staging = mirror(place)
        else:
            try:
                self.staging = mirror(place)
            except Exception as error:  # the store is out of reach: the last copy is there, not current
                self.staging = mirror_root(place)
                self.unreadable.append((place, self.staging, f"{type(error).__name__}: {error}"[:300]))
        try:
            self.manifest = first_collection.load_manifest()
        except Exception as error:
            if not tolerant:
                raise
            self.unreadable.append(("first", self.staging, f"{type(error).__name__}: {error}"[:300]))
            self.manifest = {"collection": "first", "documents": []}
        extras = extra_collections(self.unreadable) if tolerant else extra_collections()
        self.collections = [(self.manifest, self.staging), *extras]
        # Built once: a corpus collection lists tens of thousands of documents.
        self._documents = [
            {
                **document,
                "jurisdiction": document.get("jurisdiction") or manifest.get("jurisdiction"),
                "collection": manifest.get("collection"),
            }
            for manifest, staging in self.collections
            for document in manifest["documents"]
            if manifest.get("_remote") or (staging / f"{document['id']}.reading.json").exists()
        ]
        self._index = {d["id"]: d for d in self._documents}
        self._places = {
            document["id"]: (manifest, staging)
            for manifest, staging in self.collections
            for document in manifest["documents"]
        }
        self._details: dict[str, dict] = {}
        self._unassessed: set[str] = set()
        self._lock = threading.Lock()

    def documents(self) -> list[dict]:
        """Documents of any type in the collections that have a reconciled reading, as listed in
        their manifests (the details only a document's own page needs are left out)."""
        return self._documents

    def rereaders(self) -> dict[str, Callable[[], dict]]:
        """For each collection, how to read its manifest again from its file or bucket (the inventory's
        watermark), by the key workbench.inventory names it with."""
        from workbench.inventory import source_key

        def first():
            return first_collection.load_manifest()

        def remote(bucket, prefix):
            return lambda: json.loads(_store(bucket).get(f"{prefix}manifest.json"))

        def local(staging):
            return lambda: json.loads((staging / "manifest.json").read_text())

        found = {}
        for index, (manifest, staging) in enumerate(self.collections):
            where = manifest.get("_remote")
            found[source_key(staging)] = (
                first if index == 0 else remote(where["bucket"], where["prefix"]) if where else local(staging)
            )
        return found

    def adopt(self, rows: dict[str, dict], sources: dict[str, dict]) -> None:
        """Serve the verified generation (workbench.inventory: its documents by ID, each with the
        collection it came from, and what each collection's manifest said besides its documents) instead of
        what the manifests list now. A collection that cannot be read now, or was left out, is found where
        the generation recorded it, its bucket included."""
        by_key: dict[str, list[dict]] = {}
        for doc_id in sorted(rows):
            by_key.setdefault(rows[doc_id]["collection"], []).append(rows[doc_id]["entry"])
        self.collections = [
            ({**(sources.get(key) or {}).get("header", {}), "documents": documents}, Path(key))
            for key, documents in by_key.items()
        ]
        self._documents = [rows[doc_id]["entry"] for doc_id in sorted(rows)]
        self._index = {e["id"]: e for e in self._documents}
        self._places = {
            document["id"]: (manifest, staging) for manifest, staging in self.collections
            for document in manifest["documents"]
        }  # fmt: skip

    def keep_one(self, rows: dict[str, dict]) -> None:
        """One document per ID, from the collection the verified generation chose (the first that has its
        reading); the others that list it are reported by workbench.inventory."""
        from workbench.inventory import source_key

        places = {source_key(s): (m, s) for m, s in self.collections}
        seen, kept = set(), []
        for document in self._documents:
            doc_id = document["id"]
            if doc_id in seen:
                continue
            seen.add(doc_id)
            chosen = rows.get(doc_id)
            if chosen is not None and chosen["collection"] in places:
                document = chosen["entry"]
                self._places[doc_id] = places[chosen["collection"]]
            self._index[doc_id] = document
            kept.append(document)
        self._documents = kept

    def has(self, act_id: str) -> bool:
        return act_id in self._index

    def listed(self, act_id: str) -> dict:
        """A document as its manifest lists it (no details fetched): for titles and links."""
        return self._index[act_id]

    def _where(self, act_id: str) -> tuple[dict, Path]:
        try:
            return self._places[act_id]
        except KeyError:
            raise KeyError(act_id) from None

    def manifest_for(self, act_id: str) -> dict:
        return self._where(act_id)[0]

    def staging_for(self, act_id: str) -> Path:
        return self._where(act_id)[1]

    def _here(self, act_id: str, suffix: str) -> Path:
        """A document's file in its folder; from the bucket, fetched into the cache the first time.
        A source PDF is cached once under its own name: the language versions and annexes of one
        Gazette issue share it."""
        manifest, staging = self._where(act_id)
        path = staging / f"{act_id}{suffix}"
        remote = manifest.get("_remote")
        if remote:
            entry = self._index[act_id]
            # A corpus collection keeps each source file's documents in its own folder ("objects").
            objects = entry.get("objects", "")
            source = entry.get("source_object") if suffix == ".pdf" else None
            path = (
                staging / "sources" / Path(source).name if source else staging / objects / f"{act_id}{suffix}"
            )
            if path.exists():
                os.utime(path)  # recently used: kept when the cache is trimmed
            else:
                store = _store(remote["bucket"])
                data = (
                    store.get(source) if source else store.get(f"{remote['prefix']}{objects}{act_id}{suffix}")
                )
                path.parent.mkdir(parents=True, exist_ok=True)
                write_whole(path, data)
                trim_cache(min_interval=30.0)
        return path

    def act(self, act_id: str) -> dict:
        """A document with its details (the details suggested from its text, the issue it was
        printed in), which a corpus collection keeps beside it in <id>.document.json."""
        found = self._index.get(act_id)
        if found is None:
            raise KeyError(act_id)
        with self._lock:
            cached = self._details.get(act_id)
        if cached is None:
            details: dict = {}
            manifest, staging = self._where(act_id)
            local = staging / f"{act_id}.document.json"
            remote = manifest.get("_remote")
            if local.exists():
                details = json.loads(local.read_text())
            elif remote:
                objects = found.get("objects", "")
                cached_file = staging / objects / f"{act_id}.document.json"
                if cached_file.exists():
                    try:
                        os.utime(cached_file)
                    except OSError:
                        pass
                    details = json.loads(cached_file.read_text())
                else:
                    name = f"{remote['prefix']}{objects}{act_id}.document.json"
                    store = _store(remote["bucket"])
                    if hasattr(store, "get_optional"):
                        raw = store.get_optional(name)
                    else:
                        raw = store.get(name) if store.exists(name) else None
                    if raw is not None:
                        cached_file.parent.mkdir(parents=True, exist_ok=True)
                        write_whole(cached_file, raw)
                        trim_cache(min_interval=30.0)
                        details = json.loads(raw)
            with self._lock:
                if len(self._details) >= 1000:  # a bounded cache: drop the oldest (on-disk cache backs it)
                    self._details.pop(next(iter(self._details)))
                self._details[act_id] = details
                cached = details
        # The names its reader suggested as cases and laws are cited (Nigeria's, in English): collections
        # prepared before 2026-11-16 hold them in the capitals they are printed in.
        return cited_names.cited_document({**found, **cached})

    def provenance(self, act_id: str) -> dict:
        """How and when the original file was retrieved (written by the fetch step)."""
        try:
            path = self._here(act_id, ".provenance.json")
        except Exception:  # noqa: BLE001 - provenance is shown when there is some
            return {}
        return json.loads(path.read_text()) if path.exists() else {}

    def web_page(self, act_id: str) -> bool:
        """Whether the document was published as a web page (a National Industrial Court judgment): it
        has no PDF and no page images; the reviewer compares it with the official page itself."""
        return self._index[act_id].get("media_type", "application/pdf") != "application/pdf"

    def has_original(self, act_id: str) -> bool:
        """Whether the original file can be served, without fetching it: a corpus collection's PDF is
        in the bucket by design; a collection in private staging has it only where it was kept
        (its upload to a deployed workbench carries page images, not PDFs). A web page is never served
        here: it carries the site's own scripts, and its address is given instead."""
        manifest, _ = self._where(act_id)
        if self.web_page(act_id):
            return False
        if manifest.get("_remote"):
            return True
        try:
            return self._here(act_id, ".pdf").exists()
        except Exception:  # noqa: BLE001 - an unreadable place has no original to offer
            return False

    def original(self, act_id: str) -> Path:
        self.act(act_id)
        if self.web_page(act_id):
            raise FileNotFoundError(
                "This document was published as a web page: compare it with the official source"
            )
        path = self._here(act_id, ".pdf")
        if not path.exists():
            raise FileNotFoundError(act_id)
        return path

    def original_check(self, act_id: str, recorded: str | None) -> str:
        """What the original file's own bytes say of it, read afresh each time it is asked (KR-AP-01, F10):
        ``same`` as the file that was retrieved; ``other``; ``not_held``, where this workbench has only the
        pictures of its pages (a collection prepared here is uploaded without its PDFs) or the document was a
        web page; or ``no_record``, where nothing says what was retrieved."""
        if self.web_page(act_id) or not self.has_original(act_id):
            return "not_held"
        if not recorded:
            return "no_record"
        with self._here(act_id, ".pdf").open("rb") as file:
            held = hashlib.file_digest(file, "sha256").hexdigest()
        return "same" if held == recorded.strip().lower().removeprefix("sha256:") else "other"

    def reading(self, act_id: str) -> dict:
        """The reconciled reading, each page with its text-layer evidence as page["native"] where
        <id>.native.json holds evidence still bound to it (ingestion/native.py), and its units as
        page["units"] where the document's rules lay them out (workbench/page_layout.py)."""
        act = self.act(act_id)
        found = json.loads(self._here(act_id, ".reading.json").read_text())
        return lay_out(act, native.attach(found, self.native_evidence(act_id)))

    def native_evidence(self, act_id: str) -> dict | None:
        """The text-layer evidence beside a document's reading, if it has been assessed."""
        manifest, staging = self._where(act_id)
        remote = manifest.get("_remote")
        if not remote:
            path = staging / f"{act_id}.native.json"
            return json.loads(path.read_text()) if path.exists() else None
        with self._lock:
            if act_id in self._unassessed:
                return None
        objects = self._index[act_id].get("objects", "")
        cached_file = staging / objects / f"{act_id}.native.json"
        if cached_file.exists():
            try:
                os.utime(cached_file)
            except OSError:
                pass
            return json.loads(cached_file.read_text())
        name = f"{remote['prefix']}{objects}{act_id}.native.json"
        store = _store(remote["bucket"])
        if hasattr(store, "get_optional"):
            raw = store.get_optional(name)
            if raw is None:
                with self._lock:
                    self._unassessed.add(act_id)  # asked once: a listing reads many documents
                return None
            cached_file.parent.mkdir(parents=True, exist_ok=True)
            write_whole(cached_file, raw)
            trim_cache(min_interval=30.0)
            return json.loads(raw)
        if not store.exists(name):
            with self._lock:
                self._unassessed.add(act_id)  # asked once: a listing reads many documents
            return None
        return json.loads(self._here(act_id, ".native.json").read_text())

    def image(self, act_id: str, page: int) -> Path:
        """A legible page image (150 dpi), rendered once: in the sealed tools container here; in a
        deployed workbench, by the page renderer, a service holding no secrets (ALVARY_RENDER=service,
        ingestion/render.py), and never in the workbench itself; or, where the workbench's own container
        is the sandbox (ALVARY_RENDER=direct), by pdftoppm there. Images of a corpus collection's pages
        are shared by the documents of one source file and kept in the bounded cache. A collection in
        private staging uses the images prepared beside its readings, and needs the PDF only to render
        one that is missing: its upload to a deployed workbench carries no PDFs."""
        manifest, staging = self._where(act_id)
        pdf = self.original(act_id) if manifest.get("_remote") else None  # fetched from the bucket
        folder = staging / "review-images" / (pdf.stem if pdf is not None else act_id)
        path = folder / f"page-{page}.jpg"
        if whole_jpeg(
            path
        ):  # one cut short or overwritten is drawn again, never shown or taken as seen (R05)
            try:
                os.utime(path)  # recently used, so the bounded cache keeps it
            except OSError:
                pass  # a prepared image on a read-only mount is not in the cache
            return path
        pdf = pdf or self.original(act_id)
        mode = os.environ.get("ALVARY_RENDER")
        if mode == "service":
            url = os.environ.get("ALVARY_RENDER_URL")
            if not url:
                raise render.Failed(
                    "ALVARY_RENDER=service needs ALVARY_RENDER_URL: pages are drawn nowhere else"
                )
            folder.mkdir(parents=True, exist_ok=True)
            render.fetch(url, pdf, page, path, audience=os.environ.get("ALVARY_RENDER_AUDIENCE"))
            trim_cache()
        elif mode == "direct":
            folder.mkdir(parents=True, exist_ok=True)
            render.draw(pdf, page, path)
            trim_cache()
        else:
            if not shutil.which("docker"):
                raise FileNotFoundError(
                    f"page image not prepared: run python -m workbench.prepare --act {act_id}"
                )
            folder.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    "--read-only",
                    "--tmpfs",
                    "/tmp",
                    "--cap-drop",
                    "ALL",
                    "--user",
                    f"{os.getuid()}:{os.getgid()}",
                    "-e",
                    "HOME=/tmp",
                    *render_fonts(),
                    "-v",
                    f"{pdf.parent}:/in:ro",
                    "-v",
                    f"{folder}:/out",
                    first_collection.OCR_IMAGE,
                    f"pdftoppm -r 150 -jpeg -jpegopt quality=85 -singlefile -f {page} -l {page} "
                    f"/in/{pdf.name} /out/page-{page}",
                ],
                check=True,
                capture_output=True,
                timeout=120,
            )
        if not whole_jpeg(path):
            raise render.Failed(f"The image drawn of page {page} cannot be read")
        return path


def whole_jpeg(path: Path) -> bool:
    """Whether a file is a JPEG from its first mark to its last, with a picture's size in it and enough
    after that to be a picture of that size: each block of it takes at least the shortest codes the file
    itself defines, so a scan emptied out or cut to a stub is no picture (R05, F07). It has the tables its
    picture is made with: not every browser opens one without (V14). What follows the last mark is no matter."""
    try:
        raw = path.read_bytes()
    except OSError:
        return False
    raw = raw[: raw.rfind(b"\xff\xd9") + 2]
    if not raw.startswith(b"\xff\xd8") or len(raw) < 4:
        return False
    at, frame, shortest, scales = 2, None, {}, set()
    while at + 4 <= len(raw) and raw[at] == 0xFF:
        mark, length = raw[at + 1], int.from_bytes(raw[at + 2 : at + 4], "big")
        part = raw[at + 4 : at + 2 + length]
        if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
            if len(part) < 6 or len(part) < 6 + 3 * part[5]:
                return False
            high, wide = int.from_bytes(part[1:3], "big"), int.from_bytes(part[3:5], "big")
            described = [part[i : i + 3] for i in range(6, 6 + 3 * part[5], 3)]
            parts = {name: (size >> 4, size & 15) for name, size, _ in described}
            wanted = {scale for _, _, scale in described}
            frame = (mark, high, wide, parts)
        while mark == 0xDB and part:  # the scales the picture's figures are multiplied by
            scales.add(part[0] & 15)
            part = part[129 if part[0] >> 4 else 65 :]
        while mark == 0xC4 and len(part) >= 17:  # the codes: how many there are of each length, 1 to 16 bits
            counts = part[1:17]
            shortest[part[0]] = next((bits for bits, n in enumerate(counts, 1) if n), 1)
            part = part[17 + sum(counts) :]
        if mark == 0xDA:  # the picture itself follows
            if frame is None or not wanted <= scales:
                return False
            return len(raw) - 2 - (at + 2 + length) >= _least(frame, part, shortest)
        at += 2 + length
    return False


def _least(frame: tuple, scan: bytes, shortest: dict[int, int]) -> int | float:
    """The fewest bytes the first scan of a JPEG can take; infinity where it is a picture of nothing, or
    has no codes to be read by."""
    mark, high, wide, parts = frame
    if not high or not wide or not scan or len(scan) < 1 + 2 * scan[0] + 3:
        return float("inf")
    chosen = [(parts.get(scan[i]), scan[i + 1]) for i in range(1, 1 + 2 * scan[0], 2)]
    if not chosen or any(not size or not all(size) for size, _ in chosen):
        return float("inf")
    across, down = (max(size[n] for size in parts.values()) for n in (0, 1))
    first, last = scan[1 + 2 * scan[0] : 3 + 2 * scan[0]]
    bits = 0
    for (h, v), tables in chosen:
        blocks = -(-wide * h // (across * 8)) * -(-high * v // (down * 8))
        used = [tables >> 4] if first == 0 else []
        used += [0x10 | tables & 15] if last and mark in (0xC0, 0xC1) else []
        if mark < 0xC9 and not shortest.keys() >= set(used):
            return float("inf")
        bits += blocks * sum(shortest.get(table, 0) for table in used)
    return max(1, bits // 8) if mark < 0xC9 else 0  # arithmetic coding has no shortest code


def _from_reading(staging: Path, act_id: str, page: int, key: str) -> list[dict]:
    """Boxes a reading carries itself (a text-layer reading knows where every unit and line is)."""
    path = staging / f"{act_id}.reading.json"
    if not path.exists():
        return []
    found = next((p for p in json.loads(path.read_text())["pages"] if p["page"] == page), None)
    return list(found.get(key) or []) if found else []


def regions(staging: Path, act_id: str, page: int) -> list[dict]:
    """Paragraph boxes on the page image (fractions of the page), from the positional check reader,
    or from the reading itself when it was taken from the text layer."""
    path = staging / "readings" / act_id / "azure.json"
    if not path.exists():
        return _from_reading(staging, act_id, page, "regions")
    analyze = json.loads(path.read_text()).get("raw", {}).get("analyze") or {}
    size = next(
        (
            (p.get("width"), p.get("height"))
            for p in analyze.get("pages") or []
            if p.get("pageNumber") == page
        ),
        None,
    )
    if not size or not size[0] or not size[1]:
        return []
    out = []
    for paragraph in analyze.get("paragraphs") or []:
        for region in paragraph.get("boundingRegions") or []:
            polygon = region.get("polygon") or []
            if region.get("pageNumber") != page or len(polygon) < 8:
                continue
            xs, ys = polygon[0::2], polygon[1::2]
            out.append(
                {
                    "text": paragraph.get("content", "")[:300],
                    "role": paragraph.get("role"),
                    "box": [min(xs) / size[0], min(ys) / size[1], max(xs) / size[0], max(ys) / size[1]],
                }
            )
    return out


def lines(staging: Path, act_id: str, page: int) -> list[dict]:
    """Printed lines on the page image (fractions of the page), from the positional check reader,
    or from the reading itself when it was taken from the text layer."""
    path = staging / "readings" / act_id / "azure.json"
    if not path.exists():
        return _from_reading(staging, act_id, page, "lines")
    analyze = json.loads(path.read_text()).get("raw", {}).get("analyze") or {}
    found = next((p for p in analyze.get("pages") or [] if p.get("pageNumber") == page), None)
    if not found or not found.get("width") or not found.get("height"):
        return []
    out = []
    for line in found.get("lines") or []:
        polygon = line.get("polygon") or []
        if len(polygon) < 8:
            continue
        xs, ys = polygon[0::2], polygon[1::2]
        out.append(
            {
                "text": line.get("content", "")[:300],
                "box": [
                    min(xs) / found["width"],
                    min(ys) / found["height"],
                    max(xs) / found["width"],
                    max(ys) / found["height"],
                ],
            }
        )
    return out


# --- Act-wide find and replace ------------------------------------------------------------------


def _pattern(find: str, match_case: bool, whole_word: bool) -> re.Pattern:
    if not find or len(find) > 200:
        raise ValueError("search for 1 to 200 characters")
    body = re.escape(find)
    if whole_word:
        body = rf"(?<!\w){body}(?!\w)"
    return re.compile(body, 0 if match_case else re.IGNORECASE)


def _fields(unit: dict):
    """(field name, text) pairs a search covers, in reading order."""
    if unit["kind"] == "table":
        yield "caption", unit.get("caption", "")
        for r, row in enumerate(unit["rows"]):
            for c, cell in enumerate(row):
                yield f"cell:{r}:{c}", cell
        return
    yield "text", unit.get("text", "")
    for n, note in enumerate(unit.get("notes") or []):
        yield f"note:{n}", note


def search(
    pages: list[dict], find: str, match_case: bool = False, whole_word: bool = False, limit: int = 500
) -> list[dict]:
    pattern, hits = _pattern(find, match_case, whole_word), []
    for page in pages:
        for u, unit in enumerate(page["units"]):
            for field, text in _fields(unit):
                for match in pattern.finditer(text):
                    start, end = match.span()
                    hits.append(
                        {
                            "page": page["page"],
                            "unit": u,
                            "field": field,
                            "before": text[max(0, start - 50) : start],
                            "match": match.group(),
                            "after": text[end : end + 50],
                        }
                    )
                    if len(hits) >= limit:
                        return hits
    return hits


def _moved(position: int, edits: list[tuple[int, int, int, int]], closing: bool) -> int:
    """Where an offset in the old text lands in the new one. `edits` are (start, end, new start, new
    end) of each replaced match; an offset inside a match goes to the start of its replacement if it
    opens a range, to its end if it closes one, so a range covering a match covers what replaced it."""
    shift = 0
    for start, end, new_start, new_end in edits:
        if position <= start:
            break
        if position < end:
            return new_end if closing else new_start
        shift = new_end - end
    return position + shift


def _replace_text(
    pattern: re.Pattern, text: str, replacement: str, marks: list[dict]
) -> tuple[str, list[dict], int]:
    """The text with every match replaced, and its formatting ranges moved to stay on the same words."""
    pieces, edits, last = [], [], 0
    for match in pattern.finditer(text):
        start, end = match.span()
        pieces.append(text[last:start])
        new_start = len("".join(pieces))
        pieces.append(replacement)
        edits.append((start, end, new_start, new_start + len(replacement)))
        last = end
    if not edits:
        return text, marks, 0
    pieces.append(text[last:])
    moved = [
        {"type": m["type"], "start": _moved(m["start"], edits, False), "end": _moved(m["end"], edits, True)}
        for m in marks
    ]
    return "".join(pieces), [m for m in moved if m["start"] < m["end"]], len(edits)


def replace_in(
    units: list[dict], find: str, replacement: str, match_case: bool, whole_word: bool
) -> tuple[list[dict], int]:
    """A copy of the units with every match replaced, and how many were replaced. Bold, italic and
    the rest stay on the words they were on."""
    if len(replacement) > 200:
        raise ValueError("replace with at most 200 characters")
    pattern, total, out = _pattern(find, match_case, whole_word), 0, []
    for unit in units:
        unit = json.loads(json.dumps(unit))
        if unit["kind"] == "table":
            unit["caption"], marks, count = _replace_text(
                pattern, unit.get("caption", ""), replacement, unit.get("caption_marks") or []
            )
            if marks:
                unit["caption_marks"] = marks
            else:
                unit.pop("caption_marks", None)
            total += count
            cell_marks = unit.get("cell_marks") or {}
            for r, row in enumerate(unit["rows"]):
                for c, cell in enumerate(row):
                    key = f"{r},{c}"
                    row[c], marks, count = _replace_text(
                        pattern, cell, replacement, cell_marks.get(key) or []
                    )
                    if marks:
                        cell_marks[key] = marks
                    else:
                        cell_marks.pop(key, None)
                    total += count
            if cell_marks:
                unit["cell_marks"] = cell_marks
            else:
                unit.pop("cell_marks", None)
        else:
            unit["text"], marks, count = _replace_text(
                pattern, unit.get("text", ""), replacement, unit.get("marks") or []
            )
            if marks:
                unit["marks"] = marks
            else:
                unit.pop("marks", None)
            total += count
            notes = []
            for note in unit.get("notes") or []:
                note, count = pattern.subn(lambda _: replacement, note)
                total += count
                notes.append(note)
            if notes:
                unit["notes"] = notes
        out.append(unit)
    return out, total


def table_grid(cells_by_row: list[list[dict]]) -> tuple[list[list[str]], list[list[int]]]:
    """A table's cells as a full grid, every column lined up: a merged cell's text in its first
    position, the positions it covers left empty, and the merges listed as [row, column, rows,
    columns] so that they are kept, shown and published as printed."""
    taken: set[tuple[int, int]] = set()
    placed: dict[tuple[int, int], str] = {}
    spans: list[list[int]] = []
    for r, row in enumerate(cells_by_row):
        c = 0
        for cell in row:
            while (r, c) in taken:
                c += 1
            rows_over, columns_over = (
                max(1, int(cell.get("row_span", 1))),
                max(1, int(cell.get("col_span", 1))),
            )
            placed[(r, c)] = cell["text"]
            for dr in range(rows_over):
                for dc in range(columns_over):
                    taken.add((r + dr, c + dc))
            if rows_over > 1 or columns_over > 1:
                spans.append([r, c, rows_over, columns_over])
            c += columns_over
    height = len(cells_by_row)
    width = max((c for _, c in taken), default=-1) + 1
    grid = [[placed.get((r, c), "") for c in range(width)] for r in range(height)]
    spans = [[r, c, min(rs, height - r), cs] for r, c, rs, cs in spans]
    return grid, spans


HEADING_RANK = re.compile(r"heading-([1-6])")


def lay_out(document: dict, reading: dict) -> dict:
    """The reading, each page with its units laid out as the document's rules have them, where they do."""
    from workbench import page_layout  # it reads the structure, which other callers of this module need not

    if page_layout.structure.rules_for(document) not in page_layout.FAMILIES:
        return reading
    pages = []
    for page in reading["pages"]:
        units, moved = page_layout.numbers_in_place(read_units(page), page.get("flags") or [])
        pages.append({**page, "units": units, "moved_words": moved})
    laid = page_layout.laid_out(document, [{"page": page["page"], "units": page["units"]} for page in pages])
    both = zip(pages, laid, strict=True)
    return {**reading, "pages": [{**page, "units": out["units"]} for page, out in both]}


def units_from(page: dict) -> list[dict]:
    """Editable units of a page no one has reviewed: as its rules lay them out (lay_out), else as read."""
    return copy.deepcopy(page["units"]) if "units" in page else read_units(page)


def read_units(page: dict) -> list[dict]:
    """Editable units from a reconciled page, in reading order. A heading the reading ranks
    ("heading-1" to "heading-6") keeps its rank. A "subheading" (Document AI) stays unranked: a rank
    inferred from the other headings on its page would differ from page to page for the same
    printed style, so the reviewer sets it."""
    units = []
    for node in page["nodes"]:
        if node["kind"] == "furniture":
            continue
        if node["kind"] == "table":
            rows, spans = table_grid(node["header_rows"] + node["body_rows"])
            unit = {
                "kind": "table",
                "caption": node.get("caption", ""),
                "header_rows": len(node["header_rows"]),
                "rows": rows,
            }
            if spans:
                unit["spans"] = spans
            units.append(unit)
            continue
        unit = {"kind": node["kind"] if node["kind"] in KINDS else "paragraph", "text": node.get("text", "")}
        rank = HEADING_RANK.fullmatch(str(node.get("level") or ""))
        if unit["kind"] == "heading" and rank:
            unit["rank"] = int(rank.group(1))
        # A reading that knows how a unit is set (a web page's own markup: ingestion.nicn) gives its indent
        # ("indent", the unit's level: 1 for a quotation or an item within a paragraph), its alignment and
        # its formatting, in the units' own terms; other readings give none of these.
        indent = node.get("indent")
        if isinstance(indent, int) and not isinstance(indent, bool) and 0 <= indent <= 3:
            unit["level"] = indent
        if node.get("align") in {"left", "center", "right", "justify"}:
            unit["align"] = node["align"]
        if node.get("marks"):
            try:
                unit["marks"] = _clean_marks(node["marks"], unit["text"])
            except ValueError:
                pass  # formatting that does not fit the words is left out, never the words
        if node.get("marker"):
            unit["marker"] = node["marker"]
            unit["marker_source"] = node.get("marker_source")
        if node.get("notes"):
            unit["notes"] = list(node["notes"])
        units.append(unit)
    return units


def flag_id(page: int, flag: dict) -> str:
    raw = f"{page}:{flag['kind']}:{flag['tokens'][0]}:{flag['tokens'][1]}:{flag['primary']}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def page_flags(page: dict) -> list[dict]:
    """A page's flags with their ids. Flags that would share one (eleven articles missing from one
    version all flagged at the same place, with no words of their own) are told apart by what they
    report: otherwise moving to the next flag, or resolving one, would act on all of them. An id is made
    from the place the reading gives; the place shown counts the words without the repeated numbers that
    page_layout.numbers_in_place left out."""
    ids = [flag_id(page["page"], flag) for flag in page["flags"]]
    shared = {i for i in ids if ids.count(i) > 1}
    out = []
    for flag, base in zip(page["flags"], ids, strict=True):
        if base in shared:
            raw = f"{base}:{canonical_json(flag.get('checks') or flag.get('others') or {})}"
            base = hashlib.sha256(raw.encode()).hexdigest()[:16]
        out.append({**flag, "id": base})
        if moved := page.get("moved_words"):
            out[-1]["tokens"] = [at - sum(word < at for word in moved) for at in flag["tokens"]]
    return out


def standing(page: dict, resolutions: dict | None) -> dict:
    """The saved decisions that are still about one of the page's flags. A page read again can lose a
    flag or change its words, and so its id: a decision about it is then about nothing on the page, and
    a browser that sent it back with the next save was refused (review of 2026-11-16: no page reviewed
    before a re-read could be saved)."""
    known = {flag["id"] for flag in page_flags(page)}
    return {flag: decision for flag, decision in (resolutions or {}).items() if flag in known}


def reading_sha256(page: dict) -> str:
    return hashlib.sha256(
        canonical_json({"nodes": page["nodes"], "flags": page["flags"]}).encode()
    ).hexdigest()


def _clean_marks(marks, text: str) -> list[dict]:
    """Formatting ranges over `text`: bold, italic, underline, superscript or subscript, each
    within the text. Formatting is not in the published text bytes (TXP-02 rule 5)."""
    if not isinstance(marks, list) or len(marks) > 200:
        raise ValueError("marks must be a list of at most 200 ranges")
    clean = []
    for mark in marks:
        if (
            not isinstance(mark, dict)
            or mark.get("type") not in MARK_TYPES
            or not all(
                isinstance(mark.get(k), int) and not isinstance(mark.get(k), bool) for k in ("start", "end")
            )
            or not 0 <= mark["start"] < mark["end"] <= len(text)
        ):
            raise ValueError("each mark needs a type and a range within the text")
        clean.append({"type": mark["type"], "start": mark["start"], "end": mark["end"]})
    return clean


def _clean_cell_marks(cell_marks, rows: list[list[str]], spans: list[list[int]]) -> dict:
    """A table's formatting, cell by cell ({"row,column": ranges}), the ranges as in a unit's
    marks. A position a merged cell covers holds no words, so no formatting either."""
    if not isinstance(cell_marks, dict):
        raise ValueError('cell_marks must map "row,column" to ranges')
    covered = {(r + dr, c + dc) for r, c, rs, cs in spans for dr in range(rs) for dc in range(cs) if dr or dc}
    clean, total = {}, 0
    for key, marks in cell_marks.items():
        place = re.fullmatch(r"(0|[1-9]\d*),(0|[1-9]\d*)", key) if isinstance(key, str) else None
        r, c = (int(place[1]), int(place[2])) if place else (-1, -1)
        if not (0 <= r < len(rows) and 0 <= c < len(rows[r])) or (r, c) in covered:
            raise ValueError('cell_marks must name cells of the table as "row,column"')
        ranges = _clean_marks(marks, rows[r][c])
        total += len(ranges)
        if ranges:
            clean[key] = ranges
    if total > 2000:
        raise ValueError("a table holds at most 2000 formatting ranges")
    return clean


def _clean_cell_states(cell_states, rows: list[list[str]], spans: list[list[int]]) -> dict:
    """Cells the reviewer marked, {"row,column": "illegible" | "unsupported"} (TXP-02 profile
    workbench-units-2). A merged cell's mark is at its top-left position; a covered one has none."""
    if not isinstance(cell_states, dict):
        raise ValueError('cell_states must map "row,column" to illegible or unsupported')
    covered = {(r + dr, c + dc) for r, c, rs, cs in spans for dr in range(rs) for dc in range(cs) if dr or dc}
    width = max(len(row) for row in rows)
    clean = {}
    for key, state in cell_states.items():
        place = re.fullmatch(r"(0|[1-9]\d*),(0|[1-9]\d*)", key) if isinstance(key, str) else None
        r, c = (int(place[1]), int(place[2])) if place else (-1, -1)
        if not (0 <= r < len(rows) and 0 <= c < width) or (r, c) in covered:
            raise ValueError('cell_states must name cells of the table as "row,column"')
        if state not in CELL_STATES:
            raise ValueError("a cell's state must be illegible or unsupported")
        clean[key] = state
    return clean


CAPTION_LIMIT = 2000  # characters of a table's caption
MARKER_LIMIT = 40  # characters of a unit's number kept apart from its text


def validate_units(units) -> list[dict]:
    """Accept only the unit shapes the corpus can hold; bounded so a request cannot balloon."""
    if not isinstance(units, list) or len(units) > 400:
        raise ValueError("units must be a list of at most 400")
    clean = []
    for unit in units:
        if not isinstance(unit, dict) or unit.get("kind") not in KINDS:
            raise ValueError("every unit needs a kind among heading, paragraph, list_item, table")
        # A heading's rank as printed, 1 (the title) to 6: how it is set, never in the text bytes
        # (TXP-02 rule 5) and not its indent `level`. A heading without one is shown as before.
        rank = unit.get("rank")
        if rank is not None:
            if unit["kind"] != "heading":
                raise ValueError("only a heading has a rank")
            if not isinstance(rank, int) or isinstance(rank, bool) or not 1 <= rank <= 6:
                raise ValueError("a heading's rank must be 1 to 6")
        if unit["kind"] == "table":
            rows = unit.get("rows")
            if not isinstance(rows, list) or not rows or len(rows) > 100:
                raise ValueError("a table needs 1 to 100 rows")
            if any(
                not isinstance(r, list)
                or len(r) > 100
                or not all(isinstance(c, str) and len(c) <= 8192 for c in r)
                for r in rows
            ):
                raise ValueError("table rows must be lists of at most 100 text cells")
            # Refused, never cut: a page saved with words missing would be published without them.
            caption = str(unit.get("caption", ""))
            if len(caption) > CAPTION_LIMIT:
                raise ValueError(
                    f"a table's caption must be at most {CAPTION_LIMIT:,} characters (this one has "
                    f"{len(caption):,}): move all of it into paragraphs before the table"
                )
            table = {
                "kind": "table",
                "caption": caption,
                "header_rows": max(0, min(int(unit.get("header_rows", 0)), len(rows))),
                "rows": rows,
            }
            spans = unit.get("spans") or []
            width = max(len(r) for r in rows)
            if (
                not isinstance(spans, list)
                or len(spans) > 200
                or not all(
                    isinstance(span, list)
                    and len(span) == 4
                    and all(isinstance(v, int) and not isinstance(v, bool) for v in span)
                    and 0 <= span[0] < len(rows)
                    and 0 <= span[1] < width
                    and 1 <= span[2] <= len(rows) - span[0]
                    and 1 <= span[3] <= width - span[1]
                    for span in spans
                )
            ):
                raise ValueError("table spans must be [row, column, rows, columns] within the table")
            for r, c, height, across in spans:
                for dr in range(height):
                    for dc in range(across):
                        cells = rows[r + dr]
                        if (dr or dc) and c + dc < len(cells) and cells[c + dc].strip():
                            raise ValueError(
                                f"row {r + dr + 1}, column {c + dc + 1} of a table is covered by a merged "
                                "cell but has words, which would be left out: put them in the merged cell "
                                "or split it"
                            )
            if spans:
                table["spans"] = spans
            caption_marks = _clean_marks(unit.get("caption_marks") or [], table["caption"])
            if caption_marks:
                table["caption_marks"] = caption_marks
            cell_marks = _clean_cell_marks(unit.get("cell_marks") or {}, rows, spans)
            if cell_marks:
                table["cell_marks"] = cell_marks
            cell_states = _clean_cell_states(unit.get("cell_states") or {}, rows, spans)
            if cell_states:
                table["cell_states"] = cell_states
            clean.append(table)
            continue
        text = unit.get("text", "")
        if not isinstance(text, str) or len(text) > 8192:
            raise ValueError("unit text must be at most 8192 characters")
        item = {"kind": unit["kind"], "text": text}
        if rank is not None:
            item["rank"] = rank
        level = unit.get("level")
        if level is not None:
            if not isinstance(level, int) or isinstance(level, bool) or not 0 <= level <= 3:
                raise ValueError("level must be 0 (section) to 3 (sub-paragraph)")
            item["level"] = level
        clean_marks = _clean_marks(unit.get("marks") or [], text)
        if clean_marks:
            item["marks"] = clean_marks
        align = unit.get("align")
        if align is not None:
            if align not in {"left", "center", "right", "justify"}:
                raise ValueError("align must be left, center, right or justify")
            item["align"] = align
        if unit.get("marker"):
            marker = str(unit["marker"])
            if len(marker) > MARKER_LIMIT:
                raise ValueError(
                    f"a unit's number must be at most {MARKER_LIMIT} characters (this one has "
                    f"{len(marker)}): put its words in the unit's text"
                )
            item["marker"] = marker
            if unit.get("marker_source"):
                item["marker_source"] = unit["marker_source"]
        notes = unit.get("notes") or []
        if (
            not isinstance(notes, list)
            or len(notes) > 10
            or not all(isinstance(n, str) and len(n) <= 1000 for n in notes)
        ):
            raise ValueError("notes must be at most 10 short texts")
        if notes:
            item["notes"] = notes
        # A paragraph the reviewer marked as continuing the previous page, joined in the published
        # text with a space, with the previous page's final hyphen removed, or keeping that hyphen
        # with no space (TXP-02 rule 8).
        for key in ("continues_previous", "dehyphenate", "keep_hyphen"):
            if unit.get(key) not in (None, False, True):
                raise ValueError(f"{key} must be true or false")
        if unit.get("dehyphenate") and unit.get("keep_hyphen"):
            raise ValueError("a continuing paragraph cannot both remove and keep a hyphen")
        if unit.get("continues_previous"):
            item["continues_previous"] = True
            if unit.get("dehyphenate"):
                item["dehyphenate"] = True
            elif unit.get("keep_hyphen"):
                item["keep_hyphen"] = True
        elif unit.get("dehyphenate"):
            raise ValueError("dehyphenate applies only to a paragraph continuing the previous page")
        elif unit.get("keep_hyphen"):
            raise ValueError("keep_hyphen applies only to a paragraph continuing the previous page")
        clean.append(item)
    return clean


def final_pages(reading: dict, latest: dict[int, dict]) -> list[dict]:
    """Each page's units: the latest reviewed revision, else the machine reading."""
    pages = []
    for page in reading["pages"]:
        revision = latest.get(page["page"])
        pages.append(
            {
                "page": page["page"],
                "units": revision["units"] if revision else units_from(page),
                "revision": revision["revision"] if revision else 0,
                # What was said of the flags, so that nobody is asked again of what they answered.
                "resolutions": revision.get("resolutions") if revision else None,
            }
        )
    return pages


def content_sha256(pages: list[dict]) -> str:
    return hashlib.sha256(
        canonical_json([{"page": p["page"], "units": p["units"]} for p in pages]).encode()
    ).hexdigest()


def plain_text(pages: list[dict]) -> str:
    """Readable text of the final content; margin notes follow their unit in brackets, and a marked
    table cell says so in brackets ("[illegible]")."""
    lines = []
    for page in pages:
        for unit in page["units"]:
            if unit["kind"] == "table":
                if unit.get("caption"):
                    lines.append(unit["caption"])
                states = unit.get("cell_states") or {}
                for r, row in enumerate(unit["rows"]):
                    shown = [
                        f"{cell} [{states[f'{r},{c}']}]".strip() if f"{r},{c}" in states else cell
                        for c, cell in enumerate(row)
                    ]
                    lines.append("\t".join(shown))
                continue
            text = f"{unit['marker']} {unit['text']}" if unit.get("marker") else unit["text"]
            lines.append(text)
            lines.extend(f"[Margin note: {note}]" for note in unit.get("notes", []))
    return "\n".join(lines) + "\n"


# What a page's units become on the public site: the reviewer's structure and formatting, without
# where a restored number came from.
PUBLIC_KEYS = ("kind", "rank", "text", "marker", "level", "align", "marks", "notes")
TABLE_KEYS = ("kind", "caption", "caption_marks", "header_rows", "rows", "spans", "cell_marks", "cell_states")


def public_source(document: dict, manifest: dict) -> dict:
    """The catalogue record a reader sees; nothing is asserted that has not been reviewed."""
    return {
        "id": document["id"],
        "jurisdiction_id": document.get("jurisdiction") or manifest.get("jurisdiction") or "",
        "title": document["title"],
        "citation": document.get("citation") or document["title"],
        "document_type": document.get("type") or manifest.get("document_type") or "other",
        "canonical_url": document.get("url", ""),
        "legal_status": "unknown",
        "rights_status": "RIGHTS_UNDER_REVIEW",
        "catalogue_note": manifest.get("description", ""),
        "has_full_text": True,
        **({"language": document["language"]} if document.get("language") else {}),
    }


READERS = {
    "docai": "Google Document AI Layout Parser",
    "mineru": "MinerU, an open-source reader run offline",
    "azure": "Azure AI Document Intelligence (layout)",
    "web-page": "the court's own web page of the judgment, its text exactly as published",
    "official-web-page": "the official web page itself, its text exactly as published",
    "official-word-file": "the official Word file's own text, exactly as published",
    "docai-ocr": "Google Document AI OCR",
}


def reader_names(reading: dict) -> dict:
    """The machine readers behind a reading, named for the public; for a text taken from the PDF's
    own text layer, what was done instead, in plain words."""
    primary = reading["primary"]["reader"]
    if primary == "text-layer":
        checks = reading.get("checks") or {}
        here = {page["page"] for page in reading.get("pages", [])}
        ocr = here & set(checks.get("scans_read_by_ocr") or [])
        layout = here & set(checks.get("scans_read_by_docai") or [])
        if ocr and ocr == here:
            notes = ["The published PDF is a scan: its pages were read by Google's OCR (Document AI)."]
        elif ocr:
            notes = [
                "Taken from the published PDF's own text, exactly as it was published; its scanned pages "
                "were read by Google's OCR (Document AI)."
            ]
        else:
            notes = ["Taken from the published PDF's own text, exactly as it was published."]
        if checks.get("alignment"):
            notes.append(
                "Its articles were compared with the other language versions of the law; every difference was flagged."
            )
        if ocr and layout:
            notes.append(
                "Those pages were read a second time by the Document AI Layout Parser and the two readings "
                "compared word by word; the text keeps what is printed, and every difference was flagged."
            )
        elif layout:
            notes.append(
                "Its scanned pages were read by Google Document AI and compared word by word with the OCR "
                "layer already in the PDF; every difference was flagged."
            )
        primary_name = "Google's OCR of the scanned pages" if ocr and ocr == here else "the PDF's own text"
        return {"primary": primary_name, "primary_version": None, "checks": [], "notes": notes}
    return {
        "primary": READERS.get(primary, primary),
        "primary_version": (reading["primary"].get("version") or {}).get("version"),
        "checks": [READERS.get(name, name) for name in reading.get("checks", {}) if name in READERS],
    }


def public_pages(final: list[dict], latest: dict[int, dict]) -> list[dict]:
    """Each page's blocks as the public site renders them, and whether a reviewer checked it."""
    pages = []
    for page in final:
        revision = latest.get(page["page"])
        blocks = []
        for unit in page["units"]:
            keys = TABLE_KEYS if unit["kind"] == "table" else PUBLIC_KEYS
            block = {key: unit[key] for key in keys if unit.get(key) not in (None, "", [])}
            if unit["kind"] != "table":
                block.setdefault("text", "")  # an emptied paragraph still has words: none
            blocks.append(block)
        pages.append(
            {
                "page": page["page"],
                "checked": bool(revision and revision["status"] == "checked"),
                "blocks": blocks,
            }
        )
    return pages


COMPONENT_ROLES = ("main", "annex", "opinion")
COMPONENT_STATUS_OVERRIDES = (
    "in_force",
    "superseded",
    "repealed",
    "amended",
    "not_yet_in_force",
)
COMPONENT_STATUS_LABELS = {
    "in_force": "In force",
    "superseded": "Superseded",
    "repealed": "Repealed",
    "amended": "Amended",
    "not_yet_in_force": "Not yet in force",
}
_ANNEX_PREFIX_RE = re.compile(r"^\s*(?:annexe?|annexure|umugereka)\b", re.I)
_ANNEX_ORDER_RE = re.compile(r"(?:^|-)annex-(\d+)(?:$|-)", re.I)
_OPINION_ORDER_RE = re.compile(r"(?:^|-)opinion-(\d+)(?:$|-)", re.I)


_ANNEX_IN_BRACKETS_RE = re.compile(r"\(\s*(?:annexe?|annexure|umugereka)\b", re.I)


def is_annex_title_prefix(value: str | None) -> bool:
    """True when a title or printed number begins with Annex / Annexe / Umugereka."""
    return bool(value and _ANNEX_PREFIX_RE.match(str(value)))


def is_annex_title(value: str | None) -> bool:
    """True when a title reads as an annex's: it begins with Annex / Annexe / Umugereka, or names the
    annex in brackets, as in "Air Services Agreement Rwanda - Maldives (Annex to Law n° 019/2024)"."""
    return is_annex_title_prefix(value) or bool(value and _ANNEX_IN_BRACKETS_RE.search(str(value)))


def parse_component_order(key: str | None, fallback: int = 0) -> int:
    """Strict integer sort order from component_key (annex-10 -> 10, never lexicographical)."""
    if not key:
        return fallback
    match = _ANNEX_ORDER_RE.search(key) or _OPINION_ORDER_RE.search(key)
    if match:
        return int(match.group(1))
    digits = re.search(r"(\d+)", key)
    return int(digits.group(1)) if digits else fallback


def page_ranges(pages) -> str | None:
    """A document's own pages as a reader is told them: runs joined, others listed ("8–9, 87"), never
    the span from its first page to its last."""
    numbers = sorted({int(p) for p in pages if isinstance(p, int) or str(p).isdigit()})
    if not numbers:
        return None
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(f"{a}" if a == b else f"{a}–{b}" for a, b in runs)


def annex_display_label(component_key: str | None, work_annex_keys: list[str] | set[str]) -> str:
    """Per-Work annex label (never leaks Gazette issue-wide numbering like 'Annex 7' for a work's
    only annex): returns 'Annex' when the work has 1 annex, else 'Annex 1', 'Annex 2', ... by ordinal."""
    distinct = sorted({k for k in work_annex_keys if k}, key=lambda k: (parse_component_order(k, 1), k))
    if len(distinct) <= 1:
        return "Annex"
    if component_key and component_key in distinct:
        return f"Annex {distinct.index(component_key) + 1}"
    return "Annex"


def component_defaults(act: dict) -> dict:
    """Infer Level 2 component defaults from manifest metadata without mutating Level 1."""
    part = (act.get("part") or "").strip()
    role = (act.get("component_role") or "").strip().lower()
    if not role:
        if part.startswith("annex"):
            role = "annex"
        elif (act.get("opinion") or "").strip().lower() == "contribution" or (
            act.get("work")
            and act.get("work") != act.get("id")
            and not part
            and act.get("type") in ("judgment", "ruling")
        ):
            role = "opinion"
        else:
            role = "main"
    key = (act.get("component_key") or "").strip() or None
    if not key:
        if role == "annex" and part:
            key = part
        elif role == "opinion":
            work = act.get("work") or ""
            act_id = act.get("id") or ""
            suffix = act_id[len(work) :].lstrip("-") if work and act_id.startswith(work) else act_id
            key = f"opinion-{suffix}" if suffix else "opinion-1"
    raw_order = act.get("component_order")
    if isinstance(raw_order, int) and raw_order >= 0:
        order = raw_order
    elif role == "main":
        order = 0
    else:
        order = parse_component_order(key, fallback=1)

    pages_val = act.get("component_pages")
    if not pages_val:
        raw_pages = act.get("pages")
        if isinstance(raw_pages, list) and len(raw_pages) == 2 and all(isinstance(p, int) for p in raw_pages):
            pages_val = (
                f"{raw_pages[0]}" if raw_pages[0] == raw_pages[1] else f"{raw_pages[0]}–{raw_pages[1]}"
            )
        elif isinstance(raw_pages, str) and raw_pages.strip():
            pages_val = raw_pages.strip()
        else:
            pages_val = None

    title_val = (act.get("component_title") or "").strip() or None
    if not title_val and role != "main":
        if role == "opinion":
            if act.get("justice"):
                title_val = f"Opinion — {act['justice']}"
            else:
                # Readable fallback from live SC doc_id suffix (e.g. hon-justice-haruna-simon-tsammani)
                work = act.get("work") or ""
                act_id = act.get("id") or ""
                suffix = act_id[len(work) :].lstrip("-") if work and act_id.startswith(work) else ""
                if suffix:
                    pretty = " ".join(
                        ("Hon." if w.lower() == "hon" else w.capitalize()) for w in suffix.split("-") if w
                    )
                    title_val = f"Opinion — {pretty}"
                else:
                    title_val = "Opinion"
        elif act.get("title"):
            title_val = str(act["title"]).strip()

    url_val = (act.get("official_copy_url") or "").strip() or None
    if not url_val and role == "opinion" and act.get("url"):
        url_val = str(act["url"]).strip()

    return {
        "component_role": role,
        "component_key": key,
        "component_order": order,
        "component_title": title_val,
        "component_pages": pages_val,
        "official_copy_url": url_val,
        "component_status_override": None,
        "component_status_note": None,
    }


def opinion_orders(documents) -> dict[str, int]:
    """Each opinion's place within its work when no reviewer has given one: 1, 2, 3 … after the lead
    judgment (0), by its key, which is the judge's name as the court's listing gives it. The Supreme
    Court's site does not say in what order opinions were delivered, so this order is only stable and
    defensible, not the court's; a reviewer's saved order takes precedence."""
    by_work: dict[str, list[tuple[str, str]]] = {}
    for doc in documents:
        defaults = component_defaults(doc)
        if defaults["component_role"] == "opinion" and not isinstance(doc.get("component_order"), int):
            by_work.setdefault(doc.get("work") or doc["id"], []).append(
                (defaults["component_key"] or "", doc["id"])
            )
    return {
        act_id: rank
        for found in by_work.values()
        for rank, (_key, act_id) in enumerate(sorted(found), start=1)
    }


def normalize_component_details(raw: dict | None) -> dict:
    """Canonical sparse dict of Level 2 overrides. Empty dict means 'no overrides' -> identical hash."""
    if not raw or not isinstance(raw, dict):
        return {}
    data = raw.get("component") if "component" in raw and isinstance(raw["component"], dict) else raw
    out: dict = {}
    role = (data.get("component_role") or "").strip().lower()
    if role in COMPONENT_ROLES and role != "main":
        out["component_role"] = role
    key = (data.get("component_key") or "").strip()
    if key:
        out["component_key"] = key
    order = data.get("component_order")
    if order is not None and order != "":
        try:
            order_int = int(order)
            if order_int > 0 or role in ("annex", "opinion"):
                out["component_order"] = order_int
        except (TypeError, ValueError):
            pass
    for field in ("component_title", "component_pages", "official_copy_url", "component_status_note"):
        val = (data.get(field) or "").strip() if isinstance(data.get(field), str) else None
        if val:
            out[field] = val
    override = (data.get("component_status_override") or "").strip().lower().replace(" ", "_")
    if override in COMPONENT_STATUS_OVERRIDES:
        out["component_status_override"] = override
    return out


def validate_component_details(raw: dict | None) -> dict:
    """Validate and normalize a Level 2 component details submission."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("component details must be an object")
    role = (raw.get("component_role") or "main").strip().lower()
    if role not in COMPONENT_ROLES:
        raise ValueError(f"component_role must be one of {', '.join(COMPONENT_ROLES)}")
    order = raw.get("component_order")
    if order is not None and order != "":
        try:
            order_int = int(order)
        except (TypeError, ValueError) as error:
            raise ValueError("component_order must be an integer") from error
        if order_int < 0:
            raise ValueError("component_order must be 0 or greater")
    override = (raw.get("component_status_override") or "").strip().lower().replace(" ", "_")
    if override and override not in COMPONENT_STATUS_OVERRIDES:
        raise ValueError(
            f"component_status_override must be empty or one of {', '.join(COMPONENT_STATUS_OVERRIDES)}"
        )
    url = (raw.get("official_copy_url") or "").strip()
    if url and not re.match(r"^https?://\S+$", url, re.I):
        raise ValueError("official_copy_url must be a valid http(s) URL")
    return normalize_component_details(raw)


def details_sha256(record: dict | None, component_record: dict | None = None) -> str | None:
    """The fingerprint of a details record (+ optional Level 2 component overrides): what an approval
    binds to. When component overrides are absent/empty, produces the exact legacy hash so zero
    existing approved documents are invalidated on migration."""
    if not record:
        return None
    payload: dict = {"details": record["details"], "absent": record["absent"]}
    comp = normalize_component_details(component_record)
    if comp:
        payload["component"] = comp
    return hashlib.sha256(canonical_json(payload).encode()).hexdigest()


def details_state(record: dict | None, gaps: list[str]) -> dict:
    """Whether the document's details are confirmed and complete (gaps: what is neither given nor
    accounted for, from workbench/record_view.py)."""
    if not record:
        return {"revision": 0, "status": None, "missing": None, "confirmed": False}
    return {
        "revision": record["revision"],
        "status": record["status"],
        "missing": gaps,
        "confirmed": record["status"] == "confirmed" and not gaps,
    }


def readiness(reading: dict, latest: dict[int, dict], described: dict | None = None) -> dict:
    """What still stands between this document and approval: its pages and its details."""
    unchecked, open_high, stale = [], [], []
    for page in reading["pages"]:
        revision = latest.get(page["page"])
        if not revision or revision["status"] != "checked":
            unchecked.append(page["page"])
        elif revision["reading_sha256"] != reading_sha256(page):
            stale.append(page["page"])
        resolved = revision["resolutions"] if revision else {}
        for flag in page_flags(page):
            if flag["severity"] == "high" and flag["id"] not in resolved:
                open_high.append({"page": page["page"], "id": flag["id"]})
    missing = reading["summary"].get("missing_checks") or []
    described = described or details_state(None, [])
    return {
        "pages": len(reading["pages"]),
        "unchecked_pages": unchecked,
        "open_high_flags": open_high,
        "stale_pages": stale,
        "missing_checks": missing,
        "details": described,
        # Under a verification-routing decision (workbench.review): flagged pages whose flags are open.
        "unresolved_flag_pages": [],
        "routed": False,
        "ready": not unchecked and not open_high and not stale and not missing and described["confirmed"],
    }


def machine_html(page: dict) -> str:
    """The machine reading with its flags highlighted, as in the static review pack."""
    return first_collection.reconciled_body(page)[1]


__all__ = ["Library", "MATERIALS", "layout_parser"]


# --- a law's language versions side by side -------------------------------------------------------------
