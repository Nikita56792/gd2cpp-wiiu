#!/usr/bin/env python3
"""Regressions for installable-title metadata rejected by the Wii U Menu."""
import sys
import tempfile
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from package_title import TITLE_VERSION, write_app_xml, write_cos_xml, write_meta_xml
from pack_console import validate_console_xml


class ConsoleMetadata(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.title = Path(self.temp.name)
        (self.title/'code').mkdir()
        (self.title/'meta').mkdir()
        write_app_xml(self.title/'code/app.xml', '000500001337B001')
        write_cos_xml(self.title/'code/cos.xml')
        write_meta_xml(self.title/'meta/meta.xml', '000500001337B001',
                       'WUP-P-OBR0', 'Buckshot & Рулетка', 'Buckshot')

    def mutate_meta(self, change):
        path = self.title/'meta/meta.xml'
        tree = ET.parse(path)
        change(tree.getroot())
        tree.write(path, encoding='utf-8', xml_declaration=True)

    def test_complete_schema_and_utf8_names(self):
        roots = validate_console_xml(self.title)
        self.assertEqual(roots['meta'].findtext('longname_ru'), 'Buckshot & Рулетка')
        self.assertEqual(roots['meta'].findtext('version'), '33')
        self.assertIsNotNone(roots['meta'].find('add_on_unique_id31'))

    def test_reject_old_incomplete_menu_schema(self):
        self.mutate_meta(lambda root: root.remove(root.find('no_icon_database')))
        with self.assertRaisesRegex(ValueError, 'missing.*console fields'):
            validate_console_xml(self.title)

    def test_reject_old_version_one(self):
        self.mutate_meta(lambda root: setattr(root.find('version'), 'text', '1'))
        with self.assertRaisesRegex(ValueError, 'console-tested defaults'):
            validate_console_xml(self.title)

    def test_reject_old_boss_string_type(self):
        def broken(root):
            field = root.find('boss_id')
            field.set('type','string'); field.text = 'OBR0'
        self.mutate_meta(broken)
        with self.assertRaisesRegex(ValueError, 'schema/type/length'):
            validate_console_xml(self.title)

    def test_reject_old_32bit_join_mask(self):
        def broken(root):
            field = root.find('join_game_mode_mask')
            field.set('length','4'); field.text = '00000000'
        self.mutate_meta(broken)
        with self.assertRaisesRegex(ValueError, 'schema/type/length'):
            validate_console_xml(self.title)

    def test_reject_missing_localized_title(self):
        self.mutate_meta(lambda root: root.remove(root.find('longname_ru')))
        with self.assertRaises(ValueError): validate_console_xml(self.title)

    def test_reject_oversize_utf8_title(self):
        self.mutate_meta(lambda root: setattr(root.find('longname_ru'), 'text', 'Я'*256))
        with self.assertRaisesRegex(ValueError, 'oversized string'):
            validate_console_xml(self.title)

    def test_reject_application_menu_version_mismatch(self):
        self.mutate_meta(lambda root: setattr(root.find('title_version'), 'text', str(TITLE_VERSION+1)))
        with self.assertRaisesRegex(ValueError, 'title versions differ'):
            validate_console_xml(self.title)


if __name__ == '__main__': unittest.main()
