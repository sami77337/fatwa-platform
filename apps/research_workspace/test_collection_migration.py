"""Static schema alignment evidence; actual trigger execution requires PostgreSQL."""
import importlib
import importlib.util
import re
from unittest import TestCase

from .collections import SUPPORTED


class CollectionMigrationAlignmentTests(TestCase):
    def test_forward_migration_aligns_only_the_existing_supported_resource_kinds(self):
        old = importlib.import_module(
            "apps.research_workspace.migrations.0002_collection_integrity"
        )
        name = "apps.research_workspace.migrations.0003_approved_fatwa_resource_kind"
        self.assertIsNotNone(importlib.util.find_spec(name))
        new = importlib.import_module(name)
        before = re.search(
            r"CREATE FUNCTION research_collection_item_guard\(\).*?END \$\$;",
            old.SQL, re.DOTALL,
        ).group(0)
        operation, = new.Migration.operations
        expected = before.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1).replace(
            "('REFERENCE','TRANSCRIPT','KNOWLEDGE')",
            "('REFERENCE','TRANSCRIPT','KNOWLEDGE','APPROVED_FATWA')",
        )
        self.assertEqual(operation.sql.strip(), expected)
        kinds = re.search(r"NEW.resource->>'kind' NOT IN \((.*?)\)", operation.sql).group(1)
        self.assertEqual(set(re.findall(r"'([^']+)'", kinds)), SUPPORTED - {"BOOK_VERSION", "LESSON_VERSION"})
        self.assertFalse(operation.reversible)
        self.assertEqual(new.Migration.dependencies, [("research_workspace", "0002_collection_integrity")])

    def test_book_kind_forward_migration_only_expands_the_existing_guard(self):
        previous = importlib.import_module(
            "apps.research_workspace.migrations.0003_approved_fatwa_resource_kind"
        )
        current = importlib.import_module(
            "apps.research_workspace.migrations.0004_book_version_resource_kind"
        )
        operation, = current.Migration.operations
        expected = previous.SQL.replace(
            "'KNOWLEDGE','APPROVED_FATWA')",
            "'KNOWLEDGE','APPROVED_FATWA','BOOK_VERSION')",
        )
        self.assertEqual(operation.sql.strip(), expected.strip())
        kinds = re.search(r"NEW.resource->>'kind' NOT IN \((.*?)\)", operation.sql).group(1)
        self.assertEqual(set(re.findall(r"'([^']+)'", kinds)), SUPPORTED - {"LESSON_VERSION"})
        self.assertFalse(operation.reversible)
        self.assertEqual(current.Migration.dependencies,
                         [("research_workspace", "0003_approved_fatwa_resource_kind")])

    def test_lesson_kind_forward_migration_only_expands_the_existing_guard(self):
        previous = importlib.import_module(
            "apps.research_workspace.migrations.0004_book_version_resource_kind"
        )
        current = importlib.import_module(
            "apps.research_workspace.migrations.0005_lesson_version_resource_kind"
        )
        operation, = current.Migration.operations
        expected = previous.SQL.replace(
            "'APPROVED_FATWA','BOOK_VERSION')",
            "'APPROVED_FATWA','BOOK_VERSION','LESSON_VERSION')",
        )
        self.assertEqual(operation.sql.strip(), expected.strip())
        kinds = re.search(r"NEW.resource->>'kind' NOT IN \((.*?)\)", operation.sql).group(1)
        self.assertEqual(set(re.findall(r"'([^']+)'", kinds)), SUPPORTED)
        self.assertFalse(operation.reversible)
        self.assertEqual(current.Migration.dependencies,
                         [("research_workspace", "0004_book_version_resource_kind")])
