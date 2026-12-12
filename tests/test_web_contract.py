"""Web contract tests for Slice C (SPEC.md + web/ demo).

These tests pin the binding contract for the spec and demo: the files
exist, the demo is vanilla with zero external resources, the required
controls/labels/stats are present, accessibility hooks are in place,
and SPEC.md covers every required section. They intentionally check
the contract surface, not implementation details.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "SPEC.md"
WEB = ROOT / "web"
INDEX = WEB / "index.html"
CSS = WEB / "hive.css"
JS = WEB / "hive.js"


def read(path):
    return path.read_text(encoding="utf-8")


class TestFilesExist(unittest.TestCase):
    def test_spec_exists(self):
        self.assertTrue(SPEC.is_file(), "SPEC.md missing")

    def test_web_files_exist(self):
        for path in (INDEX, CSS, JS):
            self.assertTrue(path.is_file(), f"{path.relative_to(ROOT)} missing")
            self.assertGreater(path.stat().st_size, 0, f"{path} is empty")

    def test_index_references_local_assets_only(self):
        html = read(INDEX)
        self.assertIn('href="hive.css"', html)
        self.assertIn('src="hive.js"', html)


class TestZeroExternalResources(unittest.TestCase):
    """Vanilla demo: nothing may be fetched from anywhere else."""

    def test_no_external_urls_in_web_files(self):
        for path in (INDEX, CSS, JS):
            text = read(path)
            self.assertIsNone(
                re.search(r"https?://", text),
                f"external URL found in {path.name}",
            )
            self.assertIsNone(
                re.search(r'(?:src|href)\s*=\s*["\']//', text),
                f"protocol-relative external URL in {path.name}",
            )

    def test_no_css_imports_or_remote_urls(self):
        css = read(CSS)
        self.assertNotIn("@import", css)
        self.assertIsNone(re.search(r"url\(\s*['\"]?https?:", css))
        self.assertNotIn("@font-face", css)

    def test_no_external_scripts_or_frames(self):
        html = read(INDEX)
        for tag in ("<iframe", "<embed", "<object"):
            self.assertNotIn(tag, html)


class TestRequiredControlsAndLabels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(INDEX)
        cls.js = read(JS)
        cls.css = read(CSS)

    def test_required_element_ids(self):
        for element_id in (
            "mesh-canvas",
            "kill-origin",
            "pause-toggle",
            "reset",
            "origin-status",
            "simulation-label",
            "loading-state",
            "event-log",
            "stat-origin-saved",
            "stat-availability",
            "stat-peer-hits",
            "stat-requests",
            "stat-mean-latency",
            "stat-replication",
        ):
            self.assertIn(f'id="{element_id}"', self.html,
                          f"missing element id {element_id}")

    def test_kill_origin_and_reset_labels(self):
        self.assertIn("Kill Origin", self.html)
        self.assertIn("Reset", self.html)

    def test_simulation_label_is_honest(self):
        # Binding honest-labelling rule: simulation, programmatic peers,
        # real protocol rules, not real WebRTC.
        for phrase in ("Simulation", "programmatic peers",
                       "real protocol rules", "Not real WebRTC"):
            self.assertIn(phrase, self.html, f"missing label phrase: {phrase}")

    def test_stats_labels_present(self):
        for label in ("Origin load saved", "Availability", "Peer hits"):
            self.assertIn(label, self.html, f"missing stat label: {label}")

    def test_loading_state_never_blank(self):
        self.assertIn("Loading simulation", self.html)
        self.assertIn("<noscript>", self.html)

    def test_canvas_has_text_alternative(self):
        self.assertIn('role="img"', self.html)
        self.assertIn("aria-label", self.html)
        # The event log is the textual twin of the diagram.
        self.assertIn("Event log", self.html)

    def test_keyboard_accessible_controls(self):
        # Native buttons are keyboard-operable; visible focus is styled.
        self.assertRegex(self.html, r'<button[^>]*id="kill-origin"')
        self.assertRegex(self.html, r'<button[^>]*id="reset"')
        self.assertIn(":focus-visible", self.css)
        self.assertIn("aria-pressed", self.html)  # pause toggle state

    def test_reduced_motion_respected(self):
        self.assertIn("prefers-reduced-motion", self.css)
        self.assertIn("prefers-reduced-motion", self.js)
        self.assertIn("matchMedia", self.js)

    def test_status_not_colour_only(self):
        # Offline/dead states carry text and symbols, not just colour.
        self.assertIn("OFFLINE", self.js)
        self.assertIn("✕", self.js)
        self.assertIn("not colour alone", self.html)


class TestSimulationMirrorsProtocol(unittest.TestCase):
    """The JS simulation must mirror the protocol rules from SPEC.md."""

    @classmethod
    def setUpClass(cls):
        cls.js = read(JS)

    def test_content_addressed_chunks(self):
        self.assertIn("CHUNK_SIZE = 16384", self.js)
        self.assertIn("content-addressed", self.js)

    def test_peer_selection_epsilon_weighted(self):
        self.assertIn("EPSILON = 0.1", self.js)
        self.assertIn("score /", self.js)  # score/latency weighting

    def test_peer_scoring_bounds(self):
        self.assertIn("recordSuccess", self.js)
        self.assertIn("recordFailure", self.js)
        self.assertIn("SCORE_MIN", self.js)
        self.assertIn("SCORE_MAX", self.js)

    def test_proof_of_possession_audit(self):
        self.assertIn("runAudit", self.js)
        self.assertIn("nonce", self.js)

    def test_kill_origin_behaviour(self):
        self.assertIn("killOrigin", self.js)
        self.assertIn("origin.alive = false", self.js)
        # Site keeps serving from peers after the kill.
        self.assertIn("keeps serving from peer caches", self.js)

    def test_stats_computed(self):
        for stat_id in ("stat-origin-saved", "stat-availability",
                        "stat-peer-hits"):
            self.assertIn(stat_id, self.js)


class TestSpecSections(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Normalise line wrapping so phrase checks are wrap-insensitive;
        # headings are unaffected (they contain no wrapped phrases).
        cls.spec = re.sub(r"\s+", " ", read(SPEC))

    def test_rfc_style_front_matter(self):
        for phrase in ("Status of This Memo", "Abstract",
                       "Table of Contents"):
            self.assertIn(phrase, self.spec)

    def test_required_sections(self):
        required_headings = (
            "## 1. Introduction",
            "## 2. Terminology",
            "## 3. Content Addressing",
            "## 4. Manifest and Merkle Root",
            "## 5. Chunk Exchange",
            "## 6. Proof of Possession",
            "## 7. Peer Scoring",
            "## 8. Origin-Death Behaviour",
            "## 9. Abuse Model",
            "## 10. Security Considerations",
            "## 11. Honest Limits",
        )
        for heading in required_headings:
            self.assertIn(heading, self.spec, f"missing SPEC section: {heading}")

    def test_content_addressing_details(self):
        self.assertIn("16384", self.spec)
        self.assertIn("SHA-256", self.spec)
        self.assertIn("Merkle", self.spec)

    def test_proof_of_possession_who_verifies(self):
        self.assertIn("Who can verify", self.spec)
        # Downloaders verify the chunk hash against the manifest regardless.
        self.assertIn("verifies the received chunk's hash against the manifest",
                      self.spec)

    def test_abuse_model_coverage(self):
        for topic in ("Free-riding", "Poisoning", "Sybil", "Eclipse",
                      "Privacy"):
            self.assertIn(topic, self.spec, f"abuse model missing: {topic}")
        # Poisoning is defeated by content addressing, not just mitigated.
        self.assertIn("defeated by content", self.spec)
        # Sybil/eclipse are discussed, not claimed solved.
        self.assertIn("discussed, not solved", self.spec)
        # Peers see requested chunks.
        self.assertIn("Peers see requested chunks", self.spec)

    def test_honest_limits(self):
        for phrase in ("simulation", "No real WebRTC", "NAT"):
            self.assertIn(phrase, self.spec)
        self.assertIn("programmatic peers", self.spec)

    def test_origin_death_behaviour(self):
        self.assertIn("Availability after kill", self.spec)
        self.assertIn("keeps serving", self.spec)


if __name__ == "__main__":
    unittest.main()
