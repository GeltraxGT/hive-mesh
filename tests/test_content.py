"""Slice A tests: content addressing, chunking, manifest, assembly."""

import hashlib
import json
import unittest

from hive.content import (
    CHUNK_SIZE,
    Asset,
    AssetMeta,
    Chunk,
    Manifest,
    assemble,
    build_manifest,
    chunk_bytes,
    compute_root,
    content_id,
    make_asset,
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestContentId(unittest.TestCase):
    def test_is_sha256_hexdigest(self):
        self.assertEqual(content_id(b"hello hive"), sha(b"hello hive"))
        self.assertEqual(len(content_id(b"x")), 64)

    def test_empty_input(self):
        self.assertEqual(content_id(b""), sha(b""))

    def test_deterministic_and_sensitive(self):
        self.assertEqual(content_id(b"abc"), content_id(b"abc"))
        self.assertNotEqual(content_id(b"abc"), content_id(b"abd"))
        self.assertNotEqual(content_id(b"abc"), content_id(b"abcd"))


class TestChunkBytes(unittest.TestCase):
    def test_chunk_size_constant(self):
        self.assertEqual(CHUNK_SIZE, 16384)

    def test_empty_yields_no_chunks(self):
        self.assertEqual(chunk_bytes(b""), [])

    def test_smaller_than_chunk(self):
        self.assertEqual(chunk_bytes(b"tiny"), [b"tiny"])

    def test_exact_multiple_no_trailing_empty(self):
        data = b"a" * (CHUNK_SIZE * 3)
        chunks = chunk_bytes(data)
        self.assertEqual(len(chunks), 3)
        self.assertTrue(all(len(c) == CHUNK_SIZE for c in chunks))

    def test_remainder_last_chunk(self):
        data = bytes(range(256)) * 200  # 51200 bytes
        chunks = chunk_bytes(data)
        self.assertEqual([len(c) for c in chunks], [16384, 16384, 16384, 2048])
        self.assertEqual(b"".join(chunks), data)

    def test_custom_size(self):
        self.assertEqual(chunk_bytes(b"abcdefg", size=3), [b"abc", b"def", b"g"])
        self.assertEqual(chunk_bytes(b"abcdef", size=3), [b"abc", b"def"])
        self.assertEqual(chunk_bytes(b"ab", size=10), [b"ab"])

    def test_invalid_size(self):
        for bad in (0, -1, -16384):
            with self.assertRaises(ValueError):
                chunk_bytes(b"data", size=bad)

    def test_roundtrip_various_sizes(self):
        for n in (1, 100, CHUNK_SIZE - 1, CHUNK_SIZE, CHUNK_SIZE + 1, CHUNK_SIZE * 5 + 7):
            data = bytes((i * 31) % 256 for i in range(n))
            self.assertEqual(b"".join(chunk_bytes(data)), data)


class TestMakeAsset(unittest.TestCase):
    def test_fields_and_chunk_ids(self):
        data = b"x" * (CHUNK_SIZE + 5)
        asset = make_asset("index.html", data)
        self.assertIsInstance(asset, Asset)
        self.assertEqual(asset.path, "index.html")
        self.assertEqual(asset.data, data)
        self.assertEqual(asset.id, sha(data))
        self.assertEqual(len(asset.chunks), 2)
        for chunk in asset.chunks:
            self.assertIsInstance(chunk, Chunk)
            self.assertEqual(chunk.id, sha(chunk.data))
        self.assertEqual(b"".join(c.data for c in asset.chunks), data)

    def test_empty_asset(self):
        asset = make_asset("empty.txt", b"")
        self.assertEqual(asset.id, sha(b""))
        self.assertEqual(asset.chunks, [])

    def test_repeated_content_repeated_chunk_id(self):
        block = b"z" * CHUNK_SIZE
        asset = make_asset("dup.bin", block + block)
        self.assertEqual(len(asset.chunks), 2)
        self.assertEqual(asset.chunks[0].id, asset.chunks[1].id)


class TestManifest(unittest.TestCase):
    def setUp(self):
        self.site = {
            "index.html": b"<html>hive</html>",
            "app.js": b"y" * (CHUNK_SIZE * 2 + 1),
            "empty.css": b"",
        }
        self.manifest = build_manifest(self.site)

    def test_build_fields(self):
        m = self.manifest
        self.assertIsInstance(m, Manifest)
        self.assertEqual(m.version, 1)
        self.assertEqual(set(m.assets), set(self.site))
        meta = m.assets["app.js"]
        self.assertIsInstance(meta, AssetMeta)
        self.assertEqual(meta.path, "app.js")
        self.assertEqual(meta.id, sha(self.site["app.js"]))
        self.assertEqual(meta.size, len(self.site["app.js"]))
        self.assertEqual(len(meta.chunk_ids), 3)
        self.assertEqual(m.assets["empty.css"].chunk_ids, [])
        self.assertEqual(m.assets["empty.css"].size, 0)

    def test_version_parameter(self):
        self.assertEqual(build_manifest(self.site, version=7).version, 7)

    def test_deterministic_regardless_of_dict_order(self):
        reordered = dict(reversed(list(self.site.items())))
        other = build_manifest(reordered)
        self.assertEqual(other.root, self.manifest.root)
        self.assertEqual(other.to_dict(), self.manifest.to_dict())

    def test_empty_manifest_root(self):
        m = build_manifest({})
        self.assertEqual(m.assets, {})
        self.assertEqual(m.root, sha(b""))
        self.assertTrue(m.verify_root())

    def test_single_asset_root_is_asset_id(self):
        m = build_manifest({"only.txt": b"solo"})
        self.assertEqual(m.root, sha(b"solo"))
        self.assertTrue(m.verify_root())

    def test_root_matches_documented_construction(self):
        # Two assets: leaves sorted by id, parent = sha256(left||right) raw.
        ids = sorted(sha(d) for d in (b"aaa", b"bbb"))
        expected = hashlib.sha256(
            bytes.fromhex(ids[0]) + bytes.fromhex(ids[1])
        ).hexdigest()
        self.assertEqual(build_manifest({"a": b"aaa", "b": b"bbb"}).root, expected)
        self.assertEqual(compute_root(ids), expected)

    def test_root_odd_count_duplicates_last(self):
        ids = sorted(sha(d) for d in (b"1", b"22", b"333"))
        lvl = [bytes.fromhex(i) for i in ids]
        p0 = hashlib.sha256(lvl[0] + lvl[1]).digest()
        p1 = hashlib.sha256(lvl[2] + lvl[2]).digest()  # odd last duplicated
        expected = hashlib.sha256(p0 + p1).hexdigest()
        self.assertEqual(compute_root(ids), expected)
        self.assertEqual(
            build_manifest({"a": b"1", "b": b"22", "c": b"333"}).root, expected
        )

    def test_root_changes_with_content_and_count(self):
        base = build_manifest({"a": b"aaa"})
        changed = build_manifest({"a": b"aab"})
        added = build_manifest({"a": b"aaa", "b": b"aaa"})  # same content, 2 entries
        self.assertNotEqual(base.root, changed.root)
        self.assertNotEqual(base.root, added.root)

    def test_verify_root_true_for_built(self):
        self.assertTrue(self.manifest.verify_root())

    def test_verify_root_detects_tampered_entry(self):
        d = self.manifest.to_dict()
        d["assets"]["index.html"]["id"] = sha(b"forged")
        self.assertFalse(Manifest.from_dict(d).verify_root())

    def test_verify_root_detects_added_and_removed(self):
        d = self.manifest.to_dict()
        del d["assets"]["app.js"]
        self.assertFalse(Manifest.from_dict(d).verify_root())
        d2 = self.manifest.to_dict()
        d2["assets"]["evil.js"] = {
            "path": "evil.js", "id": sha(b"evil"), "size": 4,
            "chunk_ids": [sha(b"evil")],
        }
        self.assertFalse(Manifest.from_dict(d2).verify_root())

    def test_verify_root_detects_forged_root(self):
        d = self.manifest.to_dict()
        d["root"] = sha(b"not the root")
        self.assertFalse(Manifest.from_dict(d).verify_root())

    def test_verify_root_garbage_id(self):
        d = self.manifest.to_dict()
        d["assets"]["index.html"]["id"] = "not-hex!"
        self.assertFalse(Manifest.from_dict(d).verify_root())

    def test_dict_roundtrip_and_json_safe(self):
        d = self.manifest.to_dict()
        restored = Manifest.from_dict(json.loads(json.dumps(d)))
        self.assertEqual(restored.version, self.manifest.version)
        self.assertEqual(restored.root, self.manifest.root)
        self.assertEqual(restored.to_dict(), d)
        self.assertTrue(restored.verify_root())
        for path, data in self.site.items():
            self.assertTrue(restored.verify_asset(path, data))

    def test_verify_asset(self):
        m = self.manifest
        self.assertTrue(m.verify_asset("index.html", self.site["index.html"]))
        self.assertTrue(m.verify_asset("empty.css", b""))

    def test_verify_asset_tampered_data(self):
        m = self.manifest
        self.assertFalse(m.verify_asset("index.html", b"<html>evil</html>"))
        self.assertFalse(m.verify_asset("index.html", self.site["index.html"] + b" "))
        self.assertFalse(m.verify_asset("index.html", b""))
        # Right bytes, wrong path.
        self.assertFalse(m.verify_asset("app.js", self.site["index.html"]))

    def test_verify_asset_unknown_path(self):
        self.assertFalse(self.manifest.verify_asset("nope.txt", b"whatever"))


class TestAssemble(unittest.TestCase):
    def setUp(self):
        # Non-periodic deterministic bytes, so every chunk differs.
        self.data = b"".join(
            hashlib.sha256(f"block-{i}".encode()).digest() for i in range(1100)
        )[: CHUNK_SIZE * 2 + 123]
        self.asset = make_asset("big.bin", self.data)
        self.manifest = build_manifest({"big.bin": self.data})
        self.meta = self.manifest.assets["big.bin"]
        self.chunk_map = {c.id: c.data for c in self.asset.chunks}

    def test_happy_path(self):
        self.assertEqual(assemble(self.chunk_map, self.meta), self.data)

    def test_empty_asset(self):
        meta = build_manifest({"e": b""}).assets["e"]
        self.assertEqual(assemble({}, meta), b"")

    def test_missing_chunk(self):
        partial = dict(self.chunk_map)
        del partial[self.meta.chunk_ids[1]]
        self.assertIsNone(assemble(partial, self.meta))
        self.assertIsNone(assemble({}, self.meta))

    def test_corrupt_chunk_poisoning(self):
        poisoned = dict(self.chunk_map)
        cid = self.meta.chunk_ids[0]
        poisoned[cid] = b"\x00" * len(poisoned[cid])  # same length, wrong bytes
        self.assertIsNone(assemble(poisoned, self.meta))

    def test_single_bit_flip_detected(self):
        poisoned = dict(self.chunk_map)
        cid = self.meta.chunk_ids[-1]
        raw = bytearray(poisoned[cid])
        raw[0] ^= 0x01
        poisoned[cid] = bytes(raw)
        self.assertIsNone(assemble(poisoned, self.meta))

    def test_swapped_chunks_detected(self):
        # Correct chunks, but served under each other's ids.
        a, b = self.meta.chunk_ids[0], self.meta.chunk_ids[1]
        swapped = dict(self.chunk_map)
        swapped[a], swapped[b] = self.chunk_map[b], self.chunk_map[a]
        self.assertIsNone(assemble(swapped, self.meta))

    def test_extra_chunks_ignored(self):
        extra = dict(self.chunk_map)
        extra[sha(b"unrelated")] = b"unrelated"
        self.assertEqual(assemble(extra, self.meta), self.data)

    def test_repeated_chunk_id_reused(self):
        block = b"q" * CHUNK_SIZE
        data = block + block + block
        meta = build_manifest({"r.bin": data}).assets["r.bin"]
        self.assertEqual(len(set(meta.chunk_ids)), 1)
        self.assertEqual(assemble({meta.chunk_ids[0]: block}, meta), data)

    def test_tampered_meta_id(self):
        meta = AssetMeta(path="big.bin", id=sha(b"other"),
                         size=self.meta.size, chunk_ids=list(self.meta.chunk_ids))
        self.assertIsNone(assemble(self.chunk_map, meta))

    def test_tampered_meta_size(self):
        meta = AssetMeta(path="big.bin", id=self.meta.id,
                         size=self.meta.size + 1, chunk_ids=list(self.meta.chunk_ids))
        self.assertIsNone(assemble(self.chunk_map, meta))

    def test_tampered_chunk_list(self):
        meta = AssetMeta(path="big.bin", id=self.meta.id, size=self.meta.size,
                         chunk_ids=list(reversed(self.meta.chunk_ids)))
        self.assertIsNone(assemble(self.chunk_map, meta))

    def test_non_bytes_chunk_rejected(self):
        bad = dict(self.chunk_map)
        bad[self.meta.chunk_ids[0]] = "not bytes"
        self.assertIsNone(assemble(bad, self.meta))


if __name__ == "__main__":
    unittest.main()
