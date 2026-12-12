"""Content addressing for Hive Mesh (simulation — programmatic peers,
real protocol rules; not real WebRTC).

Every asset and every chunk is named by the SHA-256 of its bytes, so any
peer can serve a chunk and any downloader can verify it against the
manifest without trusting the peer. Poisoned bytes simply fail their
hash check and are discarded (see :func:`assemble`).

Merkle root construction (exact, binding for implementers)
----------------------------------------------------------
``build_manifest`` computes ``Manifest.root`` as a Merkle-style tree over
the *sorted multiset of asset ids* (one leaf per asset entry, so two
paths holding identical content contribute two identical leaves):

1. Leaves are the raw 32-byte digests ``bytes.fromhex(asset_id)`` for
   every asset in the manifest, sorted ascending by asset id (hex).
2. Each level pairs adjacent nodes left-to-right; a parent is
   ``sha256(left_bytes + right_bytes).digest()``. If a level has an odd
   number of nodes, the last node is duplicated to form the final pair.
3. Repeat until one node remains; the root is its hexdigest.
4. Edge cases: an empty manifest's root is ``sha256(b"").hexdigest()``;
   a single-asset manifest's root is that asset's id itself.

The root therefore binds the multiset of content ids (how many assets,
and exactly which contents) but not the paths: path -> id binding lives
in the manifest entries themselves and is checked by
``Manifest.verify_asset``. Recompute and compare with
``Manifest.verify_root`` to detect a tampered asset table or root.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

__all__ = [
    "CHUNK_SIZE",
    "content_id",
    "chunk_bytes",
    "Chunk",
    "Asset",
    "make_asset",
    "AssetMeta",
    "Manifest",
    "build_manifest",
    "compute_root",
    "assemble",
]

CHUNK_SIZE = 16384


def content_id(data: bytes) -> str:
    """Return the content id of ``data``: its SHA-256 hexdigest."""
    return hashlib.sha256(bytes(data)).hexdigest()


def chunk_bytes(data: bytes, size: int = CHUNK_SIZE) -> list[bytes]:
    """Split ``data`` into consecutive chunks of at most ``size`` bytes.

    Empty input yields no chunks (``[]``), so an empty asset has an empty
    chunk list and reassembles to ``b""``. The final chunk holds the
    remainder and may be shorter than ``size``; an input whose length is
    an exact multiple of ``size`` produces no trailing empty chunk.
    """
    if size <= 0:
        raise ValueError(f"chunk size must be positive, got {size!r}")
    data = bytes(data)
    return [data[i : i + size] for i in range(0, len(data), size)]


@dataclass
class Chunk:
    """One content-addressed piece of an asset."""

    id: str
    data: bytes


@dataclass
class Asset:
    """A whole asset plus its content-addressed chunks."""

    path: str
    data: bytes
    id: str
    chunks: list[Chunk] = field(default_factory=list)


def make_asset(path: str, data: bytes) -> Asset:
    """Build an :class:`Asset` from raw bytes, chunking at CHUNK_SIZE."""
    data = bytes(data)
    chunks = [Chunk(id=content_id(part), data=part) for part in chunk_bytes(data)]
    return Asset(path=path, data=data, id=content_id(data), chunks=chunks)


@dataclass
class AssetMeta:
    """Manifest entry for one asset: everything needed to fetch and
    verify it chunk by chunk without holding the bytes."""

    path: str
    id: str
    size: int
    chunk_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "id": self.id,
            "size": self.size,
            "chunk_ids": list(self.chunk_ids),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AssetMeta":
        return cls(
            path=str(d["path"]),
            id=str(d["id"]),
            size=int(d["size"]),
            chunk_ids=[str(c) for c in d.get("chunk_ids", [])],
        )


def compute_root(asset_ids) -> str:
    """Merkle-style root over the sorted multiset of ``asset_ids``.

    See the module docstring for the exact construction.
    """
    level = [bytes.fromhex(aid) for aid in sorted(asset_ids)]
    if not level:
        return hashlib.sha256(b"").hexdigest()
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left  # duplicate odd last
            nxt.append(hashlib.sha256(left + right).digest())
        level = nxt
    return level[0].hex()


@dataclass
class Manifest:
    """The site's table of contents: per-asset metadata plus a root hash
    committing to the whole set of asset ids."""

    version: int
    assets: dict[str, AssetMeta]
    root: str

    def to_dict(self) -> dict:
        """Serialise to a JSON-safe dict with assets in sorted path order."""
        return {
            "version": self.version,
            "root": self.root,
            "assets": {path: self.assets[path].to_dict() for path in sorted(self.assets)},
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Manifest":
        """Rebuild a manifest from :meth:`to_dict` output.

        Reconstruction is faithful — a tampered table or root is *not*
        rejected here, so callers can inspect it and detect the tampering
        explicitly with :meth:`verify_root` / :meth:`verify_asset`.
        """
        assets = {}
        for path, meta in d.get("assets", {}).items():
            entry = AssetMeta.from_dict(meta)
            assets[str(path)] = entry
        return cls(version=int(d["version"]), assets=assets, root=str(d["root"]))

    def verify_root(self) -> bool:
        """True iff ``root`` matches the Merkle root of the asset ids
        currently in the table (detects added/removed/altered entries
        and a forged root)."""
        try:
            return compute_root([meta.id for meta in self.assets.values()]) == self.root
        except ValueError:
            return False  # an asset id that is not valid hex cannot verify

    def verify_asset(self, path: str, data: bytes) -> bool:
        """True iff ``data`` is exactly the asset the manifest lists at
        ``path`` (same size and same content id). Unknown paths fail."""
        meta = self.assets.get(path)
        if meta is None:
            return False
        data = bytes(data)
        return len(data) == meta.size and content_id(data) == meta.id


def build_manifest(assets: dict[str, bytes], version: int = 1) -> Manifest:
    """Build a manifest from a ``{path: bytes}`` mapping of site assets."""
    metas: dict[str, AssetMeta] = {}
    for path in sorted(assets):
        asset = make_asset(path, assets[path])
        metas[path] = AssetMeta(
            path=path,
            id=asset.id,
            size=len(asset.data),
            chunk_ids=[chunk.id for chunk in asset.chunks],
        )
    root = compute_root([meta.id for meta in metas.values()])
    return Manifest(version=version, assets=metas, root=root)


def assemble(chunk_map: dict[str, bytes], meta: AssetMeta) -> bytes | None:
    """Reassemble an asset from fetched chunks, verifying everything.

    Returns the asset bytes only if *every* chunk in ``meta.chunk_ids``
    is present in ``chunk_map``, each chunk's hash matches its id, the
    total length matches ``meta.size``, and the assembled bytes hash to
    ``meta.id``. Any missing or corrupt chunk — the poisoning case —
    yields ``None``; extra entries in ``chunk_map`` are ignored. Chunk
    order is taken from ``meta.chunk_ids``, never from the map, and a
    repeated chunk id (identical repeated content) is reused per slot.
    """
    parts: list[bytes] = []
    for chunk_id in meta.chunk_ids:
        data = chunk_map.get(chunk_id)
        if data is None or not isinstance(data, (bytes, bytearray)):
            return None
        data = bytes(data)
        if content_id(data) != chunk_id:
            return None
        parts.append(data)
    assembled = b"".join(parts)
    if len(assembled) != meta.size or content_id(assembled) != meta.id:
        return None
    return assembled
