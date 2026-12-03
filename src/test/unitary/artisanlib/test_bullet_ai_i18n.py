"""Catalogue integrity, language fallback, and AI response language."""

import ast
import json
from pathlib import Path
import re
from string import Formatter
import unittest

from artisanlib.bullet_ai import AIConfig, build_request
from artisanlib.bullet_ai_i18n import catalogues, get_language, set_language, tr


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.previous = get_language()
        self.addCleanup(set_language, self.previous)

    def test_japanese_english_and_fallback(self):
        set_language('en_US')
        self.assertEqual(tr('Send'), 'Send')
        set_language('ja_JP')
        self.assertEqual(tr('Send'), '送信')
        set_language('fr_FR')
        self.assertEqual(tr('Send'), 'Send')
        self.assertEqual(tr('A new untranslated message {value}', value='hello'), 'A new untranslated message hello')

    def test_catalogue_format_fields_are_preserved(self):
        formatter = Formatter()
        for language, messages in catalogues().items():
            for source, target in messages.items():
                with self.subTest(language=language, source=source):
                    fields = lambda value: {name for _, name, _, _ in formatter.parse(value) if name is not None}
                    self.assertEqual(fields(source), fields(target))
                    self.assertFalse(re.search('[\u3040-\u30ff\u4e00-\u9fff]', source))
                    # Numeric placeholders also exercise duration formatting.
                    values = {name: 3 for name in fields(source)}
                    source.format(**values)
                    target.format(**values)

    def test_every_literal_translation_call_has_a_japanese_entry(self):
        root = Path(__file__).resolve().parents[3] / 'artisanlib'
        ja = catalogues()['ja']
        for path in root.glob('bullet_ai*.py'):
            for node in ast.walk(ast.parse(path.read_text())):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'tr'
                        and node.args and isinstance(node.args[0], ast.Constant)):
                    self.assertIn(node.args[0].value, ja, f'{path.name}:{node.lineno}')

    def test_model_uses_user_language_with_ui_language_as_default(self):
        for locale in ('en', 'ja', 'de'):
            set_language(locale)
            request = build_request(AIConfig('openai', 'test-model', 'test-key'), [{'role': 'user', 'content': 'Hello'}], None)
            instructions = json.loads(request.body)['instructions']
            self.assertIn('User interface language: ' + locale, instructions)
            self.assertNotIn('日本語で簡潔に回答', instructions)
