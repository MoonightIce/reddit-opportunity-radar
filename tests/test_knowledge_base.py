import tempfile
import unittest
from pathlib import Path

from src.reddit_radar.knowledge_base import (
    KnowledgeBaseError,
    inspect_knowledge_base,
    link_knowledge_base,
)


def make_knowledge_base(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "CLAUDE.md").write_text("# Instructions\n", encoding="utf-8")
    (root / "index.md").write_text("# Index\n", encoding="utf-8")
    (root / "wiki").mkdir()
    return root


class KnowledgeBaseLinkTest(unittest.TestCase):
    def test_link_creates_read_only_local_symlink_and_status_is_configured(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "project"
            target = make_knowledge_base(Path(tmpdir) / "LLM-Wiki")

            result = link_knowledge_base(target, project_root=root)
            status = inspect_knowledge_base(project_root=root)

            self.assertEqual(result.state, "configured")
            self.assertEqual(status.state, "configured")
            self.assertEqual(status.resolved_path, target.resolve())
            self.assertTrue((root / ".local" / "knowledge-base").is_symlink())

    def test_status_is_unconfigured_without_a_local_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            status = inspect_knowledge_base(project_root=Path(tmpdir) / "project")

            self.assertEqual(status.state, "unconfigured")
            self.assertEqual(status.exit_code, 0)
            self.assertIsNone(status.resolved_path)

    def test_link_rejects_target_missing_required_entries_without_half_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "project"
            target = Path(tmpdir) / "LLM-Wiki"
            target.mkdir()
            (target / "CLAUDE.md").write_text("# Instructions\n", encoding="utf-8")

            with self.assertRaises(KnowledgeBaseError) as context:
                link_knowledge_base(target, project_root=root)

            self.assertIn("index.md", str(context.exception))
            self.assertFalse((root / ".local" / "knowledge-base").exists())
            self.assertFalse((root / ".local" / "knowledge-base").is_symlink())

    def test_status_is_invalid_for_a_broken_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "project"
            link = root / ".local" / "knowledge-base"
            link.parent.mkdir(parents=True)
            link.symlink_to(Path(tmpdir) / "missing-LLM-Wiki", target_is_directory=True)

            status = inspect_knowledge_base(project_root=root)

            self.assertEqual(status.state, "invalid")
            self.assertEqual(status.exit_code, 1)
            self.assertIn("does not exist", status.message)

    def test_status_is_invalid_for_a_self_referential_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "project"
            link = root / ".local" / "knowledge-base"
            link.parent.mkdir(parents=True)
            link.symlink_to(link, target_is_directory=True)

            status = inspect_knowledge_base(project_root=root)

            self.assertEqual(status.state, "invalid")
            self.assertEqual(status.exit_code, 1)
            self.assertIn("symlink loop", status.message)
            self.assertEqual(status.resolved_path, link.absolute())

    def test_status_is_invalid_for_an_existing_wrong_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "project"
            target = Path(tmpdir) / "not-a-knowledge-base"
            target.mkdir()
            link = root / ".local" / "knowledge-base"
            link.parent.mkdir(parents=True)
            link.symlink_to(target, target_is_directory=True)

            status = inspect_knowledge_base(project_root=root)

            self.assertEqual(status.state, "invalid")
            self.assertEqual(status.exit_code, 1)
            self.assertIn("CLAUDE.md", status.message)

    def test_repeated_link_to_same_target_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "project"
            target = make_knowledge_base(Path(tmpdir) / "LLM-Wiki")

            first = link_knowledge_base(target, project_root=root)
            second = link_knowledge_base(target, project_root=root)

            self.assertEqual(first.state, "configured")
            self.assertEqual(second.state, "configured")
            self.assertEqual(second.resolved_path, target.resolve())
            self.assertTrue((root / ".local" / "knowledge-base").is_symlink())


if __name__ == "__main__":
    unittest.main()
